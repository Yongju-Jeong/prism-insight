"""Read-only loss classification. Run from the repository root with python -m tools.jev_review_losses."""
import argparse
import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv

from prism_core.jev import MIN_CONFIDENCE, classify, enabled, question

CAUSES = {
    "chasing": "Entered too far above a reasonable entry range",
    "false_breakout": "Failed breakout with evidence of reversal",
    "fundamentals": "Misjudged company earnings or business strength",
    "news": "Overestimated the effect of a news event",
    "market": "Adverse broad market or sector conditions",
    "early_exit": "Evidence of a premature exit and subsequent recovery",
    "unknown": "Insufficient evidence or no single supported cause",
}


def losses(path: Path, limit: int):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute("""
            SELECT id, sell_reason, one_line_summary, judgment_evaluation
            FROM trading_journal
            WHERE trade_type = 'sell' AND profit_rate < 0
            ORDER BY id DESC LIMIT ?
        """, (limit,)).fetchall()


async def review(row):
    evidence = {field: row[field] for field in ("sell_reason", "one_line_summary", "judgment_evaluation")}
    answers = await classify(
        "JOURNAL", evidence,
        {"cause": question("Select the best supported hypothesis for a realized loss. Never infer missing facts.", CAUSES)},
    )
    label, confidence = answers.get("cause", ("unavailable", None))
    if confidence is not None and confidence < MIN_CONFIDENCE:
        label = "unknown"
    return {"journal_id": row["id"], "hypothesis": label, "confidence": confidence}


async def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.limit <= 500:
        parser.error("--limit must be between 1 and 500")
    if not enabled("JOURNAL"):
        parser.error("Set TYPESAFE_API_KEY and JEV_JOURNAL_ENABLED=true first")
    rows = losses(args.db, args.limit)
    for row in rows:
        result = await review(row)
        print(json.dumps(result), flush=True)
        if result["hypothesis"] == "unavailable":
            raise SystemExit("Jev unavailable. Stopped before sending further rows.")


if __name__ == "__main__":
    asyncio.run(main())
