# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.core.config import settings


class OpenProjectClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        timeout: float = 10.0,
        max_retries: int = 2,
        session_cookie: str | None = None,
    ) -> None:
        """``session_cookie`` acts as the user it belongs to; no token is sent then."""
        self._base_url = (base_url or settings.openproject_url).rstrip("/")
        self._api_token = api_token or settings.openproject_api_token
        self._timeout = timeout
        self._max_retries = max_retries
        identity: dict[str, Any] = {"auth": ("apikey", self._api_token)}
        if session_cookie is not None:
            identity = {
                "headers": {
                    "Cookie": f"{settings.openproject_session_cookie}={session_cookie}",
                    # OpenProject takes writes from a session only as same-origin.
                    "X-Requested-With": "XMLHttpRequest",
                    "Sec-Fetch-Site": "same-origin",
                }
            }
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(self._timeout),
            **identity,
        )

    async def get(self, path: str, params: dict | None = None) -> dict:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: dict) -> dict:
        return await self._request("POST", path, json=body)

    async def write(self, method: str, path: str, body: dict | None = None) -> dict:
        """Change project data. Sent once: a lost reply doesn't mean a lost write."""
        return await self._request(method, path, retries=0, json=body or {})

    async def _request(
        self, method: str, path: str, retries: int | None = None, **kwargs: object
    ) -> dict:
        max_retries = self._max_retries if retries is None else retries
        for attempt in range(max_retries + 1):
            try:
                response = await self._client.request(method, path, **kwargs)
            except httpx.TimeoutException as exc:
                raise exceptions.OpenProjectAPIError(
                    status_code=0,
                    response_body="",
                    message="OpenProject API request timed out",
                ) from exc
            except httpx.TransportError as exc:
                raise exceptions.OpenProjectAPIError(
                    status_code=0,
                    response_body="",
                    message="OpenProject API is unreachable",
                ) from exc

            if response.status_code == 401:
                raise exceptions.OpenProjectAuthError(
                    f"Authentication failed for {path}"
                )

            if response.status_code >= 500 and attempt < max_retries:
                await asyncio.sleep(2**attempt)
                continue

            if response.status_code >= 400:
                raise exceptions.OpenProjectAPIError(
                    status_code=response.status_code,
                    response_body=response.text,
                )

            if response.status_code == 204:
                return {}

            try:
                return response.json()
            except ValueError as exc:
                raise exceptions.OpenProjectAPIError(
                    status_code=response.status_code,
                    response_body=response.text,
                    message="OpenProject API returned invalid JSON",
                ) from exc

        raise AssertionError("unreachable: the final attempt always returns or raises")

    async def close(self) -> None:
        await self._client.aclose()


@asynccontextmanager
async def client_for_token(
    api_token: str | None,
    default_client: OpenProjectClient,
) -> AsyncIterator[OpenProjectClient]:
    """Yield a client scoped to ``api_token``, or ``default_client`` if none."""
    if api_token is None:
        yield default_client
        return

    scoped_client = OpenProjectClient(api_token=api_token)
    try:
        yield scoped_client
    finally:
        await scoped_client.close()
