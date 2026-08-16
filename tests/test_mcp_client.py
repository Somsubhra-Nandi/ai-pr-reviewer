import os
import sys
import unittest
from unittest.mock import MagicMock, patch

with patch.dict(sys.modules, {"requests": MagicMock(), "github": MagicMock()}):
    from src.mcp.client import MCPClient
from src.models.review_schema import AIReviewResult, ReviewFinding


class FakeComment:
    html_url = "https://github.example/review-comment"


class FakePullRequest:
    def __init__(self):
        self.posted_body = None

    def create_issue_comment(self, body):
        self.posted_body = body
        return FakeComment()


class FakeRepository:
    def __init__(self, pull_request):
        self.pull_request = pull_request

    def get_pull(self, pr_number):
        return self.pull_request


def make_review():
    findings = [
        ReviewFinding(
            file_path=f"src/file_{index}.py",
            line_start=index,
            line_end=index,
            severity="HIGH",
            category="BUG",
            suggestion=f"Finding {index}",
        )
        for index in range(1, 4)
    ]
    return AIReviewResult(
        summary="Review summary",
        findings=findings,
        security_score=80,
        is_blocking=False,
    )


class MCPClientCommentLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pull_request = FakePullRequest()
        self.client = MCPClient.__new__(MCPClient)
        self.client.repo = FakeRepository(self.pull_request)

    async def post_with_limit(self, limit):
        environment = {} if limit is None else {"MAX_REVIEW_COMMENTS": limit}
        with patch.dict(os.environ, environment, clear=True):
            return await self.client.post_comment(22, make_review())

    async def test_omitted_limit_preserves_all_findings(self):
        await self.post_with_limit(None)

        for index in range(1, 4):
            self.assertIn(f"Finding {index}", self.pull_request.posted_body)

    async def test_limit_keeps_first_n_findings(self):
        result = await self.post_with_limit("2")

        self.assertEqual("https://github.example/review-comment", result)
        self.assertIn("Finding 1", self.pull_request.posted_body)
        self.assertIn("Finding 2", self.pull_request.posted_body)
        self.assertNotIn("Finding 3", self.pull_request.posted_body)

    async def test_zero_limit_posts_no_findings(self):
        await self.post_with_limit("0")

        self.assertIn("No major issues found", self.pull_request.posted_body)
        self.assertNotIn("Finding 1", self.pull_request.posted_body)

    async def test_invalid_limits_do_not_crash_or_remove_findings(self):
        for limit in ("not-a-number", "-1"):
            with self.subTest(limit=limit):
                await self.post_with_limit(limit)
                for index in range(1, 4):
                    self.assertIn(f"Finding {index}", self.pull_request.posted_body)


if __name__ == "__main__":
    unittest.main()
