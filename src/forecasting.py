#!/usr/bin/env python3
"""
Forecast monthly MRR from the loaded PostgreSQL warehouse.

Reads SUM(net_revenue) by invoice month, holds out the last six months,
scores Holt-Winters and SARIMA with MAPE and RMSE, then writes a six-month
forecast with 80% and 95% intervals into fact_revenue_forecast.
"""

from __future__ import annotations

import json
import logging
import os
import warnings
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.statespace.sarimax import SARIMAX

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = Path(os.getenv("PROCESSED_DATA_DIR", ROOT / "data" / "processed"))
LOG_DIR = ROOT / "logs"
FORECAST_SQL = ROOT / "sql" / "forecast_schema.sql"

HOLDOUT_MONTHS = 6
FORECAST_HORIZON = 6
METRIC_NAME = "mrr"
SEASONAL_PERIODS = 12


def db_url() -> str:
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "bi_revenue")
    user = os.getenv("POSTGRES_USER", "bi_analyst")
    password = os.getenv("POSTGRES_PASSWORD", "bi_analyst")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_DIR / "forecasting.log", mode="w"),
        ],
    )


def mape(actual: np.ndarray, predicted: np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    mask = actual != 0
    if not mask.any():
        return float("nan")
    return float(np.mean(np.abs((actual[mask] - predicted[mask]) / actual[mask])) * 100)


def rmse(actual: np.ndarray, predicted: np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    return float(np.sqrt(np.mean((actual - predicted) ** 2)))


def month_start(value) -> date:
    ts = pd.Timestamp(value)
    return date(ts.year, ts.month, 1)


def add_months(d: date, n: int) -> date:
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    return date(year, month, 1)


def date_key(d: date) -> int:
    return int(d.strftime("%Y%m%d"))


def load_monthly_mrr(engine) -> pd.Series:
    sql = """
        SELECT
            DATE_TRUNC('month', invoice_date)::date AS revenue_month,
            SUM(net_revenue) AS mrr
        FROM fact_revenue
        WHERE movement_type <> 'churn'
        GROUP BY 1
        ORDER BY 1
    """
    frame = pd.read_sql(sql, engine)
    if frame.empty:
        raise RuntimeError("fact_revenue has no rows; run the ETL before forecasting")
    series = pd.Series(
        frame["mrr"].astype(float).values,
        index=pd.to_datetime(frame["revenue_month"]),
        name="mrr",
    )
    series = series.asfreq("MS")
    if series.isna().any():
        raise RuntimeError("Monthly MRR series has gaps; cannot fit seasonal models")
    logging.info(
        "Loaded %s months of MRR from %s to %s",
        len(series),
        series.index.min().date(),
        series.index.max().date(),
    )
    return series


def fit_holt_winters(train: pd.Series):
    seasonal = "add" if len(train) >= SEASONAL_PERIODS * 2 else None
    model = ExponentialSmoothing(
        train,
        trend="add",
        seasonal=seasonal,
        seasonal_periods=SEASONAL_PERIODS if seasonal else None,
        initialization_method="estimated",
    )
    return model.fit(optimized=True, use_brute=True)


def holt_winters_forecast(fitted, steps: int) -> pd.DataFrame:
    point = fitted.forecast(steps)
    # Simulation intervals keep the additive seasonality intact.
    sims = fitted.simulate(steps, repetitions=1000, error="add", rng=np.random.default_rng(42))
    lo_80 = sims.quantile(0.10, axis=1)
    hi_80 = sims.quantile(0.90, axis=1)
    lo_95 = sims.quantile(0.025, axis=1)
    hi_95 = sims.quantile(0.975, axis=1)
    return pd.DataFrame(
        {
            "point_forecast": point.values,
            "lo_80": lo_80.values,
            "hi_80": hi_80.values,
            "lo_95": lo_95.values,
            "hi_95": hi_95.values,
        },
        index=point.index,
    )


def fit_sarima(train: pd.Series):
    # Airline-style seasonal ARIMA works on a short monthly MRR history.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = SARIMAX(
            train,
            order=(1, 1, 1),
            seasonal_order=(0, 1, 1, SEASONAL_PERIODS),
            enforce_stationarity=False,
            enforce_invertibility=False,
        )
        return model.fit(disp=False)


def sarima_forecast(fitted, steps: int) -> pd.DataFrame:
    pred = fitted.get_forecast(steps=steps)
    point = pred.predicted_mean
    ci80 = pred.conf_int(alpha=0.20)
    ci95 = pred.conf_int(alpha=0.05)
    return pd.DataFrame(
        {
            "point_forecast": point.values,
            "lo_80": ci80.iloc[:, 0].values,
            "hi_80": ci80.iloc[:, 1].values,
            "lo_95": ci95.iloc[:, 0].values,
            "hi_95": ci95.iloc[:, 1].values,
        },
        index=point.index,
    )


def evaluate_models(series: pd.Series) -> tuple[dict, pd.Series, pd.Series]:
    if len(series) <= HOLDOUT_MONTHS + SEASONAL_PERIODS:
        raise RuntimeError("Need more than 18 months of MRR to train and hold out 6 months")
    train = series.iloc[:-HOLDOUT_MONTHS]
    test = series.iloc[-HOLDOUT_MONTHS:]
    logging.info(
        "Train/test split: train %s..%s (%s months), test %s..%s (%s months)",
        train.index.min().date(),
        train.index.max().date(),
        len(train),
        test.index.min().date(),
        test.index.max().date(),
        len(test),
    )

    results = {}

    hw_fit = fit_holt_winters(train)
    hw_pred = hw_fit.forecast(HOLDOUT_MONTHS)
    results["holt_winters"] = {
        "mape": mape(test.values, hw_pred.values),
        "rmse": rmse(test.values, hw_pred.values),
        "holdout_actual": [round(float(v), 2) for v in test.values],
        "holdout_predicted": [round(float(v), 2) for v in hw_pred.values],
    }
    logging.info(
        "Holt-Winters holdout MAPE=%.4f RMSE=%.2f",
        results["holt_winters"]["mape"],
        results["holt_winters"]["rmse"],
    )

    sarima_fit = fit_sarima(train)
    sarima_pred = sarima_fit.get_forecast(steps=HOLDOUT_MONTHS).predicted_mean
    results["sarima"] = {
        "mape": mape(test.values, sarima_pred.values),
        "rmse": rmse(test.values, sarima_pred.values),
        "holdout_actual": [round(float(v), 2) for v in test.values],
        "holdout_predicted": [round(float(v), 2) for v in sarima_pred.values],
    }
    logging.info(
        "SARIMA holdout MAPE=%.4f RMSE=%.2f",
        results["sarima"]["mape"],
        results["sarima"]["rmse"],
    )
    return results, train, test


def future_index(series: pd.Series, horizon: int) -> pd.DatetimeIndex:
    start = add_months(month_start(series.index.max()), 1)
    months = [add_months(start, i) for i in range(horizon)]
    return pd.DatetimeIndex(pd.to_datetime(months), freq="MS")


def champion_name(metrics: dict) -> str:
    return min(metrics, key=lambda name: (metrics[name]["mape"], metrics[name]["rmse"]))


def ensure_forecast_table(engine) -> None:
    sql = FORECAST_SQL.read_text()
    raw = engine.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute(sql)
        raw.commit()
        cursor.close()
    finally:
        raw.close()
    logging.info("Ensured fact_revenue_forecast exists")


def write_forecasts(engine, rows: list[dict]) -> int:
    frame = pd.DataFrame(rows)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE fact_revenue_forecast RESTART IDENTITY"))
    frame.to_sql(
        "fact_revenue_forecast",
        engine,
        if_exists="append",
        index=False,
        method="multi",
    )
    with engine.connect() as conn:
        count = int(conn.execute(text("SELECT COUNT(*) FROM fact_revenue_forecast")).scalar())
    return count


def run() -> dict:
    setup_logging()
    engine = create_engine(db_url())
    ensure_forecast_table(engine)
    series = load_monthly_mrr(engine)
    metrics, train, test = evaluate_models(series)
    champion = champion_name(metrics)
    logging.info("Champion model: %s", champion)

    trained_through = month_start(series.index.max())
    generated_at = datetime.now(timezone.utc)
    horizon_index = future_index(series, FORECAST_HORIZON)
    rows: list[dict] = []

    hw_full = fit_holt_winters(series)
    hw_fcst = holt_winters_forecast(hw_full, FORECAST_HORIZON)
    hw_fcst.index = horizon_index

    sarima_full = fit_sarima(series)
    sarima_fcst = sarima_forecast(sarima_full, FORECAST_HORIZON)
    sarima_fcst.index = horizon_index

    for model_name, forecast in [("holt_winters", hw_fcst), ("sarima", sarima_fcst)]:
        for ts, rec in forecast.iterrows():
            month = month_start(ts)
            rows.append(
                {
                    "forecast_month": month,
                    "forecast_date_key": date_key(month),
                    "model_name": model_name,
                    "metric_name": METRIC_NAME,
                    "point_forecast": round(float(rec["point_forecast"]), 2),
                    "lo_80": round(float(rec["lo_80"]), 2),
                    "hi_80": round(float(rec["hi_80"]), 2),
                    "lo_95": round(float(rec["lo_95"]), 2),
                    "hi_95": round(float(rec["hi_95"]), 2),
                    "is_champion": model_name == champion,
                    "trained_through": trained_through,
                    "generated_at": generated_at,
                }
            )

    count = write_forecasts(engine, rows)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    summary = {
        "metric_name": METRIC_NAME,
        "history_start": str(series.index.min().date()),
        "history_end": str(series.index.max().date()),
        "holdout_months": HOLDOUT_MONTHS,
        "forecast_horizon": FORECAST_HORIZON,
        "champion_model": champion,
        "metrics": {
            name: {"mape": round(vals["mape"], 4), "rmse": round(vals["rmse"], 2)}
            for name, vals in metrics.items()
        },
        "forecast_rows": count,
        "generated_at": generated_at.isoformat(timespec="seconds"),
    }
    (PROCESSED_DIR / "forecast_metrics.json").write_text(json.dumps(summary, indent=2) + "\n")
    logging.info("Wrote %s forecast rows; metrics %s", count, summary["metrics"])
    return summary


def main() -> None:
    summary = run()
    print("Forecast complete")
    print(f"  champion: {summary['champion_model']}")
    for name, vals in summary["metrics"].items():
        print(f"  {name}: MAPE={vals['mape']:.4f}%  RMSE={vals['rmse']:.2f}")
    print(f"  fact_revenue_forecast rows: {summary['forecast_rows']}")
    print(f"  metrics file: {PROCESSED_DIR / 'forecast_metrics.json'}")


if __name__ == "__main__":
    main()
