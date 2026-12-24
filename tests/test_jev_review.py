import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from prism_core import jev
from tools import jev_review_losses as journal


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "dummy")
    for name in ("SUMMARY", "NEWS", "JOURNAL"):
        monkeypatch.setenv(f"JEV_{name}_ENABLED", "true")
    monkeypatch.setenv("JEV_MODEL", "jev-1.16.0")
    calls = []
    overrides = {}

    async def post(client, url, *, json, headers):
        assert url == "https://api.typesafe.ai/v1/systemone"
        assert headers == {"Authorization": "Bearer dummy"}
        assert json["model"] == "jev-1.16.0"
        calls.append(json)
        answers = {}
        for name, spec in json["questions"].items():
            assert spec["type"] == "choice"
            answers[name] = {"type": "choice", "choice": next(iter(spec["criteria"])), "confidence": .95}
        answers.update(overrides)
        return httpx.Response(200, json={"answers": answers}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return calls, overrides


def test_english_question_and_provider_usage_are_saved(api, monkeypatch, tmp_path):
    from contextlib import closing

    path = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("PRISM_API_USAGE_DB", str(path))

    async def post(client, url, *, json, headers):
        spec = json["questions"]["h0"]
        assert spec["instructions"].isascii()
        assert all(text.isascii() for text in spec["criteria"].values())
        assert "한국어 제목" in json["state"]["headlines"]["h0"]
        return httpx.Response(
            200, request=httpx.Request("POST", url),
            json={"answers": {}, "usage": {"input_tokens": 100, "output_tokens": 20}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    listing = "| 2026-12-24 | Source | 한국어 제목 |"
    assert asyncio.run(jev.annotate_news(listing, "005930")) == listing
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT provider, feature, input_tokens, output_tokens FROM api_usage"
        ).fetchone() == ("Jev", "NEWS", 100, 20)


def answer(label, confidence=.95):
    return {"type": "choice", "choice": label, "confidence": confidence}


def test_off_or_no_key_never_posts(api, monkeypatch):
    calls, _ = api
    monkeypatch.setenv("JEV_SUMMARY_ENABLED", "false")
    assert asyncio.run(jev.evaluate_summary("rules", "text")) is None
    monkeypatch.setenv("TYPESAFE_API_KEY", "")
    assert asyncio.run(jev.classify("NEWS", "state", {"q": {}})) == {}
    assert calls == []


@pytest.mark.parametrize("invalid", [answer("unknown"), answer("pass", .5), answer("bad"),
                                    answer("pass", True), answer("pass", 1.2), {}, None])
def test_us_fallback(api, invalid):
    api[1]["accuracy"] = invalid
    original = SimpleNamespace(generate_structured=AsyncMock(return_value="legacy"))
    proxy = jev.SummaryEvaluator(original, "rubric")
    assert asyncio.run(proxy.generate_structured(message="evidence")) == "legacy"
    original.generate_structured.assert_awaited_once_with(message="evidence")


def test_us_summary_pass_and_refine(api):
    calls, overrides = api
    proxy = jev.SummaryEvaluator(None, "US rules")
    assert asyncio.run(proxy.generate_structured(message="summary")).rating.value == 3
    overrides["accuracy"] = answer("fail")
    result = asyncio.run(proxy.generate_structured(message="summary"))
    assert result.needs_improvement and result.focus_areas == ["accuracy"]
    assert result.rating.value == 0 and len(calls) == 2


def test_kr_summary_replaces_evaluation_only(api):
    from cores.telegram_summary_workflow import run_telegram_summary_workflow
    agent = SimpleNamespace(name="summary", instruction="KIS rules", server_names=[])
    backend = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(text="summary")))
    result = asyncio.run(run_telegram_summary_workflow(
        optimizer=agent, evaluator=agent, message="report", model="test",
        reasoning_effort="low", backend=backend,
    ))
    assert result == "summary" and backend.run.await_count == 1
    assert len(api[0]) == 1 and len(api[0][0]["questions"]) == 4
    assert "report" in api[0][0]["state"]["evaluation"]


@pytest.mark.parametrize("symbol", ["000001", "MU"])
def test_all_news_preserved(api, symbol):
    listing = "header\n| 2026-12-23 | provider | headline |\n| 2026-12-22 | provider | 기사 |"
    api[1].update(h0=answer("risk"), h1=answer("event", .4))
    out = asyncio.run(jev.annotate_news(listing, symbol))
    assert out.startswith(listing) and "1=risk, 2=unclear" in out
    assert len(api[0]) == 1


def test_timeout_does_not_leak_or_remove_news(api, monkeypatch, caplog):
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(side_effect=httpx.ReadTimeout("secret")))
    listing = "| 2026-12-23 | provider | headline |"
    assert asyncio.run(jev.annotate_news(listing, "MU")) == listing
    assert "secret" not in caplog.text


def test_loss_review_read_only_and_minimal(api, tmp_path):
    db = tmp_path / "journal #test.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE trading_journal (id, trade_type, profit_rate, sell_reason, one_line_summary, judgment_evaluation, ticker)")
    con.executemany("INSERT INTO trading_journal VALUES (?, ?, ?, 'stop', 'summary', '{}', 'private')",
                    [(1, "sell", -5), (2, "sell", 1), (3, "buy", -1)])
    con.commit()
    con.close()
    before = db.read_bytes()
    rows = journal.losses(db, 10)
    assert len(rows) == 1
    api[1]["cause"] = answer("market")
    result = asyncio.run(journal.review(rows[0]))
    assert result["hypothesis"] == "market" and result["journal_id"] == 1
    assert "private" not in json.dumps(api[0]) and db.read_bytes() == before
