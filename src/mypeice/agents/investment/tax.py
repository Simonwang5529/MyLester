from __future__ import annotations

from typing import Any


def calculate_capital_gains_tax(
    gains: float,
    holding_days: int,
    nationality: str = "China",
    days_present_in_us_tax_year: int | None = None,
) -> dict[str, Any]:
    if holding_days < 0:
        raise ValueError("holding_days must be non-negative.")

    if gains <= 0:
        return {
            "gains": round(gains, 2),
            "tax_rate": 0.0,
            "estimated_tax": 0.0,
            "net_after_tax": round(gains, 2),
            "holding_type": _holding_type(holding_days),
            "notes": "No estimated US federal capital gains tax because there is no net gain.",
            "assumptions": [
                "Estimator only; confirm against Form 1040-NR instructions or a tax professional."
            ],
        }

    if days_present_in_us_tax_year is not None and days_present_in_us_tax_year >= 183:
        tax_rate = 0.30
        note = (
            "Estimated using the NRA 183-day presence exception assumption. This is sensitive "
            "to your exact day count and source-of-income facts."
        )
    else:
        tax_rate = 0.0
        note = (
            "Assumes NRA status and fewer than 183 days present in the US during the tax year; "
            "US stock capital gains are generally estimated at 0% US federal tax under "
            "that assumption."
        )

    estimated_tax = gains * tax_rate
    return {
        "gains": round(gains, 2),
        "tax_rate": tax_rate,
        "estimated_tax": round(estimated_tax, 2),
        "net_after_tax": round(gains - estimated_tax, 2),
        "holding_type": _holding_type(holding_days),
        "nationality": nationality,
        "notes": note,
        "assumptions": [
            "This is an estimate, not tax advice.",
            "State tax, wash sales, treaty details, and brokerage withholding are not fully "
            "modeled.",
        ],
    }


def calculate_dividend_tax(dividend_amount: float, nationality: str = "China") -> dict[str, Any]:
    if dividend_amount < 0:
        raise ValueError("dividend_amount must be non-negative.")

    tax_rate = 0.10 if nationality.strip().lower() == "china" else 0.30
    tax_withheld = dividend_amount * tax_rate
    return {
        "gross_dividend": round(dividend_amount, 2),
        "nationality": nationality,
        "tax_rate": tax_rate,
        "tax_withheld": round(tax_withheld, 2),
        "net_dividend": round(dividend_amount - tax_withheld, 2),
        "notes": (
            "Uses China treaty withholding rate when nationality is China; otherwise default "
            "NRA withholding estimate."
        ),
        "assumptions": ["This is an estimate and should be checked against brokerage tax forms."],
    }


def generate_nra_tax_summary(
    realized_gains: float = 0.0,
    qualified_or_ordinary_dividends: float = 0.0,
    nationality: str = "China",
    days_present_in_us_tax_year: int | None = None,
) -> dict[str, Any]:
    gains_tax = calculate_capital_gains_tax(
        realized_gains,
        holding_days=0,
        nationality=nationality,
        days_present_in_us_tax_year=days_present_in_us_tax_year,
    )
    dividend_tax = calculate_dividend_tax(
        qualified_or_ordinary_dividends,
        nationality=nationality,
    )
    total_tax = gains_tax["estimated_tax"] + dividend_tax["tax_withheld"]
    return {
        "tax_status": "NRA estimate",
        "nationality": nationality,
        "days_present_in_us_tax_year": days_present_in_us_tax_year,
        "realized_gains": round(realized_gains, 2),
        "dividends": round(qualified_or_ordinary_dividends, 2),
        "capital_gains_tax": gains_tax,
        "dividend_tax": dividend_tax,
        "estimated_total_us_federal_tax": round(total_tax, 2),
        "notes": [
            "For NRA investors, capital gains are generally not taxable when US presence "
            "is below 183 days in the tax year, but facts can change the result.",
            "China treaty dividend withholding is estimated at 10%; brokerage tax forms "
            "should be treated as the source of truth for filing.",
            "This is an estimate, not tax advice.",
        ],
        "source_basis": [
            "IRS Publication 519 capital-gain rules for nonresident aliens.",
            "IRS treaty table / Publication 515 withholding framework for dividends.",
        ],
    }


def _holding_type(holding_days: int) -> str:
    return "long_term" if holding_days >= 365 else "short_term"
