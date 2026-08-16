import logging
import os
from typing import Optional

from src.models.review_schema import AIReviewResult, Severity


logger = logging.getLogger("severity")

SEVERITY_RANK = {
    Severity.LOW: 0,
    Severity.MEDIUM: 1,
    Severity.HIGH: 2,
    Severity.CRITICAL: 3,
}


def get_minimum_review_severity(value: Optional[str] = None) -> Severity:
    """Return the configured minimum severity, defaulting safely to low."""
    configured_value = os.getenv("MIN_REVIEW_SEVERITY") if value is None else value

    if not configured_value:
        return Severity.LOW

    try:
        return Severity(configured_value.strip().lower())
    except ValueError:
        logger.warning(
            "Invalid MIN_REVIEW_SEVERITY value %r; falling back to low.",
            configured_value,
        )
        return Severity.LOW


def filter_review_findings(
    review: AIReviewResult,
    minimum_severity: Optional[Severity] = None,
) -> AIReviewResult:
    """Return a review containing only findings at or above the threshold."""
    threshold = minimum_severity or get_minimum_review_severity()
    findings = [
        finding
        for finding in review.findings
        if SEVERITY_RANK[finding.severity] >= SEVERITY_RANK[threshold]
    ]
    return review.model_copy(update={"findings": findings})
