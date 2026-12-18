"""A deterministic year of MGP history (Dec 2025 - Dec 2026) that exercises every behaviour of the POC.

`build()` returns a Plan: a list of event specs plus the entities that still exist afterwards. Nothing
here talks to the network, so it can be tested on its own. Event ids are derived from the spec's position,
so loading the same data twice is harmless: ingest reports every event as a duplicate.
"""

import random
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .sections import MUTABLE, SECTIONS

INV, OTH, LIA = "Assets.InvestmentAccount", "Assets.OtherAsset", "Liabilities.Liability"
INSURANCE = "Assets.InsurancePolicy"  # a section the SoT has never heard of
NAMESPACE = uuid.UUID("6f1d3a0e-5d1b-4c52-9d2b-2a3b1c0e9a77")


def at(month: int, day: int = 5, hour: int = 12) -> datetime:
    """Month 0 is Dec 2025, month 12 is Dec 2026."""
    index = 11 + month
    return datetime(2025 + index // 12, index % 12 + 1, day, hour, tzinfo=timezone.utc)


def on(month: int, day: int = 5) -> str:
    return at(month, day).date().isoformat()


@dataclass
class Spec:
    at: datetime
    kind: str
    entity: dict
    data: dict
    case: str
    event_id: str
    phase: int = 0  # 0 = history, 1 = late and corrected events, 2 = redeliveries
    redeliver: str | None = None  # event_id of an earlier spec to send again unchanged


@dataclass
class Plan:
    specs: list[Spec] = field(default_factory=list)
    entities: dict[str, dict] = field(default_factory=dict)

    def entity(self, case: str, household: int, section: str, entity_id: str, data: dict, client: int = 1) -> dict:
        entity = {
            "entityId": entity_id, "section": section, "householdId": f"H-{household}",
            "clientId": f"C-{household}" if client == 1 else f"C-{household}-{client}",
            "data": deepcopy(data), "case": case, "deleted": False,
        }
        self.entities[entity_id] = entity
        return entity

    def _add(self, entity: dict, kind: str, when: datetime, data: dict, phase: int = 0) -> Spec:
        spec = Spec(when, kind, entity, data, entity["case"], uuid.uuid5(NAMESPACE, str(len(self.specs))).hex, phase)
        self.specs.append(spec)
        return spec

    def create(self, entity: dict, month: int, day: int = 5) -> Spec:
        entity["deleted"] = False
        return self._add(entity, "CREATE", at(month, day), deepcopy(entity["data"]))

    def update(self, entity: dict, month: int, changes: dict, day: int = 5, phase: int = 0, hour: int = 12) -> Spec:
        merge(entity["data"], changes)
        return self._add(entity, "UPDATE", at(month, day, hour), deepcopy(changes), phase)

    def delete(self, entity: dict, month: int, day: int = 5) -> Spec:
        entity["deleted"] = True
        return self._add(entity, "DELETE", at(month, day), {})

    def redeliver(self, spec: Spec) -> Spec:
        again = self._add(spec.entity, spec.kind, spec.at, spec.data, phase=2)
        again.redeliver = spec.event_id
        return again

    def late(self, entity: dict, month: int, changes: dict, day: int = 9) -> Spec:
        """A change that happened earlier than the value already stored. It is sent last and must lose."""
        return self._add(entity, "UPDATE", at(month, day), changes, phase=1)

    def surviving(self) -> list[dict]:
        """Entities the simulator can keep editing: alive, and in a section it knows how to generate."""
        return [e for e in self.entities.values() if not e["deleted"] and e["section"] in SECTIONS]


def merge(target: dict, changes: dict) -> None:
    for name, value in changes.items():
        if isinstance(value, dict) and value and isinstance(target.get(name), dict):
            merge(target[name], value)
        else:
            target[name] = deepcopy(value)


# ---- record builders: full MGP-shaped records, overridable per field -------------------------------------------

def account(description: str, owner: str, kind: str, value: float, **over: Any) -> dict:
    record = {
        "description": description, "owner": owner, "accountType": kind,
        "taxStatus": "TaxFree" if kind in ("Roth IRA", "HSA") else "Taxable" if "Brokerage" in kind else "TaxDeferred",
        "custodian": "Fidelity", "accountNumberMasked": "****0000", "totalValue": value, "valueAsOf": on(0),
        "costBasis": round(value * 0.7, 2), "riskProfile": "Balanced",
        "holdings": [{"symbol": "VTI", "pct": 60}, {"symbol": "BND", "pct": 40}],
        "contribution": {"annualAmount": 0.0, "employerMatchPct": 0, "startYear": 2024, "endYear": 2040},
        "withdrawalOrder": 1, "rebalanceFrequency": "Annual", "beneficiary": "Spouse", "isManaged": True,
    }
    return record | over


def asset(description: str, owner: str, kind: str, value: float, **over: Any) -> dict:
    record = {
        "description": description, "owner": owner, "assetType": kind, "currentValue": value,
        "purchasePrice": round(value * 0.8, -2), "purchaseDate": "2018-06-15", "growthRate": 3.0,
        "sellYear": None, "useToFundGoals": False,
    }
    return record | over


def debt(description: str, owner: str, kind: str, original: float, balance: float, rate: float, term: int,
         lender: str, **over: Any) -> dict:
    record = {
        "description": description, "owner": owner, "liabilityType": kind, "currentBalance": balance,
        "interestRate": rate, "monthlyPayment": round(original / term + original * rate / 1200, 2),
        "originalAmount": original, "originationDate": "2022-03-01", "termMonths": term, "lender": lender,
        "linkedAssetId": None, "payoffYear": 2026 + term // 12, "interestDeductible": kind in ("Mortgage", "HELOC"),
        "rateType": "Fixed", "extraPayment": 0,
    }
    return record | over


def walk(rng: random.Random, start: float, months: int = 12, drift: float = 0.01, vol: float = 0.03) -> list[float]:
    """A market-like series: one value per month, months 1..N."""
    values, value = [], start
    for _ in range(months):
        value *= 1 + rng.gauss(drift, vol)
        values.append(round(value, 2))
    return values


def paydown(start: float, monthly: float, months: int = 12) -> list[float]:
    return [round(max(start - monthly * m, 0), 2) for m in range(1, months + 1)]


def revalue(plan: Plan, entity: dict, series: list[float], field_name: str, date_field: str | None = None,
            every: int = 1, first: int = 1) -> None:
    """One update per `every` months from month `first`, taking the values of `series` in order."""
    for month, value in enumerate(series, start=first):
        if month % every == 0:
            plan.update(entity, month, {field_name: value} | ({date_field: on(month)} if date_field else {}))


# ---- the stories ------------------------------------------------------------------------------------------------

def morgan(plan: Plan, rng: random.Random) -> dict:
    """Pre-retirees. Long value history, so a backfill must choose the LATEST of many values."""
    case, h = "morgan", 2001
    k401 = plan.entity(case, h, INV, "INV-MORGAN-401K", account(
        "Fidelity 401(k)", "Client", "401(k)", 640_000.0,
        contribution={"annualAmount": 23_000.0, "employerMatchPct": 4, "startYear": 2015, "endYear": 2030}))
    ira = plan.entity(case, h, INV, "INV-MORGAN-IRA", account("Vanguard Traditional IRA", "Client", "Traditional IRA", 310_000.0,
                                                                custodian="Vanguard", riskProfile="Conservative"))
    roth = plan.entity(case, h, INV, "INV-MORGAN-ROTH", account("Schwab Roth IRA", "CoClient", "Roth IRA", 180_000.0,
                                                                  custodian="Schwab", riskProfile="Growth"))
    home = plan.entity(case, h, OTH, "OTH-MORGAN-HOME", asset("Home", "Joint", "PrimaryResidence", 780_000.0,
                                                               purchasePrice=310_000.0, growthRate=3.0))
    for entity in (k401, ira, roth, home):
        plan.create(entity, 0)
    revalue(plan, k401, walk(rng, 640_000), "totalValue", "valueAsOf")
    revalue(plan, ira, walk(rng, 310_000, drift=0.004, vol=0.015), "totalValue", "valueAsOf")
    revalue(plan, roth, walk(rng, 180_000, vol=0.04), "totalValue", "valueAsOf", every=3)
    for month, basis in ((3, 455_000.0), (6, 470_500.0), (9, 489_250.0), (12, 502_000.0)):
        plan.update(k401, month, {"costBasis": basis}, day=14)
    plan.update(k401, 1, {"contribution": {"annualAmount": 24_500.0}}, day=15)
    plan.update(k401, 10, {"contribution": {"annualAmount": 0.0, "employerMatchPct": 0}}, day=15)
    plan.update(roth, 6, {"riskProfile": "Balanced", "holdings": [{"symbol": "VTI", "pct": 70}, {"symbol": "BND", "pct": 30}]})
    plan.update(home, 6, {"currentValue": 805_000.0, "growthRate": 2.5}, day=12)
    plan.update(home, 12, {"currentValue": 822_500.0}, day=12)
    return {"late": (k401, 6)}


def patel(plan: Plan, rng: random.Random) -> dict:
    """Young family with debt. A refinance changes lender, rate, payment and original amount."""
    case, h = "patel", 2002
    mortgage = plan.entity(case, h, LIA, "LIA-PATEL-MORTGAGE", debt(
        "Mortgage - Chase", "Joint", "Mortgage", 420_000.0, 401_000.0, 6.5, 360, "Chase", originationDate="2023-06-01"))
    auto = plan.entity(case, h, LIA, "LIA-PATEL-AUTO", debt("AutoLoan - Ally", "Client", "AutoLoan", 32_000.0, 21_400.0, 5.9, 60, "Ally"))
    student = plan.entity(case, h, LIA, "LIA-PATEL-STUDENT", debt(
        "StudentLoan - SoFi", "CoClient", "StudentLoan", 58_000.0, 44_800.0, 4.5, 120, "SoFi", rateType="Variable"))
    card = plan.entity(case, h, LIA, "LIA-PATEL-CARD", debt("CreditCard - Chase", "Joint", "CreditCard", 9_000.0, 4_150.0, 21.9, 24, "Chase"))
    k401 = plan.entity(case, h, INV, "INV-PATEL-401K", account(
        "Fidelity 401(k)", "Client", "401(k)", 64_000.0, riskProfile="Aggressive",
        contribution={"annualAmount": 11_000.0, "employerMatchPct": 6, "startYear": 2020, "endYear": 2057}))
    car = plan.entity(case, h, OTH, "OTH-PATEL-SUV", asset("Family SUV", "Joint", "Vehicle", 31_000.0, growthRate=-12.0))
    for entity in (mortgage, auto, student, card, k401, car):
        plan.create(entity, 0)
    for month, balance in enumerate(paydown(401_000.0, 640.0), start=1):
        if month == 7:  # refinance: new lender, rate and amount; the payment drops
            plan.update(mortgage, month, {"lender": "Rocket", "interestRate": 5.875, "originalAmount": balance,
                                          "originationDate": on(7), "monthlyPayment": 2_461.0, "currentBalance": balance,
                                          "description": "Mortgage - Rocket"})
        else:
            plan.update(mortgage, month, {"currentBalance": balance})
    revalue(plan, auto, paydown(21_400.0, 410.0), "currentBalance")
    revalue(plan, student, paydown(44_800.0, 330.0), "currentBalance", every=3)
    plan.update(student, 6, {"interestRate": 5.1}, day=1)
    for month in range(1, 13):  # the card swings up and down
        plan.update(card, month, {"currentBalance": round(max(4_150 + rng.uniform(-1_800, 2_600), 0), 2)})
    revalue(plan, k401, walk(rng, 64_000, drift=0.012, vol=0.04), "totalValue", "valueAsOf", every=2)
    plan.update(car, 12, {"currentValue": 26_500.0}, day=12)
    return {"tie": (card, 12)}


def nguyen(plan: Plan, rng: random.Random) -> dict:
    """Landlord. Nested rental income, and liabilities linked to real asset ids."""
    case, h = "nguyen", 2003
    home = plan.entity(case, h, OTH, "OTH-NGUYEN-HOME", asset("Home", "Joint", "PrimaryResidence", 540_000.0))
    rental1 = plan.entity(case, h, OTH, "OTH-NGUYEN-RENTAL1", asset(
        "Rental condo - Lakeview", "Joint", "RentalProperty", 365_000.0,
        rentalIncome={"monthlyGross": 2_850.0, "monthlyExpense": 640.0}))
    rental2 = plan.entity(case, h, OTH, "OTH-NGUYEN-RENTAL2", asset(
        "Rental duplex - Elm St", "Joint", "RentalProperty", 480_000.0,
        rentalIncome={"monthlyGross": 4_100.0, "monthlyExpense": 1_150.0}))
    broker = plan.entity(case, h, INV, "INV-NGUYEN-BROKER", account("Schwab Taxable Brokerage", "Joint", "Taxable Brokerage", 220_000.0, custodian="Schwab"))
    mort1 = plan.entity(case, h, LIA, "LIA-NGUYEN-MORT1", debt(
        "Mortgage - Lakeview", "Joint", "Mortgage", 290_000.0, 262_000.0, 4.25, 360, "Wells Fargo", linkedAssetId=rental1["entityId"]))
    mort2 = plan.entity(case, h, LIA, "LIA-NGUYEN-MORT2", debt(
        "Mortgage - Elm St", "Joint", "Mortgage", 384_000.0, 371_000.0, 6.1, 360, "Rocket", linkedAssetId=rental2["entityId"]))
    heloc = plan.entity(case, h, LIA, "LIA-NGUYEN-HELOC", debt(
        "HELOC - Ally", "Joint", "HELOC", 80_000.0, 35_000.0, 8.4, 120, "Ally", rateType="Variable", linkedAssetId=home["entityId"]))
    for entity in (home, rental1, rental2, broker, mort1, mort2, heloc):
        plan.create(entity, 0)
    plan.update(rental1, 4, {"rentalIncome": {"monthlyGross": 2_975.0}})  # nested path, one leaf
    plan.update(rental1, 8, {"rentalIncome": {"monthlyExpense": 790.0}})  # roof repair
    plan.update(rental2, 6, {"rentalIncome": {"monthlyGross": 4_350.0, "monthlyExpense": 1_200.0}})  # two leaves
    plan.update(rental2, 10, {"currentValue": 497_500.0})
    plan.update(rental1, 10, {"currentValue": 372_000.0})
    revalue(plan, mort1, paydown(262_000.0, 520.0), "currentBalance", every=2)
    revalue(plan, mort2, paydown(371_000.0, 410.0), "currentBalance", every=2)
    for month, rate in ((3, 8.6), (6, 8.9), (9, 9.1), (12, 8.8)):  # variable rate resets
        plan.update(heloc, month, {"interestRate": rate}, day=1)
    revalue(plan, broker, walk(rng, 220_000, vol=0.035), "totalValue", "valueAsOf", every=2)
    return {}


def garcia(plan: Plan, rng: random.Random) -> dict:
    """Closed account and sold car. Backfill must skip them, and say so."""
    case, h = "garcia", 2004
    old = plan.entity(case, h, INV, "INV-GARCIA-BROKER", account("Fidelity Taxable Brokerage", "Client", "Taxable Brokerage", 145_000.0, costBasis=98_000.0))
    ira = plan.entity(case, h, INV, "INV-GARCIA-IRA", account("Fidelity Traditional IRA", "Client", "Traditional IRA", 260_000.0))
    car = plan.entity(case, h, OTH, "OTH-GARCIA-TRUCK", asset("Pickup truck", "Client", "Vehicle", 24_000.0))
    loan = plan.entity(case, h, LIA, "LIA-GARCIA-AUTO", debt("AutoLoan - Ally", "Client", "AutoLoan", 28_000.0, 11_300.0, 6.2, 60, "Ally"))
    for entity in (old, ira, car, loan):
        plan.create(entity, 0)
    revalue(plan, old, walk(rng, 145_000, 5), "totalValue", "valueAsOf")
    plan.update(old, 5, {"costBasis": 101_500.0}, day=20)
    plan.delete(old, 6)  # account closed
    revalue(plan, ira, walk(rng, 260_000, 5, vol=0.02), "totalValue", "valueAsOf")
    plan.update(ira, 6, {"totalValue": 402_000.0, "valueAsOf": on(6), "costBasis": 331_000.0}, day=6)  # rollover arrives
    revalue(plan, ira, walk(rng, 402_000, 6, vol=0.02), "totalValue", "valueAsOf", first=7)
    revalue(plan, loan, paydown(11_300.0, 480.0, 7), "currentBalance")
    plan.delete(car, 8)  # sold
    plan.delete(loan, 8)  # paid off with the proceeds
    return {}


def okafor(plan: Plan, rng: random.Random) -> dict:
    """The same entity id is created, deleted and created again. The newest CREATE must win."""
    case, h = "okafor", 2005
    hsa = plan.entity(case, h, INV, "INV-OKAFOR-HSA", account("HSA - Fidelity", "Client", "HSA", 8_400.0, costBasis=7_900.0))
    card = plan.entity(case, h, LIA, "LIA-OKAFOR-CARD", debt("CreditCard - Chase", "Client", "CreditCard", 6_000.0, 2_200.0, 19.9, 24, "Chase"))
    plan.create(hsa, 0)
    plan.create(card, 0)
    revalue(plan, hsa, [8_650.0, 8_900.0, 9_150.0], "totalValue", "valueAsOf")
    plan.delete(hsa, 4)  # account closed
    hsa["data"] = account("HSA - Fidelity (reopened)", "Client", "HSA", 3_000.0, costBasis=3_000.0, riskProfile="Aggressive")
    plan.create(hsa, 9)
    revalue(plan, hsa, [3_700.0, 3_950.0, 4_200.0], "totalValue", "valueAsOf", first=10)
    revalue(plan, card, paydown(2_200.0, 150.0, 8), "currentBalance")
    return {}


def schmidt(plan: Plan, rng: random.Random) -> dict:
    """Bad data. Wrong-typed values are archived but the SoT rejects them."""
    case, h = "schmidt", 2006
    broker = plan.entity(case, h, INV, "INV-SCHMIDT-BROKER", account("Schwab Brokerage", "Client", "Taxable Brokerage", 95_000.0, custodian="Schwab"))
    loan = plan.entity(case, h, LIA, "LIA-SCHMIDT-LOAN", debt("StudentLoan - SoFi", "Client", "StudentLoan", 40_000.0, 31_000.0, 4.8, 120, "SoFi"))
    plan.create(broker, 0)
    plan.create(loan, 0)
    plan.update(broker, 2, {"totalValue": "N/A", "valueAsOf": "13/45/2026"})  # both rejected
    plan.update(broker, 4, {"totalValue": 97_850.0, "valueAsOf": on(4)})  # fixed later
    plan.update(broker, 6, {"totalValue": 101_200.0, "valueAsOf": on(6)})
    plan.update(loan, 3, {"currentBalance": 30_150.0})
    plan.update(loan, 8, {"interestRate": "5%"})  # never fixed: the latest archived value is wrong
    return {}


def lee(plan: Plan, rng: random.Random) -> dict:
    """Retirement: objects cleared to null, arrays emptied."""
    case, h = "lee", 2007
    k401 = plan.entity(case, h, INV, "INV-LEE-401K", account(
        "Vanguard 401(k)", "Client", "401(k)", 880_000.0, custodian="Vanguard",
        contribution={"annualAmount": 23_000.0, "employerMatchPct": 6, "startYear": 2005, "endYear": 2026},
        holdings=[{"symbol": "VTI", "pct": 50}, {"symbol": "VXUS", "pct": 50}]))
    lake = plan.entity(case, h, OTH, "OTH-LEE-LAKEHOUSE", asset("Lake house", "Joint", "Collectible", 410_000.0, sellYear=2032, useToFundGoals=True))
    heloc = plan.entity(case, h, LIA, "LIA-LEE-HELOC", debt("HELOC - Chase", "Joint", "HELOC", 60_000.0, 22_000.0, 7.9, 120, "Chase"))
    for entity in (k401, lake, heloc):
        plan.create(entity, 0)
    revalue(plan, k401, walk(rng, 880_000, vol=0.025), "totalValue", "valueAsOf", every=2)
    plan.update(k401, 5, {"holdings": []})
    plan.update(k401, 8, {"contribution": None, "beneficiary": None})  # retired: parent object cleared
    plan.update(lake, 7, {"sellYear": None, "useToFundGoals": False})
    plan.update(lake, 11, {"sellYear": 2028, "useToFundGoals": True})  # changed their mind
    revalue(plan, heloc, paydown(22_000.0, 1_100.0, 8), "currentBalance", every=2)
    return {}


def rossi(plan: Plan, rng: random.Random) -> dict:
    """Things MGP adds later: new attributes, deeper nesting, arrays of objects, and a whole new section."""
    case, h = "rossi", 2008
    broker = plan.entity(case, h, INV, "INV-ROSSI-BROKER", account("Fidelity Brokerage", "Joint", "Taxable Brokerage", 520_000.0))
    biz = plan.entity(case, h, OTH, "OTH-ROSSI-BIZ", asset("LLC stake", "Client", "BusinessInterest", 900_000.0, growthRate=4.5))
    mortgage = plan.entity(case, h, LIA, "LIA-ROSSI-MORT", debt("Mortgage - Wells Fargo", "Joint", "Mortgage", 600_000.0, 548_000.0, 3.9, 360, "Wells Fargo"))
    policy = plan.entity(case, h, INSURANCE, "INS-ROSSI-LIFE", {
        "description": "Whole life", "owner": "Client", "policyType": "Whole", "deathBenefit": 1_500_000.0,
        "annualPremium": 14_200.0, "cashValue": 2_000.0, "expiresYear": None})
    for entity in (broker, biz, mortgage, policy):
        plan.create(entity, 0)
    plan.update(broker, 3, {"esgScore": 72})
    plan.update(broker, 5, {"contribution": {"catchUpAmount": 7_500.0}})
    plan.update(broker, 6, {"beneficiaries": [{"name": "A. Rossi", "pct": 60, "relationship": "Spouse"},
                                              {"name": "Rossi Family Trust", "pct": 40, "relationship": "Trust"}]})
    plan.update(broker, 8, {"advisor": {"name": "J. Park", "firm": "Park Wealth", "feeBps": 85}})
    plan.update(broker, 9, {"esgScore": 78, "advisor": {"feeBps": 75}})
    revalue(plan, broker, walk(rng, 520_000), "totalValue", "valueAsOf", every=3)
    plan.update(biz, 4, {"ownershipPct": 35.0, "valuationMethod": "Multiple of EBITDA"})
    plan.update(biz, 10, {"currentValue": 960_000.0, "ownershipPct": 38.5})
    plan.update(mortgage, 2, {"escrow": {"monthlyAmount": 612.0, "includesInsurance": True}, "paymentDay": 1})
    plan.update(mortgage, 11, {"currentBalance": 541_300.0})
    for month, cash in ((3, 4_100.0), (6, 9_300.0), (9, 14_900.0)):
        plan.update(policy, month, {"cashValue": cash})
    return {}


def kim(plan: Plan, rng: random.Random) -> dict:
    """One household, two clients: the SoT lists them separately."""
    case, h = "kim", 2009
    a = plan.entity(case, h, INV, "INV-KIM-A-401K", account("Alex 401(k)", "Client", "401(k)", 210_000.0), client=1)
    b = plan.entity(case, h, INV, "INV-KIM-B-401K", account("Sam 401(k)", "CoClient", "401(k)", 175_000.0), client=2)
    home = plan.entity(case, h, OTH, "OTH-KIM-HOME", asset("Home", "Joint", "PrimaryResidence", 610_000.0), client=1)
    mortgage = plan.entity(case, h, LIA, "LIA-KIM-MORT", debt("Mortgage - Chase", "Joint", "Mortgage", 450_000.0, 421_000.0, 5.2, 360, "Chase"), client=1)
    card = plan.entity(case, h, LIA, "LIA-KIM-CARD", debt("CreditCard - Ally", "CoClient", "CreditCard", 8_000.0, 3_100.0, 22.4, 24, "Ally"), client=2)
    for entity in (a, b, home, mortgage, card):
        plan.create(entity, 0)
    revalue(plan, a, walk(rng, 210_000), "totalValue", "valueAsOf", every=2)
    revalue(plan, b, walk(rng, 175_000), "totalValue", "valueAsOf", every=2)
    revalue(plan, mortgage, paydown(421_000.0, 470.0), "currentBalance", every=3)
    plan.update(card, 5, {"currentBalance": 1_900.0})
    plan.update(home, 9, {"currentValue": 628_000.0})
    return {}


# ---- bulk background households ---------------------------------------------------------------------------------

def bulk(plan: Plan, households: int = 20) -> None:
    """Random but repeatable volume, built from the same generators as the simulator's normal seed."""
    state = random.getstate()
    random.seed(42)
    rng = random.Random(42)

    def day_in(month: int) -> int:
        return rng.randint(1, 10 if month == 12 else 28)  # never later than the current date
    try:
        for h in range(3001, 3001 + households):
            wanted = [(INV, rng.randint(2, 4)), (OTH, rng.randint(1, 2)), (LIA, rng.randint(1, 3))]
            for section, how_many in wanted:
                for n in range(how_many):
                    prefix = {INV: "INV", OTH: "OTH", LIA: "LIA"}[section]
                    entity = plan.entity("bulk", h, section, f"{prefix}-B{h}-{n}", SECTIONS[section]())
                    born = rng.randint(0, 3)
                    gone = rng.randint(9, 12) if rng.random() < 0.05 else None  # month of deletion, if any
                    plan.create(entity, born, rng.randint(1, 28))
                    for _ in range(rng.randint(3, 8)):
                        fresh = SECTIONS[section]()
                        names = rng.sample(MUTABLE[section], rng.randint(1, 3))
                        month = rng.randint(born + 1, (gone or 13) - 1)
                        plan.update(entity, month, {k: fresh[k] for k in names}, day=day_in(month), hour=rng.randint(0, 23))
                    if gone:
                        plan.delete(entity, gone, 10 if gone == 12 else 28)
    finally:
        random.setstate(state)


# ---- delivery anomalies ------------------------------------------------------------------------------------------

def anomalies(plan: Plan, marks: dict) -> None:
    k401, month = marks["morgan"]["late"]
    plan.late(k401, month, {"totalValue": 1.0, "valueAsOf": on(month, 9)})  # long before the latest value
    plan.late(plan.entities["LIA-PATEL-AUTO"], 4, {"currentBalance": 999_999.0})
    plan.late(plan.entities["INV-LEE-401K"], 3, {"contribution": {"annualAmount": 50_000.0}})  # must not undo the later clear

    card, month = marks["patel"]["tie"]
    plan.update(card, month, {"currentBalance": 912.5}, phase=1)  # same instant as an earlier update; higher sequence wins

    for entity_id in ("INV-MORGAN-401K", "LIA-PATEL-MORTGAGE", "OTH-NGUYEN-RENTAL1"):
        first = next(s for s in plan.specs if s.entity["entityId"] == entity_id and s.kind == "CREATE")
        plan.redeliver(first)


def build(bulk_households: int = 20) -> Plan:
    plan, rng = Plan(), random.Random(2026)
    marks = {fn.__name__: fn(plan, rng) for fn in (morgan, patel, nguyen, garcia, okafor, schmidt, lee, rossi, kim)}
    bulk(plan, bulk_households)
    anomalies(plan, marks)
    return plan
