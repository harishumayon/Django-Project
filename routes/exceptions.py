from typing import Any

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler


class PlannerError(Exception):
    """An expected failure that maps directly to a structured API error."""

    def __init__(self, code: str, message: str, http_status: int, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details


def _error_response(
    code: str, message: str, http_status: int, details: Any = None, headers=None
) -> Response:
    error = {"code": code, "message": message, "details": details or {}}
    return Response({"error": error}, status=http_status, headers=headers)


def api_exception_handler(exc: Exception, context: dict) -> Response | None:
    if isinstance(exc, PlannerError):
        return _error_response(exc.code, exc.message, exc.http_status, exc.details)

    response = exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ValidationError):
        return _error_response(
            "validation_error",
            "The request is invalid.",
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
    code = exc.default_code if isinstance(exc, APIException) else "error"
    message = str(response.data.get("detail", exc))
    headers = {"Allow": response["Allow"]} if response.has_header("Allow") else None
    return _error_response(code, message, response.status_code, headers=headers)
