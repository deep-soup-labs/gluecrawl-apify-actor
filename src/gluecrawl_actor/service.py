from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, HttpUrl, SecretStr, model_validator

API_BASE_URL = "https://api.gluecrawl.ai"
StatusCallback = Callable[[str], Awaitable[None]]
RowCallback = Callable[[dict[str, Any]], Awaitable[None]]


class FieldDefinition(BaseModel):
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ActorInput(BaseModel):
    mode: Literal["start", "fetch"] = "start"
    url: HttpUrl | None = None
    gluecrawl_api_key: SecretStr = Field(alias="gluecrawlApiKey", min_length=1)
    goal: str | None = Field(default=None, min_length=1)
    fields: list[FieldDefinition] | None = None
    max_pages: int = Field(default=2, alias="maxPages", ge=1, le=100)
    job_id: str | None = Field(default=None, alias="jobId", min_length=1)

    @model_validator(mode="after")
    def validate_mode_inputs(self) -> ActorInput:
        if self.mode == "start":
            if not self.url:
                raise ValueError("Target URL is required in start mode.")
            if bool(self.goal) == bool(self.fields):
                raise ValueError("Provide exactly one of goal or fields in start mode.")
        elif not self.job_id:
            raise ValueError("Gluecrawl job ID is required in fetch mode.")
        return self


class ActorFailure(RuntimeError):
    """A safe, user-facing Actor failure."""


class GluecrawlClient:
    def __init__(
        self, api_key: SecretStr, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=API_BASE_URL,
            headers={"Authorization": f"Bearer {api_key.get_secret_value()}"},
            timeout=httpx.Timeout(30.0),
            transport=transport,
        )

    async def __aenter__(self) -> GluecrawlClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    async def create_job(self, request: ActorInput) -> dict[str, Any]:
        if request.url is None:
            raise AssertionError("start mode requires a URL")
        body: dict[str, Any] = {
            "url": str(request.url),
            "max_pages": request.max_pages,
            "input": (
                {"type": "goal", "value": request.goal}
                if request.goal
                else {
                    "type": "columns",
                    "value": [field.model_dump() for field in request.fields or []],
                }
            ),
        }
        return await self._request("POST", "/v1/jobs", json=body)

    async def get_job(self, job_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/jobs/{job_id}")

    async def get_initial_run(self, job_id: str) -> dict[str, Any] | None:
        response = await self._request("GET", f"/v1/jobs/{job_id}/runs", params={"limit": 1})
        runs = response.get("data", [])
        return runs[0] if runs else None

    async def get_run(self, run_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/runs/{run_id}")

    async def get_items(self, run_id: str) -> list[dict[str, Any]]:
        offset = 0
        rows: list[dict[str, Any]] = []
        while True:
            page = await self._request(
                "GET", f"/v1/runs/{run_id}/items", params={"offset": offset, "limit": 500}
            )
            items = page.get("items", [])
            rows.extend(item["data"] for item in items)
            offset += len(items)
            if offset >= page.get("total", 0) or not items:
                return rows

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        for attempt in range(3):
            try:
                response = await self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise ActorFailure(
                        "Gluecrawl is temporarily unreachable. Please try again."
                    ) from exc
                await asyncio.sleep(2**attempt)
                continue
            if response.status_code >= 500 or response.status_code == 429:
                if attempt < 2:
                    await asyncio.sleep(2**attempt)
                    continue
                raise ActorFailure("Gluecrawl is temporarily unavailable. Please try again.")
            if response.is_error:
                raise ActorFailure(_safe_error(response.status_code))
            return response.json()
        raise AssertionError("unreachable")


def _safe_error(status_code: int) -> str:
    messages = {
        401: "Your Gluecrawl API key is invalid or revoked.",
        402: "Your Gluecrawl account has insufficient credits.",
        409: "Your Gluecrawl account cannot start another job right now.",
        422: "Gluecrawl rejected this extraction request.",
    }
    return messages.get(status_code, "Gluecrawl could not complete this request.")


async def start_extraction(
    request: ActorInput,
    push_row: RowCallback,
    set_status: StatusCallback,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    async with GluecrawlClient(request.gluecrawl_api_key, transport) as client:
        await set_status("Submitting Gluecrawl job")
        job = await client.create_job(request)
        job_id = str(job["id"])
        await push_row({"status": "submitted", "jobId": job_id})
        await set_status(f"Submitted Gluecrawl job {job_id}. Run fetch mode to retrieve results.")
        return job_id


async def fetch_extraction(
    request: ActorInput,
    push_row: RowCallback,
    set_status: StatusCallback,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    if request.job_id is None:
        raise AssertionError("fetch mode requires a job ID")
    job_id = request.job_id
    async with GluecrawlClient(request.gluecrawl_api_key, transport) as client:
        await set_status(f"Checking Gluecrawl job {job_id}")
        job = await client.get_job(job_id)
        if job.get("status") == "failed":
            raise ActorFailure(f"Gluecrawl could not map this page (job {job_id}).")
        run = await client.get_initial_run(job_id)
        if not run:
            await push_row({"status": "pending", "jobId": job_id})
            await set_status(
                "Gluecrawl is still preparing the extraction. Retry fetch mode shortly."
            )
            return 0

        run_id = str(run["id"])
        run = await client.get_run(run_id)
        status = run.get("status")
        if status in {"failed", "cancelled"}:
            raise ActorFailure(f"Gluecrawl could not complete this extraction (run {run_id}).")
        if status != "completed":
            await push_row({"status": "pending", "jobId": job_id, "runId": run_id})
            await set_status("Gluecrawl is still running. Retry fetch mode shortly.")
            return 0

        await set_status("Writing Gluecrawl results to the dataset")
        rows = await client.get_items(run_id)
        if not rows:
            raise ActorFailure(f"Gluecrawl completed with no items (run {run_id}).")
        for row in rows:
            await push_row(row)
        await set_status(f"Finished: wrote {len(rows)} items")
        return len(rows)


async def run_actor(
    request: ActorInput,
    push_row: RowCallback,
    set_status: StatusCallback,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int | str:
    if request.mode == "start":
        return await start_extraction(request, push_row, set_status, transport=transport)
    return await fetch_extraction(request, push_row, set_status, transport=transport)
