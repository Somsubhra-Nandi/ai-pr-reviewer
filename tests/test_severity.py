import os
import unittest
from unittest.mock import patch

from src.models.review_schema import AIReviewResult, ReviewFinding, Severity
from src.severity import filter_review_findings, get_minimum_review_severity


def make_review() -> AIReviewResult:
    findings = [
        ReviewFinding(
            file_path=f"{severity.value}.py",
            line_start=index,
            line_end=index,
            severity=severity,
            category="test",
            suggestion=f"{severity.value} finding",
        )
        for index, severity in enumerate(Severity, start=1)
    ]
    return AIReviewResult(
        summary="Review summary",
        findings=findings,
        security_score=75,
        is_blocking=False,
    )


class MinimumSeverityConfigurationTests(unittest.TestCase):
    def test_absent_setting_defaults_to_low(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_minimum_review_severity(), Severity.LOW)

    def test_blank_setting_defaults_to_low(self):
        self.assertEqual(get_minimum_review_severity("  "), Severity.LOW)

    def test_invalid_setting_falls_back_to_low(self):
        with self.assertLogs("severity", level="WARNING"):
            severity = get_minimum_review_severity("urgent")

        self.assertEqual(severity, Severity.LOW)

    def test_setting_is_case_insensitive(self):
        self.assertEqual(get_minimum_review_severity(" HIGH "), Severity.HIGH)


class SeverityFilteringTests(unittest.TestCase):
    def test_each_threshold_preserves_only_findings_at_or_above_it(self):
        expected = {
            Severity.LOW: ["low", "medium", "high", "critical"],
            Severity.MEDIUM: ["medium", "high", "critical"],
            Severity.HIGH: ["high", "critical"],
            Severity.CRITICAL: ["critical"],
        }

        for threshold, severities in expected.items():
            with self.subTest(threshold=threshold):
                filtered = filter_review_findings(make_review(), threshold)
                self.assertEqual(
                    [finding.severity.value for finding in filtered.findings],
                    severities,
                )

    def test_filtering_preserves_other_review_fields_and_does_not_mutate_input(self):
        review = make_review()

        filtered = filter_review_findings(review, Severity.HIGH)

        self.assertEqual(filtered.summary, review.summary)
        self.assertEqual(filtered.security_score, review.security_score)
        self.assertEqual(filtered.is_blocking, review.is_blocking)
        self.assertEqual(len(review.findings), 4)

    def test_invalid_environment_value_preserves_all_findings(self):
        review = make_review()

        with patch.dict(os.environ, {"MIN_REVIEW_SEVERITY": "urgent"}):
            filtered = filter_review_findings(review)

        self.assertEqual(filtered.findings, review.findings)

    def test_review_finding_normalizes_uppercase_severity(self):
        finding = ReviewFinding(
            file_path="example.py",
            line_start=1,
            line_end=1,
            severity="CRITICAL",
            category="test",
            suggestion="Fix it",
        )

        self.assertEqual(finding.severity, Severity.CRITICAL)


if __name__ == "__main__":
    unittest.main()
