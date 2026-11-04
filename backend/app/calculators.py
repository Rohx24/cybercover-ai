"""
Deterministic risk calculators for CyberCover AI.

CORE RULE: every number the user sees comes from this file.
These are pure functions: no LLM, no API calls, no database. The same input
always gives the same output, which makes them easy to unit test and easy to
trust.

All money amounts are in Indian Rupees (INR).
"""

import math
from typing import Literal

# ---------------------------------------------------------------------------
# 1. Posture score constants
# ---------------------------------------------------------------------------
BASE_POINTS = 10
MFA_POINTS = 25
BACKUP_POINTS = 20
PATCHING_POINTS = {"monthly": 20, "quarterly": 10, "rarely": 0}
ENDPOINT_PROTECTION_POINTS = 15
STAFF_TRAINING_POINTS = 10
PENALTY_PER_INCIDENT = 5
MAX_INCIDENT_PENALTY = 20
MIN_SCORE = 0
MAX_SCORE = 100
MAX_GAPS_REPORTED = 3

# A score at or above the threshold gets that band. Checked top to bottom.
BAND_THRESHOLDS = [(80, "Low"), (60, "Moderate"), (40, "High"), (0, "Critical")]

# ---------------------------------------------------------------------------
# 2. Breach exposure constants
# ---------------------------------------------------------------------------
COST_PER_RECORD_INR = {
    "healthcare": 9000,
    "finance": 7500,
    "tech": 5500,
    "retail": 4500,
    "other": 4000,
}
DEFAULT_INDUSTRY = "other"
LOSS_LOW_MULTIPLIER = 0.5
LOSS_HIGH_MULTIPLIER = 1.5
REVENUE_COVER_PERCENT = 1
MIN_COVER_INR = 25_00_000  # 25 lakh (Python allows underscores anywhere in a number)
COVER_ROUNDING_INR = 10_00_000  # 10 lakh

# ---------------------------------------------------------------------------
# 3. Phishing risk constants
# ---------------------------------------------------------------------------
HIGH_RISK_CLICK_RATE_PCT = 20
HIGH_RISK_REPORT_RATE_PCT = 10  # reporting BELOW this is high risk
MEDIUM_RISK_CLICK_RATE_PCT = 10

# ---------------------------------------------------------------------------
# Unit conversion (used when the user says "5 crore" instead of 50000000)
# ---------------------------------------------------------------------------
INR_UNIT_MULTIPLIERS = {
    "rupees": 1,
    "thousand": 1_000,
    "lakh": 1_00_000,
    "million": 10_00_000,
    "crore": 1_00_00_000,
}

PatchingFrequency = Literal["monthly", "quarterly", "rarely"]
RevenueUnit = Literal["rupees", "thousand", "lakh", "million", "crore"]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

# Raise a clear error for negative counts or amounts. Calculators validate
# their own inputs so they stay safe even when called without the API layer.
def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} cannot be negative (got {value}).")


# Raise a clear error if a percentage is outside 0-100.
def _require_percentage(name: str, value: float) -> None:
    if not 0 <= value <= 100:
        raise ValueError(f"{name} must be between 0 and 100 (got {value}).")


# Format a rupee amount with Indian digit grouping: 2500000 -> "₹25,00,000".
# Formatting lives here (not in the LLM) so the explainer can quote it verbatim.
def format_inr(amount: float) -> str:
    digits = str(int(round(amount)))
    if len(digits) <= 3:
        return f"₹{digits}"
    last_three, rest = digits[-3:], digits[:-3]
    groups = []
    while len(rest) > 2:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    groups.insert(0, rest)
    return "₹" + ",".join(groups + [last_three])


# Turn "2.5 crore" into 25000000. The LLM only reports the number and unit it
# heard; the multiplication happens here so the LLM never does arithmetic.
def to_inr(amount: float, unit: RevenueUnit) -> int:
    if unit not in INR_UNIT_MULTIPLIERS:
        raise ValueError(f"unit must be one of {list(INR_UNIT_MULTIPLIERS)} (got {unit!r}).")
    _require_non_negative("amount", amount)
    return round(amount * INR_UNIT_MULTIPLIERS[unit])


# ---------------------------------------------------------------------------
# 1. Security posture score
# ---------------------------------------------------------------------------

# Map a 0-100 score to its risk band using BAND_THRESHOLDS.
def _band_for(score: int) -> str:
    for threshold, band in BAND_THRESHOLDS:
        if score >= threshold:
            return band
    return "Critical"


# Pick up to 3 controls that lost points, biggest loss first. sorted() is
# stable, so ties keep the order the controls were listed in.
def _top_gaps(controls: list[tuple[str, int, int, str]]) -> list[dict]:
    gaps = [
        {"control": name, "points_lost": max_pts - earned, "recommendation": advice}
        for name, earned, max_pts, advice in controls
        if earned < max_pts
    ]
    gaps.sort(key=lambda gap: gap["points_lost"], reverse=True)
    return gaps[:MAX_GAPS_REPORTED]


# Score a company's security controls out of 100, assign a risk band and
# list the biggest gaps. Higher score = better security = lower risk.
def posture_score(
    mfa: bool,
    backups: bool,
    patching_frequency: PatchingFrequency,
    endpoint_protection: bool,
    staff_training: bool,
    past_incidents: int,
) -> dict:
    if patching_frequency not in PATCHING_POINTS:
        raise ValueError(
            f"patching_frequency must be one of {list(PATCHING_POINTS)} "
            f"(got {patching_frequency!r})."
        )
    _require_non_negative("past_incidents", past_incidents)

    # (control, points earned, max points, recommendation if missing)
    controls = [
        ("mfa", MFA_POINTS if mfa else 0, MFA_POINTS,
         "Turn on multi-factor authentication (MFA) for all accounts"),
        ("backups", BACKUP_POINTS if backups else 0, BACKUP_POINTS,
         "Set up regular, tested backups"),
        ("patching", PATCHING_POINTS[patching_frequency], PATCHING_POINTS["monthly"],
         "Patch systems monthly"),
        ("endpoint_protection",
         ENDPOINT_PROTECTION_POINTS if endpoint_protection else 0,
         ENDPOINT_PROTECTION_POINTS,
         "Install endpoint protection (antivirus/EDR) on all devices"),
        ("staff_training", STAFF_TRAINING_POINTS if staff_training else 0,
         STAFF_TRAINING_POINTS,
         "Run security awareness training for staff"),
    ]

    penalty = min(past_incidents * PENALTY_PER_INCIDENT, MAX_INCIDENT_PENALTY)
    breakdown = {name: earned for name, earned, _, _ in controls}
    breakdown["base"] = BASE_POINTS
    breakdown["incident_penalty"] = -penalty

    score = max(MIN_SCORE, min(MAX_SCORE, sum(breakdown.values())))

    return {
        "score": score,
        "band": _band_for(score),
        "gaps": _top_gaps(controls),
        "breakdown": breakdown,
        "assumptions": [
            f"Points: MFA {MFA_POINTS}, backups {BACKUP_POINTS}, patching monthly "
            f"{PATCHING_POINTS['monthly']} / quarterly {PATCHING_POINTS['quarterly']} "
            f"/ rarely {PATCHING_POINTS['rarely']}, endpoint protection "
            f"{ENDPOINT_PROTECTION_POINTS}, staff training {STAFF_TRAINING_POINTS}, "
            f"base {BASE_POINTS}.",
            f"Penalty of {PENALTY_PER_INCIDENT} points per past incident, "
            f"capped at {MAX_INCIDENT_PENALTY}.",
            f"Score is clamped to {MIN_SCORE}-{MAX_SCORE}.",
            "Bands: 80+ Low, 60-79 Moderate, 40-59 High, below 40 Critical.",
        ],
    }


# ---------------------------------------------------------------------------
# 2. Breach exposure and suggested insurance cover
# ---------------------------------------------------------------------------

# Round an amount UP to the next multiple of `step` (e.g. next 10 lakh).
def _round_up_to(amount: float, step: int) -> int:
    return math.ceil(amount / step) * step


# Estimate what a data breach could cost and how much cyber insurance cover
# to suggest. Unknown industries fall back to the "other" cost per record.
def breach_exposure(records_held: int, industry: str, annual_revenue: int) -> dict:
    _require_non_negative("records_held", records_held)
    _require_non_negative("annual_revenue", annual_revenue)

    industry_key = industry.strip().lower()
    industry_used = industry_key if industry_key in COST_PER_RECORD_INR else DEFAULT_INDUSTRY
    cost_per_record = COST_PER_RECORD_INR[industry_used]

    base = records_held * cost_per_record
    loss_low = round(base * LOSS_LOW_MULTIPLIER)
    loss_high = round(base * LOSS_HIGH_MULTIPLIER)
    revenue_cover = annual_revenue * REVENUE_COVER_PERCENT / 100

    # The largest of the three candidates decides the cover.
    candidates = {
        "expected_loss_high": loss_high,
        "revenue_floor": revenue_cover,
        "minimum_floor": MIN_COVER_INR,
    }
    cover_basis = max(candidates, key=candidates.get)
    suggested_cover = _round_up_to(candidates[cover_basis], COVER_ROUNDING_INR)

    return {
        "industry_used": industry_used,
        "cost_per_record": cost_per_record,
        "records_held": records_held,
        "base_exposure": base,
        "expected_loss_low": loss_low,
        "expected_loss_high": loss_high,
        "revenue_floor": round(revenue_cover),
        "suggested_cover": suggested_cover,
        "cover_basis": cover_basis,
        "display": {
            "base_exposure": format_inr(base),
            "expected_loss_low": format_inr(loss_low),
            "expected_loss_high": format_inr(loss_high),
            "revenue_floor": format_inr(revenue_cover),
            "suggested_cover": format_inr(suggested_cover),
        },
        "assumptions": [
            f"Cost per breached record for {industry_used}: {format_inr(cost_per_record)}"
            + ("" if industry_used == industry_key else f" (industry '{industry}' not recognised, used 'other')")
            + ".",
            f"Expected loss range is {LOSS_LOW_MULTIPLIER}x to {LOSS_HIGH_MULTIPLIER}x "
            f"of records held x cost per record.",
            f"Suggested cover is the largest of: high expected loss, "
            f"{REVENUE_COVER_PERCENT}% of annual revenue, or {format_inr(MIN_COVER_INR)}.",
            f"Suggested cover is rounded up to the nearest {format_inr(COVER_ROUNDING_INR)}.",
            "All amounts are in INR.",
        ],
    }


# ---------------------------------------------------------------------------
# 3. Phishing risk
# ---------------------------------------------------------------------------

# Round to the nearest whole number with .5 always going up. Python's built-in
# round() uses "banker's rounding" (round(2.5) == 2), which surprises people.
def _round_half_up(value: float) -> int:
    return math.floor(value + 0.5)


# Classify phishing risk from a phishing simulation (or best guess) and
# estimate how many employees would likely click a malicious link.
def phishing_risk(employee_count: int, click_rate_pct: float, report_rate_pct: float) -> dict:
    _require_non_negative("employee_count", employee_count)
    _require_percentage("click_rate_pct", click_rate_pct)
    _require_percentage("report_rate_pct", report_rate_pct)

    likely_clickers = _round_half_up(employee_count * click_rate_pct / 100)

    if click_rate_pct >= HIGH_RISK_CLICK_RATE_PCT:
        risk_level = "High"
        reason = f"Click rate of {click_rate_pct:g}% is at or above {HIGH_RISK_CLICK_RATE_PCT}%."
    elif report_rate_pct < HIGH_RISK_REPORT_RATE_PCT:
        risk_level = "High"
        reason = f"Report rate of {report_rate_pct:g}% is below {HIGH_RISK_REPORT_RATE_PCT}%."
    elif click_rate_pct >= MEDIUM_RISK_CLICK_RATE_PCT:
        risk_level = "Medium"
        reason = f"Click rate of {click_rate_pct:g}% is at or above {MEDIUM_RISK_CLICK_RATE_PCT}%."
    else:
        risk_level = "Low"
        reason = (
            f"Click rate of {click_rate_pct:g}% is below {MEDIUM_RISK_CLICK_RATE_PCT}% "
            f"and report rate of {report_rate_pct:g}% is at least {HIGH_RISK_REPORT_RATE_PCT}%."
        )

    return {
        "risk_level": risk_level,
        "likely_clickers": likely_clickers,
        "reason": reason,
        "assumptions": [
            f"High risk if click rate >= {HIGH_RISK_CLICK_RATE_PCT}% "
            f"or report rate < {HIGH_RISK_REPORT_RATE_PCT}%.",
            f"Medium risk if click rate >= {MEDIUM_RISK_CLICK_RATE_PCT}%; otherwise Low.",
            "Likely clickers = employees x click rate, rounded to the nearest person.",
        ],
    }
