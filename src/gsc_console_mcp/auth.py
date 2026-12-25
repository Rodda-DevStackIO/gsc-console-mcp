"""Service-account authentication and write-safety gates.

v1 is service-account only (spec §Goals 4): tokens are minted from the
JSON key named by ``GSC_CREDENTIALS_PATH``. Reads use the readonly
scope; writes use the full ``webmasters`` scope. Mutating tools must
call :func:`require_write` before any client call; deletes need the
stricter destructive flag even for ``dry_run`` previews.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from google.oauth2 import service_account

if TYPE_CHECKING:  # pragma: no cover
    import google.oauth2.service_account

READONLY_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
WRITE_SCOPE = "https://www.googleapis.com/auth/webmasters"

CREDENTIALS_ENV = "GSC_CREDENTIALS_PATH"
WRITE_FLAG_ENV = "GSC_ALLOW_WRITE"
DESTRUCTIVE_FLAG_ENV = "GSC_ALLOW_DESTRUCTIVE"

_TRUTHY = {"1", "true"}


class AuthConfigError(Exception):
    """Credentials are missing or unusable; message names the fix."""


class WriteGateError(Exception):
    """A mutating tool was called without the required env gate(s)."""


class ConfirmationRequiredError(Exception):
    """A mutating tool was called without per-action user approval.

    The env flags are the operator's capability switch for the session;
    ``confirm=true`` on the call records that the user approved THIS
    action after the agent asked. Without it the action does not happen —
    the human decision is the gate.
    """


def env_flag(name: str) -> bool:
    """True iff the env var holds one of {"1", "true"} (case-insensitive)."""
    return (os.environ.get(name) or "").strip().lower() in _TRUTHY


def require_write(destructive: bool = False) -> None:
    """Gate mutating tools. Raises WriteGateError unless the env gate(s) are set.

    ``destructive=True`` additionally requires ``GSC_ALLOW_DESTRUCTIVE=true``
    — including for dry-run previews (design §Goals 4, builder-check call).
    """
    if not env_flag(WRITE_FLAG_ENV):
        raise WriteGateError(
            f"Refusing to run: set {WRITE_FLAG_ENV}=true to enable write tools."
        )
    if destructive and not env_flag(DESTRUCTIVE_FLAG_ENV):
        raise WriteGateError(
            f"Refusing to run: destructive operation requires "
            f"{DESTRUCTIVE_FLAG_ENV}=true (dry-run previews included)."
        )


def require_confirm(confirm: bool, action: str, target: str) -> None:
    """Per-action user-approval gate for mutating tools (non-dry_run only).

    Raises ConfirmationRequiredError with ask-first instructions unless the
    caller passes confirm=True — which should only happen after the agent
    asked the user and they approved.
    """
    if not confirm:
        raise ConfirmationRequiredError(
            f"Refusing to execute: {action} on {target} is a WRITE/DESTRUCTIVE action. "
            "Ask the user for explicit permission first, then call again with "
            "confirm=true only after they approve. (Use dry_run=true to preview "
            "the exact request without acting.)"
        )


def load_credentials(path: str | None, *, write: bool) -> "google.oauth2.service_account.Credentials":
    """Load service-account credentials with readonly or full scope.

    Raises AuthConfigError with a fix-it message when the path is missing,
    unset, or the file cannot be parsed as a service-account key.
    """
    source = path or os.environ.get(CREDENTIALS_ENV) or ""
    if not source:
        raise AuthConfigError(
            f"No credentials path. Set {CREDENTIALS_ENV} to your "
            "service-account JSON key file (GSC → Settings → Users → "
            "Service accounts → Add user, then Keys → Add key → JSON)."
        )
    scopes = [WRITE_SCOPE] if write else [READONLY_SCOPE]
    try:
        creds = service_account.Credentials.from_service_account_file(source, scopes=scopes)
    except FileNotFoundError:
        raise AuthConfigError(f"Credentials file not found: {source!r}") from None
    except OSError as exc:
        raise AuthConfigError(
            f"Cannot read service-account key. Set {CREDENTIALS_ENV} to a readable JSON file."
        ) from exc
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        # Non-object JSON can fail inside google-auth when it reads mapping keys.
        raise AuthConfigError(
            f"Cannot parse service-account key. Set {CREDENTIALS_ENV} to a valid JSON key file."
        ) from exc
    return creds


def bearer_header(creds: "google.auth.credentials.Credentials") -> dict[str, str]:
    """Return an Authorization header, refreshing the token when expired."""
    import google.auth.transport.requests

    if not creds.valid:
        creds.refresh(google.auth.transport.requests.Request())
    return {"Authorization": f"Bearer {creds.token}"}
