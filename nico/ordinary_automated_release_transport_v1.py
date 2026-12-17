"""Bounded GitHub Actions GET transport for Ordinary release review.

Only a reviewed host outside the PR may supply an already-authenticated,
NICO-scoped read token and create a reader for one review. This module
does not establish repository installation scope, trust or publication
authority. It is not registered on any route and is not a publisher.
"""
from collections.abc import Callable
from http.client import HTTPException, HTTPSConnection
import json
from re import fullmatch
from ssl import create_default_context
from time import monotonic

from .ordinary_automated_release_github_v1 import API_PATH

_HOST = "api.github.com"
_ID = r"[1-9][0-9]{0,19}"
_PATH = (
    rf"{API_PATH}/(?:actions/runs/{_ID}"
    rf"(?:/attempts/{_ID}/jobs\?per_page=100&page=(?:[1-9]|10))?"
    rf"|check-runs/{_ID})"
)
_MAX_BODY = 2 * 1024 * 1024
_MAX_CALLS = 512
_TOTAL_SECONDS = 45.0
_IO_SECONDS = 3.0
_CHUNK_BYTES = 64 * 1024


def _denied() -> ValueError:
    return ValueError("protected GitHub evidence read unavailable")


def _unique_object(items):
    value = {}
    for key, item in items:
        if key in value:
            raise _denied()
        value[key] = item
    return value


def _reject_constant(_):
    raise _denied()


def make_review_github_get(read_token: str) -> Callable[[str], dict]:
    """Return a single-review reader; never use PR input for the token.

    Does not follow redirects, retry, use a proxy, perform mutations, or
    return provider errors. Socket timeouts bound waits; an expired review
    is discarded, not treated as proof of a preemptive cancellation.
    """
    if (type(read_token) is not str or not 1 <= len(read_token) <= 4096
            or fullmatch(r"[A-Za-z0-9._~+/=-]+", read_token) is None):
        raise _denied()
    tls = create_default_context()
    deadline = monotonic() + _TOTAL_SECONDS
    remaining_calls = _MAX_CALLS

    def time_left() -> float:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise _denied()
        return remaining

    def get_object(path: str) -> dict:
        nonlocal remaining_calls
        if (type(path) is not str or len(path) > 180
                or fullmatch(_PATH, path) is None or remaining_calls <= 0):
            raise _denied()
        remaining_calls -= 1
        connection = HTTPSConnection(_HOST, timeout=min(_IO_SECONDS, time_left()), context=tls)
        try:
            connection.request("GET", path, headers={
                "Accept": "application/vnd.github+json",
                "Accept-Encoding": "identity",
                "Authorization": "Bearer " + read_token,
                "User-Agent": "NICO-Ordinary-Release-Review",
                "X-GitHub-Api-Version": "2022-11-28",
            })
            time_left()
            with connection.getresponse() as response:
                if (response.status != 200
                        or response.headers.get_content_type() != "application/json"
                        or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                    raise _denied()
                length = response.getheader("Content-Length")
                if length is not None and (
                    fullmatch(r"[0-9]{1,10}", length) is None or int(length) > _MAX_BODY
                ):
                    raise _denied()
                payload = bytearray()
                while True:
                    time_left()
                    chunk = response.read1(min(_CHUNK_BYTES, _MAX_BODY + 1 - len(payload)))
                    if not chunk:
                        break
                    payload.extend(chunk)
                    if len(payload) > _MAX_BODY:
                        raise _denied()
                if length is not None and len(payload) != int(length):
                    raise _denied()
            time_left()
            result = json.loads(payload.decode("utf-8", errors="strict"),
                                object_pairs_hook=_unique_object, parse_constant=_reject_constant)
            if type(result) is not dict:
                raise _denied()
            time_left()
            return result
        except (HTTPException, OSError, ValueError, RecursionError):
            raise _denied() from None
        finally:
            connection.close()

    return get_object
