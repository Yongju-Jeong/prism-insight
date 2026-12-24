"""Collect token usage without storing requests, responses or credentials."""
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# Standard OpenAI API prices per million short-context tokens, USD.
OPENAI_RATES = {
    "gpt-6.2-sol": (2.0, 0.10, 2.50, 10.0),
    "gpt-5.4-mini": (0.75, 0.075, None, 4.50),
}


def usage_path():
    default = Path(__file__).resolve().parents[1] / "runtime/api-usage/usage.sqlite3"
    return Path(os.getenv("PRISM_API_USAGE_DB") or default)


def record_usage(provider, model, feature, usage, *, requests=1, observed_at=None):
    now = (observed_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tokens = [usage.get(key) for key in ("input_tokens", "output_tokens")]
    tokens_in, tokens_out = (n if type(n) is int and n >= 0 else None for n in tokens)
    cached_tokens = usage.get("cached_tokens")
    if type(cached_tokens) is not int or cached_tokens < 0 or (
        tokens_in is not None and cached_tokens > tokens_in
    ):
        cached_tokens = None
    cost = None
    if provider == "Jev" and tokens_in is not None:
        discount = model == "jev-1.16.0" and now < datetime(2027, 1, 1, tzinfo=timezone.utc)
        cost = tokens_in * (0.021 if discount else 0.042) / 1_000_000
    if (provider in {"OpenAI", "OpenAI OAuth"} and model in OPENAI_RATES
            and tokens_in is not None and tokens_out is not None):
        cached = cached_tokens or 0
        written = usage.get("cache_write_tokens") or 0
        regular_rate, cached_rate, write_rate, output_rate = OPENAI_RATES[model]
        if (type(cached) is not int or type(written) is not int or cached < 0 or written < 0
                or cached + written > tokens_in):
            cached = written = 0
        if write_rate is None:
            written = 0
        cost = ((tokens_in - cached - written) * regular_rate + cached * cached_rate
                + written * (write_rate or 0) + tokens_out * output_rate) / 1_000_000
    path = usage_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=3)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS api_usage (
                observed_at TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                feature TEXT NOT NULL, requests INTEGER NOT NULL,
                input_tokens INTEGER, output_tokens INTEGER, estimated_usd REAL, cached_tokens INTEGER
            )""")
            if "cached_tokens" not in {column[1] for column in db.execute("PRAGMA table_info(api_usage)")}:
                db.execute("ALTER TABLE api_usage ADD COLUMN cached_tokens INTEGER")
            db.execute("CREATE INDEX IF NOT EXISTS api_usage_time ON api_usage(observed_at)")
            db.execute("INSERT INTO api_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (now.isoformat(), provider, model, feature, requests, tokens_in,
                        tokens_out, cost, cached_tokens))
    except (OSError, sqlite3.Error) as exc:
        logger.warning("API usage was not saved (%s): %s", provider, type(exc).__name__)
