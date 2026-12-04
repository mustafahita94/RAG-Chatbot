"""PII screen — match boolean only; never return or log the matched span."""

from __future__ import annotations

import re

# PAN: five letters, four digits, one letter (e.g. ABCDE1234F)
_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", re.I)

# Aadhaar: twelve digits, optional spaces between 4-digit groups
_AADHAAR = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")

# Email
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)

# Indian mobile: optional +91, then 10 digits starting 6–9
_MOBILE = re.compile(r"(?:\+91[\s-]?)?[6-9]\d{9}\b")

# OTP phrasing plus a 4–8 digit code nearby
_OTP = re.compile(
    r"(?i)(?:\botp\b.{0,24}\b\d{4,8}\b|\b\d{4,8}\b.{0,24}\botp\b)"
)

# Folio / account / demat labels near a number (or vice versa)
_LABELED_ID = re.compile(
    r"(?i)(?:\b(?:folio|account|demat|a/?c)\b[\s#:.-]{0,12}\d{4,}|\b\d{4,}[\s#:.-]{0,12}\b(?:folio|account|demat)\b)"
)


def contains_pii(text: str) -> bool:
    """Return True if the question appears to contain personal identifiers."""
    if not text or not text.strip():
        return False
    if _PAN.search(text):
        return True
    if _EMAIL.search(text):
        return True
    if _OTP.search(text):
        return True
    if _MOBILE.search(text):
        return True
    if _AADHAAR.search(text):
        return True
    if _LABELED_ID.search(text):
        return True
    return False
