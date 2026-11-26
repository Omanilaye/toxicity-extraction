"""Step 3: schema for one extracted toxicity record.

The Field descriptions are sent to the LLM as part of the JSON schema in step 4,
so they double as extraction instructions. Keep them short and concrete.
"""

from typing import Optional

from pydantic import BaseModel, Field


class ToxRecord(BaseModel):
    chemical: str = Field(description="Test substance as written in the paper, e.g. 'Cu(II)' or 'CuSO4'.")
    species: str = Field(description="Test organism, e.g. 'Daphnia magna'.")
    effect: Optional[str] = Field(None, description="Observed effect: immobilisation, mortality, growth, reproduction ...")
    endpoint: str = Field(description="EC50, LC50, NOEC, LOEC, EC10 ...")
    value: float = Field(description="Point estimate exactly as reported, in the paper's own unit.")
    ci_lower: Optional[float] = Field(None, description="Lower 95% confidence limit, if reported.")
    ci_upper: Optional[float] = Field(None, description="Upper 95% confidence limit, if reported.")
    unit: str = Field(description="Unit as written, e.g. 'mg/L' or 'mg-metal/L'.")
    duration: Optional[float] = Field(None, description="Exposure duration as a number, e.g. 48.")
    duration_unit: Optional[str] = Field(None, description="'h' or 'd'.")
    concentration_type: Optional[str] = Field(None, description="'nominal' or 'measured'; null if not stated.")
    test_condition: Optional[str] = Field(
        None,
        description="Treatment that modifies the test, e.g. 'control (no chelator)' or 'EDTA 10 mg/L'.",
    )
    page: Optional[int] = Field(None, description="PDF page number, if it can be determined.")
    evidence_quote: str = Field(
        description="The exact sentence or table row from the text that contains this value. Copy it verbatim."
    )


class Extraction(BaseModel):
    records: list[ToxRecord]


if __name__ == "__main__":
    # Sanity check: build the copper control record by hand and print the schema.
    example = ToxRecord(
        chemical="Cu(II)",
        species="Daphnia magna",
        effect="immobilisation",
        endpoint="EC50",
        value=0.0054,
        ci_lower=0.0030,
        ci_upper=0.0068,
        unit="mg/L",
        duration=48,
        duration_unit="h",
        concentration_type=None,
        test_condition="control (no chelator)",
        page=6,
        evidence_quote="When the test solution did not contain any chelators, the EC50 values for "
        "Cu(II), Zn(II), Pb(II), Cd(II) and As(V) were 0.0054, 0.55, 0.40, 0.0080, and 2.3 mg/L, respectively.",
    )
    print(example.model_dump_json(indent=2))
    print(f"\nSchema has {len(Extraction.model_json_schema()['$defs']['ToxRecord']['properties'])} fields per record.")
