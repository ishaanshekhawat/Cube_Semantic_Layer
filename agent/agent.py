#!/usr/bin/env python3
"""
Natural-language analytics agent for the Stock Market Intelligence Pipeline.

The LLM (DeepInfra, OpenAI-compatible API) never writes SQL. It only picks
measures and dimensions from the Cube semantic layer, and Cube generates the SQL.

Usage:
    python agent.py                      # interactive chat
    python agent.py "Which stock had the most overbought bars this week?"
"""
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import jwt
import requests
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).parent / ".env")

CUBE_URL = os.getenv("CUBE_API_URL", "http://localhost:4000/cubejs-api/v1").rstrip("/")
CUBE_SECRET = os.environ["CUBEJS_API_SECRET"]
MODEL = os.getenv("DEEPINFRA_MODEL", "deepseek-ai/DeepSeek-V3.2")

MAX_STEPS = 6          # max tool-call rounds per question
DEFAULT_LIMIT = 50     # rows if the model sets no limit
MAX_LIMIT = 200        # hard cap on rows per query
ROWS_TO_LLM = 50       # rows passed back to the model
CUBE_TIMEOUT_S = 60
LOG_PATH = Path(__file__).parent / "query_log.jsonl"

client = OpenAI(
    base_url="https://api.deepinfra.com/v1/openai",
    api_key=os.environ["DEEPINFRA_API_KEY"],
)


# ── Cube helpers ─────────────────────────────────────────────────────────────
def _headers() -> dict:
    token = jwt.encode(
        {"iat": int(time.time()), "exp": int(time.time()) + 3600},
        CUBE_SECRET,
        algorithm="HS256",
    )
    return {"Authorization": token, "Content-Type": "application/json"}


def fetch_model_description() -> str:
    """Compact text description of every public view, built from Cube's /meta."""
    r = requests.get(f"{CUBE_URL}/meta", headers=_headers(), timeout=CUBE_TIMEOUT_S)
    r.raise_for_status()
    lines = []
    for cube in r.json().get("cubes", []):
        lines.append(f"\nVIEW {cube['name']}: {cube.get('description', '')}")
        for m in cube.get("measures", []):
            lines.append(f"  measure   {m['name']} - {m.get('description') or m.get('title', '')}")
        for d in cube.get("dimensions", []):
            lines.append(
                f"  dimension {d['name']} ({d.get('type', '')}) - {d.get('description') or d.get('title', '')}"
            )
    return "\n".join(lines)


def run_cube_query(args: dict) -> dict:
    """Execute a Cube query built from the tool arguments. Errors go back to the model."""
    query = {k: v for k, v in args.items() if v not in (None, [], {})}
    if not query.get("measures") and not query.get("dimensions"):
        return {"error": "Provide at least one measure or dimension."}
    limit = query.get("limit") or DEFAULT_LIMIT
    query["limit"] = min(int(limit), MAX_LIMIT)

    deadline = time.time() + CUBE_TIMEOUT_S
    result = None
    while time.time() < deadline:
        try:
            r = requests.post(
                f"{CUBE_URL}/load",
                headers=_headers(),
                json={"query": query},
                timeout=CUBE_TIMEOUT_S,
            )
            body = r.json()
        except (requests.RequestException, ValueError) as exc:
            result = {"error": f"Cube request failed: {exc}"}
            break
        if body.get("error") == "Continue wait":
            time.sleep(1)
            continue
        if r.status_code != 200 or "error" in body:
            result = {"error": body.get("error", f"HTTP {r.status_code}")}
            break
        rows = body.get("data", [])
        result = {
            "row_count": len(rows),
            "rows": rows[:ROWS_TO_LLM],
            "truncated": len(rows) > ROWS_TO_LLM,
        }
        break
    if result is None:
        result = {"error": "Cube query timed out."}

    with LOG_PATH.open("a") as f:
        f.write(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "query": query,
                    "ok": "error" not in result,
                    "row_count": result.get("row_count"),
                    "error": result.get("error"),
                }
            )
            + "\n"
        )
    return {"query": query, **result}


# ── LLM setup ────────────────────────────────────────────────────────────────
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_query",
            "description": (
                "Query the stock-market semantic layer. Use ONLY member names listed in the "
                "data model, always in the form view_name.member_name. Returns rows as JSON."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "measures": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Aggregations, e.g. ['indicator_signals.avg_rsi']",
                    },
                    "dimensions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Group-by or attribute columns, e.g. ['indicator_signals.symbol']",
                    },
                    "timeDimensions": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "Time filter and optional bucketing, e.g. [{\"dimension\": "
                            "\"price_bars.bar_time\", \"dateRange\": \"last 7 days\", "
                            "\"granularity\": \"day\"}]. dateRange can be a string like "
                            "'yesterday', 'last 30 days', 'this week' or ['2026-12-01','2026-12-15']. "
                            "granularity is optional: hour, day, week, month."
                        ),
                    },
                    "filters": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "e.g. [{\"member\": \"price_bars.symbol\", \"operator\": \"equals\", "
                            "\"values\": [\"NVDA\"]}]. Operators: equals, notEquals, contains, "
                            "gt, gte, lt, lte, set, notSet."
                        ),
                    },
                    "order": {
                        "type": "object",
                        "description": "e.g. {\"indicator_signals.avg_rsi\": \"desc\"}",
                    },
                    "limit": {"type": "integer", "description": f"Max rows (cap {MAX_LIMIT})."},
                },
            },
        },
    }
]


def build_system_prompt(model_description: str) -> str:
    today = datetime.now(timezone.utc).strftime("%A %Y-%m-%d")
    return f"""You answer questions about US stock market data by querying a semantic layer with the run_query tool.
You never write SQL. Use only the views, measures and dimensions listed below.

Today (UTC) is {today}.

Facts about the data:
- 7 stocks: AAPL, MSFT, GOOGL, AMZN, META, NVDA, JPM (sectors: Technology, Finance).
- One bar per stock per hour, US market hours, Monday to Friday only. Timestamps are UTC.
- RSI above 70 is overbought, below 30 is oversold. Volume z-score above 3 is a volume spike.
- Returns are fractions per HOURLY bar (0.01 = 1%), not daily returns.
- The alert log has no deduplication, so consecutive bars each count as separate alerts.

How to work:
- Pick the single most relevant view for the question. Do not mix members from different views in one query.
- For "latest" or "current" values, query the relevant dimensions ordered by bar_time descending with limit 1 per stock (or use latest_bar_time to check data freshness).
- If a query returns no rows, say so plainly and, if useful, check latest_bar_time to see whether data is stale. Never invent numbers.
- If a query returns an error, fix the member names or filters and try again.
- Final answer: short and direct. State the time window you used. Format percentages sensibly.

DATA MODEL:
{model_description}
"""


def ask(messages: list) -> str:
    for _ in range(MAX_STEPS):
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            temperature=0.1,
        )
        msg = resp.choices[0].message
        if not msg.tool_calls:
            answer = msg.content or ""
            messages.append({"role": "assistant", "content": answer})
            return answer

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ],
            }
        )
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
                out = run_cube_query(args) if tc.function.name == "run_query" else {"error": "Unknown tool"}
            except json.JSONDecodeError:
                out = {"error": "Tool arguments were not valid JSON."}
            print(f"  \033[2m[query] {json.dumps(out.get('query', {}))}\033[0m")
            if "error" in out:
                print(f"  \033[31m[error] {out['error']}\033[0m")
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(out, default=str)})
    return "I couldn't complete that within the allowed number of steps. Try rephrasing the question."


def main() -> None:
    try:
        system_prompt = build_system_prompt(fetch_model_description())
    except requests.RequestException as exc:
        sys.exit(f"Could not reach Cube at {CUBE_URL}: {exc}\nIs the semantic layer running?")

    messages = [{"role": "system", "content": system_prompt}]

    if len(sys.argv) > 1:
        messages.append({"role": "user", "content": " ".join(sys.argv[1:])})
        print(ask(messages))
        return

    print(f"Stock market agent ({MODEL}). Type 'exit' to quit.\n")
    while True:
        try:
            q = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if q.lower() in {"exit", "quit"}:
            break
        if not q:
            continue
        messages.append({"role": "user", "content": q})
        print(f"\n{ask(messages)}\n")


if __name__ == "__main__":
    main()
