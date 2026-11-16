"""SAFETY-CRITICAL (evidence, audit and prompt framing): the rules for text that is stored, shown to staff or sent on.

Two different problems live here, and both are about characters a reader cannot see:

1. INVISIBLE FORMATTING. Unicode format characters (category Cf: bidi overrides and embeddings U+202A-U+202E and
   U+2066-U+2069, zero-width space and joiners, BOM, soft hyphen) and control characters change what a reader sees
   without being visible themselves. A customer can send "refund \\u202e 0.01" and an operator, reading the handoff
   briefing or the audit log, sees text that is not what the system acted on (the "Trojan Source" problem, aimed at a
   person instead of a compiler). evidence_safe() removes them; it never touches Arabic letters, diacritics or digits.

2. NAMES. An operator's name is recorded in a case's history and decides who may act. A name carrying an invisible
   character could make one person appear as another, so it is refused (422) rather than silently cleaned.

3. CREDENTIALS. A provider's error often quotes the key it rejected, and a customer may paste one into a message.
   mask_secrets() hides credential-shaped runs so a trace, a log line or a third-party tracing service never stores a
   working key.

Text the CUSTOMER receives is not rewritten: their own words come back to them unchanged. Only stored copies, staff
screens and data handed to other systems pass through here.
"""

import re
import unicodedata

# C0/C1 controls (and line/paragraph separators) that would break a single-line field; tab and newlines are kept
# because a briefing or a log line may legitimately hold them.
_KEEP_CONTROLS = frozenset("\n\r\t")
_INVISIBLE_OR_CONTROL = frozenset({"Cf", "Cc", "Cs", "Zl", "Zp"})

# Credentials that must never reach a stored trace, a log line or a third-party tracing service. A provider's error
# message often quotes the key it rejected ("Incorrect API key provided: gsk_..."), and a customer may paste one.
SECRET = re.compile(
    r"(?i)(?:"
    r"\b(?:gsk|sk|pk|rk|ghp|gho|ghs|ghu|xox[abprs])[-_][A-Za-z0-9_-]{16,}"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
    r"|\bBearer\s+[A-Za-z0-9._-]{12,}"
    r"|\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret|password|passwd)\b\s*[:=]\s*\S{8,}"
    r")"
)


def mask_secrets(text: str) -> str:
    """The text with every credential-shaped run replaced by [secret]."""
    return SECRET.sub("[secret]", text)


def evidence_safe(text: str) -> str:
    """The text as it may be stored or shown: no invisible formatting, no control characters, no lone surrogates.

    Cf and unpaired surrogates (Cs) are removed. Cc/Zl/Zp become a space, except tabs and newlines. Idempotent.
    """
    out: list[str] = []
    for ch in text:
        category = unicodedata.category(ch)
        if category in ("Cf", "Cs"):
            continue
        if category in ("Cc", "Zl", "Zp") and ch not in _KEEP_CONTROLS:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def unsafe_characters(text: str) -> bool:
    """Does this text carry an invisible/control character (the reason a name or a tool argument is refused)?"""
    return any(unicodedata.category(ch) in _INVISIBLE_OR_CONTROL for ch in text)


def plain_name(value: str) -> bool:
    """A name an operator is recorded and shown under: printable, with nothing invisible in it."""
    return bool(value) and not unsafe_characters(value)
