#!/usr/bin/env python3
"""
Extract dirty SaaS source CSVs, log data-quality issues, clean and conform,
then load the PostgreSQL star schema.

Reload is idempotent: warehouse tables are truncated and rewritten.
Connection settings come from environment variables with local defaults.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = Path(os.getenv("RAW_DATA_DIR", ROOT / "data" / "raw"))
PROCESSED_DIR = Path(os.getenv("PROCESSED_DATA_DIR", ROOT / "data" / "processed"))
LOG_DIR = ROOT / "logs"

WINDOW_START = date(2023, 1, 1)
WINDOW_END = date(2025, 12, 31)

PLAN_CATALOG = {
    "PLAN-ST": {"plan_name": "Starter", "tier_rank": 1, "monthly_price": 29.00, "cogs_per_seat": 6.40},
    "PLAN-GR": {"plan_name": "Growth", "tier_rank": 2, "monthly_price": 79.00, "cogs_per_seat": 13.75},
    "PLAN-EN": {"plan_name": "Enterprise", "tier_rank": 3, "monthly_price": 149.00, "cogs_per_seat": 21.50},
}
PLAN_NAME_TO_ID = {
    "starter": "PLAN-ST",
    "growth": "PLAN-GR",
    "enterprise": "PLAN-EN",
}

CHANNEL_MAP = {
    "organic search": "Organic Search",
    "organic": "Organic Search",
    "seo": "Organic Search",
    "paid search": "Paid Search",
    "paid-search": "Paid Search",
    "sem": "Paid Search",
    "ppc": "Paid Search",
    "content marketing": "Content Marketing",
    "content": "Content Marketing",
    "content mktg": "Content Marketing",
    "blog": "Content Marketing",
    "partner": "Partner",
    "partners": "Partner",
    "channel partner": "Partner",
    "reseller": "Partner",
    "outbound sales": "Outbound Sales",
    "outbound": "Outbound Sales",
    "sales outbound": "Outbound Sales",
    "sdr": "Outbound Sales",
    "referral": "Referral",
    "word of mouth": "Referral",
    "customer referral": "Referral",
    "events": "Events",
    "event": "Events",
    "conference": "Events",
    "trade show": "Events",
}

REGION_MAP = {
    "north america": "North America",
    "na": "North America",
    "n. america": "North America",
    "us/canada": "North America",
    "namer": "North America",
    "emea": "EMEA",
    "europe": "EMEA",
    "eu": "EMEA",
    "europe/middle east": "EMEA",
    "apac": "APAC",
    "asia pacific": "APAC",
    "asia-pacific": "APAC",
    "apj": "APAC",
    "latam": "LATAM",
    "latin america": "LATAM",
    "south america": "LATAM",
}

COUNTRY_TO_REGION = {
    "United States": "North America",
    "Canada": "North America",
    "United Kingdom": "EMEA",
    "Germany": "EMEA",
    "France": "EMEA",
    "Netherlands": "EMEA",
    "Ireland": "EMEA",
    "Australia": "APAC",
    "Singapore": "APAC",
    "India": "APAC",
    "Japan": "APAC",
    "Brazil": "LATAM",
    "Mexico": "LATAM",
    "Colombia": "LATAM",
}

SIZE_MAP = {
    "smb": "SMB",
    "small business": "SMB",
    "small-business": "SMB",
    "s": "SMB",
    "mid-market": "Mid-Market",
    "mid market": "Mid-Market",
    "midmarket": "Mid-Market",
    "mm": "Mid-Market",
    "enterprise": "Enterprise",
    "ent": "Enterprise",
    "large enterprise": "Enterprise",
}

INDUSTRY_MAP = {
    "financial services": "Financial Services",
    "finserv": "Financial Services",
    "fs": "Financial Services",
    "insurance": "Insurance",
    "insurtech": "Insurance",
    "payments": "Payments",
    "payment processing": "Payments",
    "lending": "Lending",
    "credit": "Lending",
    "wealth management": "Wealth Management",
    "wealth": "Wealth Management",
    "asset management": "Wealth Management",
    "healthcare": "Healthcare",
    "health care": "Healthcare",
    "software": "Software",
    "saas": "Software",
    "technology": "Software",
    "retail": "Retail",
    "e-commerce": "Retail",
    "manufacturing": "Manufacturing",
    "industrial": "Manufacturing",
    "professional services": "Professional Services",
    "prof services": "Professional Services",
    "consulting": "Professional Services",
}

MOVEMENT_MAP = {
    "new": "new",
    "new_business": "new",
    "new business": "new",
    "expansion": "expansion",
    "upgrade": "expansion",
    "upsell": "expansion",
    "contraction": "contraction",
    "downgrade": "contraction",
    "renewal": "renewal",
    "renew": "renewal",
    "churn": "churn",
    "cancelled": "churn",
    "canceled": "churn",
    "churned": "churn",
}

DEPARTMENT_MAP = {
    "sales & marketing": "Sales & Marketing",
    "sales and marketing": "Sales & Marketing",
    "s&m": "Sales & Marketing",
    "marketing": "Sales & Marketing",
    "r&d": "R&D",
    "rnd": "R&D",
    "r and d": "R&D",
    "research & development": "R&D",
    "engineering": "R&D",
    "g&a": "G&A",
    "gna": "G&A",
    "g and a": "G&A",
    "general & administrative": "G&A",
    "sg&a": "G&A",
}

STATUS_MAP = {
    "posted": "posted",
    "paid": "posted",
    "closed": "closed",
    "open": "open",
}


def date_key(value: date | pd.Timestamp | None) -> int | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        value = value.date()
    return int(value.strftime("%Y%m%d"))


def normalize_token(value) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
        return None
    text_value = str(value).strip()
    return text_value or None


class QualityLog:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(
        self,
        source: str,
        issue_type: str,
        record_id: str | None,
        field: str | None,
        raw_value,
        action: str,
        detail: str = "",
    ) -> None:
        self.rows.append(
            {
                "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": source,
                "issue_type": issue_type,
                "record_id": record_id,
                "field": field,
                "raw_value": None if raw_value is None or (isinstance(raw_value, float) and np.isnan(raw_value)) else str(raw_value),
                "action": action,
                "detail": detail,
            }
        )

    def to_frame(self) -> pd.DataFrame:
        columns = ["logged_at", "source", "issue_type", "record_id", "field", "raw_value", "action", "detail"]
        if not self.rows:
            return pd.DataFrame(columns=columns)
        return pd.DataFrame(self.rows)[columns]

    def summary(self) -> dict[str, int]:
        if not self.rows:
            return {}
        frame = self.to_frame()
        return frame.groupby("issue_type").size().sort_values(ascending=False).to_dict()


@dataclass
class DbConfig:
    host: str
    port: str
    db: str
    user: str
    password: str

    @classmethod
    def from_env(cls) -> "DbConfig":
        return cls(
            host=os.getenv("POSTGRES_HOST", "localhost"),
            port=os.getenv("POSTGRES_PORT", "5432"),
            db=os.getenv("POSTGRES_DB", "bi_revenue"),
            user=os.getenv("POSTGRES_USER", "bi_analyst"),
            password=os.getenv("POSTGRES_PASSWORD", "bi_analyst"),
        )

    def url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.db}"
        )


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_DIR / "etl_pipeline.log", mode="w"),
        ],
    )


def extract() -> dict[str, pd.DataFrame]:
    files = {
        "customers": "customers.csv",
        "plans": "subscription_plans.csv",
        "invoices": "subscriptions_and_invoices.csv",
        "expenses": "operating_expenses.csv",
    }
    extracted = {}
    for key, filename in files.items():
        path = RAW_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"Missing raw extract: {path}")
        extracted[key] = pd.read_csv(path)
        logging.info("Extracted %s rows from %s", f"{len(extracted[key]):,}", path)
    return extracted


def build_dim_date(start: date = date(2022, 1, 1), end: date = date(2026, 12, 31)) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    frame = pd.DataFrame({"full_date": days})
    frame["date_key"] = frame["full_date"].dt.strftime("%Y%m%d").astype(int)
    frame["year"] = frame["full_date"].dt.year
    frame["quarter"] = frame["full_date"].dt.quarter
    frame["month"] = frame["full_date"].dt.month
    frame["month_name"] = frame["full_date"].dt.month_name()
    frame["year_month"] = frame["full_date"].dt.strftime("%Y-%m")
    frame["day"] = frame["full_date"].dt.day
    frame["day_of_week"] = frame["full_date"].dt.isocalendar().day.astype(int)
    frame["day_name"] = frame["full_date"].dt.day_name()
    frame["week_of_year"] = frame["full_date"].dt.isocalendar().week.astype(int)
    frame["is_weekend"] = frame["day_of_week"] >= 6
    frame["is_month_start"] = frame["full_date"].dt.is_month_start
    frame["is_month_end"] = frame["full_date"].dt.is_month_end
    frame["is_quarter_end"] = frame["full_date"].dt.is_quarter_end
    # Fiscal year aligned to calendar year for this company model.
    frame["fiscal_year"] = frame["year"]
    frame["fiscal_quarter"] = frame["quarter"]
    frame["full_date"] = frame["full_date"].dt.date
    return frame[
        [
            "date_key",
            "full_date",
            "year",
            "quarter",
            "month",
            "month_name",
            "year_month",
            "day",
            "day_of_week",
            "day_name",
            "week_of_year",
            "is_weekend",
            "is_month_start",
            "is_month_end",
            "is_quarter_end",
            "fiscal_year",
            "fiscal_quarter",
        ]
    ]


def standardize_mapped(value, mapping: dict[str, str], default: str | None = None) -> str | None:
    token = normalize_token(value)
    if token is None:
        return default
    return mapping.get(token.lower(), default if default is not None else token)


def clean_plans(raw: pd.DataFrame, dq: QualityLog) -> pd.DataFrame:
    frame = raw.copy()
    cleaned = []
    seen_ids: set[str] = set()
    for _, row in frame.iterrows():
        plan_id = normalize_token(row.get("plan_id"))
        plan_name = normalize_token(row.get("plan_name"))
        if plan_id is None and plan_name:
            plan_id = PLAN_NAME_TO_ID.get(plan_name.lower())
        if plan_id not in PLAN_CATALOG:
            dq.add("subscription_plans", "unknown_plan", plan_id, "plan_id", row.get("plan_id"), "dropped")
            continue
        if plan_id in seen_ids:
            dq.add("subscription_plans", "duplicate_plan", plan_id, "plan_id", plan_id, "dropped_duplicate")
            continue
        catalog = PLAN_CATALOG[plan_id]
        if plan_name and plan_name.strip().title() != catalog["plan_name"]:
            dq.add(
                "subscription_plans",
                "inconsistent_plan_name",
                plan_id,
                "plan_name",
                row.get("plan_name"),
                "standardized",
                catalog["plan_name"],
            )
        price = pd.to_numeric(row.get("monthly_price"), errors="coerce")
        cogs = pd.to_numeric(row.get("cogs_per_seat"), errors="coerce")
        if pd.isna(price) or price <= 0:
            dq.add("subscription_plans", "invalid_price", plan_id, "monthly_price", row.get("monthly_price"), "imputed_catalog")
            price = catalog["monthly_price"]
        if pd.isna(cogs) or cogs < 0:
            dq.add("subscription_plans", "invalid_cogs", plan_id, "cogs_per_seat", row.get("cogs_per_seat"), "imputed_catalog")
            cogs = catalog["cogs_per_seat"]
        cleaned.append(
            {
                "plan_id": plan_id,
                "plan_name": catalog["plan_name"],
                "tier_rank": catalog["tier_rank"],
                "monthly_price_per_seat": round(float(price), 2),
                "cogs_per_seat": round(float(cogs), 2),
                "billing_currency": normalize_token(row.get("billing_currency")) or "USD",
            }
        )
        seen_ids.add(plan_id)
    return pd.DataFrame(cleaned).sort_values("tier_rank").reset_index(drop=True)


def clean_customers(raw: pd.DataFrame, invoices: pd.DataFrame, dq: QualityLog) -> pd.DataFrame:
    frame = raw.copy()
    frame["customer_id"] = frame["customer_id"].map(normalize_token)

    missing_id = frame["customer_id"].isna()
    for _, row in frame[missing_id].iterrows():
        dq.add("customers", "null_customer_id", None, "customer_id", row.get("customer_id"), "dropped")
    frame = frame[~missing_id].copy()

    dup_mask = frame.duplicated("customer_id", keep="first")
    for _, row in frame[dup_mask].iterrows():
        dq.add("customers", "duplicate_customer", row["customer_id"], "customer_id", row["customer_id"], "dropped_duplicate")
    frame = frame[~dup_mask].copy()

    invoice_signup = (
        invoices.dropna(subset=["customer_id"])
        .assign(customer_id=lambda d: d["customer_id"].map(normalize_token))
        .assign(invoice_date=lambda d: pd.to_datetime(d["invoice_date"], errors="coerce"))
        .groupby("customer_id")["invoice_date"]
        .min()
    )

    cleaned_rows = []
    for _, row in frame.iterrows():
        customer_id = row["customer_id"]
        company_name = normalize_token(row.get("company_name"))
        if company_name is None:
            dq.add("customers", "null_company_name", customer_id, "company_name", row.get("company_name"), "imputed")
            company_name = f"Unknown Company {customer_id}"

        size_raw = row.get("company_size")
        company_size = standardize_mapped(size_raw, SIZE_MAP)
        if normalize_token(size_raw) and normalize_token(size_raw) != company_size:
            dq.add("customers", "inconsistent_company_size", customer_id, "company_size", size_raw, "standardized", company_size or "")
        if company_size not in {"SMB", "Mid-Market", "Enterprise"}:
            dq.add("customers", "invalid_company_size", customer_id, "company_size", size_raw, "imputed", "SMB")
            company_size = "SMB"

        industry_raw = row.get("industry")
        industry = standardize_mapped(industry_raw, INDUSTRY_MAP)
        if pd.isna(industry_raw) or normalize_token(industry_raw) is None:
            dq.add("customers", "null_industry", customer_id, "industry", industry_raw, "imputed", "Unknown")
            industry = "Unknown"
        elif normalize_token(industry_raw) != industry:
            dq.add("customers", "inconsistent_industry", customer_id, "industry", industry_raw, "standardized", industry or "")
        if industry not in set(INDUSTRY_MAP.values()) | {"Unknown"}:
            industry = "Unknown"

        channel_raw = row.get("acquisition_channel")
        channel = standardize_mapped(channel_raw, CHANNEL_MAP)
        if pd.isna(channel_raw) or normalize_token(channel_raw) is None:
            dq.add("customers", "null_channel", customer_id, "acquisition_channel", channel_raw, "imputed", "Unknown")
            channel = "Unknown"
        elif normalize_token(channel_raw) != channel:
            dq.add("customers", "inconsistent_channel", customer_id, "acquisition_channel", channel_raw, "standardized", channel or "")
        if channel not in set(CHANNEL_MAP.values()) | {"Unknown"}:
            channel = "Unknown"

        country = normalize_token(row.get("country"))
        if country is None:
            dq.add("customers", "null_country", customer_id, "country", row.get("country"), "imputed", "Unknown")
            country = "Unknown"

        region_raw = row.get("region")
        region = standardize_mapped(region_raw, REGION_MAP)
        if pd.isna(region_raw) or normalize_token(region_raw) is None:
            inferred = COUNTRY_TO_REGION.get(country, "Unknown")
            dq.add("customers", "null_region", customer_id, "region", region_raw, "imputed", inferred)
            region = inferred
        elif normalize_token(region_raw) != region:
            dq.add("customers", "inconsistent_region", customer_id, "region", region_raw, "standardized", region or "")
        if region not in {"North America", "EMEA", "APAC", "LATAM", "Unknown"}:
            region = COUNTRY_TO_REGION.get(country, "Unknown")

        signup = pd.to_datetime(row.get("signup_date"), errors="coerce")
        if pd.isna(signup):
            inferred = invoice_signup.get(customer_id)
            if pd.isna(inferred):
                dq.add("customers", "null_signup_date", customer_id, "signup_date", row.get("signup_date"), "dropped")
                continue
            dq.add(
                "customers",
                "null_signup_date",
                customer_id,
                "signup_date",
                row.get("signup_date"),
                "imputed_from_first_invoice",
                str(inferred.date()),
            )
            signup = inferred

        cleaned_rows.append(
            {
                "customer_id": customer_id,
                "company_name": company_name,
                "company_size": company_size,
                "industry": industry,
                "acquisition_channel": channel,
                "signup_date": signup.date(),
                "signup_date_key": date_key(signup.date()),
                "country": country,
                "region": region,
                "is_active": True,
            }
        )
    return pd.DataFrame(cleaned_rows)


def _parse_date(value) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def impute_missing_plans(frame: pd.DataFrame, dq: QualityLog) -> pd.DataFrame:
    """Fill null plan_id from the same subscription, then the same customer."""
    frame = frame.copy()
    frame["subscription_id"] = frame["subscription_id"].map(normalize_token)
    frame["customer_id"] = frame["customer_id"].map(normalize_token)
    frame["plan_id"] = frame["plan_id"].map(normalize_token)

    def mode_or_none(series: pd.Series):
        known = series.dropna()
        if known.empty:
            return None
        return known.mode().iloc[0]

    sub_plan = frame.groupby("subscription_id")["plan_id"].transform(mode_or_none)
    cust_plan = frame.groupby("customer_id")["plan_id"].transform(mode_or_none)
    missing = frame["plan_id"].isna()
    for idx in frame[missing].index:
        invoice_id = normalize_token(frame.at[idx, "invoice_id"])
        filled = sub_plan.at[idx] if pd.notna(sub_plan.at[idx]) else cust_plan.at[idx]
        if pd.notna(filled) and filled:
            dq.add(
                "subscriptions_and_invoices",
                "null_or_unknown_plan",
                invoice_id,
                "plan_id",
                None,
                "imputed_from_history",
                str(filled),
            )
            frame.at[idx, "plan_id"] = filled
        else:
            dq.add(
                "subscriptions_and_invoices",
                "null_or_unknown_plan",
                invoice_id,
                "plan_id",
                None,
                "unresolved",
            )
    return frame


def clean_invoices(
    raw: pd.DataFrame,
    customers: pd.DataFrame,
    plans: pd.DataFrame,
    dq: QualityLog,
) -> pd.DataFrame:
    frame = raw.copy()
    customer_ids = set(customers["customer_id"])
    plan_lookup = plans.set_index("plan_id").to_dict(orient="index")
    signup_lookup = customers.set_index("customer_id")["signup_date"].to_dict()

    frame["invoice_id"] = frame["invoice_id"].map(normalize_token)
    missing_invoice = frame["invoice_id"].isna()
    for _, row in frame[missing_invoice].iterrows():
        dq.add("subscriptions_and_invoices", "null_invoice_id", None, "invoice_id", row.get("invoice_id"), "dropped")
    frame = frame[~missing_invoice].copy()

    dup_mask = frame.duplicated("invoice_id", keep="first")
    for _, row in frame[dup_mask].iterrows():
        dq.add(
            "subscriptions_and_invoices",
            "duplicate_invoice",
            row["invoice_id"],
            "invoice_id",
            row["invoice_id"],
            "dropped_duplicate",
        )
    frame = frame[~dup_mask].copy()
    frame = impute_missing_plans(frame, dq)

    repaired = []
    for _, row in frame.iterrows():
        invoice_id = row["invoice_id"]
        customer_id = normalize_token(row.get("customer_id"))
        if customer_id is None or customer_id not in customer_ids:
            dq.add(
                "subscriptions_and_invoices",
                "orphan_or_null_customer",
                invoice_id,
                "customer_id",
                row.get("customer_id"),
                "dropped",
            )
            continue

        plan_id = normalize_token(row.get("plan_id"))
        if plan_id is None or plan_id not in plan_lookup:
            dq.add("subscriptions_and_invoices", "null_or_unknown_plan", invoice_id, "plan_id", row.get("plan_id"), "dropped")
            continue

        invoice_date = _parse_date(row.get("invoice_date"))
        period_start = _parse_date(row.get("period_start"))
        period_end = _parse_date(row.get("period_end"))
        if invoice_date is None:
            dq.add("subscriptions_and_invoices", "invalid_or_null_date", invoice_id, "invoice_date", row.get("invoice_date"), "requires_repair")
        if period_start is None:
            dq.add("subscriptions_and_invoices", "invalid_or_null_date", invoice_id, "period_start", row.get("period_start"), "requires_repair")
        if period_end is None:
            dq.add("subscriptions_and_invoices", "invalid_or_null_date", invoice_id, "period_end", row.get("period_end"), "requires_repair")

        if invoice_date is None and period_start is not None:
            invoice_date = period_start
            dq.add("subscriptions_and_invoices", "null_invoice_date", invoice_id, "invoice_date", row.get("invoice_date"), "imputed_from_period_start")
        if period_start is None and invoice_date is not None:
            period_start = invoice_date
            dq.add("subscriptions_and_invoices", "null_period_start", invoice_id, "period_start", row.get("period_start"), "imputed_from_invoice_date")
        if invoice_date is None or period_start is None:
            dq.add("subscriptions_and_invoices", "unrecoverable_dates", invoice_id, "invoice_date", row.get("invoice_date"), "dropped")
            continue
        if period_end is None:
            period_end = (pd.Timestamp(period_start) + pd.offsets.MonthEnd(0)).date()
            dq.add("subscriptions_and_invoices", "null_period_end", invoice_id, "period_end", row.get("period_end"), "imputed_month_end")
        if period_end < period_start:
            dq.add(
                "subscriptions_and_invoices",
                "inverted_period",
                invoice_id,
                "period_end",
                row.get("period_end"),
                "swapped_or_aligned",
            )
            period_start, period_end = min(period_start, period_end), max(period_start, period_end)

        movement_raw = row.get("movement_type")
        movement = standardize_mapped(movement_raw, MOVEMENT_MAP)
        if normalize_token(movement_raw) and str(movement_raw).strip().lower() != movement:
            dq.add(
                "subscriptions_and_invoices",
                "inconsistent_movement_type",
                invoice_id,
                "movement_type",
                movement_raw,
                "standardized",
                movement or "",
            )
        if movement not in {"new", "expansion", "contraction", "churn", "renewal"}:
            dq.add("subscriptions_and_invoices", "unknown_movement_type", invoice_id, "movement_type", movement_raw, "defaulted_renewal")
            movement = "renewal"

        seats = pd.to_numeric(row.get("seats"), errors="coerce")
        if pd.isna(seats):
            dq.add("subscriptions_and_invoices", "null_seats", invoice_id, "seats", row.get("seats"), "imputed")
            seats = 0 if movement == "churn" else 1
        seats = int(seats)
        if seats < 0:
            dq.add("subscriptions_and_invoices", "negative_seats", invoice_id, "seats", seats, "absolute_value")
            seats = abs(seats)

        plan = plan_lookup[plan_id]
        list_amount = pd.to_numeric(row.get("list_amount"), errors="coerce")
        if pd.isna(list_amount):
            list_amount = round(float(plan["monthly_price_per_seat"]) * seats, 2)
            dq.add("subscriptions_and_invoices", "null_list_amount", invoice_id, "list_amount", row.get("list_amount"), "recomputed")
        list_amount = float(list_amount)

        discount_pct = pd.to_numeric(row.get("discount_pct"), errors="coerce")
        if pd.isna(discount_pct) or discount_pct < 0:
            discount_pct = 0.0
        discount_pct = float(min(discount_pct, 0.9))
        discount_amount = pd.to_numeric(row.get("discount_amount"), errors="coerce")
        if pd.isna(discount_amount):
            discount_amount = round(list_amount * discount_pct, 2)

        billed = pd.to_numeric(row.get("billed_amount"), errors="coerce")
        if pd.isna(billed):
            billed = round(list_amount - float(discount_amount), 2)
            dq.add("subscriptions_and_invoices", "null_billed_amount", invoice_id, "billed_amount", row.get("billed_amount"), "recomputed")
        billed = float(billed)

        expected = round(max(list_amount - float(discount_amount), 0.0), 2)
        if billed < 0:
            dq.add(
                "subscriptions_and_invoices",
                "negative_amount",
                invoice_id,
                "billed_amount",
                billed,
                "sign_corrected",
                f"expected_about {expected}",
            )
            billed = abs(billed)

        outlier_cap = max(expected * 8.0, float(plan["monthly_price_per_seat"]) * max(seats, 1) * 8.0, 25000.0)
        if billed > outlier_cap and movement != "churn":
            dq.add(
                "subscriptions_and_invoices",
                "outlier_amount",
                invoice_id,
                "billed_amount",
                billed,
                "replaced_with_expected",
                f"cap={outlier_cap:.2f}; expected={expected:.2f}",
            )
            billed = expected

        cogs = pd.to_numeric(row.get("cogs"), errors="coerce")
        if pd.isna(cogs):
            cogs = round(float(plan["cogs_per_seat"]) * seats, 2)
            dq.add("subscriptions_and_invoices", "null_cogs", invoice_id, "cogs", row.get("cogs"), "recomputed")
        cogs = float(cogs)
        if cogs < 0:
            dq.add("subscriptions_and_invoices", "negative_cogs", invoice_id, "cogs", cogs, "absolute_value")
            cogs = abs(cogs)

        if movement == "churn":
            seats = 0
            list_amount = 0.0
            discount_amount = 0.0
            billed = 0.0
            cogs = 0.0

        status_raw = row.get("billing_status")
        status = STATUS_MAP.get((normalize_token(status_raw) or "posted").lower(), "posted")
        if normalize_token(status_raw) and normalize_token(status_raw) != status:
            dq.add("subscriptions_and_invoices", "inconsistent_status", invoice_id, "billing_status", status_raw, "standardized", status)

        contract_term = (normalize_token(row.get("contract_term")) or "monthly").lower()
        if contract_term not in {"monthly", "annual"}:
            contract_term = "monthly"

        subscription_id = normalize_token(row.get("subscription_id")) or f"SUB-UNK-{customer_id}"
        gross_revenue = round(list_amount if movement != "churn" else 0.0, 2)
        net_revenue = round(billed, 2)
        cogs = round(cogs, 2)
        gross_profit = round(net_revenue - cogs, 2)

        repaired.append(
            {
                "invoice_id": invoice_id,
                "subscription_id": subscription_id,
                "customer_id": customer_id,
                "plan_id": plan_id,
                "invoice_date": invoice_date,
                "period_start": period_start,
                "period_end": period_end,
                "movement_type": movement,
                "seats": seats,
                "list_amount": round(list_amount, 2),
                "discount_pct": round(discount_pct, 4),
                "discount_amount": round(float(discount_amount), 2),
                "gross_revenue": gross_revenue,
                "net_revenue": net_revenue,
                "cogs": cogs,
                "gross_profit": gross_profit,
                "billing_status": status,
                "contract_term": contract_term,
            }
        )

    cleaned = pd.DataFrame(repaired)
    cleaned = repair_overlapping_subscriptions(cleaned, dq)
    cleaned = recompute_movements(cleaned, signup_lookup, dq)
    return cleaned.sort_values(["customer_id", "invoice_date", "invoice_id"]).reset_index(drop=True)


def repair_overlapping_subscriptions(frame: pd.DataFrame, dq: QualityLog) -> pd.DataFrame:
    """Close or drop overlapping subscription windows for the same customer."""
    if frame.empty:
        return frame

    kept_rows = []
    for customer_id, group in frame.groupby("customer_id", sort=False):
        ordered = group.sort_values(["period_start", "invoice_date", "invoice_id"]).copy()
        # Prefer the original commercial subscription when windows collide:
        # keep the earliest subscription_id for a customer as primary when overlaps exist.
        subscription_first = (
            ordered.groupby("subscription_id")["period_start"].min().sort_values()
        )
        primary_sub = subscription_first.index[0]
        primary = ordered[ordered["subscription_id"] == primary_sub]
        others = ordered[ordered["subscription_id"] != primary_sub]

        primary_windows = list(zip(primary["period_start"], primary["period_end"], primary["invoice_id"]))
        for _, row in others.iterrows():
            overlap = False
            for start, end, invoice_id in primary_windows:
                if row["period_start"] <= end and row["period_end"] >= start:
                    overlap = True
                    dq.add(
                        "subscriptions_and_invoices",
                        "overlapping_subscription",
                        row["invoice_id"],
                        "period_start",
                        f"{row['period_start']}..{row['period_end']}",
                        "dropped_overlap",
                        f"overlaps {invoice_id} on primary {primary_sub}",
                    )
                    break
            if not overlap:
                kept_rows.append(row)
        for _, row in primary.iterrows():
            kept_rows.append(row)

        # Second pass: if the same subscription still has overlapping invoice windows, clip the earlier end.
        # Collected later after concat.

    repaired = pd.DataFrame(kept_rows)
    clipped = []
    for subscription_id, group in repaired.groupby("subscription_id", sort=False):
        ordered = group.sort_values(["period_start", "invoice_id"]).copy()
        records = ordered.to_dict(orient="records")
        for i in range(len(records) - 1):
            current = records[i]
            nxt = records[i + 1]
            if current["period_end"] >= nxt["period_start"] and current["movement_type"] != "churn":
                new_end = nxt["period_start"] - timedelta(days=1)
                if new_end < current["period_start"]:
                    new_end = current["period_start"]
                dq.add(
                    "subscriptions_and_invoices",
                    "overlapping_subscription",
                    current["invoice_id"],
                    "period_end",
                    current["period_end"],
                    "clipped_period_end",
                    f"{current['period_end']} -> {new_end}",
                )
                current["period_end"] = new_end
        clipped.extend(records)
    return pd.DataFrame(clipped)


def recompute_movements(frame: pd.DataFrame, signup_lookup: dict, dq: QualityLog) -> pd.DataFrame:
    """Derive movement type from plan/seat history so later MRR bridges are consistent."""
    if frame.empty:
        return frame

    result = []
    plan_rank = {plan_id: meta["tier_rank"] for plan_id, meta in PLAN_CATALOG.items()}
    for customer_id, group in frame.groupby("customer_id", sort=False):
        ordered = group.sort_values(["invoice_date", "invoice_id"]).copy()
        prev = None
        for _, row in ordered.iterrows():
            derived = row["movement_type"]
            if row["movement_type"] == "churn" or (row["seats"] == 0 and row["net_revenue"] == 0 and row["billing_status"] == "closed"):
                derived = "churn"
            elif prev is None:
                derived = "new"
            else:
                rank_now = plan_rank.get(row["plan_id"], 0)
                rank_prev = plan_rank.get(prev["plan_id"], 0)
                if rank_now > rank_prev or row["seats"] > prev["seats"] or row["net_revenue"] > prev["net_revenue"] + 1:
                    derived = "expansion"
                elif rank_now < rank_prev or row["seats"] < prev["seats"] or row["net_revenue"] + 1 < prev["net_revenue"]:
                    derived = "contraction"
                else:
                    derived = "renewal"
            if derived != row["movement_type"]:
                dq.add(
                    "subscriptions_and_invoices",
                    "movement_recomputed",
                    row["invoice_id"],
                    "movement_type",
                    row["movement_type"],
                    "recomputed_from_history",
                    derived,
                )
            row = row.copy()
            row["movement_type"] = derived
            result.append(row)
            if derived != "churn":
                prev = row
    return pd.DataFrame(result)


def clean_expenses(raw: pd.DataFrame, dq: QualityLog) -> pd.DataFrame:
    frame = raw.copy()
    frame["expense_id"] = frame["expense_id"].map(normalize_token)

    dup_mask = frame.duplicated("expense_id", keep="first")
    for _, row in frame[dup_mask].iterrows():
        dq.add("operating_expenses", "duplicate_expense", row.get("expense_id"), "expense_id", row.get("expense_id"), "dropped_duplicate")
    frame = frame[~dup_mask].copy()

    cleaned = []
    monthly_medians: dict[tuple[str, str], float] = {}
    tmp = frame.copy()
    tmp["department_std"] = tmp["department"].map(lambda v: standardize_mapped(v, DEPARTMENT_MAP, "Unknown"))
    tmp["amount_num"] = pd.to_numeric(tmp["amount"], errors="coerce")
    tmp["month"] = pd.to_datetime(tmp["expense_month"], errors="coerce")
    for (month, dept), grp in tmp.groupby([tmp["month"].dt.to_period("M"), "department_std"]):
        monthly_medians[(str(month), dept)] = float(grp["amount_num"].median(skipna=True) or 0.0)

    for _, row in frame.iterrows():
        expense_id = normalize_token(row.get("expense_id"))
        if expense_id is None:
            dq.add("operating_expenses", "null_expense_id", None, "expense_id", row.get("expense_id"), "dropped")
            continue
        month = pd.to_datetime(row.get("expense_month"), errors="coerce")
        if pd.isna(month):
            dq.add("operating_expenses", "invalid_expense_month", expense_id, "expense_month", row.get("expense_month"), "dropped")
            continue
        month_date = date(month.year, month.month, 1)
        dept_raw = row.get("department")
        department = standardize_mapped(dept_raw, DEPARTMENT_MAP)
        if normalize_token(dept_raw) and normalize_token(dept_raw) != department:
            dq.add("operating_expenses", "inconsistent_department", expense_id, "department", dept_raw, "standardized", department or "")
        if department not in {"Sales & Marketing", "R&D", "G&A"}:
            dq.add("operating_expenses", "unknown_department", expense_id, "department", dept_raw, "dropped")
            continue
        category = normalize_token(row.get("category")) or "Uncategorized"
        amount = pd.to_numeric(row.get("amount"), errors="coerce")
        if pd.isna(amount):
            imputed = monthly_medians.get((str(pd.Period(month_date, freq="M")), department), 0.0)
            dq.add("operating_expenses", "null_expense_amount", expense_id, "amount", row.get("amount"), "imputed_median", f"{imputed:.2f}")
            amount = imputed
        amount = float(amount)
        if amount < 0:
            dq.add("operating_expenses", "negative_expense", expense_id, "amount", amount, "absolute_value")
            amount = abs(amount)
        cleaned.append(
            {
                "expense_id": expense_id,
                "expense_month": month_date,
                "expense_date_key": date_key(month_date),
                "department": department,
                "category": category,
                "amount": round(amount, 2),
                "is_cac_eligible": department == "Sales & Marketing",
            }
        )
    return pd.DataFrame(cleaned)


def mark_customer_activity(customers: pd.DataFrame, invoices: pd.DataFrame) -> pd.DataFrame:
    churned = set(invoices.loc[invoices["movement_type"] == "churn", "customer_id"])
    customers = customers.copy()
    customers["is_active"] = ~customers["customer_id"].isin(churned)
    return customers


def apply_schema(engine: Engine) -> None:
    schema_path = ROOT / "sql" / "schema.sql"
    sql = schema_path.read_text()
    with engine.begin() as conn:
        conn.exec_driver_sql(sql)
    logging.info("Applied schema from %s", schema_path)


def load_warehouse(
    engine: Engine,
    dim_date: pd.DataFrame,
    customers: pd.DataFrame,
    plans: pd.DataFrame,
    invoices: pd.DataFrame,
    expenses: pd.DataFrame,
) -> dict[str, int]:
    customer_keys = customers.reset_index(drop=True).copy()
    customer_keys["customer_key"] = np.arange(1, len(customer_keys) + 1)
    plan_keys = plans.reset_index(drop=True).copy()
    plan_keys["plan_key"] = np.arange(1, len(plan_keys) + 1)

    cust_map = customer_keys.set_index("customer_id")["customer_key"]
    plan_map = plan_keys.set_index("plan_id")["plan_key"]

    fact_revenue = invoices.copy()
    fact_revenue["customer_key"] = fact_revenue["customer_id"].map(cust_map)
    fact_revenue["plan_key"] = fact_revenue["plan_id"].map(plan_map)
    fact_revenue["invoice_date_key"] = fact_revenue["invoice_date"].map(date_key)
    fact_revenue["period_start_key"] = fact_revenue["period_start"].map(date_key)
    fact_revenue["period_end_key"] = fact_revenue["period_end"].map(date_key)

    missing_fk = fact_revenue["customer_key"].isna() | fact_revenue["plan_key"].isna()
    if missing_fk.any():
        raise RuntimeError(f"{int(missing_fk.sum())} revenue rows are missing dimension keys")

    revenue_cols = [
        "invoice_id",
        "subscription_id",
        "customer_key",
        "plan_key",
        "invoice_date_key",
        "period_start_key",
        "period_end_key",
        "invoice_date",
        "period_start",
        "period_end",
        "movement_type",
        "seats",
        "list_amount",
        "discount_pct",
        "discount_amount",
        "gross_revenue",
        "net_revenue",
        "cogs",
        "gross_profit",
        "billing_status",
        "contract_term",
    ]
    customer_cols = [
        "customer_key",
        "customer_id",
        "company_name",
        "company_size",
        "industry",
        "acquisition_channel",
        "signup_date",
        "signup_date_key",
        "country",
        "region",
        "is_active",
    ]
    plan_cols = [
        "plan_key",
        "plan_id",
        "plan_name",
        "tier_rank",
        "monthly_price_per_seat",
        "cogs_per_seat",
        "billing_currency",
    ]

    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE fact_revenue, fact_expenses, dim_customers, dim_plans, dim_date "
                "RESTART IDENTITY CASCADE"
            )
        )

    dim_date.to_sql("dim_date", engine, if_exists="append", index=False, method="multi", chunksize=1000)
    plan_keys[plan_cols].to_sql("dim_plans", engine, if_exists="append", index=False, method="multi")
    customer_keys[customer_cols].to_sql("dim_customers", engine, if_exists="append", index=False, method="multi", chunksize=1000)
    fact_revenue[revenue_cols].to_sql("fact_revenue", engine, if_exists="append", index=False, method="multi", chunksize=1000)
    expenses.to_sql("fact_expenses", engine, if_exists="append", index=False, method="multi", chunksize=1000)

    # Reset sequences after explicit key assignment.
    with engine.begin() as conn:
        conn.execute(text("SELECT setval(pg_get_serial_sequence('dim_customers', 'customer_key'), COALESCE((SELECT MAX(customer_key) FROM dim_customers), 1))"))
        conn.execute(text("SELECT setval(pg_get_serial_sequence('dim_plans', 'plan_key'), COALESCE((SELECT MAX(plan_key) FROM dim_plans), 1))"))

    counts = {}
    with engine.connect() as conn:
        for table in ["dim_date", "dim_plans", "dim_customers", "fact_revenue", "fact_expenses"]:
            counts[table] = int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar())
    return counts


def write_outputs(dq: QualityLog, counts: dict[str, int], cleaned: dict[str, pd.DataFrame]) -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    dq_frame = dq.to_frame()
    dq_path = PROCESSED_DIR / "data_quality_log.csv"
    dq_frame.to_csv(dq_path, index=False)
    summary_path = PROCESSED_DIR / "load_summary.txt"
    lines = [
        "ETL load summary",
        f"generated_at: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        "warehouse_row_counts:",
    ]
    for table, count in counts.items():
        lines.append(f"  {table}: {count}")
    lines.append("")
    lines.append("cleaned_frame_counts:")
    for name, frame in cleaned.items():
        lines.append(f"  {name}: {len(frame)}")
    lines.append("")
    lines.append("data_quality_issue_counts:")
    for issue, count in dq.summary().items():
        lines.append(f"  {issue}: {count}")
    lines.append(f"  total_issues: {len(dq_frame)}")
    summary_path.write_text("\n".join(lines) + "\n")
    logging.info("Wrote %s (%s issues) and %s", dq_path, f"{len(dq_frame):,}", summary_path)


def run() -> dict[str, int]:
    setup_logging()
    dq = QualityLog()
    raw = extract()

    plans = clean_plans(raw["plans"], dq)
    customers = clean_customers(raw["customers"], raw["invoices"], dq)
    invoices = clean_invoices(raw["invoices"], customers, plans, dq)
    expenses = clean_expenses(raw["expenses"], dq)
    customers = mark_customer_activity(customers, invoices)
    dim_date = build_dim_date()

    logging.info(
        "Cleaned rows — customers=%s plans=%s invoices=%s expenses=%s",
        len(customers),
        len(plans),
        len(invoices),
        len(expenses),
    )
    logging.info("Data-quality issues logged: %s", dq.summary())

    config = DbConfig.from_env()
    engine = create_engine(config.url())
    apply_schema(engine)
    counts = load_warehouse(engine, dim_date, customers, plans, invoices, expenses)
    write_outputs(
        dq,
        counts,
        {
            "customers": customers,
            "plans": plans,
            "invoices": invoices,
            "expenses": expenses,
            "dim_date": dim_date,
        },
    )
    logging.info("Warehouse counts: %s", counts)
    return counts


def main() -> None:
    counts = run()
    print("ETL complete")
    for table, count in counts.items():
        print(f"  {table}: {count:,}")
    print(f"Data-quality log: {PROCESSED_DIR / 'data_quality_log.csv'}")


if __name__ == "__main__":
    main()
