"""Mask personal data and secrets in log lines before the hub returns them.

Everyone but admins gets masked lines. The platform already redacts much of
this before it writes a line; this is the second net, for old lines and for
whatever slipped past.

Masked: email addresses (first letter and domain kept), phone numbers (Saudi
mobile in any common form, and international numbers that start with + or 00),
JWTs, bearer and API-key-looking tokens, `password=...` style secrets in
`key=value`, `key: value` and JSON form, secret query parameters, and IPv4
addresses (the last octet).
"""

from __future__ import annotations

import re

_SECRET_KEYS = (
    r"password|passwd|pwd|pass|secret|client_secret|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|token|access_token|refresh_token|id_token|auth_token|session(?:id)?|"
    r"authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-internal-proxy-secret|"
    r"otp|signature"
)
_QUERY_KEYS = (
    r"token|access|refresh|access_token|refresh_token|id_token|jwt|auth|api_key|apikey|key|"
    r"secret|password|otp|code|ticket|signature|sig"
)

R = "[redacted]"

_RULES: list[tuple[re.Pattern[str], str]] = [
    # Secret query parameters: ?token=..., &password=...
    (re.compile(r"([?&](?:" + _QUERY_KEYS + r")=)(?!\[redacted\])[^&\s\"'#]+", re.I), r"\1" + R),
    # JWTs anywhere.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), R),
    # Well-known API key shapes.
    (
        re.compile(
            r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|sk_(?:live|test)_[A-Za-z0-9]{16,}|"
            r"rk_(?:live|test)_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
            r"glsa_[A-Za-z0-9_]{20,}|qhub_[A-Za-z0-9_.-]{16,}|xox[abprs]-[A-Za-z0-9-]{10,}|"
            r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})"
        ),
        R,
    ),
    # key=value, key: value, "key": "value" for secret-looking keys.
    (
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])([\"']?(?:" + _SECRET_KEYS + r")[\"']?)"
            r"(\s*[:=]\s*)(\\?[\"']?)(?!\[redacted\])(?:bearer\s+|basic\s+)?[^\s\"',;&}\\]+"
        ),
        r"\1\2\3" + R,
    ),
    # Bearer / token / jwt followed by a long value.
    (re.compile(r"(?i)\b(bearer|basic|jwt|token)\s+(?!\[redacted\])[A-Za-z0-9._~+/=-]{16,}"), r"\1 " + R),
    # Emails: keep the first letter and the domain.
    (
        re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b"),
        r"\1***@\2",
    ),
    # Saudi mobiles: +9665..., 009665..., 9665..., 05... (spaces or dashes allowed).
    (re.compile(r"(?<![\d+])(?:\+966|00966|966|0)[\s-]?5\d(?:[\s-]?\d){7}(?!\d)"), "[phone]"),
    # International numbers written with + or 00 and at least 8 digits.
    (re.compile(r"(?<![\w+])(?:\+|00)[1-9]\d{0,3}(?:[\s.-]?\(?\d{1,4}\)?){2,5}(?!\d)"), "[phone]"),
    # IPv4: hide the last octet.
    (
        re.compile(
            r"(?<![\d.])((?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3})(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\d.]*\d)"
        ),
        r"\1x",
    ),
]

# An international match must hold at least this many digits, so short codes
# such as "+1 2" stay.
_MIN_PHONE_DIGITS = 8


def _phone_guard(match: re.Match[str]) -> str:
    digits = sum(ch.isdigit() for ch in match.group(0))
    return "[phone]" if digits >= _MIN_PHONE_DIGITS else match.group(0)


def mask(text: str) -> str:
    """Return `text` with personal data and secrets masked."""
    if not text:
        return text
    for rule, repl in _RULES:
        if repl == "[phone]":
            text = rule.sub(_phone_guard, text)
        else:
            text = rule.sub(repl, text)
    return text
