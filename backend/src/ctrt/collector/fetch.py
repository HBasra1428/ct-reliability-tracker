"""Fetch the GTFS-RT snapshot. Outcomes are values, never exceptions."""

from dataclasses import dataclass

import httpx
from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2 as pb


@dataclass
class FetchResult:
    ok: bool
    http_status: int | None = None
    wire_bytes: int = 0  # bytes actually downloaded (after any gzip)
    message: pb.FeedMessage | None = None  # None on failure and on 304
    not_modified: bool = False
    error: str | None = None


class Fetcher:
    """One reused ``httpx.Client`` with conditional GET (ETag / Last-Modified) and gzip."""

    def __init__(self, url: str, user_agent: str, timeout: float, transport=None):
        self.url = url
        self.client = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip"},
        )
        self._validators: dict[str, str] = {}

    def fetch(self) -> FetchResult:
        try:
            with self.client.stream("GET", self.url, headers=self._validators) as resp:
                body = resp.read()
                status, wire = resp.status_code, resp.num_bytes_downloaded
                headers = resp.headers
        except httpx.HTTPError as exc:
            return FetchResult(False, error=f"{type(exc).__name__}: {exc}"[:200])
        if status == 304:
            return FetchResult(True, status, wire, not_modified=True)
        if status != 200:
            return FetchResult(False, status, wire, error=f"http {status}")
        if not body:
            return FetchResult(False, status, wire, error="empty body")
        msg = pb.FeedMessage()
        try:
            msg.ParseFromString(body)
        except DecodeError as exc:
            return FetchResult(False, status, wire, error=f"decode error: {exc}"[:200])
        self._validators = {
            k: headers[h]
            for h, k in (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since"))
            if h in headers
        }
        return FetchResult(True, status, wire, message=msg)

    def close(self) -> None:
        self.client.close()
