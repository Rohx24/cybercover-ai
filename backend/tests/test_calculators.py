"""
Unit tests for the deterministic calculators.

No API key, network or database needed: the calculators are pure functions.
Run from the backend/ folder with:  python -m pytest -v
"""

from collections.abc import Callable

import pytest

from app.calculators import breach_exposure, format_inr, phishing_risk, posture_score, to_inr


# ---------------------------------------------------------------------------
# Shared contract: every calculator returns assumptions
# ---------------------------------------------------------------------------

# The UI shows "assumptions" verbatim, so every calculator must return a
# non-empty list of non-empty strings under that exact key.
@pytest.mark.parametrize(
    "run_calculator",
    [
        lambda: posture_score(True, True, "monthly", True, True, past_incidents=0),
        lambda: breach_exposure(records_held=1000, industry="retail", annual_revenue=5_00_00_000),
        lambda: phishing_risk(employee_count=40, click_rate_pct=18, report_rate_pct=8),
    ],
    ids=["posture_score", "breach_exposure", "phishing_risk"],
)
def test_every_calculator_returns_non_empty_assumptions(run_calculator: Callable[[], dict]) -> None:
    assumptions = run_calculator()["assumptions"]
    assert isinstance(assumptions, list) and len(assumptions) > 0
    assert all(isinstance(item, str) and item.strip() for item in assumptions)


# ---------------------------------------------------------------------------
# posture_score
# ---------------------------------------------------------------------------

# Every control in place and no incidents should give the maximum score.
def test_posture_perfect_score() -> None:
    result = posture_score(True, True, "monthly", True, True, past_incidents=0)
    assert result["score"] == 100
    assert result["band"] == "Low"
    assert result["gaps"] == []


# Nothing in place plus many incidents goes below zero, so it must clamp to 0.
def test_posture_worst_score_clamps_to_zero() -> None:
    result = posture_score(False, False, "rarely", False, False, past_incidents=10)
    assert result["score"] == 0
    assert result["band"] == "Critical"
    # Only the top 3 gaps, biggest loss first. Backups and patching tie at 20,
    # so they keep their listed order.
    assert [g["control"] for g in result["gaps"]] == ["mfa", "backups", "patching"]


# The incident penalty stops growing at 20 points.
def test_posture_incident_penalty_is_capped() -> None:
    four = posture_score(True, True, "monthly", True, True, past_incidents=4)
    ten = posture_score(True, True, "monthly", True, True, past_incidents=10)
    assert four["score"] == ten["score"] == 80
    assert ten["breakdown"]["incident_penalty"] == -20


# Quarterly patching earns half the patching points and shows up as a gap.
def test_posture_quarterly_patching_is_partial_gap() -> None:
    result = posture_score(True, True, "quarterly", True, True, past_incidents=0)
    assert result["score"] == 90
    assert result["gaps"] == [
        {"control": "patching", "points_lost": 10, "recommendation": "Patch systems monthly"}
    ]


# Scores exactly on a band threshold fall into the better band.
@pytest.mark.parametrize(
    "args, expected_score, expected_band",
    [
        ((True, True, "quarterly", True, False, 0), 80, "Low"),
        ((True, True, "rarely", True, False, 0), 70, "Moderate"),
        ((True, False, "rarely", True, False, 2), 40, "High"),
        ((True, True, "rarely", True, False, 2), 60, "Moderate"),
        ((False, False, "quarterly", False, True, 0), 30, "Critical"),
    ],
)
def test_posture_band_boundaries(args: tuple, expected_score: int, expected_band: str) -> None:
    result = posture_score(*args)
    assert result["score"] == expected_score
    assert result["band"] == expected_band


# Bad inputs are rejected with a ValueError.
def test_posture_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        posture_score(True, True, "weekly", True, True, 0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        posture_score(True, True, "monthly", True, True, -1)


# ---------------------------------------------------------------------------
# breach_exposure
# ---------------------------------------------------------------------------

# Typical case: high expected loss drives the cover, rounded up to 10 lakh.
def test_breach_known_industry() -> None:
    result = breach_exposure(records_held=1000, industry="retail", annual_revenue=5_00_00_000)
    assert result["cost_per_record"] == 4500
    assert result["base_exposure"] == 45_00_000
    assert result["expected_loss_low"] == 22_50_000
    assert result["expected_loss_high"] == 67_50_000
    assert result["suggested_cover"] == 70_00_000
    assert result["cover_basis"] == "expected_loss_high"


# Unknown industries fall back to "other"; matching ignores case and spaces.
def test_breach_unknown_industry_uses_other() -> None:
    assert breach_exposure(100, "agriculture", 0)["cost_per_record"] == 4000
    assert breach_exposure(100, "agriculture", 0)["industry_used"] == "other"
    assert breach_exposure(100, "  HealthCare ", 0)["cost_per_record"] == 9000


# Tiny exposure hits the 25 lakh floor, which then rounds up to 30 lakh.
def test_breach_minimum_cover_floor() -> None:
    result = breach_exposure(records_held=10, industry="tech", annual_revenue=10_00_000)
    assert result["cover_basis"] == "minimum_floor"
    assert result["suggested_cover"] == 30_00_000


# Zero records still gets the minimum cover.
def test_breach_zero_records() -> None:
    result = breach_exposure(records_held=0, industry="finance", annual_revenue=0)
    assert result["expected_loss_high"] == 0
    assert result["suggested_cover"] == 30_00_000


# 1% of revenue drives the cover; a fractional amount rounds UP,
# an exact multiple of 10 lakh stays as it is.
def test_breach_revenue_floor_rounding() -> None:
    fractional = breach_exposure(10, "retail", annual_revenue=52_34_56_789)
    assert fractional["cover_basis"] == "revenue_floor"
    assert fractional["suggested_cover"] == 60_00_000

    exact = breach_exposure(10, "retail", annual_revenue=50_00_00_000)
    assert exact["suggested_cover"] == 50_00_000


# Negative counts or amounts are rejected.
def test_breach_negative_inputs_raise() -> None:
    with pytest.raises(ValueError):
        breach_exposure(-1, "retail", 0)
    with pytest.raises(ValueError):
        breach_exposure(1, "retail", -100)


# Indian digit grouping used in the display strings.
def test_format_inr() -> None:
    assert format_inr(500) == "₹500"
    assert format_inr(4500) == "₹4,500"
    assert format_inr(25_00_000) == "₹25,00,000"
    assert format_inr(12_34_56_789) == "₹12,34,56,789"


# Revenue unit conversion happens in Python, not in the LLM.
def test_to_inr_units() -> None:
    assert to_inr(2.5, "crore") == 2_50_00_000
    assert to_inr(40, "lakh") == 40_00_000
    assert to_inr(1.1, "crore") == 1_10_00_000  # float noise is rounded away
    with pytest.raises(ValueError):
        to_inr(5, "dollars")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# phishing_risk
# ---------------------------------------------------------------------------

# Each risk rule, including values exactly on the thresholds.
@pytest.mark.parametrize(
    "click, report, expected",
    [
        (25, 30, "High"),     # click rate too high
        (20, 30, "High"),     # exactly on the high click threshold
        (5, 5, "High"),       # report rate too low
        (15, 20, "Medium"),
        (10, 20, "Medium"),   # exactly on the medium threshold
        (5, 30, "Low"),
        (5, 10, "Low"),       # report rate of exactly 10 is not "below 10"
    ],
)
def test_phishing_risk_levels(click: float, report: float, expected: str) -> None:
    assert phishing_risk(100, click, report)["risk_level"] == expected


# Likely clickers rounds to the nearest person, with .5 going up.
def test_phishing_likely_clickers_rounding() -> None:
    assert phishing_risk(37, 15, 20)["likely_clickers"] == 6   # 5.55 -> 6
    assert phishing_risk(50, 25, 20)["likely_clickers"] == 13  # 12.5 -> 13
    assert phishing_risk(10, 12, 20)["likely_clickers"] == 1   # 1.2 -> 1


# A company with zero employees has zero likely clickers.
def test_phishing_zero_employees() -> None:
    result = phishing_risk(0, 30, 5)
    assert result["likely_clickers"] == 0
    assert result["risk_level"] == "High"


# Percentages outside 0-100 and negative headcounts are rejected.
@pytest.mark.parametrize(
    "employees, click, report",
    [(10, -1, 20), (10, 101, 20), (10, 20, -5), (10, 20, 150), (-3, 20, 20)],
)
def test_phishing_invalid_inputs_raise(employees: int, click: float, report: float) -> None:
    with pytest.raises(ValueError):
        phishing_risk(employees, click, report)
