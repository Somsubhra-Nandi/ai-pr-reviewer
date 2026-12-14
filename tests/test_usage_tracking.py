import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src import orchestrator, usage as usage_mod
from src.config import UsageSettings
from src.llm_engine import LLMEngine, build_prompt
from src.models.review_schema import AIReviewResult, ReviewUsage
from src.usage import UsageMetrics, format_usage_footer

VALID_JSON = '{"summary": "ok", "findings": [], "security_score": 90, "is_blocking": false}'
DIFF = "diff --git a/x.py b/x.py\n@@ -1,3 +1,3 @@\n context line\n-old\n+new\n"

SETTINGS = UsageSettings(
    model_name="test-model",
    input_price_per_1m=1.0,
    output_price_per_1m=10.0,
    max_input_tokens=1000,
    max_output_tokens=100,
    max_cost_usd=0.01,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def engine():
    """LLMEngine with a fully mocked Gemini model and fixed settings."""
    e = LLMEngine()
    e.settings = SETTINGS
    e.model = MagicMock()
    return e


def gemini_response(text=VALID_JSON, prompt=200, output=50, total=250, with_meta=True):
    meta = SimpleNamespace(prompt_token_count=prompt, candidates_token_count=output,
                           total_token_count=total) if with_meta else None
    return SimpleNamespace(text=text, usage_metadata=meta)


def count_result(n):
    return SimpleNamespace(total_tokens=n)


# ---------- tracking ----------

def test_usage_parsed_correctly(engine):
    engine.model.generate_content.return_value = gemini_response(prompt=200, output=50, total=250)
    result, usage = run(engine.analyze_code(DIFF, "developer", "detailed"))

    assert result.summary == "ok"
    assert (usage.prompt_tokens, usage.output_tokens, usage.total_tokens) == (200, 50, 250)
    # 200 * $1/1M + 50 * $10/1M
    assert usage.estimated_cost_usd == pytest.approx(0.0007)
    assert usage.latency_ms is not None and usage.latency_ms >= 0
    assert usage.model_name == "test-model"
    # max_output_tokens is sent to Gemini
    cfg = engine.model.generate_content.call_args.kwargs["generation_config"]
    assert cfg["max_output_tokens"] == 100


def test_thinking_tokens_billed_as_output(engine):
    # total includes 30 hidden thinking tokens: billed output = 280 - 200 = 80
    engine.model.generate_content.return_value = gemini_response(prompt=200, output=50, total=280)
    _, usage = run(engine.analyze_code(DIFF, "developer", "detailed"))
    assert usage.estimated_cost_usd == pytest.approx((200 * 1 + 80 * 10) / 1e6)


def test_usage_metadata_missing(engine):
    engine.model.generate_content.return_value = gemini_response(with_meta=False)
    result, usage = run(engine.analyze_code(DIFF, "developer", "detailed"))

    assert result.summary == "ok"
    assert usage.prompt_tokens is None
    assert usage.output_tokens is None
    assert usage.total_tokens is None
    assert usage.estimated_cost_usd is None
    assert usage.latency_ms is not None


def test_tracking_error_does_not_break_review(engine):
    engine.model.generate_content.return_value = gemini_response()
    with patch("src.llm_engine.parse_usage", side_effect=RuntimeError("boom")):
        result, usage = run(engine.analyze_code(DIFF, "developer", "detailed"))

    assert result.summary == "ok"
    assert usage.total_tokens is None
    assert usage.latency_ms is not None


def test_record_review_error_is_swallowed():
    with patch.object(usage_mod.METRICS, "record", side_effect=RuntimeError("boom")):
        usage_mod.record_review("o/r", 1, "detailed", "developer", None, None)  # must not raise


# ---------- caps ----------

def test_under_caps_uses_detailed_mode(engine):
    engine.model.count_tokens.return_value = count_result(500)
    plan = run(engine.plan_review(DIFF, "developer"))
    assert (plan.mode, plan.cap_hit, plan.prompt_tokens) == ("detailed", None, 500)


def test_input_cap_triggers_summary_mode(engine):
    engine.model.count_tokens.side_effect = [count_result(5000), count_result(400)]
    plan = run(engine.plan_review(DIFF, "developer"))

    assert plan.mode == "summary"
    assert plan.cap_hit == "input"
    # The second count was done on the real summary prompt
    summary_prompt = engine.model.count_tokens.call_args_list[1].args[0]
    assert "SHORT HIGH-LEVEL review" in summary_prompt


def test_still_too_big_triggers_skip(engine):
    engine.model.count_tokens.side_effect = [count_result(5000), count_result(3000)]
    plan = run(engine.plan_review(DIFF, "developer"))
    assert plan.mode == "skipped"
    assert plan.cap_hit == "input"


def test_cost_cap_triggers(engine):
    # Input cap is 1000 tokens, so these counts never hit it; only the $0.01 cost cap matters.
    # Worst case = input * $10/1M + max_output(100) * $100/1M
    engine.settings = UsageSettings(**{**SETTINGS.__dict__, "input_price_per_1m": 10.0,
                                       "output_price_per_1m": 100.0})
    # detailed: $0.009 + $0.01 = $0.019 > cap; summary: $0.003 + $0.01 = $0.013 > cap -> skip
    engine.model.count_tokens.side_effect = [count_result(900), count_result(300)]
    plan = run(engine.plan_review(DIFF, "developer"))
    assert (plan.mode, plan.cap_hit) == ("skipped", "cost")


def test_cost_cap_downgrades_to_summary(engine):
    engine.settings = UsageSettings(**{**SETTINGS.__dict__, "input_price_per_1m": 10.0,
                                       "output_price_per_1m": 100.0, "max_output_tokens": 50})
    # detailed: $0.009 + $0.005 = $0.014 > cap; summary: $0.0001 + $0.005 = $0.0051 < cap
    engine.model.count_tokens.side_effect = [count_result(900), count_result(10)]
    plan = run(engine.plan_review(DIFF, "developer"))
    assert (plan.mode, plan.cap_hit) == ("summary", "cost")


def test_count_tokens_failure_fails_open(engine):
    engine.model.count_tokens.side_effect = RuntimeError("network down")
    plan = run(engine.plan_review(DIFF, "developer"))
    assert plan.mode == "detailed"
    assert plan.prompt_tokens is None


def test_summary_prompt_is_really_different():
    detailed = build_prompt(DIFF, "developer", "detailed")
    summary = build_prompt(DIFF, "developer", "summary")
    assert "SHORT HIGH-LEVEL review" in summary
    assert "SHORT HIGH-LEVEL review" not in detailed
    # unchanged context lines are dropped in summary mode
    assert "\n context line" in detailed
    assert "\n context line" not in summary
    assert "+new" in summary and "-old" in summary


# ---------- orchestrator ----------

PAYLOAD = {"pull_request": {"number": 7}, "repository": {"full_name": "o/r"}}


def _run_orchestrator(plan_mode, cap_hit=None):
    mcp = MagicMock()
    mcp.get_pr_diff = AsyncMock(return_value=DIFF)
    mcp.post_comment = AsyncMock(return_value="url")
    mcp.post_text_comment = AsyncMock(return_value="url")
    llm = MagicMock()
    llm.plan_review = AsyncMock(return_value=SimpleNamespace(mode=plan_mode, prompt_tokens=10, cap_hit=cap_hit))
    usage = ReviewUsage(model_name="m", prompt_tokens=10, output_tokens=5, total_tokens=15,
                        latency_ms=12.0, estimated_cost_usd=0.001)
    llm.analyze_code = AsyncMock(return_value=(AIReviewResult(summary="s", security_score=90), usage))
    with patch.object(orchestrator, "MCPClient", return_value=mcp), \
         patch.object(orchestrator, "LLMEngine", return_value=llm):
        run(orchestrator.process_pr_event(PAYLOAD))
    return mcp, llm


def test_orchestrator_skip_posts_too_large_and_skips_llm():
    mcp, llm = _run_orchestrator("skipped", cap_hit="input")
    llm.analyze_code.assert_not_called()
    mcp.post_comment.assert_not_called()
    body = mcp.post_text_comment.call_args.args[1]
    assert "too large for automated review" in body


def test_orchestrator_passes_usage_to_comment():
    mcp, llm = _run_orchestrator("summary", cap_hit="input")
    assert llm.analyze_code.call_args.kwargs["mode"] == "summary"
    assert mcp.post_comment.call_args.kwargs["usage"].total_tokens == 15


def test_structured_log_has_no_diff(caplog):
    with caplog.at_level(logging.INFO, logger="usage"):
        _run_orchestrator("detailed")
    lines = [r.getMessage() for r in caplog.records if r.name == "usage"]
    data = json.loads(lines[-1])
    assert data["event"] == "review_usage"
    assert data["repo"] == "o/r" and data["pr_number"] == 7
    assert data["total_tokens"] == 15 and data["cap_hit"] is None
    assert "+new" not in lines[-1]


# ---------- reporting ----------

def test_footer_formatting():
    u = ReviewUsage(model_name="gemini-x", prompt_tokens=1200, output_tokens=345,
                    total_tokens=1545, latency_ms=2345.6, estimated_cost_usd=0.00123)
    footer = format_usage_footer(u)
    assert "Tokens: 1,545 (in 1,200 / out 345)" in footer
    assert "Latency: 2.3s" in footer
    assert "Est. cost: $0.0012" in footer
    assert "Model: gemini-x" in footer


def test_footer_with_missing_values():
    footer = format_usage_footer(ReviewUsage(model_name="m", latency_ms=100.0))
    assert "Tokens: n/a" in footer and "Est. cost: n/a" in footer
    assert format_usage_footer(None) == ""


def test_metrics_totals():
    m = UsageMetrics()
    m.record(ReviewUsage(model_name="m", total_tokens=100, latency_ms=200.0, estimated_cost_usd=0.01), None, False)
    m.record(ReviewUsage(model_name="m", total_tokens=50, latency_ms=400.0, estimated_cost_usd=0.02), "input", False)
    m.record(None, "cost", True)
    snap = m.snapshot()
    assert snap["reviews"] == 3
    assert snap["skipped"] == 1
    assert snap["total_tokens"] == 150
    assert snap["total_cost_usd"] == pytest.approx(0.03)
    assert snap["avg_latency_ms"] == pytest.approx(300.0)
    assert snap["caps_hit"] == 2


def test_metrics_endpoint():
    from src import main
    fresh = UsageMetrics()
    fresh.record(ReviewUsage(model_name="m", total_tokens=42, latency_ms=10.0, estimated_cost_usd=0.5), None, False)
    with patch.object(main, "METRICS", fresh):
        resp = TestClient(main.app).get("/metrics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["reviews"] == 1 and body["total_tokens"] == 42
    assert "resets on restart" in body["note"]
