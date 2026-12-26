# Semantic layer + natural-language agent

Ask questions about the pipeline's data in plain English.

```
Postgres marts (dbt)  →  Cube (semantic layer)  →  agent/agent.py (DeepInfra LLM)
```

The LLM never writes SQL. It picks measures and dimensions from three Cube views
(`price_bars`, `indicator_signals`, `signal_alerts`) and Cube generates the SQL.

## One-time setup (on the VM, no Docker)

1. Read-only DB role: run `create_readonly_role.sql` as a Postgres admin (see the usage line at the top of the file; the password is passed on the command line, not stored in the file).
2. Cube:
   ```bash
   cd semantic_layer
   cp .env.example .env        # fill in DB credentials + CUBEJS_API_SECRET
   npm install                 # needs internet: downloads Cube's native binary
   npm start                   # API on http://localhost:4000
   ```
   Requires Node.js 18+ (20 or 22 recommended).
3. Agent:
   ```bash
   cd agent
   python -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env        # DeepInfra key, model, same CUBEJS_API_SECRET
   python agent.py "Which stock had the most overbought bars this week?"
   python agent.py             # interactive chat
   ```

Every query the agent runs is appended to `agent/query_log.jsonl`.

## Notes
- Cube listens on localhost by default. Do not expose port 4000 publicly.
- Model is set to match the dbt marts as written (`fetched_at` is exposed as `bar_time`,
  `daily_return` as `bar_return`). If `\d public.fact_alerts` in your database shows different
  columns, adjust `model/cubes/fact_alerts.yml`.
- Set `CUBEJS_DEV_MODE=true` to use the Cube Playground at http://localhost:4000 for testing queries.
