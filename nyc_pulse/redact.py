"""A safety net for logs: the values of our secret settings never get printed.

Our own code already avoids logging keys. But libraries put addresses in their error
texts, and some services want the key inside the address. So every log line passes
through here, tracebacks included.
"""

import logging
import os
from urllib.parse import quote, quote_plus

SECRET_NAMES = ("KEY", "TOKEN", "PASSWORD", "SECRET")
SHORTEST_SECRET = 6  # hiding something like "1" would only garble the log


def secret_values() -> list[str]:
    values = {value.strip() for name, value in os.environ.items() if name.upper().endswith(SECRET_NAMES)}
    return sorted((value for value in values if len(value) >= SHORTEST_SECRET), key=len, reverse=True)


def redact(text: str) -> str:
    for value in secret_values():
        for spelling in {value, quote(value, safe=""), quote_plus(value)}:  # also as written inside an address
            text = text.replace(spelling, "[hidden]")
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
