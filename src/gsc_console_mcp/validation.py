"""Shared input checks before dispatching a Google request."""

from urllib.parse import urlsplit


def is_http_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
        _ = parts.port  # Access triggers port syntax/range validation.
        return (
            parts.scheme in ("http", "https")
            and bool(parts.hostname)
            and not any(c.isspace() for c in value)
        )
    except ValueError:
        return False
