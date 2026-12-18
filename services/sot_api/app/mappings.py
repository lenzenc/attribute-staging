"""Registry of MGP attribute paths the source of truth currently supports.

(MGP section) -> (entity type, {MGP attribute path: SoT field})
"""

from .models import MODELS

MAPPINGS: dict[str, tuple[str, dict[str, str]]] = {
    "Assets.InvestmentAccount": (
        "assets",
        {
            "description": "description",
            "owner": "owner",
            "accountType": "account_type",
            "totalValue": "market_value",
            "valueAsOf": "value_as_of",
            "taxStatus": "tax_treatment",
            # --- Demo: uncomment (with the matching field in models.py)
            # "costBasis": "cost_basis",
            # "contribution.annualAmount": "annual_contribution",
        },
    ),
    "Assets.OtherAsset": (
        "assets",
        {
            "description": "description",
            "owner": "owner",
            "assetType": "asset_type",
            "currentValue": "market_value",
        },
    ),
    "Liabilities.Liability": (
        "liabilities",
        {
            "description": "description",
            "owner": "owner",
            "liabilityType": "liability_type",
            "currentBalance": "balance",
            "interestRate": "interest_rate",
            "monthlyPayment": "monthly_payment",
            # --- Demo: uncomment (with the matching field in models.py)
            # "lender": "lender",
            # "originalAmount": "original_amount",
        },
    ),
}


def supported_attributes() -> list[dict[str, str]]:
    return [
        {"section": section, "entity_type": entity_type, "attribute_path": path, "field": field}
        for section, (entity_type, fields) in MAPPINGS.items()
        for path, field in fields.items()
    ]


def _validate() -> None:
    """Fail at startup if a mapping points at a field the model does not declare."""
    for section, (entity_type, fields) in MAPPINGS.items():
        missing = set(fields.values()) - set(MODELS[entity_type].model_fields)
        if missing:
            raise RuntimeError(f"{section}: mapped fields missing from model: {sorted(missing)}")


_validate()
