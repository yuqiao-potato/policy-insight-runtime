from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(slots=True)
class FetchedDocument:
    url: str
    text: str
    content: bytes
    headers: dict[str, str]
    status_code: int = 200


def fetch_document(
    url: str,
    *,
    timeout: float,
    verify_tls: bool = True,
    use_curl_fallback: bool = False,
    use_playwright: bool = False,
    request_headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> FetchedDocument:
    headers = _merged_headers(request_headers)
    if use_playwright:
        return _fetch_with_httpx(
            url,
            timeout=timeout,
            verify_tls=verify_tls,
            headers=headers,
            params=params,
        )

    try:
        return _fetch_with_httpx(
            url,
            timeout=timeout,
            verify_tls=verify_tls,
            headers=headers,
            params=params,
        )
    except Exception as exc:
        if not use_curl_fallback or not _should_fallback_to_curl(exc):
            raise
        return _fetch_with_curl(
            url,
            timeout=timeout,
            verify_tls=verify_tls,
            headers=headers,
            params=params,
        )


def _should_fallback_to_curl(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ),
    )


def fetch_bytes(
    url: str,
    *,
    timeout: float,
    verify_tls: bool = True,
    use_curl_fallback: bool = False,
    use_playwright: bool = False,
    request_headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> FetchedDocument:
    return fetch_document(
        url,
        timeout=timeout,
        verify_tls=verify_tls,
        use_curl_fallback=use_curl_fallback,
        use_playwright=use_playwright,
        request_headers=request_headers,
        params=params,
    )


def _fetch_with_httpx(
    url: str,
    *,
    timeout: float,
    verify_tls: bool,
    headers: dict[str, str],
    params: dict[str, Any] | None,
    ) -> FetchedDocument:
    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
        verify=verify_tls,
        trust_env=False,
    ) as client:
        response = client.get(url, params=params)
        if response.status_code != httpx.codes.NOT_MODIFIED:
            response.raise_for_status()
        return FetchedDocument(
            url=str(response.url),
            text=response.text,
            content=response.content,
            headers={key.lower(): value for key, value in response.headers.items()},
            status_code=int(response.status_code),
        )


def _fetch_with_curl(
    url: str,
    *,
    timeout: float,
    verify_tls: bool,
    headers: dict[str, str],
    params: dict[str, Any] | None,
) -> FetchedDocument:
    command = ["curl", "-L", "--silent", "--show-error", "--max-time", str(timeout)]
    if not verify_tls:
        command.append("--insecure")
    for key, value in headers.items():
        command.extend(["-H", f"{key}: {value}"])
    if params:
        from urllib.parse import urlencode

        url = f"{url}?{urlencode(params)}"
    command.append(url)
    completed = subprocess.run(command, check=True, capture_output=True, text=True)
    return FetchedDocument(
        url=url,
        text=completed.stdout,
        content=completed.stdout.encode(),
        headers={},
        status_code=200,
    )


def _merged_headers(request_headers: dict[str, str] | None) -> dict[str, str]:
    headers = {
        "User-Agent": "policy-runtime-crawler/0.1",
        "Accept": "*/*",
    }
    if request_headers:
        headers.update(request_headers)
    return headers
