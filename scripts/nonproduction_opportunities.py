"""Recognize explicit submission-system tests without excluding research tests."""
from __future__ import annotations

import re


_TEST_AGENCY = re.compile(r"\bIV&V Test Agency\b", re.I)
_DO_NOT_APPLY_TEST = re.compile(
    r"\btest (?:NOFO|funding opportunity)\b.{0,120}\bdo not apply\b",
    re.I | re.S,
)
_SUBMISSION_TEST_NUMBER = re.compile(r"(?:20\d{2})?endtoendtest")
_SUBMISSION_TEST_TITLE = "testing the grant submission process from start to finish"


def nonproduction_test_reason(record: dict) -> str | None:
    """Return a bounded reason only for an explicit non-production identity.

    A test rod, proficiency test, demonstration project, or scientific testbed
    is ordinary funding. Do not infer a submission-system test from those words.
    Keep the older agency and do-not-apply description rules unchanged.
    """
    if _TEST_AGENCY.search(str(record.get("agency") or "")):
        return "test_agency"
    if _DO_NOT_APPLY_TEST.search(str(record.get("description") or "")):
        return "test_notice_do_not_apply"
    number = re.sub(r"\s+", "", str(record.get("opportunity_number") or "")).casefold()
    if _SUBMISSION_TEST_NUMBER.fullmatch(number):
        return "test_submission_number"
    title = " ".join(str(record.get("title") or "").split()).casefold()
    if title == _SUBMISSION_TEST_TITLE:
        return "test_submission_title"
    return None
