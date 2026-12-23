# Executive summary

**Audience:** CEO / CFO  
**Period:** warehouse history 2023-01-01 through 2025-12-31; latest closed month December 2025  
**Source:** queries against the loaded PostgreSQL star schema. Figures below are warehouse results, not estimates.

## Headline results

Lifetime recognized revenue is **$258,435,803.34**, with gross profit of **$211,736,051.04** and a gross margin of **81.93%**. After **$129,825,558.39** of operating expense, lifetime net profit is **$81,910,492.65**.

```sql
SELECT SUM(net_revenue) AS total_revenue,
       SUM(gross_profit) AS gross_profit,
       SUM(gross_profit) / SUM(net_revenue) AS gross_margin,
       SUM(gross_profit) - (SELECT SUM(amount) FROM fact_expenses) AS net_profit
FROM fact_revenue;
```

December 2025 MRR is **$14,916,202.49** (ARR **$178,994,429.88**). MRR grew **1.95%** month over month and **58.28%** year over year. December logo churn is **1.59%**. Monthly NRR is **99.04%**; trailing-twelve-month NRR is **93.70%**.

```sql
SELECT revenue_month, mrr, arr, mom_mrr_growth, yoy_mrr_growth,
       customer_churn_rate, nrr_monthly, nrr_ttm
FROM v_executive_monthly_kpis
ORDER BY revenue_month DESC
LIMIT 1;
```

FY2025 revenue is **$148,079,296.09**, up **79.20%** from FY2024 revenue of **$82,631,241.27**. FY2025 net profit is **$46,220,401.21**.

```sql
SELECT SUM(net_revenue) FROM fact_revenue
WHERE invoice_date >= '2025-01-01' AND invoice_date < '2026-01-01';
-- FY2024 uses the same filter for 2024.
-- FY2025 net profit = FY2025 gross profit − FY2025 operating expense.
```

## Revenue drivers

Enterprise accounts are the growth engine: **487** customers produced **$155,743,373.33**, or **60.26%** of lifetime revenue, at an **82.19%** gross margin and average historical LTV of **$262,859.54**. North America contributes **$136,655,790.00** (**52.88%** of revenue). The Enterprise plan tier itself generated **$159,613,702.51** at an **83.20%** margin.

December 2025 still added **$388,140.56** of new MRR and **$167,963.71** of expansion, which more than offset **$105,752.94** of contraction and **$139,513.31** of churned MRR.

```sql
SELECT company_size, total_revenue, gross_margin_pct, avg_ltv
FROM v_segment_company_size;
SELECT region, total_revenue FROM v_region_performance;
SELECT waterfall_bucket, mrr_delta FROM v_mrr_waterfall
WHERE revenue_month = '2025-12-01';
```

## Margin leaks

Gross margin is stable near 82%, but three leaks are visible in the warehouse:

1. **Discounting.** Lifetime discounts are **$38,135,092.38**, a **12.87%** discount rate on gross revenue. Enterprise accounts absorbed **$27,853,475.67** of those discounts. Enterprise customers on the Enterprise plan discount at **15.21%**.
2. **Starter-tier margin.** Starter gross margin is **76.44%**, versus **80.40%** on Growth and **83.20%** on Enterprise.
3. **Go-to-market cost.** Sales & Marketing spend is **$69,368,185.55**, **26.84%** of lifetime revenue. December 2025 CAC is **$37,802.66** with a **13.00-month** payback, well above the lifetime average payback of **4.96 months**.

```sql
SELECT SUM(discount_amount), SUM(discount_amount) / SUM(gross_revenue)
FROM fact_revenue WHERE movement_type <> 'churn';
SELECT plan_name, gross_margin_pct FROM v_plan_tier_margin;
SELECT signup_month, cac, cac_payback_months
FROM v_cac_payback ORDER BY signup_month DESC LIMIT 1;
```

## Churn risks

Lifetime logo churn is **1,057 / 4,200 = 25.17%**. The risk is concentrated in SMB: **31.77%** of SMB logos have churned, versus **17.78%** of Mid-Market and **11.50%** of Enterprise. Average monthly logo churn across the history is **2.18%**; in 2025 it improved to **1.86%**, but TTM NRR of **93.70%** in December 2025 shows the installed base is still leaking revenue even as new logos keep the top line growing. Average 2025 TTM NRR is **94.14%**.

```sql
SELECT company_size,
       COUNT(*) FILTER (WHERE NOT is_active)::numeric / COUNT(*) AS lifetime_logo_churn
FROM dim_customers GROUP BY company_size;
SELECT AVG(nrr_ttm) FROM v_executive_monthly_kpis
WHERE revenue_month >= '2025-01-01';
```

## Recommendations

1. **Defend NRR before buying more growth.** TTM NRR below 95% means expansion is not fully replacing contraction and churn. Put a retention desk on SMB logos in the first 90 days, where lifetime SMB churn is 31.77%.
2. **Tighten Enterprise discounting.** A 15.21% Enterprise-plan discount rate is the largest dollar leak. Require CFO approval above a 10% discount and trade multi-year terms for price, not the reverse.
3. **Reset late-2025 CAC.** December CAC is **$37,802.66** with a **13.00-month** payback, versus a historical average payback of **4.96 months**. Hold incremental Sales & Marketing spend until payback compresses, because S&M is already **26.84%** of lifetime revenue.
4. **Use the SARIMA forecast as the FY2026 plan baseline.** Holdout MAPE is **1.66%** (RMSE **$264,284**), better than Holt-Winters MAPE **2.85%**. Champion January 2026 MRR is **$15,386,885.17**, with a 95% interval of **$15,045,629.10** to **$15,728,141.24**. Plan hiring and S&M against the low end of that band until NRR recovers.

```sql
SELECT forecast_month, point_forecast, lo_95, hi_95
FROM fact_revenue_forecast
WHERE is_champion AND model_name = 'sarima'
ORDER BY forecast_month;
```
