from __future__ import annotations

import re

_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_SECRET = re.compile(r"(?i)(token|cookie|authorization|password|passwd|secret)=([^\s&]+)")
_SECRET_HEADER = re.compile(
    r"(?im)\b(authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+"
)
_HOME_PATH = re.compile(r"(?i)(?:[A-Z]:\\Users\\|/home/)[^\\/\s]+")


def sanitize_technical_text(value: str) -> str:
    value = _URL.sub("[URL omitida]", value)
    value = _SECRET_HEADER.sub(r"\1: [REDACTED]", value)
    value = _SECRET.sub(r"\1=[REDACTED]", value)
    return _HOME_PATH.sub("[diretório pessoal]", value)
