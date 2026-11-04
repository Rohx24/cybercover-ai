"""
Pydantic models: the "contracts" of the app.

Three groups:
1. LLM output   - what the intent parser must return (structured output).
2. Calculator inputs - strict validation before any calculator runs.
3. API bodies   - request/response shapes for FastAPI.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.calculators import PatchingFrequency, RevenueUnit

Scenario = Literal["posture_score", "breach_exposure", "phishing_risk"]


# ---------------------------------------------------------------------------
# 1. LLM structured output (intent parser)
# ---------------------------------------------------------------------------

# Every parameter any calculator might need. All are nullable: the LLM fills
# in what the user said and leaves the rest as null. No defaults on purpose,
# so OpenAI's strict structured-output mode accepts the schema.
class ExtractedParams(BaseModel):
    mfa: bool | None = Field(description="Uses multi-factor authentication")
    backups: bool | None = Field(description="Has regular data backups")
    patching_frequency: PatchingFrequency | None = Field(
        description="How often software is patched/updated"
    )
    endpoint_protection: bool | None = Field(
        description="Has antivirus / endpoint protection on devices"
    )
    staff_training: bool | None = Field(description="Staff get security awareness training")
    past_incidents: int | None = Field(description="Number of past security incidents")
    records_held: int | None = Field(description="Number of customer/personal data records held")
    industry: str | None = Field(
        description="One of: healthcare, finance, tech, retail, other"
    )
    annual_revenue_amount: float | None = Field(
        description="The annual revenue number exactly as the user said it, e.g. 2.5 for '2.5 crore'"
    )
    annual_revenue_unit: RevenueUnit | None = Field(
        description="The unit the user used for revenue: rupees, thousand, lakh, million or crore"
    )
    employee_count: int | None = Field(description="Number of employees")
    click_rate_pct: float | None = Field(
        description="Percent of staff who click phishing links, 0-100"
    )
    report_rate_pct: float | None = Field(
        description="Percent of staff who report phishing emails, 0-100"
    )


# What the intent parser LLM returns. Missing fields are NOT asked from the
# LLM; graph.py computes them in code, which is more reliable.
class IntentResult(BaseModel):
    scenario: Literal["posture_score", "breach_exposure", "phishing_risk", "out_of_scope"] = Field(
        description="Which calculation the user wants, or out_of_scope"
    )
    params: ExtractedParams


# ---------------------------------------------------------------------------
# 2. Calculator inputs (validated before dispatch)
# ---------------------------------------------------------------------------

# Inputs for calculators.posture_score.
class PostureInput(BaseModel):
    mfa: bool
    backups: bool
    patching_frequency: PatchingFrequency
    endpoint_protection: bool
    staff_training: bool
    past_incidents: int = Field(ge=0)


# Inputs for calculators.breach_exposure.
class BreachInput(BaseModel):
    records_held: int = Field(ge=0)
    industry: str = Field(min_length=1)
    annual_revenue: int = Field(ge=0)


# Inputs for calculators.phishing_risk.
class PhishingInput(BaseModel):
    employee_count: int = Field(ge=0)
    click_rate_pct: float = Field(ge=0, le=100)
    report_rate_pct: float = Field(ge=0, le=100)


# Scenario name -> input model. The model's fields are the required fields.
SCENARIO_INPUTS: dict[str, type[BaseModel]] = {
    "posture_score": PostureInput,
    "breach_exposure": BreachInput,
    "phishing_risk": PhishingInput,
}


# ---------------------------------------------------------------------------
# 3. API request / response bodies
# ---------------------------------------------------------------------------

# Body of POST /api/chat.
class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=4000)


# The calculation part of a chat response.
class AssessmentResult(BaseModel):
    scenario: Scenario
    calculator_output: dict
    explanation: str
    assumptions: list[str]


# Response of POST /api/chat.
class ChatResponse(BaseModel):
    session_id: str
    type: Literal["clarifying_question", "result", "out_of_scope", "error"]
    message: str
    result: AssessmentResult | None = None


# One row of GET /api/history.
class HistoryItem(BaseModel):
    id: int
    scenario: str
    inputs: dict
    result: dict
    created_at: str
