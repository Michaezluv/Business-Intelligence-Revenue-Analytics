-- Business Intelligence and Revenue Analytics
-- PostgreSQL star schema for subscription revenue, customer dimensions,
-- plan catalog, calendar, and operating expenses.
--
-- Idempotent: drops dependent objects and recreates the warehouse.

DROP TABLE IF EXISTS fact_revenue_forecast CASCADE;
DROP TABLE IF EXISTS fact_revenue CASCADE;
DROP TABLE IF EXISTS fact_expenses CASCADE;
DROP TABLE IF EXISTS dim_customers CASCADE;
DROP TABLE IF EXISTS dim_plans CASCADE;
DROP TABLE IF EXISTS dim_date CASCADE;

-- ---------------------------------------------------------------------------
-- dim_date
-- Integer date keys use YYYYMMDD so facts can join without casting.
-- ---------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_key            INTEGER PRIMARY KEY,
    full_date           DATE NOT NULL UNIQUE,
    year                SMALLINT NOT NULL,
    quarter             SMALLINT NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month               SMALLINT NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name          VARCHAR(12) NOT NULL,
    year_month          CHAR(7) NOT NULL,
    day                 SMALLINT NOT NULL CHECK (day BETWEEN 1 AND 31),
    day_of_week         SMALLINT NOT NULL CHECK (day_of_week BETWEEN 1 AND 7), -- ISO: 1 = Monday
    day_name            VARCHAR(12) NOT NULL,
    week_of_year        SMALLINT NOT NULL,
    is_weekend          BOOLEAN NOT NULL,
    is_month_start      BOOLEAN NOT NULL,
    is_month_end        BOOLEAN NOT NULL,
    is_quarter_end      BOOLEAN NOT NULL,
    fiscal_year         SMALLINT NOT NULL,
    fiscal_quarter      SMALLINT NOT NULL CHECK (fiscal_quarter BETWEEN 1 AND 4)
);

CREATE INDEX idx_dim_date_year_month ON dim_date (year, month);
CREATE INDEX idx_dim_date_year_month_label ON dim_date (year_month);

COMMENT ON TABLE dim_date IS 'Conformed calendar covering the analytics window plus a one-year buffer.';
COMMENT ON COLUMN dim_date.date_key IS 'Surrogate calendar key in YYYYMMDD form.';

-- ---------------------------------------------------------------------------
-- dim_plans
-- ---------------------------------------------------------------------------
CREATE TABLE dim_plans (
    plan_key                SERIAL PRIMARY KEY,
    plan_id                 VARCHAR(20) NOT NULL UNIQUE,
    plan_name               VARCHAR(32) NOT NULL UNIQUE,
    tier_rank               SMALLINT NOT NULL CHECK (tier_rank BETWEEN 1 AND 3),
    monthly_price_per_seat  NUMERIC(12, 2) NOT NULL CHECK (monthly_price_per_seat >= 0),
    cogs_per_seat           NUMERIC(12, 2) NOT NULL CHECK (cogs_per_seat >= 0),
    billing_currency        CHAR(3) NOT NULL DEFAULT 'USD'
);

CREATE INDEX idx_dim_plans_tier_rank ON dim_plans (tier_rank);

COMMENT ON TABLE dim_plans IS 'Subscription tiers: Starter, Growth, Enterprise.';

-- ---------------------------------------------------------------------------
-- dim_customers
-- ---------------------------------------------------------------------------
CREATE TABLE dim_customers (
    customer_key            SERIAL PRIMARY KEY,
    customer_id             VARCHAR(20) NOT NULL UNIQUE,
    company_name            VARCHAR(200) NOT NULL,
    company_size            VARCHAR(32) NOT NULL,
    industry                VARCHAR(64) NOT NULL,
    acquisition_channel     VARCHAR(64) NOT NULL,
    signup_date             DATE NOT NULL,
    signup_date_key         INTEGER NOT NULL REFERENCES dim_date (date_key),
    country                 VARCHAR(64) NOT NULL,
    region                  VARCHAR(32) NOT NULL,
    is_active               BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX idx_dim_customers_region ON dim_customers (region);
CREATE INDEX idx_dim_customers_industry ON dim_customers (industry);
CREATE INDEX idx_dim_customers_channel ON dim_customers (acquisition_channel);
CREATE INDEX idx_dim_customers_size ON dim_customers (company_size);
CREATE INDEX idx_dim_customers_signup_key ON dim_customers (signup_date_key);

COMMENT ON TABLE dim_customers IS 'Current customer attributes after source-system standardization.';
COMMENT ON COLUMN dim_customers.acquisition_channel IS 'Standardized GTM channel used later for CAC.';

-- ---------------------------------------------------------------------------
-- fact_revenue
-- Grain: one cleaned invoice / revenue movement event.
-- ---------------------------------------------------------------------------
CREATE TABLE fact_revenue (
    revenue_key         BIGSERIAL PRIMARY KEY,
    invoice_id          VARCHAR(32) NOT NULL UNIQUE,
    subscription_id     VARCHAR(32) NOT NULL,
    customer_key        INTEGER NOT NULL REFERENCES dim_customers (customer_key),
    plan_key            INTEGER NOT NULL REFERENCES dim_plans (plan_key),
    invoice_date_key    INTEGER NOT NULL REFERENCES dim_date (date_key),
    period_start_key    INTEGER NOT NULL REFERENCES dim_date (date_key),
    period_end_key      INTEGER REFERENCES dim_date (date_key),
    invoice_date        DATE NOT NULL,
    period_start        DATE NOT NULL,
    period_end          DATE,
    movement_type       VARCHAR(20) NOT NULL
                        CHECK (movement_type IN ('new', 'expansion', 'contraction', 'churn', 'renewal')),
    seats               INTEGER NOT NULL CHECK (seats >= 0),
    list_amount         NUMERIC(14, 2) NOT NULL,
    discount_pct        NUMERIC(8, 4) NOT NULL DEFAULT 0,
    discount_amount     NUMERIC(14, 2) NOT NULL DEFAULT 0,
    gross_revenue       NUMERIC(14, 2) NOT NULL,
    net_revenue         NUMERIC(14, 2) NOT NULL,
    cogs                NUMERIC(14, 2) NOT NULL,
    gross_profit        NUMERIC(14, 2) NOT NULL,
    billing_status      VARCHAR(20) NOT NULL,
    contract_term       VARCHAR(16) NOT NULL,
    CONSTRAINT chk_fact_revenue_period CHECK (period_end IS NULL OR period_end >= period_start)
);

CREATE INDEX idx_fact_revenue_customer ON fact_revenue (customer_key);
CREATE INDEX idx_fact_revenue_plan ON fact_revenue (plan_key);
CREATE INDEX idx_fact_revenue_invoice_date_key ON fact_revenue (invoice_date_key);
CREATE INDEX idx_fact_revenue_period_start_key ON fact_revenue (period_start_key);
CREATE INDEX idx_fact_revenue_movement ON fact_revenue (movement_type);
CREATE INDEX idx_fact_revenue_subscription ON fact_revenue (subscription_id);
CREATE INDEX idx_fact_revenue_invoice_date ON fact_revenue (invoice_date);
CREATE INDEX idx_fact_revenue_customer_date ON fact_revenue (customer_key, invoice_date_key);

COMMENT ON TABLE fact_revenue IS 'Invoice-grain subscription revenue with movement type, net revenue, and gross profit.';
COMMENT ON COLUMN fact_revenue.gross_revenue IS 'List price × seats before discount.';
COMMENT ON COLUMN fact_revenue.net_revenue IS 'Recognized billed revenue after discount and cleaning.';
COMMENT ON COLUMN fact_revenue.gross_profit IS 'net_revenue − cogs.';
COMMENT ON COLUMN fact_revenue.movement_type IS 'new | expansion | contraction | churn | renewal.';

-- ---------------------------------------------------------------------------
-- fact_expenses
-- Grain: monthly department / category operating expense.
-- Sales & Marketing rows are CAC-eligible.
-- ---------------------------------------------------------------------------
CREATE TABLE fact_expenses (
    expense_key         BIGSERIAL PRIMARY KEY,
    expense_id          VARCHAR(32) NOT NULL UNIQUE,
    expense_date_key    INTEGER NOT NULL REFERENCES dim_date (date_key),
    expense_month       DATE NOT NULL,
    department          VARCHAR(64) NOT NULL
                        CHECK (department IN ('Sales & Marketing', 'R&D', 'G&A')),
    category            VARCHAR(64) NOT NULL,
    amount              NUMERIC(14, 2) NOT NULL,
    is_cac_eligible     BOOLEAN NOT NULL
);

CREATE INDEX idx_fact_expenses_date_key ON fact_expenses (expense_date_key);
CREATE INDEX idx_fact_expenses_department ON fact_expenses (department);
CREATE INDEX idx_fact_expenses_month ON fact_expenses (expense_month);
CREATE INDEX idx_fact_expenses_cac ON fact_expenses (is_cac_eligible);

COMMENT ON TABLE fact_expenses IS 'Monthly operating expenses for CAC, R&D, and G&A analysis.';
COMMENT ON COLUMN fact_expenses.is_cac_eligible IS 'True for Sales & Marketing spend used in CAC.';

-- ---------------------------------------------------------------------------
-- fact_revenue_forecast
-- Grain: one model × forecast month. Written by src/forecasting.py.
-- ---------------------------------------------------------------------------
CREATE TABLE fact_revenue_forecast (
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

CREATE INDEX idx_fact_revenue_forecast_month ON fact_revenue_forecast (forecast_month);
CREATE INDEX idx_fact_revenue_forecast_date_key ON fact_revenue_forecast (forecast_date_key);
CREATE INDEX idx_fact_revenue_forecast_champion ON fact_revenue_forecast (is_champion);

COMMENT ON TABLE fact_revenue_forecast IS 'Six-month MRR forecasts with 80% and 95% confidence intervals.';
COMMENT ON COLUMN fact_revenue_forecast.metric_name IS 'Forecast target; Phase 4 writes mrr.';
COMMENT ON COLUMN fact_revenue_forecast.is_champion IS 'True for the model with the lowest holdout MAPE.';
