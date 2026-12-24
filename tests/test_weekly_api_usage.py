from datetime import datetime

from prism_core.api_usage import record_usage
from tools.weekly_api_usage import KST, build_message


def test_weekly_report_keeps_kst_boundaries_and_missing_cost(monkeypatch, tmp_path):
    monkeypatch.setenv("PRISM_API_USAGE_DB", str(tmp_path / "usage.sqlite3"))
    cutoff = datetime(2026, 12, 27, 7, tzinfo=KST)
    monday = datetime(2026, 12, 21, tzinfo=KST)
    usage = {"input_tokens": 1_000_000, "output_tokens": 500}
    record_usage("Jev", "jev-1.16.0", "NEWS", usage, observed_at=monday)
    record_usage("Jev", "jev-1.16.0", "NEWS", usage, observed_at=cutoff)
    record_usage("OpenAI OAuth", "gpt-6.2-sol", "summary", {}, observed_at=monday)
    record_usage("OpenAI OAuth", "gpt-6.2-sol", "summary",
                 {**usage, "cached_tokens": 800_000}, observed_at=monday)
    record_usage("OpenAI OAuth", "unpriced-model", "summary", {}, observed_at=monday)
    actual_cutoff, message = build_message(cutoff)
    assert actual_cutoff == cutoff
    assert "2026-12-21 00:00 ~ 2026-12-27 07:00" in message
    assert "입력 1,000,000 · 출력 500 | 추정 USD 0.021000" in message
    assert "입력 미측정 · 출력 미측정 | 추정 미산정" in message
    assert "입력 1,000,000 · 출력 500 | 추정 USD 0.485000 | 캐시 적중 입력 800,000" in message
