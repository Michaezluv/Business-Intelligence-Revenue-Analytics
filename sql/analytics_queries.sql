-- Business Intelligence and Revenue Analytics
-- Phase 3: analytical views and KPI queries against the Phase 2 star schema.
--
-- Grain notes
--   fact_revenue     one cleaned invoice / movement event
--   fact_expenses    monthly department / category operating expense
--   net_revenue      billed subscription revenue after discount
--   MRR              monthly SUM(net_revenue) excluding churn events (churn rows are $0)
--   ARR              MRR * 12
--
-- Apply after the warehouse is loaded:
--   psql -h localhost -U bi_analyst -d bi_revenue -f sql/analytics_queries.sql

-- ===========================================================================
-- Helper: month spine from invoice activity
-- ===========================================================================
CREATE OR REPLACE VIEW v_revenue_months AS
SELECT DISTINCT
    DATE_TRUNC('month', invoice_date)::date AS revenue_month
FROM fact_revenue;

-- ===========================================================================
-- Monthly P&L building blocks
-- ===========================================================================
CREATE OR REPLACE VIEW v_monthly_revenue AS
SELECT
    DATE_TRUNC('month', f.invoice_date)::date AS revenue_month,
    SUM(f.net_revenue)                        AS total_revenue,
    SUM(f.gross_revenue)                      AS gross_revenue,
    SUM(f.discount_amount)                    AS discount_amount,
    SUM(f.cogs)                               AS cogs,
    SUM(f.gross_profit)                       AS gross_profit,
    SUM(f.net_revenue) FILTER (WHERE f.movement_type <> 'churn') AS mrr,
    COUNT(*) FILTER (WHERE f.movement_type = 'new')   AS new_logos,
    COUNT(*) FILTER (WHERE f.movement_type = 'churn') AS churned_logos,
    COUNT(DISTINCT f.customer_key) FILTER (WHERE f.movement_type <> 'churn') AS paying_customers
FROM fact_revenue f
GROUP BY 1;

CREATE OR REPLACE VIEW v_monthly_expenses AS
SELECT
    DATE_TRUNC('month', expense_month)::date AS expense_month,
    SUM(amount) AS total_opex,
    SUM(amount) FILTER (WHERE department = 'Sales & Marketing') AS sales_marketing,
    SUM(amount) FILTER (WHERE department = 'R&D') AS rnd,
    SUM(amount) FILTER (WHERE department = 'G&A') AS g_and_a,
    SUM(amount) FILTER (WHERE is_cac_eligible) AS cac_spend
FROM fact_expenses
GROUP BY 1;

-- ===========================================================================
-- Core monthly KPIs with MoM / YoY window functions
-- ===========================================================================
CREATE OR REPLACE VIEW v_monthly_kpis AS
WITH joined AS (
    SELECT
        r.revenue_month,
        r.total_revenue,
        r.mrr,
        r.mrr * 12 AS arr,
        r.gross_profit,
        CASE WHEN r.total_revenue = 0 THEN NULL
             ELSE r.gross_profit / r.total_revenue
        END AS gross_margin_pct,
        COALESCE(e.total_opex, 0) AS total_opex,
        COALESCE(e.sales_marketing, 0) AS sales_marketing,
        COALESCE(e.rnd, 0) AS rnd,
        COALESCE(e.g_and_a, 0) AS g_and_a,
        r.gross_profit - COALESCE(e.total_opex, 0) AS net_profit,
        r.new_logos,
        r.churned_logos,
        r.paying_customers
    FROM v_monthly_revenue r
    LEFT JOIN v_monthly_expenses e
        ON e.expense_month = r.revenue_month
)
SELECT
    revenue_month,
    total_revenue,
    mrr,
    arr,
    gross_profit,
    gross_margin_pct,
    total_opex,
    sales_marketing,
    rnd,
    g_and_a,
    net_profit,
    new_logos,
    churned_logos,
    paying_customers,
    LAG(mrr) OVER (ORDER BY revenue_month) AS prior_month_mrr,
    LAG(mrr, 12) OVER (ORDER BY revenue_month) AS prior_year_mrr,
    CASE
        WHEN LAG(mrr) OVER (ORDER BY revenue_month) IS NULL
          OR LAG(mrr) OVER (ORDER BY revenue_month) = 0 THEN NULL
        ELSE (mrr - LAG(mrr) OVER (ORDER BY revenue_month))
             / LAG(mrr) OVER (ORDER BY revenue_month)
    END AS mom_mrr_growth,
    CASE
        WHEN LAG(mrr, 12) OVER (ORDER BY revenue_month) IS NULL
          OR LAG(mrr, 12) OVER (ORDER BY revenue_month) = 0 THEN NULL
        ELSE (mrr - LAG(mrr, 12) OVER (ORDER BY revenue_month))
             / LAG(mrr, 12) OVER (ORDER BY revenue_month)
    END AS yoy_mrr_growth,
    CASE
        WHEN LAG(total_revenue) OVER (ORDER BY revenue_month) IS NULL
          OR LAG(total_revenue) OVER (ORDER BY revenue_month) = 0 THEN NULL
        ELSE (total_revenue - LAG(total_revenue) OVER (ORDER BY revenue_month))
             / LAG(total_revenue) OVER (ORDER BY revenue_month)
    END AS mom_revenue_growth,
    CASE
        WHEN LAG(total_revenue, 12) OVER (ORDER BY revenue_month) IS NULL
          OR LAG(total_revenue, 12) OVER (ORDER BY revenue_month) = 0 THEN NULL
        ELSE (total_revenue - LAG(total_revenue, 12) OVER (ORDER BY revenue_month))
             / LAG(total_revenue, 12) OVER (ORDER BY revenue_month)
    END AS yoy_revenue_growth
FROM joined;

-- ===========================================================================
-- Customer activity by month, used for churn and NRR
-- A customer is active in a month when they have a non-churn invoice.
-- ===========================================================================
CREATE OR REPLACE VIEW v_customer_month_revenue AS
SELECT
    f.customer_key,
    DATE_TRUNC('month', f.invoice_date)::date AS revenue_month,
    SUM(f.net_revenue) FILTER (WHERE f.movement_type <> 'churn') AS net_revenue,
    BOOL_OR(f.movement_type = 'churn') AS churned_in_month,
    BOOL_OR(f.movement_type = 'new') AS new_in_month,
    BOOL_OR(f.movement_type = 'expansion') AS expanded_in_month,
    BOOL_OR(f.movement_type = 'contraction') AS contracted_in_month
FROM fact_revenue f
GROUP BY 1, 2;

-- Logo churn: customers who churned this month / customers active last month.
CREATE OR REPLACE VIEW v_monthly_churn AS
WITH months AS (
    SELECT revenue_month FROM v_revenue_months
),
active AS (
    SELECT revenue_month, customer_key
    FROM v_customer_month_revenue
    WHERE COALESCE(net_revenue, 0) > 0
),
churned AS (
    SELECT revenue_month, customer_key
    FROM v_customer_month_revenue
    WHERE churned_in_month
),
base AS (
    SELECT
        m.revenue_month,
        COUNT(DISTINCT a.customer_key) AS starting_customers,
        COUNT(DISTINCT c.customer_key) AS churned_customers
    FROM months m
    LEFT JOIN active a
        ON a.revenue_month = (m.revenue_month - INTERVAL '1 month')::date
    LEFT JOIN churned c
        ON c.revenue_month = m.revenue_month
    GROUP BY 1
)
SELECT
    revenue_month,
    starting_customers,
    churned_customers,
    CASE WHEN starting_customers = 0 THEN NULL
         ELSE churned_customers::numeric / starting_customers
    END AS customer_churn_rate
FROM base;

-- Monthly NRR: revenue in month t from customers who paid in t-1,
-- divided by those customers' revenue in t-1.
-- Trailing-twelve-month NRR uses a 12-month lookback.
CREATE OR REPLACE VIEW v_monthly_nrr AS
WITH prior AS (
    SELECT
        customer_key,
        revenue_month,
        net_revenue
    FROM v_customer_month_revenue
    WHERE COALESCE(net_revenue, 0) > 0
),
-- Include customers who paid last month but have $0 / churn this month.
mom_full AS (
    SELECT
        (prev.revenue_month + INTERVAL '1 month')::date AS revenue_month,
        SUM(prev.net_revenue) AS starting_mrr,
        SUM(COALESCE(curr.net_revenue, 0)) AS ending_mrr_from_cohort
    FROM prior prev
    LEFT JOIN v_customer_month_revenue curr
        ON curr.customer_key = prev.customer_key
       AND curr.revenue_month = (prev.revenue_month + INTERVAL '1 month')::date
    GROUP BY 1
),
ttm AS (
    SELECT
        (prev.revenue_month + INTERVAL '12 month')::date AS revenue_month,
        SUM(prev.net_revenue) AS starting_mrr,
        SUM(COALESCE(curr.net_revenue, 0)) AS ending_mrr_from_cohort
    FROM prior prev
    LEFT JOIN v_customer_month_revenue curr
        ON curr.customer_key = prev.customer_key
       AND curr.revenue_month = (prev.revenue_month + INTERVAL '12 month')::date
    GROUP BY 1
)
SELECT
    m.revenue_month,
    m.starting_mrr AS mom_starting_mrr,
    m.ending_mrr_from_cohort AS mom_ending_mrr,
    CASE WHEN m.starting_mrr = 0 THEN NULL
         ELSE m.ending_mrr_from_cohort / m.starting_mrr
    END AS nrr_monthly,
    t.starting_mrr AS ttm_starting_mrr,
    t.ending_mrr_from_cohort AS ttm_ending_mrr,
    CASE WHEN t.starting_mrr = 0 THEN NULL
         ELSE t.ending_mrr_from_cohort / t.starting_mrr
    END AS nrr_ttm
FROM mom_full m
LEFT JOIN ttm t
    ON t.revenue_month = m.revenue_month;

-- Combined KPI board used by reporting queries.
CREATE OR REPLACE VIEW v_executive_monthly_kpis AS
SELECT
    k.*,
    c.starting_customers,
    c.churned_customers,
    c.customer_churn_rate,
    n.nrr_monthly,
    n.nrr_ttm
FROM v_monthly_kpis k
LEFT JOIN v_monthly_churn c
    ON c.revenue_month = k.revenue_month
LEFT JOIN v_monthly_nrr n
    ON n.revenue_month = k.revenue_month;

-- ===========================================================================
-- MRR waterfall: new, expansion, contraction, churn, renewal
-- Expansion / contraction dollars are the month-over-month change in a
-- customer's MRR, classified by movement_type on that month's invoice.
-- ===========================================================================
CREATE OR REPLACE VIEW v_mrr_waterfall AS
WITH customer_mrr AS (
    SELECT
        customer_key,
        revenue_month,
        COALESCE(net_revenue, 0) AS mrr,
        LAG(COALESCE(net_revenue, 0)) OVER (
            PARTITION BY customer_key ORDER BY revenue_month
        ) AS prior_mrr,
        churned_in_month,
        new_in_month
    FROM v_customer_month_revenue
),
classified AS (
    SELECT
        revenue_month,
        CASE
            WHEN new_in_month THEN 'new'
            WHEN churned_in_month THEN 'churn'
            WHEN mrr > COALESCE(prior_mrr, 0) THEN 'expansion'
            WHEN mrr < COALESCE(prior_mrr, 0) THEN 'contraction'
            ELSE 'renewal'
        END AS waterfall_bucket,
        CASE
            WHEN new_in_month THEN mrr
            WHEN churned_in_month THEN -COALESCE(prior_mrr, 0)
            ELSE mrr - COALESCE(prior_mrr, 0)
        END AS mrr_delta
    FROM customer_mrr
)
SELECT
    revenue_month,
    waterfall_bucket,
    SUM(mrr_delta) AS mrr_delta,
    COUNT(*) AS customer_events
FROM classified
GROUP BY 1, 2;

-- ===========================================================================
-- Cohort retention: signup month vs months since signup
-- ===========================================================================
CREATE OR REPLACE VIEW v_cohort_retention AS
WITH cohorts AS (
    SELECT
        customer_key,
        DATE_TRUNC('month', signup_date)::date AS cohort_month
    FROM dim_customers
),
activity AS (
    SELECT
        c.cohort_month,
        c.customer_key,
        a.revenue_month,
        (
            (EXTRACT(YEAR FROM a.revenue_month) - EXTRACT(YEAR FROM c.cohort_month)) * 12
            + (EXTRACT(MONTH FROM a.revenue_month) - EXTRACT(MONTH FROM c.cohort_month))
        )::int AS months_since_signup,
        COALESCE(a.net_revenue, 0) AS net_revenue
    FROM cohorts c
    JOIN v_customer_month_revenue a
        ON a.customer_key = c.customer_key
    WHERE COALESCE(a.net_revenue, 0) > 0
),
cohort_size AS (
    SELECT cohort_month, COUNT(*) AS cohort_customers
    FROM cohorts
    GROUP BY 1
)
SELECT
    a.cohort_month,
    a.months_since_signup,
    s.cohort_customers,
    COUNT(DISTINCT a.customer_key) AS retained_customers,
    SUM(a.net_revenue) AS retained_revenue,
    COUNT(DISTINCT a.customer_key)::numeric / s.cohort_customers AS retention_rate
FROM activity a
JOIN cohort_size s
    ON s.cohort_month = a.cohort_month
GROUP BY 1, 2, 3;

-- ===========================================================================
-- Customer LTV and CAC payback
-- Historical LTV = lifetime gross profit to date.
-- CAC in a signup month = Sales & Marketing spend / new logos that month.
-- Payback months = CAC / (monthly gross profit per active customer).
-- ===========================================================================
CREATE OR REPLACE VIEW v_customer_ltv AS
SELECT
    c.customer_key,
    c.customer_id,
    c.company_name,
    c.company_size,
    c.industry,
    c.region,
    c.acquisition_channel,
    c.signup_date,
    c.is_active,
    COALESCE(SUM(f.net_revenue), 0) AS lifetime_revenue,
    COALESCE(SUM(f.gross_profit), 0) AS lifetime_gross_profit,
    COALESCE(SUM(f.gross_profit), 0) AS ltv_historical,
    COUNT(*) FILTER (WHERE f.movement_type <> 'churn') AS billed_months,
    CASE
        WHEN COUNT(*) FILTER (WHERE f.movement_type <> 'churn') = 0 THEN NULL
        ELSE SUM(f.gross_profit) / COUNT(*) FILTER (WHERE f.movement_type <> 'churn')
    END AS avg_monthly_gross_profit
FROM dim_customers c
LEFT JOIN fact_revenue f
    ON f.customer_key = c.customer_key
GROUP BY
    c.customer_key, c.customer_id, c.company_name, c.company_size,
    c.industry, c.region, c.acquisition_channel, c.signup_date, c.is_active;

CREATE OR REPLACE VIEW v_cac_payback AS
WITH new_logos AS (
    SELECT
        DATE_TRUNC('month', signup_date)::date AS signup_month,
        COUNT(*) AS new_customers
    FROM dim_customers
    GROUP BY 1
),
cac AS (
    SELECT
        e.expense_month AS signup_month,
        e.cac_spend,
        n.new_customers,
        CASE WHEN n.new_customers = 0 THEN NULL
             ELSE e.cac_spend / n.new_customers
        END AS cac
    FROM v_monthly_expenses e
    LEFT JOIN new_logos n
        ON n.signup_month = e.expense_month
),
unit AS (
    SELECT
        DATE_TRUNC('month', c.signup_date)::date AS signup_month,
        AVG(l.avg_monthly_gross_profit) AS avg_monthly_gp_per_customer
    FROM dim_customers c
    JOIN v_customer_ltv l
        ON l.customer_key = c.customer_key
    GROUP BY 1
)
SELECT
    cac.signup_month,
    cac.cac_spend,
    cac.new_customers,
    cac.cac,
    unit.avg_monthly_gp_per_customer,
    CASE
        WHEN unit.avg_monthly_gp_per_customer IS NULL
          OR unit.avg_monthly_gp_per_customer = 0 THEN NULL
        ELSE cac.cac / unit.avg_monthly_gp_per_customer
    END AS cac_payback_months
FROM cac
LEFT JOIN unit
    ON unit.signup_month = cac.signup_month;

-- ===========================================================================
-- Segmentation: company size, industry, region, plan tier
-- ===========================================================================
CREATE OR REPLACE VIEW v_segment_company_size AS
WITH revenue AS (
    SELECT
        c.company_size,
        COUNT(DISTINCT c.customer_key) AS customers,
        COUNT(DISTINCT c.customer_key) FILTER (WHERE c.is_active) AS active_customers,
        SUM(f.net_revenue) AS total_revenue,
        SUM(f.gross_profit) AS gross_profit
    FROM dim_customers c
    LEFT JOIN fact_revenue f
        ON f.customer_key = c.customer_key
    GROUP BY c.company_size
),
ltv AS (
    SELECT company_size, AVG(ltv_historical) AS avg_ltv
    FROM v_customer_ltv
    GROUP BY company_size
)
SELECT
    r.company_size,
    r.customers,
    r.active_customers,
    r.total_revenue,
    r.gross_profit,
    CASE WHEN r.total_revenue = 0 THEN NULL
         ELSE r.gross_profit / r.total_revenue
    END AS gross_margin_pct,
    l.avg_ltv,
    r.total_revenue / NULLIF(r.customers, 0) AS revenue_per_customer
FROM revenue r
JOIN ltv l ON l.company_size = r.company_size;

CREATE OR REPLACE VIEW v_segment_industry AS
WITH revenue AS (
    SELECT
        c.industry,
        COUNT(DISTINCT c.customer_key) AS customers,
        SUM(f.net_revenue) AS total_revenue,
        SUM(f.gross_profit) AS gross_profit
    FROM dim_customers c
    LEFT JOIN fact_revenue f
        ON f.customer_key = c.customer_key
    GROUP BY c.industry
),
ltv AS (
    SELECT industry, AVG(ltv_historical) AS avg_ltv
    FROM v_customer_ltv
    GROUP BY industry
)
SELECT
    r.industry,
    r.customers,
    r.total_revenue,
    r.gross_profit,
    CASE WHEN r.total_revenue = 0 THEN NULL
         ELSE r.gross_profit / r.total_revenue
    END AS gross_margin_pct,
    l.avg_ltv
FROM revenue r
JOIN ltv l ON l.industry = r.industry;

CREATE OR REPLACE VIEW v_region_performance AS
SELECT
    c.region,
    COUNT(DISTINCT c.customer_key) AS customers,
    SUM(f.net_revenue) AS total_revenue,
    SUM(f.gross_profit) AS gross_profit,
    CASE WHEN SUM(f.net_revenue) = 0 THEN NULL
         ELSE SUM(f.gross_profit) / SUM(f.net_revenue)
    END AS gross_margin_pct
FROM dim_customers c
JOIN fact_revenue f
    ON f.customer_key = c.customer_key
GROUP BY c.region;

CREATE OR REPLACE VIEW v_plan_tier_margin AS
SELECT
    p.plan_name,
    p.tier_rank,
    SUM(f.net_revenue) AS total_revenue,
    SUM(f.cogs) AS cogs,
    SUM(f.gross_profit) AS gross_profit,
    CASE WHEN SUM(f.net_revenue) = 0 THEN NULL
         ELSE SUM(f.gross_profit) / SUM(f.net_revenue)
    END AS gross_margin_pct,
    SUM(f.discount_amount) AS discount_amount,
    CASE WHEN SUM(f.gross_revenue) = 0 THEN NULL
         ELSE SUM(f.discount_amount) / SUM(f.gross_revenue)
    END AS discount_rate,
    AVG(f.seats) FILTER (WHERE f.movement_type <> 'churn') AS avg_seats
FROM fact_revenue f
JOIN dim_plans p
    ON p.plan_key = f.plan_key
GROUP BY p.plan_name, p.tier_rank;

CREATE OR REPLACE VIEW v_region_plan_revenue AS
SELECT
    c.region,
    p.plan_name,
    SUM(f.net_revenue) AS total_revenue,
    SUM(f.gross_profit) AS gross_profit,
    CASE WHEN SUM(f.net_revenue) = 0 THEN NULL
         ELSE SUM(f.gross_profit) / SUM(f.net_revenue)
    END AS gross_margin_pct
FROM fact_revenue f
JOIN dim_customers c ON c.customer_key = f.customer_key
JOIN dim_plans p ON p.plan_key = f.plan_key
GROUP BY c.region, p.plan_name;

CREATE OR REPLACE VIEW v_channel_cac_ltv AS
SELECT
    c.acquisition_channel,
    COUNT(*) AS customers,
    AVG(l.ltv_historical) AS avg_ltv,
    SUM(l.lifetime_revenue) AS total_revenue
FROM dim_customers c
JOIN v_customer_ltv l
    ON l.customer_key = c.customer_key
GROUP BY c.acquisition_channel;

-- Discount leakage by plan and company size.
CREATE OR REPLACE VIEW v_discount_leakage AS
SELECT
    c.company_size,
    p.plan_name,
    SUM(f.gross_revenue) AS gross_revenue,
    SUM(f.discount_amount) AS discount_amount,
    SUM(f.net_revenue) AS net_revenue,
    CASE WHEN SUM(f.gross_revenue) = 0 THEN NULL
         ELSE SUM(f.discount_amount) / SUM(f.gross_revenue)
    END AS discount_rate
FROM fact_revenue f
JOIN dim_customers c ON c.customer_key = f.customer_key
JOIN dim_plans p ON p.plan_key = f.plan_key
WHERE f.movement_type <> 'churn'
GROUP BY c.company_size, p.plan_name;

-- ===========================================================================
-- Reporting queries (SELECT statements). Views above must already exist.
-- ===========================================================================

-- Q1. Lifetime company KPIs
-- Total Revenue, Gross Profit, Gross Margin %, Net Profit
SELECT
    ROUND(SUM(f.net_revenue), 2) AS total_revenue,
    ROUND(SUM(f.gross_profit), 2) AS gross_profit,
    ROUND(SUM(f.gross_profit) / NULLIF(SUM(f.net_revenue), 0) * 100, 2) AS gross_margin_pct,
    ROUND(SUM(f.gross_profit) - (SELECT SUM(amount) FROM fact_expenses), 2) AS net_profit
FROM fact_revenue f;

-- Q2. Latest-month MRR, ARR, MoM / YoY growth, churn, NRR
SELECT
    revenue_month,
    ROUND(mrr, 2) AS mrr,
    ROUND(arr, 2) AS arr,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct,
    ROUND(net_profit, 2) AS net_profit,
    ROUND(mom_mrr_growth * 100, 2) AS mom_mrr_growth_pct,
    ROUND(yoy_mrr_growth * 100, 2) AS yoy_mrr_growth_pct,
    ROUND(customer_churn_rate * 100, 2) AS customer_churn_rate_pct,
    ROUND(nrr_monthly * 100, 2) AS nrr_monthly_pct,
    ROUND(nrr_ttm * 100, 2) AS nrr_ttm_pct
FROM v_executive_monthly_kpis
ORDER BY revenue_month DESC
LIMIT 1;

-- Q3. Full monthly KPI trend
SELECT
    revenue_month,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(mrr, 2) AS mrr,
    ROUND(arr, 2) AS arr,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct,
    ROUND(net_profit, 2) AS net_profit,
    ROUND(mom_mrr_growth * 100, 2) AS mom_mrr_growth_pct,
    ROUND(yoy_mrr_growth * 100, 2) AS yoy_mrr_growth_pct,
    ROUND(customer_churn_rate * 100, 2) AS customer_churn_rate_pct,
    ROUND(nrr_ttm * 100, 2) AS nrr_ttm_pct
FROM v_executive_monthly_kpis
ORDER BY revenue_month;

-- Q4. Company-size segmentation
SELECT
    company_size,
    customers,
    active_customers,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct,
    ROUND(avg_ltv, 2) AS avg_ltv,
    ROUND(revenue_per_customer, 2) AS revenue_per_customer
FROM v_segment_company_size
ORDER BY CASE company_size
    WHEN 'Enterprise' THEN 1
    WHEN 'Mid-Market' THEN 2
    ELSE 3
END;

-- Q5. Industry segmentation
SELECT
    industry,
    customers,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct,
    ROUND(avg_ltv, 2) AS avg_ltv
FROM v_segment_industry
ORDER BY total_revenue DESC;

-- Q6. Regional revenue and margin
SELECT
    region,
    customers,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct
FROM v_region_performance
ORDER BY total_revenue DESC;

-- Q7. Plan-tier revenue and margin
SELECT
    plan_name,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(gross_margin_pct * 100, 2) AS gross_margin_pct,
    ROUND(discount_rate * 100, 2) AS discount_rate_pct,
    ROUND(avg_seats, 1) AS avg_seats
FROM v_plan_tier_margin
ORDER BY tier_rank;

-- Q8. Average historical LTV and latest CAC payback
SELECT
    ROUND(AVG(ltv_historical), 2) AS avg_historical_ltv,
    ROUND(AVG(ltv_historical) FILTER (WHERE company_size = 'Enterprise'), 2) AS enterprise_avg_ltv,
    ROUND(AVG(ltv_historical) FILTER (WHERE company_size = 'SMB'), 2) AS smb_avg_ltv
FROM v_customer_ltv;

SELECT
    signup_month,
    ROUND(cac, 2) AS cac,
    ROUND(avg_monthly_gp_per_customer, 2) AS avg_monthly_gp_per_customer,
    ROUND(cac_payback_months, 2) AS cac_payback_months
FROM v_cac_payback
ORDER BY signup_month DESC
LIMIT 6;

-- Q9. Latest-month MRR waterfall
SELECT
    waterfall_bucket,
    ROUND(mrr_delta, 2) AS mrr_delta,
    customer_events
FROM v_mrr_waterfall
WHERE revenue_month = (SELECT MAX(revenue_month) FROM v_mrr_waterfall)
ORDER BY CASE waterfall_bucket
    WHEN 'new' THEN 1
    WHEN 'expansion' THEN 2
    WHEN 'contraction' THEN 3
    WHEN 'churn' THEN 4
    ELSE 5
END;

-- Q10. Discount leakage by company size and plan
SELECT
    company_size,
    plan_name,
    ROUND(discount_amount, 2) AS discount_amount,
    ROUND(discount_rate * 100, 2) AS discount_rate_pct
FROM v_discount_leakage
ORDER BY discount_rate DESC;

-- Q11. Top 10 accounts by lifetime revenue
SELECT
    customer_id,
    company_name,
    company_size,
    industry,
    region,
    ROUND(lifetime_revenue, 2) AS lifetime_revenue,
    ROUND(ltv_historical, 2) AS ltv_historical
FROM v_customer_ltv
ORDER BY lifetime_revenue DESC
LIMIT 10;

-- Q12. Logo churn by company size (lifetime)
SELECT
    c.company_size,
    COUNT(*) AS customers,
    COUNT(*) FILTER (WHERE NOT c.is_active) AS churned_customers,
    ROUND(
        COUNT(*) FILTER (WHERE NOT c.is_active)::numeric / COUNT(*) * 100,
        2
    ) AS lifetime_logo_churn_pct
FROM dim_customers c
GROUP BY c.company_size
ORDER BY lifetime_logo_churn_pct DESC;
