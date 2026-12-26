-- Run once as a Postgres admin. Gives Cube (and therefore the agent) read-only access.
-- Usage (password stays in your shell, never in this file):
--   psql -d market_db -v pw="'your_real_password'" -v dbt_user=your_dbt_role -f create_readonly_role.sql
-- dbt_user is the role dbt connects as (see dbt_project/profiles.yml).

CREATE ROLE cube_ro LOGIN PASSWORD :pw;
GRANT CONNECT ON DATABASE market_db TO cube_ro;
GRANT USAGE ON SCHEMA public, raw TO cube_ro;

GRANT SELECT ON public.fact_prices, public.fact_indicators, public.fact_alerts,
                raw.dim_tickers TO cube_ro;

-- dbt rebuilds mart tables on every run (create new + rename + drop old),
-- which wipes table-level grants. Default privileges keep access across rebuilds.
ALTER DEFAULT PRIVILEGES FOR ROLE :dbt_user IN SCHEMA public GRANT SELECT ON TABLES TO cube_ro;

-- Guardrail: runaway queries get killed.
ALTER ROLE cube_ro SET statement_timeout = '15s';
