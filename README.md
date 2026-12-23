# Business Intelligence and Revenue Analytics Platform

Portfolio-ready executive analytics for a B2B SaaS and FinTech subscription company. The warehouse covers three calendar years (2023-01-01 through 2025-12-31) and supports KPI reporting, retention analysis, a six-month MRR forecast, and a three-page Power BI model.

## Architecture

```mermaid
flowchart LR
    gen[src/data_generator.py] --> raw[data/raw dirty CSVs]
    raw --> etl[src/etl_pipeline.py]
    etl --> pg[(PostgreSQL star schema)]
    pg --> sql[sql/analytics_queries.sql]
    pg --> fcst[src/forecasting.py]
    fcst --> factfc[fact_revenue_forecast]
    pg --> pbi[Power BI Import model]
    factfc --> pbi
    sql --> exec[EXECUTIVE_SUMMARY.md]
```

```
Raw CSVs (seeded, dirty)
        |
        v
   ETL clean + conform -----> dim_date, dim_customers, dim_plans
        |                     fact_revenue, fact_expenses
        v
   Analytics views / KPIs
        |
        +--> Holt-Winters + SARIMA --> fact_revenue_forecast
        |
        +--> Power BI (measures.dax + 3-page guide)
```

## Repository layout

```
src/data_generator.py      Seeded generator for dirty operational CSVs
src/etl_pipeline.py        Clean, conform, and load PostgreSQL
src/forecasting.py         Holt-Winters and SARIMA MRR forecast
sql/schema.sql             Star schema, including fact_revenue_forecast
sql/forecast_schema.sql    Idempotent forecast-table migration
sql/analytics_queries.sql  KPI views and reporting queries
powerbi/measures.dax       DAX measures for the Import model
powerbi/powerbi_guide.md   Connection, relationships, wireframes
data/raw/                  Dirty source extracts
data/processed/            ETL quality log and forecast metrics
EXECUTIVE_SUMMARY.md       One-page CEO/CFO brief from warehouse queries
```

## Setup

Python 3.10+ and PostgreSQL 14+ are required.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a local database (ETL and forecasting use these defaults when env vars are unset):

```bash
createuser -P bi_analyst          # password: bi_analyst
createdb -O bi_analyst bi_revenue
```

| Variable | Default |
|---|---|
| `POSTGRES_HOST` | `localhost` |
| `POSTGRES_PORT` | `5432` |
| `POSTGRES_DB` | `bi_revenue` |
| `POSTGRES_USER` | `bi_analyst` |
| `POSTGRES_PASSWORD` | `bi_analyst` |

## Run

```bash
python src/data_generator.py
psql -h localhost -U bi_analyst -d bi_revenue -f sql/schema.sql
python src/etl_pipeline.py
psql -h localhost -U bi_analyst -d bi_revenue -f sql/analytics_queries.sql
python src/forecasting.py
```

The generator is seeded (`SEED=42`). ETL is idempotent. Forecasting applies `sql/forecast_schema.sql` if the warehouse was created before the forecast table existed.

Confirm the warehouse:

```bash
psql -h localhost -U bi_analyst -d bi_revenue -c "
SELECT 'dim_date' AS tbl, COUNT(*) FROM dim_date
UNION ALL SELECT 'dim_plans', COUNT(*) FROM dim_plans
UNION ALL SELECT 'dim_customers', COUNT(*) FROM dim_customers
UNION ALL SELECT 'fact_revenue', COUNT(*) FROM fact_revenue
UNION ALL SELECT 'fact_expenses', COUNT(*) FROM fact_expenses
UNION ALL SELECT 'fact_revenue_forecast', COUNT(*) FROM fact_revenue_forecast;
"
```

## Data-cleaning summary

The generator writes **62,999** raw records across four dirty CSVs and injects operational defects on purpose. The ETL logged and cleaned **9,647** anomalies, including:

- nulls in industry, region, channel, country, amounts, dates, plans, and seats
- duplicate customers, invoices, plans, and expenses
- overlapping subscription windows
- inconsistent region, channel, industry, company-size, department, status, and movement names
- negative billed amounts, COGS, and expenses
- outlier billing spikes
- orphan invoice customers and unknown plans (plans imputed from subscription or customer history when possible)

Verified warehouse counts after the load:

| Object | Rows |
|---|---|
| Raw source records | 62,999 |
| Anomalies cleaned | 9,647 |
| `dim_date` | 1,826 |
| `dim_plans` | 3 |
| `dim_customers` | 4,200 |
| `fact_revenue` | 57,651 |
| `fact_expenses` | 504 |

`fact_revenue` holds 57,651 cleaned invoice and movement events. Quality findings are written to `data/processed/data_quality_log.csv`.

## Analytics, forecast, and dashboard

`sql/analytics_queries.sql` creates views for Total Revenue, MRR, ARR, Gross Profit, Gross Margin %, Net Profit, MoM/YoY growth, customer churn, NRR, LTV, CAC payback, company size, industry, region, and plan tier.

`src/forecasting.py` trains Holt-Winters and SARIMA on monthly MRR, scores a six-month holdout with MAPE and RMSE, and writes both models plus the champion flag into `fact_revenue_forecast`.

Power BI import instructions, relationships, and the three-page wireframe are in `powerbi/powerbi_guide.md`. Measures are in `powerbi/measures.dax`.

### Dashboard screenshot placeholder

A published `.pbix` is not bundled. After Import and layout from the guide, replace this block with the Executive Overview screenshot:

```
[ Dashboard screenshot placeholder — Page 1 Executive Overview ]
KPI cards | MRR trend with SARIMA forecast overlay | regional performance
```

## Executive brief

See [EXECUTIVE_SUMMARY.md](EXECUTIVE_SUMMARY.md) for CEO/CFO findings queried from the loaded warehouse.
