"""Step 6: compare extracted records with the ECOTOX export (the answer key).

Match on species + endpoint + duration + metal, after converting units:
  concentration -> mg/L, duration -> hours.
Each ECOTOX row becomes  found / wrong value / missed;  each unmatched extracted
record becomes  extra  (in the paper but not in ECOTOX).

Reads  data/ecotox/*.txt (ECOTOX "Delimited" export), outputs/extraction.json,
       outputs/verification.csv (optional, from step 5)
Writes outputs/comparison.csv and outputs/comparison.md (table for the README)

Run from the project root:  python src/compare.py [outputs/extraction_agent.json]
(the _agent suffix carries over: verification_agent.csv in, comparison_agent.* out)
"""

import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"
REL_TOL = 0.01  # values within 1 % count as equal (rounding)
ECOTOX_REF = "170005"  # Nakajima et al. 2012; an author search also returns co-authored papers

# Metal named in an ECOTOX chemical name, or by its symbol in the paper ("Cu(II)", "CuSO4").
ELEMENTS = {"copper": "Cu", "zinc": "Zn", "lead": "Pb", "cadmium": "Cd", "arsen": "As",
            "nickel": "Ni", "chromium": "Cr", "mercury": "Hg", "silver": "Ag"}
TO_MG_PER_L = {"g/l": 1e3, "mg/l": 1.0, "ug/l": 1e-3, "µg/l": 1e-3, "ng/l": 1e-6}
TO_HOURS = {"h": 1, "hr": 1, "hour": 1, "hours": 1, "hour(s)": 1, "d": 24, "day": 24, "days": 24, "day(s)": 24}


def element(name: str) -> str | None:
    low = name.lower()
    for word, sym in ELEMENTS.items():
        if word in low:
            return sym
    m = re.match(r"([A-Z][a-z]?)", name.strip())
    return m.group(1) if m and m.group(1) in ELEMENTS.values() else None


def to_mg_per_l(value: float, unit: str) -> float | None:
    # 'AI mg/L' (active ingredient) and 'mg-metal/L' both mean mg/L here.
    u = unit.lower().replace("ai ", "").replace("-metal", "").replace(" ", "")
    factor = TO_MG_PER_L.get(u)
    return value * factor if factor is not None else None


def to_hours(value, unit) -> float | None:
    if value is None or unit is None or (isinstance(value, float) and math.isnan(value)):
        return None
    factor = TO_HOURS.get(str(unit).strip().lower())
    return float(value) * factor if factor else None


def is_control(cond) -> bool:
    return cond is None or bool(re.search(r"control|no chelator|none", str(cond), re.I))


def load_ecotox() -> pd.DataFrame:
    frames = []
    for path in sorted((ROOT / "data" / "ecotox").glob("*.txt")):
        df = pd.read_csv(path, sep="|", dtype=str)
        df.columns = [c.strip() for c in df.columns]
        frames.append(df.apply(lambda col: col.str.strip()))
    df = pd.concat(frames, ignore_index=True)
    other = df[df["Reference Number"] != ECOTOX_REF]
    if len(other):
        print(f"Skipping {len(other)} ECOTOX row(s) from other references: "
              + ", ".join(sorted(set(other["Author"].str.split(",").str[0] + " (ref " + other["Reference Number"] + ")"))))
    df = df[df["Reference Number"] == ECOTOX_REF].reset_index(drop=True)
    return pd.DataFrame({
        "ecotox_chemical": df["Chemical Name"],
        "element": df["Chemical Name"].map(element),
        "species": df["Species Scientific Name"].str.lower(),
        "endpoint": df["Endpoint"].str.upper(),
        "value_mg_l": [to_mg_per_l(float(v), u) for v, u in zip(df["Conc 1 Mean (Standardized)"], df["Conc 1 Units (Standardized)"])],
        "hours": [to_hours(v, u) for v, u in zip(df["Observed Duration Mean (Days)"], df["Observed Duration Units (Days)"])],
        "ref": df["Reference Number"],
    })


def load_extraction(path: Path, suffix: str) -> pd.DataFrame:
    recs = json.loads(path.read_text(encoding="utf-8"))["records"]
    ext = pd.DataFrame(recs)
    ext["i"] = range(len(ext))
    ext["element"] = ext["chemical"].map(element)
    ext["species_l"] = ext["species"].str.lower()
    ext["endpoint_u"] = ext["endpoint"].str.upper()
    ext["value_mg_l"] = [to_mg_per_l(v, u) for v, u in zip(ext["value"], ext["unit"])]
    ext["hours"] = [to_hours(v, u) for v, u in zip(ext["duration"], ext["duration_unit"])]
    ver = OUT / f"verification{suffix}.csv"
    ext["supported"] = pd.read_csv(ver)["supported"].values if ver.exists() else None
    return ext


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "extraction.json"
    suffix = path.stem.removeprefix("extraction")  # extraction_agent.json -> "_agent"
    eco, ext = load_ecotox(), load_extraction(path, suffix)
    rows, used = [], set()

    for _, e in eco.iterrows():
        cand = ext[
            (ext.species_l == e.species) & (ext.endpoint_u == e.endpoint)
            & (ext.hours == e.hours) & (ext.element == e.element) & ~ext.i.isin(used)
        ]
        if cand.empty:
            # Explain the miss: which key had no match?
            same_metal = ext[ext.element == e.element]
            if same_metal.empty:
                reason = f"no record for {e.element}"
            elif same_metal[same_metal.endpoint_u == e.endpoint].empty:
                reason = f"{e.element} extracted, but not as {e.endpoint}"
            else:
                reason = f"{e.element} {e.endpoint} extracted, but duration differs from {e.hours:g} h"
            rows.append({**e.to_dict(), "status": "missed", "extracted_mg_l": None, "test_condition": None,
                         "supported": None, "reason": reason})
            continue

        # ECOTOX only lists control tests here, so prefer control records, then the closest value.
        cand = cand.assign(ctrl=cand.test_condition.map(is_control),
                           diff=(cand.value_mg_l - e.value_mg_l).abs())
        best = cand.sort_values(["ctrl", "diff"], ascending=[False, True]).iloc[0]
        used.add(best.i)
        ok = math.isclose(best.value_mg_l, e.value_mg_l, rel_tol=REL_TOL)
        reason = "" if ok else f"extracted {best.value_mg_l:g} vs ECOTOX {e.value_mg_l:g} mg/L"
        if ok and not best.ctrl:
            reason = f"value matches, but labelled '{best.test_condition}'"
        rows.append({**e.to_dict(), "status": "found" if ok else "wrong value", "extracted_mg_l": best.value_mg_l,
                     "test_condition": best.test_condition, "supported": best.supported, "reason": reason})

    for _, x in ext[~ext.i.isin(used)].iterrows():
        rows.append({"ecotox_chemical": None, "element": x.element, "species": x.species_l, "endpoint": x.endpoint_u,
                     "value_mg_l": None, "hours": x.hours, "ref": None, "status": "extra",
                     "extracted_mg_l": x.value_mg_l, "test_condition": x.test_condition, "supported": x.supported,
                     "reason": "in the paper, not in ECOTOX" + ("" if is_control(x.test_condition) else " (treatment, not control)")})

    df = pd.DataFrame(rows)
    df.to_csv(OUT / f"comparison{suffix}.csv", index=False)

    key = df[df.status != "extra"]
    table = key[["element", "endpoint", "hours", "value_mg_l", "extracted_mg_l", "status", "reason"]].rename(columns={
        "element": "Metal", "endpoint": "Endpoint", "hours": "Duration (h)",
        "value_mg_l": "ECOTOX (mg/L)", "extracted_mg_l": "Extracted (mg/L)", "status": "Status", "reason": "Reason"})
    (OUT / f"comparison{suffix}.md").write_text(table.to_markdown(index=False), encoding="utf-8")

    counts = key.status.value_counts()
    extras = df[df.status == "extra"]
    print(f"ECOTOX rows: {len(eco)}  |  extracted records: {len(ext)}")
    print(f"  found:       {counts.get('found', 0)}")
    print(f"  wrong value: {counts.get('wrong value', 0)}")
    print(f"  missed:      {counts.get('missed', 0)}")
    print(f"  extra:       {len(extras)}  ({(~extras.test_condition.map(is_control)).sum()} are treatments ECOTOX doesn't list)")
    print()
    print(table.to_string(index=False))
    print(f"\n-> outputs/comparison{suffix}.csv, outputs/comparison{suffix}.md")


if __name__ == "__main__":
    main()
