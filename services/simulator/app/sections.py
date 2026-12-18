"""MGP-like sections. Deliberately far richer than what the SoT API supports."""

import random
from datetime import date, timedelta


def money(low: int, high: int) -> float:
    return float(random.randrange(low, high, 100))


def day(start: int = 2010, end: int = 2025) -> str:
    first = date(start, 1, 1)
    return (first + timedelta(days=random.randrange((date(end, 12, 31) - first).days))).isoformat()


def pick(*options):
    return random.choice(options)


OWNERS = ("Client", "CoClient", "Joint")


def investment_account() -> dict:
    total = money(10_000, 900_000)
    kind = pick("401(k)", "Traditional IRA", "Roth IRA", "Taxable Brokerage", "403(b)", "HSA")
    return {
        "description": f"{pick('Fidelity', 'Vanguard', 'Schwab')} {kind}",
        "owner": pick(*OWNERS),
        "accountType": kind,
        "taxStatus": "TaxFree" if kind in ("Roth IRA", "HSA") else pick("TaxDeferred", "Taxable"),
        "custodian": pick("Fidelity", "Vanguard", "Schwab", "Pershing"),
        "accountNumberMasked": f"****{random.randrange(1000, 9999)}",
        "totalValue": total,
        "valueAsOf": day(2025, 2025),
        "costBasis": round(total * random.uniform(0.4, 0.95), 2),
        "riskProfile": pick("Conservative", "Balanced", "Growth", "Aggressive"),
        "holdings": [{"symbol": s, "pct": 50} for s in random.sample(["VTI", "BND", "VXUS", "SCHD", "QQQ"], 2)],
        "contribution": {
            "annualAmount": money(0, 23_000),
            "employerMatchPct": pick(0, 3, 4, 6),
            "startYear": 2024,
            "endYear": pick(2035, 2040, 2045),
        },
        "withdrawalOrder": random.randrange(1, 6),
        "rebalanceFrequency": pick("Annual", "Quarterly", "None"),
        "beneficiary": pick("Spouse", "Children", "Trust"),
        "isManaged": pick(True, False),
    }


def other_asset() -> dict:
    kind = pick("PrimaryResidence", "RentalProperty", "BusinessInterest", "Vehicle", "Collectible")
    value = money(15_000, 1_200_000)
    asset = {
        "description": {"PrimaryResidence": "Home", "RentalProperty": "Rental condo", "BusinessInterest": "LLC stake",
                        "Vehicle": "Family SUV", "Collectible": "Art collection"}[kind],
        "owner": pick(*OWNERS),
        "assetType": kind,
        "currentValue": value,
        "purchasePrice": round(value * random.uniform(0.5, 1.1), -2),
        "purchaseDate": day(),
        "growthRate": pick(0.0, 2.0, 3.0, 4.5),
        "sellYear": pick(None, 2032, 2040),
        "useToFundGoals": pick(True, False),
    }
    if kind == "RentalProperty":
        asset["rentalIncome"] = {"monthlyGross": money(1200, 5000), "monthlyExpense": money(200, 1200)}
    return asset


def liability() -> dict:
    kind, low, high, term = pick(
        ("Mortgage", 100_000, 800_000, 360), ("AutoLoan", 8_000, 70_000, 60), ("StudentLoan", 5_000, 120_000, 120),
        ("CreditCard", 1_000, 25_000, 24), ("HELOC", 10_000, 150_000, 120),
    )
    original = money(low, high)
    rate = round(random.uniform(2.5, 24 if kind == "CreditCard" else 8), 2)
    return {
        "description": f"{kind} - {pick('Chase', 'Wells Fargo', 'SoFi', 'Ally')}",
        "owner": pick(*OWNERS),
        "liabilityType": kind,
        "currentBalance": round(original * random.uniform(0.3, 0.98), 2),
        "interestRate": rate,
        "monthlyPayment": round(original / term + original * rate / 1200, 2),
        "originalAmount": original,
        "originationDate": day(2015, 2025),
        "termMonths": term,
        "lender": pick("Chase", "Wells Fargo", "SoFi", "Ally", "Rocket"),
        "linkedAssetId": None,
        "payoffYear": 2027 + term // 12,
        "interestDeductible": kind in ("Mortgage", "HELOC"),
        "rateType": pick("Fixed", "Variable"),
        "extraPayment": pick(0, 0, 100, 500),
    }


SECTIONS = {
    "Assets.InvestmentAccount": investment_account,
    "Assets.OtherAsset": other_asset,
    "Liabilities.Liability": liability,
}

# Attributes a user is likely to edit after creating a record.
MUTABLE = {
    "Assets.InvestmentAccount": ["totalValue", "valueAsOf", "costBasis", "riskProfile", "contribution", "holdings", "owner"],
    "Assets.OtherAsset": ["currentValue", "growthRate", "sellYear", "description", "useToFundGoals"],
    "Liabilities.Liability": ["currentBalance", "interestRate", "monthlyPayment", "lender", "extraPayment", "payoffYear"],
}
