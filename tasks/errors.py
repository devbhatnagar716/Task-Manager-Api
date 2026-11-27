"""One consistent error shape for every 4xx/5xx the API returns."""
from django.http import Http404
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


def error_response(code, message, details=None, status=400):
    return Response(
        {"error": {"code": str(code), "message": str(message), "details": details or []}},
        status=status,
    )


def serializer_errors_to_details(errors, prefix=""):
    """Flatten serializer.errors into [{"field": ..., "issue": ...}, ...]."""
    details = []
    if isinstance(errors, dict):
        for field, value in errors.items():
            name = f"{prefix}.{field}" if prefix else str(field)
            details += serializer_errors_to_details(value, name)
    elif isinstance(errors, (list, tuple)):
        for item in errors:
            if isinstance(item, (dict, list, tuple)):
                details += serializer_errors_to_details(item, prefix)
            else:
                details.append({"field": prefix or "non_field_errors", "issue": str(item)})
    else:
        details.append({"field": prefix or "non_field_errors", "issue": str(errors)})
    return details


def validation_response(serializer, status=400, code="VALIDATION_ERROR"):
    return error_response(
        code, "Validation failed", serializer_errors_to_details(serializer.errors), status
    )


def api_exception_handler(exc, context):
    """Safety net so filter/pagination/404/405 errors also use our shape."""
    if isinstance(exc, ValidationError):
        return error_response(
            "VALIDATION_ERROR", "Validation failed", serializer_errors_to_details(exc.detail), 400
        )
    if isinstance(exc, (NotFound, Http404)):
        return error_response("NOT_FOUND", "Not found", [], 404)
    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # real 500s stay 500s
    code = exc.default_code.upper() if isinstance(exc, APIException) else "ERROR"
    message = str(exc.detail) if isinstance(exc, APIException) else "Error"
    return error_response(code, message, [], response.status_code)
