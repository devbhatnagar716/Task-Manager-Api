"""In-memory idempotency store: {key: {"body": fingerprint, "response": {...}}}"""
import json

from rest_framework.response import Response

from .errors import error_response

_STORE = {}


def run_idempotent(request, handler):
    key = request.headers.get("Idempotency-Key")
    if not key:
        return handler()

    fingerprint = {
        "path": request.path,
        "body": json.dumps(request.data, sort_keys=True, default=str),
    }
    entry = _STORE.get(key)
    if entry is not None:
        if entry["body"] == fingerprint:
            return Response(entry["response"]["data"], status=entry["response"]["status"])
        return error_response(
            "IDEMPOTENCY_KEY_REUSED",
            "Idempotency-Key was already used with a different request",
            [{"field": "Idempotency-Key", "issue": "already used with a different request body"}],
            422,
        )

    response = handler()
    if 200 <= response.status_code < 300:  # only successes are remembered
        _STORE[key] = {
            "body": fingerprint,
            "response": {"data": response.data, "status": response.status_code},
        }
    return response
