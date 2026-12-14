#import dependencies
import os
import time
import logging
import asyncio
from dataclasses import dataclass
from typing import Optional, Tuple
from dotenv import load_dotenv
import google.generativeai as genai
from src.config import load_usage_settings
from src.models.review_schema import AIReviewResult, ReviewUsage
from src.usage import parse_usage, worst_case_cost

logger = logging.getLogger("llm_engine")

# Load .env
load_dotenv(override=True)

PERSONA_MAP = {
    "security": "You are a Security Engineer. Focus on OWASP, secrets, and auth.",
    "developer": "You are a Senior Python Dev. Focus on bugs and clean code.",
}

TASK_BY_MODE = {
    "detailed": "Analyze the provided Git Diff.",
    "summary": (
        "This PR is large, so give a SHORT HIGH-LEVEL review only.\n"
        "The diff below is condensed: unchanged context lines were removed.\n"
        "- summary: at most 5 sentences describing what the PR does and its main risks.\n"
        "- findings: at most 3, only CRITICAL or HIGH severity. Leave it empty if none.\n"
        "Do not comment on style."
    ),
}


def condense_diff(diff: str) -> str:
    """Keep file headers, hunk headers and changed lines; drop unchanged context lines."""
    keep = ("diff --git", "+", "-", "@@")
    return "\n".join(line for line in diff.splitlines() if line.startswith(keep))


def build_prompt(diff: str, persona: str, mode: str) -> str:
    if mode == "summary":
        diff = condense_diff(diff)

    # We put instructions in the prompt to avoid API complexity
    return f"""
        ROLE: {PERSONA_MAP.get(persona, PERSONA_MAP["developer"])}
        
        TASK:
        {TASK_BY_MODE[mode]}
        
        STRICT OUTPUT FORMAT:
        You must return ONLY valid JSON. Do not use markdown blocks (```json).
        The JSON must match this structure exactly:
        {{
            "summary": "High-level summary...",
            "findings": [
                {{
                    "file_path": "path/to/file.py",
                    "line_start": 10,
                    "line_end": 12,
                    "severity": "CRITICAL",
                    "category": "SECURITY",
                    "suggestion": "Fix advice...",
                    "code_snippet": "code"
                }}
            ],
            "security_score": 85,
            "is_blocking": false
        }}

        GIT DIFF:
        {diff}
        """


@dataclass
class ReviewPlan:
    mode: str                     # "detailed", "summary" or "skipped"
    prompt_tokens: Optional[int]  # counted before the call; None if counting failed
    cap_hit: Optional[str]        # None, "input" or "cost"


class LLMEngine:
    def __init__(self):
        # 1. READ THE NEW VARIABLE NAME
        self.api_key = os.getenv("MY_NEW_GEMINI_KEY")
        
        if not self.api_key:
            logger.error("MY_NEW_GEMINI_KEY is missing in .env!")
        
        # 2. Configure the STABLE library
        if self.api_key:
            genai.configure(api_key=self.api_key)

        # 3. Prices, caps and model name come from env vars (see .env.example)
        self.settings = load_usage_settings()
        self.model = genai.GenerativeModel(self.settings.model_name)

    async def count_tokens(self, prompt: str) -> Optional[int]:
        """Exact prompt token count from Gemini. Returns None on any error (fail-open)."""
        try:
            result = await asyncio.to_thread(self.model.count_tokens, prompt)
            return int(result.total_tokens)
        except Exception as e:
            logger.warning(f"count_tokens failed, caps not enforced for this request: {type(e).__name__}")
            return None

    async def plan_review(self, diff: str, persona: str) -> ReviewPlan:
        """
        Checks the caps BEFORE calling Gemini.
        Try detailed mode, then summary mode (condensed diff); if both break a cap, skip.
        """
        s = self.settings
        cap_hit = None
        tokens = None
        for mode in ("detailed", "summary"):
            tokens = await self.count_tokens(build_prompt(diff, persona, mode))
            if tokens is None:
                # Fail-open: we can't measure, so don't block the review
                return ReviewPlan(mode=mode, prompt_tokens=None, cap_hit=cap_hit)
            if tokens > s.max_input_tokens:
                cap_hit = "input"
            elif worst_case_cost(tokens, s) > s.max_cost_usd:
                cap_hit = "cost"
            else:
                return ReviewPlan(mode=mode, prompt_tokens=tokens, cap_hit=cap_hit)
            logger.warning(f"{mode} mode exceeds the {cap_hit} cap ({tokens} prompt tokens)")
        return ReviewPlan(mode="skipped", prompt_tokens=tokens, cap_hit=cap_hit)

    async def analyze_code(self, diff: str, persona: str, mode: str) -> Tuple[AIReviewResult, ReviewUsage]:
        logger.info(f"Gemini: Analyzing {len(diff)} chars (Persona: {persona}, Mode: {mode})")
        full_prompt = build_prompt(diff, persona, mode)

        response = None
        start = time.perf_counter()
        try:
            # 3. Call Gemini (Async Wrapper)
            response = await asyncio.to_thread(
                self.model.generate_content,
                full_prompt,
                generation_config={
                    "response_mime_type": "application/json",
                    "max_output_tokens": self.settings.max_output_tokens,
                }
            )
            latency_ms = (time.perf_counter() - start) * 1000

            # 4. Parse Response
            raw_text = response.text.strip()
            
            # Clean up markdown if present
            if raw_text.startswith("```json"):
                raw_text = raw_text[7:]
            if raw_text.endswith("```"):
                raw_text = raw_text[:-3]

            result = AIReviewResult.model_validate_json(raw_text)

        except Exception as e:
            latency_ms = (time.perf_counter() - start) * 1000
            logger.error(f"Gemini Error: {e}")
            result = AIReviewResult(
                summary=f"Analysis Failed: {str(e)}",
                security_score=0,
                is_blocking=False,
                findings=[]
            )

        return result, self._safe_usage(response, latency_ms)

    def _safe_usage(self, response, latency_ms: float) -> ReviewUsage:
        """Tracking must never break the review: fall back to an empty usage record."""
        try:
            return parse_usage(response, latency_ms, self.settings)
        except Exception as e:
            logger.warning(f"Usage parsing failed (ignored): {type(e).__name__}")
            return ReviewUsage(model_name=self.settings.model_name, latency_ms=round(latency_ms, 1))
