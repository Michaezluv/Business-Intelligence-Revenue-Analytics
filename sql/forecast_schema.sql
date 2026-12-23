-- Idempotent migration for fact_revenue_forecast.
-- Safe to run after the Phase 2 warehouse is already loaded.
-- src/forecasting.py applies this automatically.

CREATE TABLE IF NOT EXISTS fact_revenue_forecast (
    forecast_key        BIGSERIAL PRIMARY KEY,
    forecast_month      DATE NOT NULL,
    forecast_date_key   INTEGER NOT NULL REFERENCES dim_date (date_key),
    model_name          VARCHAR(32) NOT NULL,
    metric_name         VARCHAR(32) NOT NULL DEFAULT 'mrr',
    point_forecast      NUMERIC(14, 2) NOT NULL,
    lo_80               NUMERIC(14, 2),
    hi_80               NUMERIC(14, 2),
    lo_95               NUMERIC(14, 2),
    hi_95               NUMERIC(14, 2),
    is_champion         BOOLEAN NOT NULL DEFAULT FALSE,
    trained_through     DATE NOT NULL,
    generated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_forecast_model_month UNIQUE (model_name, metric_name, forecast_month)
);

CREATE INDEX IF NOT EXISTS idx_fact_revenue_forecast_month ON fact_revenue_forecast (forecast_month);
CREATE INDEX IF NOT EXISTS idx_fact_revenue_forecast_date_key ON fact_revenue_forecast (forecast_date_key);
CREATE INDEX IF NOT EXISTS idx_fact_revenue_forecast_champion ON fact_revenue_forecast (is_champion);

COMMENT ON TABLE fact_revenue_forecast IS 'Six-month MRR forecasts with 80% and 95% confidence intervals.';
