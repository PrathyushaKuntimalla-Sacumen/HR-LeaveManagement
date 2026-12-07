"""Stage 1: app boots, docs are served, and errors share one body shape."""

from __future__ import annotations

from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.errors import ConflictError, DomainError
from app.schemas import LeaveRequestCreate


class _Payload(BaseModel):
    count: int


def test_docs_page_is_served(client: TestClient) -> None:
    response = client.get("/docs")
    assert response.status_code == 200
    assert "swagger-ui" in response.text


def test_openapi_schema_is_served(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "LeaveFlow"


def test_openapi_lists_the_implemented_paths(client: TestClient) -> None:
    """A router that is written but never included would otherwise pass silently."""
    schema = client.get("/openapi.json").json()

    assert set(schema["paths"]) == {
        "/employees",
        "/employees/{employee_id}",
        "/employees/{employee_id}/balances",
        "/leave-types",
        "/leave-types/{leave_type_id}",
        "/holidays",
        "/holidays/{holiday_id}",
        "/leave-requests",
        "/leave-requests/{request_id}",
        "/leave-requests/{request_id}/approve",
        "/leave-requests/{request_id}/reject",
        "/leave-requests/{request_id}/cancel",
    }

def test_domain_error_serialises_detail_and_code(app) -> None:
    @app.get("/_test_conflict")
    def _raise() -> None:
        raise ConflictError("something is in use", code="RESOURCE_IN_USE")

    with TestClient(app) as client:
        response = client.get("/_test_conflict")

    assert response.status_code == 409
    assert response.json() == {
        "detail": "something is in use",
        "code": "RESOURCE_IN_USE",
    }


def test_validation_error_keeps_field_errors_with_code(app) -> None:
    @app.post("/_test_validation")
    def _accept(payload: _Payload) -> dict[str, int]:
        return {"count": payload.count}

    with TestClient(app) as client:
        response = client.post("/_test_validation", json={"count": "not-a-number"})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["detail"][0]["loc"] == ["body", "count"]


def test_cross_field_validator_failure_is_422_not_500(app) -> None:
    """A ``model_validator`` puts a ValueError and raw dates in ``ctx``/``input``.

    Neither is JSON-serialisable, so before the ``jsonable_encoder`` fix in
    ``app/errors.py`` this response was a 500. The body is still a validation
    error, with ``loc`` pointing at the model rather than a field.
    """
    from datetime import date

    @app.post("/_test_cross_field")
    def _accept(payload: LeaveRequestCreate) -> dict[str, int]:
        return {"days": 0}

    with TestClient(app) as client:
        response = client.post(
            "/_test_cross_field",
            json={
                "leave_type_id": 1,
                "start_date": date(2026, 3, 10).isoformat(),
                "end_date": date(2026, 3, 9).isoformat(),
            },
        )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["detail"][0]["type"] == "value_error"
    assert "end_date must be on or after start_date" in body["detail"][0]["msg"]


def test_domain_error_defaults() -> None:
    error = DomainError("boom")
    assert error.status_code == 400
    assert error.code == "DOMAIN_ERROR"
