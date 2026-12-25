"""Tool-boundary error conversion (spec: tool execution errors).

The MCP spec says failures a model can act on — API errors, gate
refusals, bad input — must come back as ``isError:true`` tool results
with actionable text, not as protocol errors or opaque crashes. The SDK
converts ``ToolError`` faithfully but wraps anything else as a generic
"Error executing tool" crash that loses the message, so every tool is
wrapped with :func:`guarded`, which converts our exception classes into
``ToolError`` with the original (already actionable) text.
"""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable, Coroutine

from mcp.server.mcpserver.exceptions import ToolError

from .auth import AuthConfigError, ConfirmationRequiredError, WriteGateError
from .client import GscApiError

_CONVERTIBLE = (GscApiError, AuthConfigError, WriteGateError, ConfirmationRequiredError, ValueError)


def guarded(fn: Callable[..., Coroutine[Any, Any, Any]]) -> Callable[..., Coroutine[Any, Any, Any]]:
    """Wrap an async tool body: known failure types become ToolError(text)."""

    @wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except ToolError:
            raise
        except _CONVERTIBLE as exc:
            raise ToolError(str(exc)) from exc

    return wrapper
