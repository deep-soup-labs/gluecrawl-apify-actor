from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from gluecrawl_actor.service import (
    ActorFailure,
    ActorInput,
    GluecrawlClient,
    fetch_extraction,
    run_actor,
    start_extraction,
)


def valid_input(**overrides: Any) -> dict[str, Any]:
    return {
        "url": "https://books.toscrape.com/catalogue/category/books/travel_2/index.html",
        "gluecrawlApiKey": "glue_test_secret",
        "goal": "Extract title and price",
        **overrides,
    }


def test_input_requires_exactly_one_definition() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        ActorInput.model_validate(valid_input(fields=[{"name": "title", "description": "Title"}]))
    with pytest.raises(ValidationError, match="exactly one"):
        ActorInput.model_validate(valid_input(goal=None))


def test_fetch_mode_requires_a_job_id_but_not_extraction_inputs() -> None:
    with pytest.raises(ValidationError, match="job ID"):
        ActorInput.model_validate({"mode": "fetch", "gluecrawlApiKey": "glue_test_secret"})
    request = ActorInput.model_validate(
        {"mode": "fetch", "gluecrawlApiKey": "glue_test_secret", "jobId": "job-1"}
    )
    assert request.job_id == "job-1"


def test_input_defaults_max_pages_and_accepts_fields() -> None:
    request = ActorInput.model_validate(
        valid_input(goal=None, fields=[{"name": "title", "description": "Book title"}])
    )
    assert request.max_pages == 2
    assert request.fields[0].name == "title"


@pytest.mark.asyncio
async def test_fields_are_forwarded_as_gluecrawl_columns() -> None:
    seen: list[dict[str, Any]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(201, json={"id": "job-1"})

    request = ActorInput.model_validate(
        valid_input(goal=None, fields=[{"name": "title", "description": "Book title"}])
    )
    async with GluecrawlClient(request.gluecrawl_api_key, httpx.MockTransport(handler)) as client:
        await client.create_job(request)

    assert seen[0]["input"] == {
        "type": "columns",
        "value": [{"name": "title", "description": "Book title"}],
    }


@pytest.mark.asyncio
async def test_start_submits_a_job_and_exits_with_a_receipt() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "POST"
        assert request.url.path == "/v1/jobs"
        return httpx.Response(201, json={"id": "job-1"})

    rows: list[dict[str, Any]] = []
    statuses: list[str] = []

    async def push(row: dict[str, Any]) -> None:
        rows.append(row)

    async def status(message: str) -> None:
        statuses.append(message)

    job_id = await start_extraction(
        ActorInput.model_validate(valid_input()),
        push,
        status,
        transport=httpx.MockTransport(handler),
    )

    assert job_id == "job-1"
    assert rows == [{"status": "submitted", "jobId": "job-1"}]
    assert len(seen) == 1
    assert "Submitted Gluecrawl job job-1" in statuses[-1]


@pytest.mark.asyncio
async def test_fetch_completed_run_writes_all_item_pages() -> None:
    requests: list[httpx.Request] = []
    job_reads = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal job_reads
        requests.append(request)
        if request.url.path == "/v1/jobs/job-1" and request.method == "GET":
            job_reads += 1
            return httpx.Response(200, json={"id": "job-1", "status": "ready"})
        if request.url.path == "/v1/jobs/job-1/runs":
            return httpx.Response(200, json={"data": [{"id": "run-1"}], "total": 1})
        if request.url.path == "/v1/runs/run-1":
            return httpx.Response(200, json={"id": "run-1", "status": "completed"})
        if request.url.path == "/v1/runs/run-1/items":
            offset = request.url.params["offset"]
            if offset == "0":
                return httpx.Response(
                    200,
                    json={
                        "items": [{"data": {"title": "A"}}, {"data": {"title": "B"}}],
                        "total": 3,
                    },
                )
            return httpx.Response(200, json={"items": [{"data": {"title": "C"}}], "total": 3})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    rows: list[dict[str, Any]] = []
    statuses: list[str] = []

    async def push(row: dict[str, Any]) -> None:
        rows.append(row)

    async def status(message: str) -> None:
        statuses.append(message)

    count = await fetch_extraction(
        ActorInput.model_validate(
            {"mode": "fetch", "gluecrawlApiKey": "glue_test_secret", "jobId": "job-1"}
        ),
        push,
        status,
        transport=httpx.MockTransport(handler),
    )

    assert count == 3
    assert rows == [{"title": "A"}, {"title": "B"}, {"title": "C"}]
    assert "Finished: wrote 3 items" in statuses
    assert job_reads == 1
    assert all("glue_test_secret" not in str(request.headers) for request in requests)


@pytest.mark.asyncio
async def test_zero_item_completion_fails() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        responses = {
            ("POST", "/v1/jobs"): {"id": "job-1"},
            ("GET", "/v1/jobs/job-1"): {"status": "ready"},
            ("GET", "/v1/jobs/job-1/runs"): {"data": [{"id": "run-1"}]},
            ("GET", "/v1/runs/run-1"): {"status": "completed"},
            ("GET", "/v1/runs/run-1/items"): {"items": [], "total": 0},
        }
        status_code = 200 if request.method == "GET" else 201
        return httpx.Response(status_code, json=responses[(request.method, request.url.path)])

    async def noop(_: Any) -> None:
        return None

    with pytest.raises(ActorFailure, match="no items"):
        await fetch_extraction(
            ActorInput.model_validate(
                {"mode": "fetch", "gluecrawlApiKey": "glue_test_secret", "jobId": "job-1"}
            ),
            noop,
            noop,
            transport=httpx.MockTransport(handler),
        )


@pytest.mark.asyncio
async def test_auth_errors_are_safe_and_do_not_echo_response_body() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "secret upstream detail"}})

    async def noop(_: Any) -> None:
        return None

    with pytest.raises(ActorFailure, match="invalid or revoked") as error:
        await run_actor(
            ActorInput.model_validate(valid_input()),
            noop,
            noop,
            transport=httpx.MockTransport(handler),
        )
    assert "secret upstream detail" not in str(error.value)


@pytest.mark.asyncio
async def test_fetch_pending_writes_a_retry_receipt_without_waiting() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        responses = {
            ("GET", "/v1/jobs/job-1"): {"status": "running"},
            ("GET", "/v1/jobs/job-1/runs"): {"data": [{"id": "run-1"}]},
            ("GET", "/v1/runs/run-1"): {"status": "running"},
        }
        return httpx.Response(200, json=responses[(request.method, request.url.path)])

    rows: list[dict[str, Any]] = []
    statuses: list[str] = []

    async def push(row: dict[str, Any]) -> None:
        rows.append(row)

    async def status(message: str) -> None:
        statuses.append(message)

    count = await fetch_extraction(
        ActorInput.model_validate(
            {"mode": "fetch", "gluecrawlApiKey": "glue_test_secret", "jobId": "job-1"}
        ),
        push,
        status,
        transport=httpx.MockTransport(handler),
    )

    assert count == 0
    assert rows == [{"status": "pending", "jobId": "job-1", "runId": "run-1"}]
    assert "still running" in statuses[-1]


@pytest.mark.asyncio
async def test_transient_server_error_retries_before_succeeding() -> None:
    attempts = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"id": "job-1", "status": "ready"})

    request = ActorInput.model_validate(valid_input())
    async with GluecrawlClient(request.gluecrawl_api_key, httpx.MockTransport(handler)) as client:
        assert (await client.get_job("job-1"))["status"] == "ready"
    assert attempts == 3
