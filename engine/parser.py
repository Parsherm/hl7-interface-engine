"""HL7v2 parsing and validation.

An HL7v2 message is plain text:

* Segments are separated by carriage returns (\\r). Each segment starts with a
  three-letter ID such as MSH, PID or OBX.
* Fields inside a segment are separated by the field separator, almost always |.
* Fields can be split further into components (^), repetitions (~) and
  subcomponents (&). The escape character (\\) lets those characters appear
  inside data.

The MSH (message header) segment is special: the character right after "MSH"
*is* the field separator, and it counts as MSH-1. MSH-2 holds the other four
encoding characters (^~\\&). That is why MSH field numbers are shifted by one
compared with every other segment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

SUPPORTED_TYPES = {"ADT^A01", "ADT^A08", "ORU^R01"}

# Fields that must be present for each message type (segment-field[.component]).
REQUIRED_FIELDS = {
    "ADT^A01": ["PID-3.1", "PID-5.1"],
    "ADT^A08": ["PID-3.1", "PID-5.1"],
    "ORU^R01": ["PID-3.1"],
}

REQUIRED_SEGMENTS = {
    "ORU^R01": ["OBX"],
}


class HL7Error(Exception):
    """Base class for problems with an incoming message."""


class HL7ParseError(HL7Error):
    """The text is not a well-formed HL7v2 message."""


class HL7ValidationError(HL7Error):
    """The message is well formed but fails this interface's rules."""


@dataclass
class EncodingChars:
    """The five delimiter characters declared in MSH-1 and MSH-2."""

    field: str = "|"
    component: str = "^"
    repetition: str = "~"
    escape: str = "\\"
    subcomponent: str = "&"


@dataclass
class Segment:
    """One segment: its ID plus its fields, numbered the HL7 way (from 1)."""

    name: str
    fields: list[str]  # fields[0] is the segment ID; fields[n] is field n

    def field(self, n: int) -> str:
        """Return field n as raw text, or '' if the segment is too short."""
        return self.fields[n] if n < len(self.fields) else ""


@dataclass
class HL7Message:
    """A parsed message with helpers to read fields by HL7 path."""

    raw: str
    enc: EncodingChars
    segments: list[Segment] = field(default_factory=list)

    # -- lookups ---------------------------------------------------------
    def segments_named(self, name: str) -> list[Segment]:
        """All segments with this ID, in order (OBX often repeats)."""
        return [s for s in self.segments if s.name == name]

    def get(self, path: str, segment: Segment | None = None) -> str:
        """Read a value by path, e.g. 'PID-5', 'PID-5.2' or 'MSH-9.1'.

        Only the first repetition is used. Escape sequences are decoded.
        Pass `segment` to read from a specific segment (e.g. one OBX).
        """
        match = re.fullmatch(r"([A-Z0-9]{3})-(\d+)(?:\.(\d+))?(?:\.(\d+))?", path)
        if not match:
            raise ValueError(f"Bad HL7 path: {path}")
        seg_name, field_no, comp_no, sub_no = match.groups()
        seg = segment
        if seg is None:
            found = self.segments_named(seg_name)
            if not found:
                return ""
            seg = found[0]
        value = seg.field(int(field_no))
        if seg.name == "MSH" and int(field_no) in (1, 2):
            # MSH-1 and MSH-2 ARE the delimiters, so they are never split.
            return value
        value = value.split(self.enc.repetition)[0]
        if comp_no:
            parts = value.split(self.enc.component)
            idx = int(comp_no) - 1
            value = parts[idx] if idx < len(parts) else ""
        if sub_no:
            parts = value.split(self.enc.subcomponent)
            idx = int(sub_no) - 1
            value = parts[idx] if idx < len(parts) else ""
        return unescape(value, self.enc)

    # -- common header values ---------------------------------------------
    @property
    def message_type(self) -> str:
        """Message code + trigger event, e.g. 'ADT^A01' (from MSH-9)."""
        return f"{self.get('MSH-9.1')}^{self.get('MSH-9.2')}"

    @property
    def control_id(self) -> str:
        """MSH-10: the sender's unique ID for this message, echoed in the ACK."""
        return self.get("MSH-10")


def unescape(value: str, enc: EncodingChars) -> str:
    """Decode the standard HL7 escape sequences (\\F\\, \\S\\, \\T\\, \\R\\, \\E\\)."""
    e = enc.escape
    if e not in value:
        return value
    table = {
        f"{e}F{e}": enc.field,
        f"{e}S{e}": enc.component,
        f"{e}T{e}": enc.subcomponent,
        f"{e}R{e}": enc.repetition,
        f"{e}E{e}": enc.escape,
    }
    for code, char in table.items():
        value = value.replace(code, char)
    return value


def escape(value: str, enc: EncodingChars) -> str:
    """The reverse of unescape: make text safe to place inside a field."""
    e = enc.escape
    value = value.replace(e, f"{e}E{e}")          # escape char first
    value = value.replace(enc.field, f"{e}F{e}")
    value = value.replace(enc.component, f"{e}S{e}")
    value = value.replace(enc.subcomponent, f"{e}T{e}")
    value = value.replace(enc.repetition, f"{e}R{e}")
    return value


def parse_message(raw: str) -> HL7Message:
    """Parse HL7v2 text into an HL7Message.

    Accepts \\r, \\n or \\r\\n between segments, so samples saved by text
    editors still parse. Raises HL7ParseError when the text is not HL7.
    """
    text = raw.strip().replace("\r\n", "\r").replace("\n", "\r")
    if not text.startswith("MSH"):
        raise HL7ParseError("Message must start with an MSH segment")
    if len(text) < 8:
        raise HL7ParseError("MSH segment is too short to hold encoding characters")

    sep = text[3]
    declared = text[4:8]
    enc = EncodingChars(
        field=sep,
        component=declared[0],
        repetition=declared[1],
        escape=declared[2],
        subcomponent=declared[3],
    )

    segments: list[Segment] = []
    for line in filter(None, text.split("\r")):
        parts = line.split(sep)
        name = parts[0]
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", name):
            raise HL7ParseError(f"Invalid segment ID: {name!r}")
        if name == "MSH":
            # Re-insert MSH-1 (the separator itself) so MSH-n == fields[n].
            parts = [name, sep] + parts[1:]
        segments.append(Segment(name=name, fields=parts))

    return HL7Message(raw=raw, enc=enc, segments=segments)


def validate(msg: HL7Message) -> None:
    """Apply this interface's rules. Raises HL7ValidationError with a reason."""
    if not msg.control_id:
        raise HL7ValidationError("MSH-10 (message control ID) is missing")
    mtype = msg.message_type
    if mtype not in SUPPORTED_TYPES:
        raise HL7ValidationError(f"Unsupported message type: {mtype}")
    for seg_name in REQUIRED_SEGMENTS.get(mtype, []):
        if not msg.segments_named(seg_name):
            raise HL7ValidationError(f"{mtype} requires at least one {seg_name} segment")
    for path in REQUIRED_FIELDS.get(mtype, []):
        if not msg.get(path):
            raise HL7ValidationError(f"Required field {path} is empty")


def parse_and_validate(raw: str) -> HL7Message:
    """Convenience wrapper: parse, then validate. Raises an HL7Error subclass."""
    msg = parse_message(raw)
    validate(msg)
    return msg
