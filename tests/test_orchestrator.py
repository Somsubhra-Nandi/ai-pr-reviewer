import os
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from src.models.review_schema import AIReviewResult, ReviewFinding

# Keep orchestration unit tests independent of external GitHub, HTTP, and Gemini
# packages. Their behavior is replaced with mocks at the posting-boundary test.
mcp_client_module = types.ModuleType("src.mcp.client")
mcp_client_module.MCPClient = MagicMock
sys.modules["src.mcp.client"] = mcp_client_module

llm_engine_module = types.ModuleType("src.llm_engine")
llm_engine_module.LLMEngine = MagicMock
sys.modules["src.llm_engine"] = llm_engine_module

from src.orchestrator import (
    apply_review_comment_limit,
    get_max_review_comments,
    process_pr_event,
)


def make_finding(index: int) -> ReviewFinding:
    return ReviewFinding(
        file_path=f"src/file_{index}.py",
        line_start=index,
        line_end=index,
        severity="MEDIUM",
        category="BUG",
        suggestion=f"Finding {index}",
    )


def make_review(finding_count: int = 3) -> AIReviewResult:
    return AIReviewResult(
        summary="Review summary",
        findings=[make_finding(index) for index in range(1, finding_count + 1)],
        security_score=80,
        is_blocking=False,
    )


class ReviewCommentLimitTests(unittest.TestCase):
    def test_absent_configuration_preserves_existing_behavior(self):
        with patch.dict(os.environ, {}, clear=True):
            review = make_review()

            self.assertIs(apply_review_comment_limit(review), review)

    def test_valid_configuration_keeps_first_n_findings(self):
        with patch.dict(os.environ, {"MAX_REVIEW_COMMENTS": "2"}, clear=True):
            original = make_review()

            limited = apply_review_comment_limit(original)

        self.assertEqual(
            [finding.suggestion for finding in limited.findings],
            ["Finding 1", "Finding 2"],
        )
        self.assertEqual(len(original.findings), 3)
        self.assertEqual(limited.summary, original.summary)
        self.assertEqual(limited.security_score, original.security_score)

    def test_zero_keeps_summary_without_findings(self):
        with patch.dict(os.environ, {"MAX_REVIEW_COMMENTS": "0"}, clear=True):
            limited = apply_review_comment_limit(make_review())

        self.assertEqual(limited.findings, [])

    def test_limit_at_or_above_finding_count_does_not_change_review(self):
        for configured_limit in ("3", "10"):
            with self.subTest(configured_limit=configured_limit):
                with patch.dict(
                    os.environ,
                    {"MAX_REVIEW_COMMENTS": configured_limit},
                    clear=True,
                ):
                    review = make_review()
                    self.assertIs(apply_review_comment_limit(review), review)

    def test_invalid_configuration_is_ignored(self):
        for invalid_value in ("", "not-a-number", "1.5", "-1"):
            with self.subTest(invalid_value=invalid_value):
                with patch.dict(
                    os.environ,
                    {"MAX_REVIEW_COMMENTS": invalid_value},
                    clear=True,
                ):
                    self.assertIsNone(get_max_review_comments())
                    review = make_review()
                    self.assertIs(apply_review_comment_limit(review), review)


class ReviewCommentPostingBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_limit_is_applied_before_posting(self):
        review = make_review()
        mcp = MagicMock()
        mcp.get_pr_diff = AsyncMock(return_value="small diff")
        mcp.post_comment = AsyncMock(return_value="https://example.test/comment")
        llm = MagicMock()
        llm.analyze_code = AsyncMock(return_value=review)
        payload = {
            "pull_request": {"number": 16},
            "repository": {"full_name": "owner/repository"},
        }

        with (
            patch.dict(os.environ, {"MAX_REVIEW_COMMENTS": "1"}, clear=True),
            patch("src.orchestrator.MCPClient", return_value=mcp),
            patch("src.orchestrator.LLMEngine", return_value=llm),
        ):
            await process_pr_event(payload)

        posted_review = mcp.post_comment.await_args.kwargs["review"]
        self.assertEqual(len(posted_review.findings), 1)
        self.assertEqual(posted_review.findings[0].suggestion, "Finding 1")
        self.assertEqual(len(review.findings), 3)


if __name__ == "__main__":
    unittest.main()
