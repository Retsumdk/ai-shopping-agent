"""The browser bridge: JSON in, JSON out, over the same router table.

The public demo runs this package inside Pyodide, where there is no HTTP server
to call. The page hands a request to :func:`answer` and gets the same status and
body the FastAPI routes would have produced, because both go through
``dispatch()`` and neither re-implements a rule.
"""

from __future__ import annotations

import json
from typing import Any

from .dispatch import dispatch, forget_passport
from .missions import MissionService

_SERVICE: MissionService | None = None


def service() -> MissionService:
    """One mission service for the life of the page, as the server keeps one."""
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = MissionService()
    return _SERVICE


def reset() -> None:
    """Forget the held mission — used by tests and by the page's *start again*."""
    global _SERVICE
    _SERVICE = None
    forget_passport()


def _json(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def answer(request_json: str) -> str:
    """Answer one request: ``{"method","path","query","body"}`` → ``{"status","body"}``.

    Anything the engine cannot serialise (a Decimal, a date, an id object) is
    written as its string, which is what the HTTP response carries too.
    """
    request = json.loads(request_json) if request_json else {}
    status, body = dispatch(
        service(),
        str(request.get("method", "GET")),
        str(request.get("path", "/")),
        {str(key): str(value) for key, value in (request.get("query") or {}).items()},
        request.get("body") or {},
    )
    return json.dumps({"status": status, "body": _json(body)}, ensure_ascii=False)
