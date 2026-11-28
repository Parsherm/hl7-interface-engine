"""Helpers shared by the HL7 -> FHIR transforms."""

from __future__ import annotations

import html
import re
from datetime import datetime


class TransformError(Exception):
    """A field could not be converted (for example, an impossible date)."""


def hl7_date(value: str) -> str | None:
    """HL7 date YYYYMMDD[...] -> FHIR date YYYY-MM-DD. Empty -> None."""
    if not value:
        return None
    digits = value[:8]
    try:
        return datetime.strptime(digits, "%Y%m%d").date().isoformat()
    except ValueError:
        raise TransformError(f"Invalid HL7 date: {value!r}") from None


def hl7_datetime(value: str) -> str | None:
    """HL7 timestamp YYYYMMDDHHMM[SS] -> FHIR dateTime with a UTC offset.

    FHIR requires a time zone whenever a time is given. HL7 timestamps often
    leave it out, so we assume the engine's local time zone.
    A date-only value stays a plain date, which FHIR also accepts.
    """
    if not value:
        return None
    digits = value.split("+")[0].split("-")[0].split(".")[0]
    formats = {14: "%Y%m%d%H%M%S", 12: "%Y%m%d%H%M", 8: "%Y%m%d"}
    fmt = formats.get(len(digits))
    if fmt is None:
        raise TransformError(f"Invalid HL7 timestamp: {value!r}")
    try:
        parsed = datetime.strptime(digits, fmt)
    except ValueError:
        raise TransformError(f"Invalid HL7 timestamp: {value!r}") from None
    if len(digits) == 8:
        return parsed.date().isoformat()
    return parsed.astimezone().isoformat()


def fhir_id(*parts: str) -> str:
    """Build a valid FHIR resource id from source values.

    FHIR ids may only contain letters, digits, '-' and '.', up to 64 characters.
    Servers such as HAPI also refuse client-assigned ids that are all digits,
    so callers add a prefix (e.g. 'mrn-100001' rather than '100001').
    """
    raw = "-".join(p for p in parts if p)
    cleaned = re.sub(r"[^A-Za-z0-9.-]+", "-", raw).strip("-.")
    if not cleaned:
        raise TransformError("Cannot build a FHIR id from empty values")
    return cleaned[:64]


def narrative(summary: str) -> dict:
    """A FHIR narrative: a short human-readable summary of the resource.

    FHIR recommends one in every resource (constraint dom-6) so a person can
    read it without software that understands the structured data. It must be
    XHTML in a <div>, so the text is HTML-escaped.
    """
    return {
        "status": "generated",
        "div": f'<div xmlns="http://www.w3.org/1999/xhtml">{html.escape(summary)}</div>',
    }


def drop_empty(data):
    """Remove keys whose values are None, '' or empty lists/dicts, recursively.

    FHIR does not allow empty elements, so `{"city": ""}` must not be sent.
    """
    if isinstance(data, dict):
        cleaned = {k: drop_empty(v) for k, v in data.items()}
        return {k: v for k, v in cleaned.items() if v not in (None, "", [], {})}
    if isinstance(data, list):
        cleaned = [drop_empty(v) for v in data]
        return [v for v in cleaned if v not in (None, "", [], {})]
    return data
