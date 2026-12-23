# Power BI guide

This model sits on the PostgreSQL star schema loaded by `src/etl_pipeline.py` and the forecast table written by `src/forecasting.py`. Import table and column names exactly as they exist in the warehouse.

## 1. Connect to PostgreSQL

1. In Power BI Desktop choose **Get data → PostgreSQL database**.
2. Server: `localhost:5432` (or `POSTGRES_HOST:POSTGRES_PORT`).
3. Database: `bi_revenue`.
4. Data connectivity mode: **Import** (the warehouse is small; Import keeps DAX time intelligence reliable).
5. Credentials: database user `bi_analyst` unless the environment variables were changed.

### Power Query tips

- Select these tables only:
  - `dim_date`
  - `dim_customers`
  - `dim_plans`
  - `fact_revenue`
  - `fact_expenses`
  - `fact_revenue_forecast`
- Set types explicitly:
  - `dim_date[full_date]`, `fact_revenue[invoice_date]`, `fact_expenses[expense_month]`, `fact_revenue_forecast[forecast_month]` → Date
  - money columns (`net_revenue`, `gross_profit`, `amount`, `point_forecast`, interval columns) → Decimal number
  - keys → Whole number
  - `is_champion`, `is_active`, `is_cac_eligible` → True/False
- Do not expand related tables in Power Query. Keep the star schema and model relationships in Power BI.
- Rename nothing. DAX in `powerbi/measures.dax` uses the warehouse names.
- Mark `dim_date` as the date table using `dim_date[full_date]`.
- Create a blank table named `_Measures` and paste the measures from `powerbi/measures.dax`.

## 2. Relationships

All relationships are **many-to-one**, single direction, from the fact (many) to the dimension (one). Dimension tables filter facts. Facts do not filter dimensions.

| From (many) | To (one) | Cardinality | Cross-filter |
|---|---|---|---|
| `fact_revenue[customer_key]` | `dim_customers[customer_key]` | Many to one | Single |
| `fact_revenue[plan_key]` | `dim_plans[plan_key]` | Many to one | Single |
| `fact_revenue[invoice_date_key]` | `dim_date[date_key]` | Many to one | Single |
| `fact_expenses[expense_date_key]` | `dim_date[date_key]` | Many to one | Single |
| `fact_revenue_forecast[forecast_date_key]` | `dim_date[date_key]` | Many to one | Single |

Leave these keys unused in the active model, or create **inactive** relationships if a drill needs them:

- `fact_revenue[period_start_key]` → `dim_date[date_key]`
- `fact_revenue[period_end_key]` → `dim_date[date_key]`
- `dim_customers[signup_date_key]` → `dim_date[date_key]`

Do **not** relate `fact_revenue` to `fact_expenses` or `fact_revenue_forecast` directly. Both facts meet at `dim_date`. Enable bidirectional filtering only if a visual cannot otherwise filter expenses from a customer slicer; the default single direction is the correct star-schema pattern.

`dim_date` covers 2022-01-01 through 2026-12-31, which includes the six-month 2026 forecast window.

## 3. Hierarchies and slicers

Create these hierarchies:

- **Calendar**: `dim_date[year]` → `dim_date[quarter]` → `dim_date[month_name]` → `dim_date[full_date]`
- **Geography**: `dim_customers[region]` → `dim_customers[country]`
- **Plan**: `dim_plans[tier_rank]` → `dim_plans[plan_name]`
- **Account**: `dim_customers[company_size]` → `dim_customers[industry]` → `dim_customers[company_name]`

Place these slicers on every page, synced:

- Date (`dim_date` hierarchy, default year 2025)
- Region
- Company size
- Plan name
- Industry

## 4. Three-page wireframe

The layout is ZoomCharts-inspired: dense KPI strip, one dominant trend, supporting breakdowns, and a narrative card. Visuals should support drill-down on the hierarchies above.

### Page 1 — Executive Overview

```
+----------------------------------------------------------------------------------+
| [Date] [Region] [Size] [Plan] [Industry]                         Executive Overview |
+----------+----------+----------+----------+----------+----------+----------------+
| Total    | MRR      | ARR      | Gross    | Gross    | Net      | YoY Growth %   |
| Revenue  |          |          | Profit   | Margin % | Profit   |                |
+----------+----------+----------+----------+----------+----------+----------------+
| Revenue and Gross Profit trend                         | Regional performance    |
| Actual MRR / Total Revenue with champion forecast      | Bar: Total Revenue      |
| overlay and 80/95% bands from fact_revenue_forecast    | Color: Gross Margin %   |
|                                                        | Drill: Region → Country |
+--------------------------------------------------------+-------------------------+
| Plan-tier margin                         | Executive narrative card              |
| Starter / Growth / Enterprise            | [Executive Narrative]                 |
+------------------------------------------+---------------------------------------+
```

- KPI cards: `Total Revenue`, `MRR`, `ARR`, `Gross Profit`, `Gross Margin %`, `Net Profit`, `YoY Growth %`.
- Line chart: `MRR` and `Gross Profit` by `dim_date[year_month]`. Add `Champion Forecast MRR`, `Forecast Lo 80`, `Forecast Hi 80` after December 2025.
- Regional bar: `Total Revenue` by `dim_customers[region]`.
- Narrative card uses `[Executive Narrative]`.

### Page 2 — SaaS Growth and Retention

```
+----------------------------------------------------------------------------------+
| Synced slicers                                              SaaS Growth & Retention |
+--------------------------------------+-------------------------------------------+
| MRR waterfall                        | Cohort retention matrix                   |
| new → expansion → contraction →      | Rows: signup cohort month                 |
| churn → ending MRR                   | Columns: months since signup              |
| movement_type on fact_revenue        | Values: retention % / retained revenue    |
+--------------------------------------+-------------------------------------------+
| Plan tier profitability              | Retention narrative                       |
| Total Revenue, Gross Margin %,       | NRR %, Churn Rate %, [Retention Narrative]|
| discount rate by dim_plans[plan_name]|                                           |
+--------------------------------------+-------------------------------------------+
```

- Waterfall categories: `fact_revenue[movement_type]` with `Total Revenue`. For a true MRR bridge, plot New / Expansion / Contraction and a churn proxy from prior-month MRR of churned logos.
- Cohort matrix: `dim_customers[signup_date]` (month) vs months since signup. A calculated column `Months Since Signup` on a cohort snapshot table is optional; the SQL view `v_cohort_retention` can also be imported if a pre-aggregated matrix is preferred.
- Plan profitability: `Total Revenue` and `Gross Margin %` by `dim_plans[plan_name]`.

### Page 3 — Customer and Unit Economics

```
+----------------------------------------------------------------------------------+
| Synced slicers                                           Customer & Unit Economics |
+-------------------------------+--------------------------------------------------+
| Enterprise vs SMB             | CAC vs LTV                                       |
| Clustered columns:            | Scatter: CAC (month) vs Historical LTV            |
| Total Revenue, Gross Margin %,| Payback months card                              |
| Churn Rate %, avg LTV         | Drill: acquisition_channel                       |
+-------------------------------+--------------------------------------------------+
| Top accounts table                                                               |
| company_name, company_size, industry, region, Total Revenue, Gross Profit, LTV   |
| Top N = 10                                                                       |
+----------------------------------------------------------------------------------+
| Dynamic narrative: Enterprise concentration, SMB churn, CAC payback              |
+----------------------------------------------------------------------------------+
```

- Compare `dim_customers[company_size]` for Enterprise vs SMB.
- Scatter or dual-axis: `CAC` and `Historical LTV` by month or channel.
- Top accounts: table sorted by `Total Revenue`.
- Narrative card should restate concentration and churn using the KPI cards on the page.

## 5. Forecast vs actuals

`fact_revenue_forecast` stores both `holt_winters` and `sarima`. Filter champion rows with `is_champion = TRUE`. `forecast_month` joins to `dim_date` through `forecast_date_key`. Historical months show `[MRR]`; future months show `[Champion Forecast MRR]` with 80% and 95% bands (`lo_80`/`hi_80`, `lo_95`/`hi_95`).

## 6. Refresh order

1. `python src/etl_pipeline.py`
2. `psql ... -f sql/analytics_queries.sql` (optional for SQL reporting)
3. `python src/forecasting.py`
4. Refresh the Power BI dataset
