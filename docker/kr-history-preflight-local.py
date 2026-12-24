"""Local cron job for verifying and warming the Korean demo history cache."""

import argparse
from datetime import datetime, time
import fcntl
import json
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
from check_market_day import is_market_day
from cores.kis_market_snapshot import (
    KisSnapshotError,
    _master_volume_match_kind,
    _valid_history_row,
    fetch_kis_master_data,
    fetch_kis_previous_history,
    previous_session,
)
from prism_core.time_windows import KST
from trading.kis_auth import getEnv

CACHE = Path("runtime/kis_previous_history_v1")
RIGHTS_FLAGS = {("01", "00", "01"), ("01", "00", "02")}
logger = logging.getLogger(__name__)


def matches(path, date, master, *, fresh=False):
    try:
        packet = json.loads(path.read_text(encoding="utf-8"))
        row = packet["row"]
        if (packet["schema"] != 1 or packet["source"] != "kis" or packet["date"] != date
                or packet["ticker"] != path.stem or packet["adjusted"] is not False
                or not _valid_history_row(row)):
            return False
        return (_master_volume_match_kind(master.previous_volumes.get(path.stem), row["Volume"]) is not None
                or (fresh and master.action_flags.get(path.stem) in RIGHTS_FLAGS))
    except (OSError, TypeError, ValueError, KeyError):
        return False


def refresh(day, master, missing, cutoff):
    target = CACHE / day
    target.mkdir(parents=True, exist_ok=True)
    recovery = CACHE / ".preflight"
    quarantine = recovery / day / "previous"
    quarantine.mkdir(parents=True, exist_ok=True)
    for code in missing:
        filename = f"{code}.json"
        path = target / filename
        if path.exists():
            path.replace(quarantine / filename)

    while missing:
        remaining = (cutoff - datetime.now(KST)).total_seconds()
        if remaining <= 0:
            break
        try:
            fetch_kis_previous_history(missing, day, cache_dir=recovery,
                                       max_duration_sec=min(remaining, 3600))
        except KisSnapshotError as exc:
            logger.warning("Preflight interrupted: %s", exc)
            if "deadline" not in str(exc):
                publish(day, master, missing, recovery, target)
                raise
        retry = publish(day, master, missing, recovery, target)
        if len(retry) == len(missing):
            break
        missing = retry
    if missing:
        raise RuntimeError(f"KIS preflight incomplete: {len(missing)} unverified rows remain")


def publish(day, master, missing, recovery, target):
    remaining = []
    for code in missing:
        filename = f"{code}.json"
        staged = recovery / day / filename
        if matches(staged, day, master, fresh=True):
            staged.replace(target / filename)
        else:
            staged.unlink(missing_ok=True)
            remaining.append(code)
    logger.info("Published %d verified rows; %d remaining", len(missing) - len(remaining), len(remaining))
    return remaining


def main(check_only):
    now = datetime.now(KST)
    cutoff = datetime.combine(now.date(), time(9, 20), tzinfo=KST)
    if (str(getEnv().get("default_mode", "")).strip().lower() != "demo"
            or not is_market_day(now.date())):
        logger.info("Skipped: no Korean demo trading session")
        return
    if not check_only and now >= cutoff:
        raise RuntimeError("KIS preflight must start before 09:20 KST")
    session = now.strftime("%Y%m%d")
    day = previous_session(session)
    master = fetch_kis_master_data()
    if master.observed_date != session:
        raise RuntimeError("KIS master date mismatch")
    caps = master.cap_df["시가총액"]
    eligible = [code for code in master.names
                if master.listed_dates.get(code) != session and caps.get(code, 0) > 0]
    if not eligible:
        raise RuntimeError("KIS master has no eligible stocks")
    missing = [code for code in eligible
               if not matches(CACHE / day / f"{code}.json", day, master)]
    logger.info("Previous session %s: eligible=%d matched=%d refresh=%d check_only=%s",
                day, len(eligible), len(eligible) - len(missing), len(missing), check_only)
    if missing and not check_only:
        refresh(day, master, missing, cutoff)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True)
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Compare cache without modifying it")
    args = parser.parse_args()
    if args.check:
        main(True)
    else:
        with Path("/tmp/prism-kr-history-preflight.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main(False)
