"""ACK (acknowledgment) messages: the receiver's reply to every message.

Every HL7 message gets an ACK so the sender knows whether to move on or
resend. The key segment is MSA (message acknowledgment):

    MSA-1  acknowledgment code
           AA = application accept   (we took it)
           AE = application error    (readable, but broke a rule; do not resend as is)
           AR = application reject   (we could not process it at all)
    MSA-2  the control ID (MSH-10) of the message being acknowledged
    MSA-3  a human-readable reason, for errors
"""

from __future__ import annotations

from datetime import datetime
from itertools import count

from engine.parser import EncodingChars, HL7Message, escape

_ack_ids = count(1)


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def build_ack(code: str, original: HL7Message | None = None, reason: str = "") -> str:
    """Build an ACK for `original` with MSA-1 = code ('AA', 'AE' or 'AR').

    `original` is None when the incoming text could not be parsed at all;
    then the sender and control ID are unknown and left empty.
    """
    if code not in {"AA", "AE", "AR"}:
        raise ValueError(f"Unknown ACK code: {code}")
    enc = original.enc if original else EncodingChars()
    get = original.get if original else (lambda _path: "")

    # The ACK goes back the way the message came, so sender and receiver swap.
    msh = [
        "MSH",
        f"{enc.component}{enc.repetition}{enc.escape}{enc.subcomponent}",
        get("MSH-5") or "HL7_ENGINE",   # sending app    = original receiving app
        get("MSH-6"),                    # sending fac    = original receiving fac
        get("MSH-3"),                    # receiving app  = original sending app
        get("MSH-4"),                    # receiving fac  = original sending fac
        _timestamp(),
        "",
        f"ACK{enc.component}{get('MSH-9.2')}{enc.component}ACK",
        f"ACK{next(_ack_ids):05d}",      # the ACK's own control ID
        get("MSH-11") or "P",
        get("MSH-12") or "2.5.1",
    ]
    msa = ["MSA", code, get("MSH-10")]
    if reason:
        msa.append(escape(reason, enc))
    return "\r".join([enc.field.join(msh), enc.field.join(msa)])
