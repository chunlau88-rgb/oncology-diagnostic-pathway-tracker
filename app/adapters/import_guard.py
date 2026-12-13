"""Checks for common identifiers in invented demo input. These cannot anonymise free text."""

import re


_SYNTHETIC_ID = re.compile(r"SYN-[A-Z0-9]+(?:-[A-Z0-9]+)*", re.ASCII)
_IDENTIFIER_PATTERNS = (
    re.compile(r"\b\d{3}[\s-]?\d{3}[\s-]?\d{4}\b"),
    re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b", re.I),
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    re.compile(r"(?:\+44\s?|0)7\d{3}[\s-]?\d{6}\b"),
)


def contains_identifier_pattern(text: str) -> bool:
    return any(pattern.search(text) for pattern in _IDENTIFIER_PATTERNS)


def require_synthetic_id(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 64
        or not _SYNTHETIC_ID.fullmatch(value)
        or contains_identifier_pattern(value)
    ):
        raise ValueError("Use a synthetic case ID such as SYN-DEMO-001 (up to 64 characters).")
    return value
