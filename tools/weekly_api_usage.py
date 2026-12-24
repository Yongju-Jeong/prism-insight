"""Send the current week's observed API usage on Sunday at 07:00 KST."""
import argparse
import asyncio
import fcntl
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from prism_core.api_usage import usage_path

KST = ZoneInfo("Asia/Seoul")


def report_period(now):
    local = now.astimezone(KST)
    cutoff = (local - timedelta(days=(local.weekday() + 1) % 7)).replace(
        hour=7, minute=0, second=0, microsecond=0,
    )
    if cutoff > local:
        cutoff -= timedelta(days=7)
    return cutoff - timedelta(days=6, hours=7), cutoff


def build_message(now):
    start, cutoff = report_period(now)
    lines = [
        "📊 주간 외부 API 사용량",
        f"{start:%Y-%m-%d %H:%M} ~ {cutoff:%Y-%m-%d %H:%M} KST (종료 시각 제외)",
        "",
    ]
    rows = []
    path = usage_path()
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            columns = {column[1] for column in db.execute("PRAGMA table_info(api_usage)")}
            cached = "SUM(cached_tokens)" if "cached_tokens" in columns else "NULL"
            rows = db.execute(f"""
                SELECT provider, model, SUM(requests), SUM(input_tokens), SUM(output_tokens),
                       SUM(estimated_usd),
                       SUM(CASE WHEN input_tokens IS NULL OR output_tokens IS NULL
                                THEN requests ELSE 0 END),
                       SUM(CASE WHEN estimated_usd IS NULL THEN requests ELSE 0 END),
                       {cached}
                FROM api_usage WHERE observed_at >= ? AND observed_at < ?
                GROUP BY provider, model ORDER BY provider, model
            """, tuple(t.astimezone(timezone.utc).isoformat() for t in (start, cutoff))).fetchall()

    def count(value):
        return "미측정" if value is None else f"{value:,}"

    for provider, model, calls, tokens_in, tokens_out, cost, missing, unpriced, cached in rows:
        price = "미산정" if cost is None else f"USD {cost:.6f}"
        line = (f"• {provider} / {model} | {calls:,}회 | 입력 {count(tokens_in)}"
                f" · 출력 {count(tokens_out)} | 추정 {price}")
        if provider.startswith("OpenAI"):
            line += f" | 캐시 적중 입력 {count(cached)}"
        if missing or unpriced:
            line += f" (토큰 미측정 {missing:,}회, 비용 미산정 {unpriced:,}회)"
        lines.append(line)
    if rows:
        priced = [row[5] for row in rows if row[5] is not None]
        lines.append(f"확인된 비용 합계 USD {sum(priced):.6f}" if priced else "확인된 비용 합계 미산정")
    else:
        lines.append("이 기간에 수집된 기록이 없습니다.")
    lines.extend(("", "OpenAI 비용은 구독 호출을 포함한 표준 API 기본 구간 단가 환산액입니다. "
                  "캐시 정보가 없으면 일반 입력 단가를 적용합니다. "
                  "실제 청구액, 기타 API 및 누락 사용량은 반영하지 않습니다."))
    return cutoff, "\n".join(lines)


async def send(message):
    from telegram import Bot

    chat_id = (os.getenv("API_USAGE_TELEGRAM_CHAT_ID") or os.getenv("OPS_ALERT_CHAT_ID")
               or os.getenv("TELEGRAM_CHANNEL_ID"))
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not chat_id or not token:
        raise SystemExit("Configure the Telegram bot token and usage-report chat ID.")
    async with Bot(token=token) as bot:
        await bot.send_message(chat_id=chat_id, text=message)


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Print without sending")
    args = parser.parse_args()
    now = datetime.now(KST)
    if args.dry_run:
        print(build_message(now)[1])
        return

    directory = usage_path().parent
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "weekly.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cutoff, message = build_message(now)
        sent = directory / f"sent-{cutoff:%Y%m%d}"
        if not sent.exists():
            try:
                asyncio.run(send(message))
            except Exception as exc:
                raise SystemExit(f"Telegram delivery failed: {type(exc).__name__}") from None
            sent.touch()


if __name__ == "__main__":
    main()
