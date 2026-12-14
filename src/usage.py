import json
import logging
import threading
from typing import Any, Optional
from src.config import UsageSettings
from src.models.review_schema import ReviewUsage

logger = logging.getLogger("usage")


def token_cost(prompt_tokens: int, output_tokens: int, settings: UsageSettings) -> float:
    """USD cost = tokens x price-per-1M / 1M, priced separately for input and output."""
    return (prompt_tokens * settings.input_price_per_1m
            + output_tokens * settings.output_price_per_1m) / 1_000_000


def worst_case_cost(prompt_tokens: int, settings: UsageSettings) -> float:
    """Upper bound before the call: counted input + the full MAX_OUTPUT_TOKENS allowance."""
    return token_cost(prompt_tokens, settings.max_output_tokens, settings)


def parse_usage(response: Any, latency_ms: float, settings: UsageSettings) -> ReviewUsage:
    """Read real token counts from response.usage_metadata. Missing values stay None."""
    meta = getattr(response, "usage_metadata", None)
    prompt = getattr(meta, "prompt_token_count", None) if meta else None
    output = getattr(meta, "candidates_token_count", None) if meta else None
    total = getattr(meta, "total_token_count", None) if meta else None

    cost = None
    if prompt is not None and output is not None:
        # Thinking models bill hidden "thought" tokens as output. This SDK doesn't expose
        # them, but they are included in total_token_count, so bill total - prompt.
        billed_output = max(output, total - prompt) if total is not None else output
        cost = token_cost(prompt, billed_output, settings)

    return ReviewUsage(
        model_name=settings.model_name,
        prompt_tokens=prompt,
        output_tokens=output,
        total_tokens=total,
        latency_ms=round(latency_ms, 1),
        estimated_cost_usd=cost,
    )


def format_usage_footer(usage: Optional[ReviewUsage]) -> str:
    """One-line footer for the PR comment. Unknown values are shown as n/a."""
    if usage is None:
        return ""
    tokens = f"{usage.total_tokens:,}" if usage.total_tokens is not None else "n/a"
    if usage.prompt_tokens is not None and usage.output_tokens is not None:
        tokens += f" (in {usage.prompt_tokens:,} / out {usage.output_tokens:,})"
    latency = f"{usage.latency_ms / 1000:.1f}s" if usage.latency_ms is not None else "n/a"
    cost = f"${usage.estimated_cost_usd:.4f}" if usage.estimated_cost_usd is not None else "n/a"
    return f"<sub>Tokens: {tokens} · Latency: {latency} · Est. cost: {cost} · Model: {usage.model_name}</sub>"


class UsageMetrics:
    """In-memory totals since process start. Resets on restart; not shared across workers."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reviews = 0
        self.skipped = 0
        self.total_tokens = 0
        self.total_cost_usd = 0.0
        self.caps_hit = 0
        self._latency_sum_ms = 0.0
        self._latency_count = 0

    def record(self, usage: Optional[ReviewUsage], cap_hit: Optional[str], skipped: bool):
        with self._lock:
            self.reviews += 1
            self.skipped += int(skipped)
            self.caps_hit += int(cap_hit is not None)
            if usage:
                self.total_tokens += usage.total_tokens or 0
                self.total_cost_usd += usage.estimated_cost_usd or 0.0
                if usage.latency_ms is not None:
                    self._latency_sum_ms += usage.latency_ms
                    self._latency_count += 1

    def snapshot(self) -> dict:
        with self._lock:
            avg = self._latency_sum_ms / self._latency_count if self._latency_count else 0.0
            return {
                "reviews": self.reviews,
                "skipped": self.skipped,
                "total_tokens": self.total_tokens,
                "total_cost_usd": round(self.total_cost_usd, 6),
                "avg_latency_ms": round(avg, 1),
                "caps_hit": self.caps_hit,
                "note": "in-memory since startup; resets on restart",
            }


METRICS = UsageMetrics()


def record_review(repo: str, pr_number: int, mode: str, persona: str,
                  usage: Optional[ReviewUsage], cap_hit: Optional[str]):
    """Log one structured JSON line and update /metrics. Never logs diff, prompt or secrets.
    Fail-open: any error here is logged and swallowed."""
    try:
        skipped = mode == "skipped"
        METRICS.record(usage, cap_hit, skipped)
        logger.info(json.dumps({
            "event": "review_usage",
            "repo": repo,
            "pr_number": pr_number,
            "mode": mode,
            "persona": persona,
            "model": usage.model_name if usage else None,
            "prompt_tokens": usage.prompt_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
            "total_tokens": usage.total_tokens if usage else None,
            "latency_ms": usage.latency_ms if usage else None,
            "estimated_cost_usd": usage.estimated_cost_usd if usage else None,
            "cap_hit": cap_hit,
        }))
    except Exception as e:
        logger.warning(f"Usage tracking failed (ignored): {type(e).__name__}")
