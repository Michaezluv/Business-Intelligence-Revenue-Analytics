#!/usr/bin/env python3
"""
Generate three years of dirty B2B SaaS / FinTech subscription source data.

The extract is intentionally imperfect so the Phase 2 ETL can demonstrate
null handling, deduplication, overlap repair, and naming standardization.

Outputs (data/raw/):
    customers.csv
    subscription_plans.csv
    subscriptions_and_invoices.csv
    operating_expenses.csv
    generation_manifest.json
"""

from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

SEED = 42
START_DATE = date(2023, 1, 1)
END_DATE = date(2025, 12, 31)
N_CUSTOMERS = 4200

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"

COMPANY_SIZES = ["SMB", "Mid-Market", "Enterprise"]
SIZE_WEIGHTS = [0.58, 0.30, 0.12]

INDUSTRIES = [
    "Financial Services",
    "Insurance",
    "Payments",
    "Lending",
    "Wealth Management",
    "Healthcare",
    "Software",
    "Retail",
    "Manufacturing",
    "Professional Services",
]

CHANNELS = [
    "Organic Search",
    "Paid Search",
    "Content Marketing",
    "Partner",
    "Outbound Sales",
    "Referral",
    "Events",
]
CHANNEL_WEIGHTS = [0.22, 0.18, 0.14, 0.12, 0.16, 0.10, 0.08]

GEO = [
    ("United States", "North America", 0.46),
    ("Canada", "North America", 0.07),
    ("United Kingdom", "EMEA", 0.09),
    ("Germany", "EMEA", 0.06),
    ("France", "EMEA", 0.04),
    ("Netherlands", "EMEA", 0.03),
    ("Ireland", "EMEA", 0.02),
    ("Australia", "APAC", 0.05),
    ("Singapore", "APAC", 0.04),
    ("India", "APAC", 0.05),
    ("Japan", "APAC", 0.03),
    ("Brazil", "LATAM", 0.03),
    ("Mexico", "LATAM", 0.02),
    ("Colombia", "LATAM", 0.01),
]

PLANS = [
    {
        "plan_id": "PLAN-ST",
        "plan_name": "Starter",
        "monthly_price": 29.00,
        "cogs_per_seat": 6.40,
        "billing_currency": "USD",
        "tier_rank": 1,
    },
    {
        "plan_id": "PLAN-GR",
        "plan_name": "Growth",
        "monthly_price": 79.00,
        "cogs_per_seat": 13.75,
        "billing_currency": "USD",
        "tier_rank": 2,
    },
    {
        "plan_id": "PLAN-EN",
        "plan_name": "Enterprise",
        "monthly_price": 149.00,
        "cogs_per_seat": 21.50,
        "billing_currency": "USD",
        "tier_rank": 3,
    },
]
PLAN_BY_ID = {p["plan_id"]: p for p in PLANS}

DIRTY_REGIONS = {
    "North America": ["North America", "NA", "N. America", "north america", "US/Canada", "NAMER"],
    "EMEA": ["EMEA", "emea", "Europe", "EU", "Europe/Middle East"],
    "APAC": ["APAC", "apac", "Asia Pacific", "Asia-Pacific", "APJ"],
    "LATAM": ["LATAM", "latam", "Latin America", "LatAm", "South America"],
}

DIRTY_CHANNELS = {
    "Organic Search": ["Organic Search", "organic search", "SEO", "seo", "Organic"],
    "Paid Search": ["Paid Search", "paid search", "SEM", "PPC", "Paid-Search"],
    "Content Marketing": ["Content Marketing", "content", "Content", "blog", "Content Mktg"],
    "Partner": ["Partner", "partner", "Channel Partner", "Reseller", "Partners"],
    "Outbound Sales": ["Outbound Sales", "outbound", "SDR", "Sales Outbound", "Outbound"],
    "Referral": ["Referral", "referral", "Word of Mouth", "Customer Referral"],
    "Events": ["Events", "events", "Conference", "Trade Show", "Event"],
}

DIRTY_SIZES = {
    "SMB": ["SMB", "smb", "Small Business", "Small-Business", "S"],
    "Mid-Market": ["Mid-Market", "mid market", "Mid Market", "MM", "Midmarket"],
    "Enterprise": ["Enterprise", "enterprise", "ENT", "Large Enterprise"],
}

DIRTY_INDUSTRIES = {
    "Financial Services": ["Financial Services", "financial services", "FinServ", "FS"],
    "Insurance": ["Insurance", "insurance", "InsurTech"],
    "Payments": ["Payments", "payments", "Payment Processing"],
    "Lending": ["Lending", "lending", "Credit"],
    "Wealth Management": ["Wealth Management", "wealth", "Asset Management"],
    "Healthcare": ["Healthcare", "healthcare", "Health Care"],
    "Software": ["Software", "software", "SaaS", "Technology"],
    "Retail": ["Retail", "retail", "E-commerce"],
    "Manufacturing": ["Manufacturing", "manufacturing", "Industrial"],
    "Professional Services": ["Professional Services", "Prof Services", "Consulting"],
}

DIRTY_MOVEMENTS = {
    "new": ["new", "New", "NEW", "new_business", "New Business"],
    "expansion": ["expansion", "Expansion", "upgrade", "Upgrade", "upsell"],
    "contraction": ["contraction", "Contraction", "downgrade", "Downgrade"],
    "renewal": ["renewal", "Renewal", "RENEWAL", "renew"],
    "churn": ["churn", "Churn", "cancelled", "Canceled", "churned"],
}

EXPENSE_DEPARTMENTS = [
    ("Sales & Marketing", ["Paid Media", "Events", "SDR Compensation", "Partner Programs", "Brand"]),
    ("R&D", ["Engineering Payroll", "Cloud Platform", "QA", "Data Science"]),
    ("G&A", ["Finance", "People Ops", "Legal", "Facilities", "Insurance"]),
]

DIRTY_DEPARTMENTS = {
    "Sales & Marketing": ["Sales & Marketing", "S&M", "Sales and Marketing", "Marketing", "sales & marketing"],
    "R&D": ["R&D", "RnD", "R and D", "Research & Development", "Engineering"],
    "G&A": ["G&A", "GNA", "G and A", "General & Administrative", "SG&A"],
}


def month_starts(start: date, end: date) -> list[date]:
    months = []
    cursor = date(start.year, start.month, 1)
    last = date(end.year, end.month, 1)
    while cursor <= last:
        months.append(cursor)
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return months


def month_end(d: date) -> date:
    if d.month == 12:
        return date(d.year, 12, 31)
    return date(d.year, d.month + 1, 1) - timedelta(days=1)


def add_months(d: date, n: int) -> date:
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, month_end(date(year, month, 1)).day)
    return date(year, month, day)


def clip_date(d: date) -> date:
    return min(max(d, START_DATE), END_DATE)


@dataclass
class CustomerState:
    customer_id: str
    company_size: str
    industry: str
    signup_date: date
    plan_id: str
    seats: int
    discount_pct: float
    contract_term: str
    subscription_id: str
    active: bool = True
    billed_months: int = 0
    invoices: list[dict] = field(default_factory=list)


class Generator:
    def __init__(self, seed: int = SEED) -> None:
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.fake = Faker()
        Faker.seed(seed)
        self.months = month_starts(START_DATE, END_DATE)
        self.invoice_seq = 1
        self.sub_seq = 1

    def choice(self, values, p=None):
        idx = self.rng.choice(len(values), p=p)
        return values[idx]

    def uniform(self, a: float, b: float) -> float:
        return float(self.rng.uniform(a, b))

    def randint(self, a: int, b: int) -> int:
        return int(self.rng.integers(a, b + 1))

    def chance(self, p: float) -> bool:
        return bool(self.rng.random() < p)

    def next_invoice_id(self) -> str:
        invoice_id = f"INV-{self.invoice_seq:07d}"
        self.invoice_seq += 1
        return invoice_id

    def next_subscription_id(self) -> str:
        sub_id = f"SUB-{self.sub_seq:06d}"
        self.sub_seq += 1
        return sub_id

    def pick_geo(self) -> tuple[str, str]:
        weights = np.array([g[2] for g in GEO], dtype=float)
        weights = weights / weights.sum()
        country, region, _ = GEO[int(self.rng.choice(len(GEO), p=weights))]
        return country, region

    def starting_plan_and_seats(self, size: str) -> tuple[str, int]:
        if size == "SMB":
            plan = self.choice(["PLAN-ST", "PLAN-ST", "PLAN-GR"])
            seats = self.randint(3, 18) if plan == "PLAN-ST" else self.randint(8, 30)
        elif size == "Mid-Market":
            plan = self.choice(["PLAN-GR", "PLAN-GR", "PLAN-EN", "PLAN-ST"])
            seats = self.randint(20, 80)
        else:
            plan = self.choice(["PLAN-EN", "PLAN-EN", "PLAN-GR"])
            seats = self.randint(60, 320)
        return plan, seats

    def starting_discount(self, size: str, term: str) -> float:
        base = {"SMB": 0.02, "Mid-Market": 0.06, "Enterprise": 0.11}[size]
        if term == "annual":
            base += 0.05
        return round(min(0.28, max(0.0, base + self.uniform(-0.02, 0.04))), 4)

    def monthly_churn_prob(self, size: str, tenure: int) -> float:
        base = {"SMB": 0.028, "Mid-Market": 0.014, "Enterprise": 0.007}[size]
        if tenure < 3:
            base *= 1.35
        elif tenure > 18:
            base *= 0.7
        return base

    def generate_customers(self) -> tuple[pd.DataFrame, list[CustomerState]]:
        # Growing book of business: more logos in later years.
        year_weights = np.array([0.26, 0.34, 0.40])
        year_counts = self.rng.multinomial(N_CUSTOMERS, year_weights)
        signup_dates: list[date] = []
        for year, count in zip([2023, 2024, 2025], year_counts):
            for _ in range(int(count)):
                month = self.randint(1, 12)
                day = self.randint(1, 28)
                signup_dates.append(date(year, month, day))
        signup_dates.sort()

        rows = []
        states = []
        used_names: set[str] = set()
        for i, signup in enumerate(signup_dates, start=1):
            size = self.choice(COMPANY_SIZES, p=SIZE_WEIGHTS)
            industry = self.choice(INDUSTRIES)
            channel = self.choice(CHANNELS, p=CHANNEL_WEIGHTS)
            country, region = self.pick_geo()
            name = self.fake.company()
            while name in used_names:
                name = self.fake.company()
            used_names.add(name)
            customer_id = f"CUST-{i:05d}"
            plan_id, seats = self.starting_plan_and_seats(size)
            term = "annual" if (size != "SMB" and self.chance(0.55)) or self.chance(0.18) else "monthly"
            discount = self.starting_discount(size, term)
            rows.append(
                {
                    "customer_id": customer_id,
                    "company_name": name,
                    "company_size": size,
                    "industry": industry,
                    "acquisition_channel": channel,
                    "signup_date": signup.isoformat(),
                    "country": country,
                    "region": region,
                }
            )
            states.append(
                CustomerState(
                    customer_id=customer_id,
                    company_size=size,
                    industry=industry,
                    signup_date=signup,
                    plan_id=plan_id,
                    seats=seats,
                    discount_pct=discount,
                    contract_term=term,
                    subscription_id=self.next_subscription_id(),
                )
            )
        return pd.DataFrame(rows), states

    def invoice_row(
        self,
        state: CustomerState,
        invoice_date: date,
        period_start: date,
        period_end: date,
        movement: str,
        seats: int | None = None,
        plan_id: str | None = None,
        billed_override: float | None = None,
    ) -> dict:
        plan_id = plan_id or state.plan_id
        seats = state.seats if seats is None else seats
        plan = PLAN_BY_ID[plan_id]
        list_amount = round(plan["monthly_price"] * max(seats, 0), 2)
        discount_amount = round(list_amount * state.discount_pct, 2)
        billed = round(list_amount - discount_amount, 2) if billed_override is None else billed_override
        cogs = round(plan["cogs_per_seat"] * max(seats, 0), 2)
        if movement == "churn":
            list_amount = 0.0
            discount_amount = 0.0
            billed = 0.0
            cogs = 0.0
        return {
            "invoice_id": self.next_invoice_id(),
            "subscription_id": state.subscription_id,
            "customer_id": state.customer_id,
            "plan_id": plan_id,
            "invoice_date": invoice_date.isoformat(),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "seats": seats if movement != "churn" else 0,
            "list_amount": list_amount,
            "discount_pct": state.discount_pct if movement != "churn" else 0.0,
            "discount_amount": discount_amount,
            "billed_amount": billed,
            "cogs": cogs,
            "movement_type": movement,
            "billing_status": "posted" if movement != "churn" else "closed",
            "contract_term": state.contract_term,
            "notes": "",
        }

    def simulate_subscriptions(self, states: list[CustomerState]) -> pd.DataFrame:
        invoices: list[dict] = []
        for state in states:
            cursor = date(state.signup_date.year, state.signup_date.month, 1)
            first = True
            while cursor <= END_DATE and state.active:
                period_start = max(cursor, state.signup_date)
                period_end = month_end(cursor)
                invoice_date = period_start if first else cursor
                movement = "new" if first else "renewal"
                prior_plan = state.plan_id
                prior_seats = state.seats

                if not first:
                    tenure = state.billed_months
                    if self.chance(self.monthly_churn_prob(state.company_size, tenure)):
                        invoices.append(
                            self.invoice_row(
                                state,
                                invoice_date=cursor,
                                period_start=cursor,
                                period_end=cursor,
                                movement="churn",
                            )
                        )
                        state.active = False
                        break

                    # Seat and plan movement before the monthly invoice.
                    if self.chance(0.07 if state.company_size != "Enterprise" else 0.10):
                        add = self.randint(1, 6 if state.company_size == "SMB" else 18)
                        state.seats += add
                        movement = "expansion"
                    elif self.chance(0.035):
                        drop = self.randint(1, max(1, state.seats // 6))
                        state.seats = max(2, state.seats - drop)
                        if state.seats < prior_seats:
                            movement = "contraction"

                    if state.plan_id == "PLAN-ST" and self.chance(0.018) and state.seats >= 10:
                        state.plan_id = "PLAN-GR"
                        movement = "expansion"
                    elif state.plan_id == "PLAN-GR" and state.company_size != "SMB" and self.chance(0.012):
                        state.plan_id = "PLAN-EN"
                        movement = "expansion"
                    elif state.plan_id == "PLAN-EN" and self.chance(0.006):
                        state.plan_id = "PLAN-GR"
                        movement = "contraction"
                    elif state.plan_id == "PLAN-GR" and self.chance(0.005):
                        state.plan_id = "PLAN-ST"
                        movement = "contraction"

                    if state.seats != prior_seats or state.plan_id != prior_plan:
                        if movement == "renewal":
                            movement = "expansion" if (
                                PLAN_BY_ID[state.plan_id]["tier_rank"] > PLAN_BY_ID[prior_plan]["tier_rank"]
                                or state.seats > prior_seats
                            ) else "contraction"

                    # Occasional commercial true-up.
                    if self.chance(0.04):
                        state.discount_pct = round(
                            min(0.30, max(0.0, state.discount_pct + self.uniform(-0.02, 0.03))),
                            4,
                        )

                invoices.append(
                    self.invoice_row(
                        state,
                        invoice_date=invoice_date,
                        period_start=period_start,
                        period_end=period_end,
                        movement=movement,
                    )
                )
                state.billed_months += 1
                first = False
                cursor = add_months(cursor, 1)

        return pd.DataFrame(invoices)

    def generate_expenses(self, customer_df: pd.DataFrame, invoice_df: pd.DataFrame) -> pd.DataFrame:
        signups = pd.to_datetime(customer_df["signup_date"])
        new_logos = signups.dt.to_period("M").value_counts()
        billed = invoice_df.copy()
        billed["invoice_date"] = pd.to_datetime(billed["invoice_date"])
        monthly_rev = billed.groupby(billed["invoice_date"].dt.to_period("M"))["billed_amount"].sum()

        rows = []
        seq = 1
        for month in self.months:
            period = pd.Period(month, freq="M")
            logos = int(new_logos.get(period, 0))
            revenue = float(monthly_rev.get(period, 0.0))
            growth = 1.0 + 0.012 * ((month.year - 2023) * 12 + month.month)

            sm_base = 42000 + logos * 1450 + revenue * 0.18
            rd_base = 78000 + revenue * 0.12
            ga_base = 36000 + revenue * 0.06
            bases = {
                "Sales & Marketing": sm_base * growth,
                "R&D": rd_base * growth,
                "G&A": ga_base * (0.98 + 0.01 * month.month / 12),
            }

            for department, categories in EXPENSE_DEPARTMENTS:
                remaining = bases[department]
                splits = self.rng.dirichlet(np.ones(len(categories)))
                for category, share in zip(categories, splits):
                    amount = round(float(remaining * share * self.uniform(0.96, 1.05)), 2)
                    rows.append(
                        {
                            "expense_id": f"EXP-{seq:05d}",
                            "expense_month": month.isoformat(),
                            "department": department,
                            "category": category,
                            "amount": amount,
                            "currency": "USD",
                            "notes": "",
                        }
                    )
                    seq += 1
        return pd.DataFrame(rows)

    def inject_customer_anomalies(self, df: pd.DataFrame) -> pd.DataFrame:
        dirty = df.copy()
        n = len(dirty)

        # Inconsistent naming.
        for idx in dirty.sample(frac=0.08, random_state=self.seed).index:
            dirty.at[idx, "region"] = self.choice(DIRTY_REGIONS[dirty.at[idx, "region"]])
        for idx in dirty.sample(frac=0.09, random_state=self.seed + 1).index:
            dirty.at[idx, "acquisition_channel"] = self.choice(
                DIRTY_CHANNELS[dirty.at[idx, "acquisition_channel"]]
            )
        for idx in dirty.sample(frac=0.05, random_state=self.seed + 2).index:
            dirty.at[idx, "company_size"] = self.choice(DIRTY_SIZES[dirty.at[idx, "company_size"]])
        for idx in dirty.sample(frac=0.05, random_state=self.seed + 3).index:
            dirty.at[idx, "industry"] = self.choice(DIRTY_INDUSTRIES[dirty.at[idx, "industry"]])

        # Nulls.
        for col, frac, offset in [
            ("industry", 0.025, 11),
            ("region", 0.018, 12),
            ("acquisition_channel", 0.016, 13),
            ("country", 0.012, 14),
            ("company_name", 0.006, 15),
            ("signup_date", 0.008, 16),
        ]:
            for idx in dirty.sample(frac=frac, random_state=self.seed + offset).index:
                dirty.at[idx, col] = np.nan

        # A handful of duplicate customer rows.
        dupes = dirty.sample(n=18, random_state=self.seed + 21)
        dirty = pd.concat([dirty, dupes], ignore_index=True)

        # Whitespace noise.
        for idx in dirty.sample(n=40, random_state=self.seed + 22).index:
            if pd.notna(dirty.at[idx, "company_name"]):
                dirty.at[idx, "company_name"] = f"  {dirty.at[idx, 'company_name']} "
        return dirty.sample(frac=1.0, random_state=self.seed + 23).reset_index(drop=True)

    def inject_plan_anomalies(self, df: pd.DataFrame) -> pd.DataFrame:
        dirty = df.copy()
        dirty.loc[dirty["plan_name"] == "Growth", "plan_name"] = "growth"
        dirty.loc[dirty["plan_id"] == "PLAN-ST", "plan_name"] = "Starter "
        extra = dirty.iloc[[0]].copy()
        extra["plan_name"] = "STARTER"
        return pd.concat([dirty, extra], ignore_index=True)

    def inject_invoice_anomalies(self, df: pd.DataFrame) -> pd.DataFrame:
        dirty = df.copy()
        n = len(dirty)

        for idx in dirty.sample(frac=0.06, random_state=self.seed + 31).index:
            movement = str(dirty.at[idx, "movement_type"])
            dirty.at[idx, "movement_type"] = self.choice(DIRTY_MOVEMENTS.get(movement, [movement]))

        for col, frac, offset in [
            ("billed_amount", 0.012, 32),
            ("cogs", 0.010, 33),
            ("plan_id", 0.006, 34),
            ("invoice_date", 0.005, 35),
            ("seats", 0.004, 36),
            ("customer_id", 0.002, 37),
        ]:
            for idx in dirty.sample(frac=frac, random_state=self.seed + offset).index:
                dirty.at[idx, col] = np.nan

        # Duplicate invoices (same invoice_id, sometimes a second copy with a later load timestamp implied).
        dup_src = dirty.dropna(subset=["invoice_id"]).sample(n=min(280, n // 80), random_state=self.seed + 41)
        dirty = pd.concat([dirty, dup_src], ignore_index=True)

        # Negative and outlier adjustments.
        eligible = dirty.index[dirty["billed_amount"].fillna(0) > 0]
        neg_idx = self.rng.choice(eligible, size=min(160, len(eligible)), replace=False)
        for idx in neg_idx:
            dirty.at[idx, "billed_amount"] = -abs(float(dirty.at[idx, "billed_amount"]))
            dirty.at[idx, "notes"] = "sign_error_or_unapplied_credit"

        out_idx = self.rng.choice(eligible, size=min(35, len(eligible)), replace=False)
        for idx in out_idx:
            dirty.at[idx, "billed_amount"] = round(float(dirty.at[idx, "list_amount"] or 0) * self.uniform(18, 40), 2)
            dirty.at[idx, "notes"] = "outlier_billing_spike"

        # A few negative COGS values.
        cogs_idx = dirty.index[dirty["cogs"].fillna(0) > 0]
        for idx in self.rng.choice(cogs_idx, size=min(40, len(cogs_idx)), replace=False):
            dirty.at[idx, "cogs"] = -abs(float(dirty.at[idx, "cogs"]))

        # Overlapping subscription periods: clone a run of invoices onto a second subscription.
        active_customers = (
            dirty.dropna(subset=["customer_id", "period_start", "period_end"])
            .groupby("customer_id")
            .size()
        )
        candidates = active_customers[active_customers >= 6].index.to_list()
        chosen = list(self.rng.choice(candidates, size=min(55, len(candidates)), replace=False))
        overlap_rows = []
        for customer_id in chosen:
            cust_rows = dirty[dirty["customer_id"] == customer_id].head(4).copy()
            new_sub = self.next_subscription_id()
            for _, row in cust_rows.iterrows():
                cloned = row.copy()
                cloned["invoice_id"] = self.next_invoice_id()
                cloned["subscription_id"] = new_sub
                start = pd.to_datetime(cloned["period_start"])
                cloned["period_start"] = (start + pd.Timedelta(days=10)).date().isoformat()
                cloned["period_end"] = (start + pd.Timedelta(days=40)).date().isoformat()
                cloned["movement_type"] = "expansion"
                cloned["notes"] = "overlapping_subscription_window"
                overlap_rows.append(cloned)
        if overlap_rows:
            dirty = pd.concat([dirty, pd.DataFrame(overlap_rows)], ignore_index=True)

        # Inconsistent status labels.
        for idx in dirty.sample(frac=0.04, random_state=self.seed + 51).index:
            dirty.at[idx, "billing_status"] = self.choice(["Posted", "POSTED", "paid", "Paid", "posted"])

        return dirty.sample(frac=1.0, random_state=self.seed + 52).reset_index(drop=True)

    def inject_expense_anomalies(self, df: pd.DataFrame) -> pd.DataFrame:
        dirty = df.copy()
        for idx in dirty.sample(frac=0.20, random_state=self.seed + 61).index:
            dept = dirty.at[idx, "department"]
            dirty.at[idx, "department"] = self.choice(DIRTY_DEPARTMENTS[dept])
        for idx in dirty.sample(frac=0.03, random_state=self.seed + 62).index:
            dirty.at[idx, "amount"] = np.nan
        for idx in dirty.sample(n=8, random_state=self.seed + 63).index:
            dirty.at[idx, "amount"] = -abs(float(dirty.at[idx, "amount"] or 0))
            dirty.at[idx, "notes"] = "negative_accrual"
        dupes = dirty.sample(n=6, random_state=self.seed + 64)
        return pd.concat([dirty, dupes], ignore_index=True)

    def run(self) -> dict:
        RAW_DIR.mkdir(parents=True, exist_ok=True)

        customers_clean, states = self.generate_customers()
        plans_clean = pd.DataFrame(PLANS).drop(columns=["tier_rank"])
        invoices_clean = self.simulate_subscriptions(states)
        expenses_clean = self.generate_expenses(customers_clean, invoices_clean)

        customers = self.inject_customer_anomalies(customers_clean)
        plans = self.inject_plan_anomalies(plans_clean)
        invoices = self.inject_invoice_anomalies(invoices_clean)
        expenses = self.inject_expense_anomalies(expenses_clean)

        customers.to_csv(RAW_DIR / "customers.csv", index=False)
        plans.to_csv(RAW_DIR / "subscription_plans.csv", index=False)
        invoices.to_csv(RAW_DIR / "subscriptions_and_invoices.csv", index=False)
        expenses.to_csv(RAW_DIR / "operating_expenses.csv", index=False)

        manifest = {
            "seed": self.seed,
            "window_start": START_DATE.isoformat(),
            "window_end": END_DATE.isoformat(),
            "row_counts": {
                "customers": int(len(customers)),
                "subscription_plans": int(len(plans)),
                "subscriptions_and_invoices": int(len(invoices)),
                "operating_expenses": int(len(expenses)),
                "total": int(len(customers) + len(plans) + len(invoices) + len(expenses)),
            },
            "clean_baseline_counts": {
                "customers": int(len(customers_clean)),
                "subscription_plans": int(len(plans_clean)),
                "subscriptions_and_invoices": int(len(invoices_clean)),
                "operating_expenses": int(len(expenses_clean)),
            },
            "checksums_sha256": {},
        }
        for name in [
            "customers.csv",
            "subscription_plans.csv",
            "subscriptions_and_invoices.csv",
            "operating_expenses.csv",
        ]:
            digest = hashlib.sha256((RAW_DIR / name).read_bytes()).hexdigest()
            manifest["checksums_sha256"][name] = digest

        (RAW_DIR / "generation_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        return manifest


def main() -> None:
    manifest = Generator().run()
    counts = manifest["row_counts"]
    print("Generated dirty source extracts in", RAW_DIR)
    for key, value in counts.items():
        print(f"  {key}: {value:,}")


if __name__ == "__main__":
    main()
