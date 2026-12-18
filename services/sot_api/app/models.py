"""Source-of-truth models. Only the attributes declared here are stored.

To support a new MGP attribute:
  1. add a field here
  2. map it in mappings.py
  3. redeploy this service and run a backfill
"""

from datetime import date

from pydantic import BaseModel, ConfigDict


class AssetData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    owner: str | None = None
    account_type: str | None = None
    asset_type: str | None = None
    market_value: float | None = None
    value_as_of: date | None = None
    tax_treatment: str | None = None
    # --- Demo: uncomment to support more attributes (and do the same in mappings.py)
    # cost_basis: float | None = None
    # annual_contribution: float | None = None


class LiabilityData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    owner: str | None = None
    liability_type: str | None = None
    balance: float | None = None
    interest_rate: float | None = None
    monthly_payment: float | None = None
    # --- Demo: uncomment to support more attributes (and do the same in mappings.py)
    # lender: str | None = None
    # original_amount: float | None = None


MODELS: dict[str, type[BaseModel]] = {"assets": AssetData, "liabilities": LiabilityData}
