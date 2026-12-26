## Natural-language analytics on top of the Stock Market Intelligence Pipeline (Cube semantic layer)

I added a semantic layer and an AI agent on top of my stock-market data warehouse, so I can ask questions in plain English and get reliable answers.

**Semantic layer**: Cube sits over the dbt mart tables in PostgreSQL. It defines metrics once, such as "overbought bar = RSI above 70", and exposes three curated views: prices, technical indicators and alerts. It renames confusing columns (for example, fetched_at becomes bar_time) and documents the quirks of the data.

**Agent**: a Python CLI agent uses an open-source LLM (via DeepInfra) with tool calling. The model never writes SQL. It only picks measures and dimensions from the semantic layer, and Cube generates the SQL.

**Guardrails**: a read-only Postgres role with a query timeout, row limits on every query, and a log of every query the agent runs.

**Example**: "Which stock had the most overbought bars this week?" returns a correct, consistent answer without the user knowing the schema.

**Stack**: Cube, PostgreSQL, dbt, Python, DeepInfra (OpenAI-compatible API), Node.js
