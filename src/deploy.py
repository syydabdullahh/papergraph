"""Serve the validated public snapshot through one Uvicorn worker."""

import asyncio
import logging
import os
import re
from functools import partial
from http import HTTPStatus
from time import monotonic

from .graph_explorer import GraphExplorer, StaleAuthorityError
from .graph_schema import GraphValidationError
from .query_engine import EntityNotFoundError, QueryInputError
from .run_explorer import (
    INSTANCE_HEADER, MAX_BODY, ROOT, WEB, ExplorerHTTP,
    Response, error_response, post_length,
)
from .run_queries import REVIEW_PATH
from .verify_release import verify_release

LOG = logging.getLogger("uvicorn.error")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
PUBLIC_HOST = re.compile(rb"([a-zA-Z0-9.-]{1,253})(?::([0-9]{1,5}))?")
EXPENSIVE = frozenset({
    "/api/query", "/api/export", "/api/analytics", "/api/evidence",
})


def allowed_hosts() -> frozenset[str]:
    extra = os.environ.get("PAPERGRAPH_ALLOWED_HOSTS", "")
    render = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")
    hosts = {host.strip().lower() for host in (*extra.split(","), render) if host.strip()}
    if not hosts and not os.environ.get("RENDER"):
        hosts = {"127.0.0.1", "localhost"}
    if not hosts or any(len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in host.split("."))
                        for host in hosts):
        raise ValueError("Configure exact PaperGraph hostnames.")
    return frozenset(hosts)


def _open_snapshot() -> ExplorerHTTP:
    verify_release(ROOT)
    return ExplorerHTTP(GraphExplorer.open(ROOT, ROOT / REVIEW_PATH), WEB)


def _header(headers, name: bytes) -> bytes | None:
    values = [value for key, value in headers if key == name]
    if len(values) > 1:
        raise QueryInputError("Send one value for each required HTTP header.")
    return values[0] if values else None


def _problem(status: HTTPStatus, message: str) -> Response:
    return Response.json(status, {"error": message})


class ProductionApp:
    def __init__(self, hosts: frozenset[str], *, load_snapshot=_open_snapshot, body_timeout: float = 5,
                 queue_timeout: float = 2, queue_size: int = 12, burst: int = 36, refill: int = 12):
        self.hosts = hosts
        self.load_snapshot = load_snapshot
        self.body_timeout = body_timeout
        self.queue_timeout = queue_timeout
        self.queue_size = queue_size
        self.burst = burst
        self.refill = refill
        self.service: ExplorerHTTP | None = None
        self.graph_slot = asyncio.Lock()
        self.graph_task: asyncio.Task | None = None
        self.graph_requests = 0
        self.active_requests = 0
        self.body_readers = 0
        self.tokens = float(burst)
        self.token_time = monotonic()

    def _valid_host(self, headers) -> bool:
        hosts = [value for name, value in headers if name == b"host"]
        match = PUBLIC_HOST.fullmatch(hosts[0]) if len(hosts) == 1 else None
        if match is None:
            return False
        name, port = match.groups()
        return name.decode("ascii").lower() in self.hosts and (port is None or 0 < int(port) <= 65535)

    async def _lifespan(self, receive, send) -> None:
        await receive()
        try:
            self.service = await asyncio.to_thread(self.load_snapshot)
        except Exception:
            await send({"type": "lifespan.startup.failed", "message": "PaperGraph snapshot validation failed."})
            return
        await send({"type": "lifespan.startup.complete"})
        await receive()
        self.service = None
        if self.graph_task is not None:
            await asyncio.shield(self.graph_task)
        await send({"type": "lifespan.shutdown.complete"})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope["type"] != "http":
            return
        try:
            headers = scope["headers"]
            if not self._valid_host(headers):
                response = _problem(HTTPStatus.MISDIRECTED_REQUEST, "Use an approved PaperGraph hostname.")
            else:
                response = await self._request(scope, headers, receive)
        except (QueryInputError, UnicodeError, StaleAuthorityError) as exc:
            response = error_response(exc, public=True)
        except Exception:
            LOG.error("PaperGraph could not complete an HTTP request.")
            response = _problem(HTTPStatus.INTERNAL_SERVER_ERROR, "PaperGraph could not complete the request.")

        instance = self.service.instance if self.service is not None else None
        headers = response.headers(instance if scope["path"] != "/healthz" else None)
        if response.status in {HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE}:
            headers["Retry-After"] = "1"
        if response.status >= HTTPStatus.BAD_REQUEST:
            headers["Connection"] = "close"
        await send({"type": "http.response.start", "status": int(response.status),
                    "headers": [(name.lower().encode("ascii"), value.encode("ascii"))
                                for name, value in headers.items()]})
        await send({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else response.body})

    async def _request(self, scope, headers, receive) -> Response:
        raw_path = scope.get("raw_path") or scope["path"].encode("ascii")
        query = scope["query_string"]
        if len(raw_path) + len(query) > 8192:
            return _problem(HTTPStatus.REQUEST_URI_TOO_LONG, "PaperGraph request URL is too long.")
        path = raw_path.decode("ascii")
        method = scope["method"]
        if method not in {"GET", "HEAD", "POST"}:
            return _problem(HTTPStatus.METHOD_NOT_ALLOWED, "Unsupported HTTP method.")

        length = _header(headers, b"content-length")
        transfer = _header(headers, b"transfer-encoding")
        if transfer is not None or method != "POST" and length not in (None, b"0"):
            raise QueryInputError("Unsupported request body framing.")
        service = self.service
        if path == "/healthz" and method in {"GET", "HEAD"}:
            if service is not None:
                try:
                    service.explorer.assert_current()
                except StaleAuthorityError:
                    pass
                else:
                    return Response.json(HTTPStatus.OK, {"status": "ready"})
            return _problem(HTTPStatus.SERVICE_UNAVAILABLE, "PaperGraph snapshot is unavailable.")
        if service is None or self.active_requests >= 32:
            return _problem(HTTPStatus.SERVICE_UNAVAILABLE, "PaperGraph is busy. Retry shortly.")
        self.active_requests += 1
        try:
            return await self._route(service, method, path, query, headers, length, receive)
        finally:
            self.active_requests -= 1

    async def _route(self, service, method, path, query, headers, length, receive) -> Response:
        instance = _header(headers, INSTANCE_HEADER.lower().encode("ascii"))
        expected = instance.decode("ascii") if instance is not None else None
        if method == "POST":
            if path not in service.operations:
                raise EntityNotFoundError("Unknown endpoint")
            content_type = (_header(headers, b"content-type") or b"").partition(b";")[0].strip().lower()
            length = post_length((length or b"").decode("ascii"), content_type.decode("ascii"))
            if self.body_readers >= 8:
                return _problem(HTTPStatus.SERVICE_UNAVAILABLE, "PaperGraph is receiving too many requests.")
            self.body_readers += 1
            try:
                body = await self._read_body(receive, length)
            except TimeoutError:
                return _problem(HTTPStatus.REQUEST_TIMEOUT, "PaperGraph request body deadline exceeded.")
            finally:
                self.body_readers -= 1
            operation = partial(service.post, path, body, expected)
        else:
            operation = partial(service.get, path, query.decode("ascii"), expected, public=True)
        if path.startswith("/api/"):
            return await self._graph_response(path, operation)
        return await asyncio.to_thread(self._dispatch, operation)

    async def _read_body(self, receive, length: int) -> bytes:
        body = bytearray()
        async with asyncio.timeout(self.body_timeout):
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    raise QueryInputError("The request body is incomplete")
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > length or len(body) + len(chunk) > MAX_BODY:
                    raise QueryInputError("The request body exceeds the size limit")
                body.extend(chunk)
                if not message.get("more_body", False):
                    break
        if len(body) != length:
            raise QueryInputError("The request body is incomplete")
        return bytes(body)

    def _take_token(self) -> bool:
        now = monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.token_time) * self.refill)
        self.token_time = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True

    async def _graph_response(self, path: str, operation) -> Response:
        if self.graph_requests >= 1 + self.queue_size:
            return _problem(HTTPStatus.SERVICE_UNAVAILABLE, "PaperGraph graph queue is full. Retry shortly.")
        if path in EXPENSIVE and not self._take_token():
            return _problem(HTTPStatus.TOO_MANY_REQUESTS, "PaperGraph graph request limit reached. Retry shortly.")
        self.graph_requests += 1
        try:
            async with asyncio.timeout(self.queue_timeout):
                await self.graph_slot.acquire()
        except TimeoutError:
            self.graph_requests -= 1
            return _problem(HTTPStatus.SERVICE_UNAVAILABLE, "PaperGraph graph queue timed out. Retry shortly.")
        except asyncio.CancelledError:
            self.graph_requests -= 1
            raise
        # Keep the graph slot until the work actually finishes, even if the caller disconnects.
        self.graph_task = asyncio.create_task(self._run_graph(operation))
        return await asyncio.shield(self.graph_task)

    async def _run_graph(self, operation) -> Response:
        try:
            return await asyncio.to_thread(self._dispatch, operation)
        finally:
            self.graph_task = None
            self.graph_slot.release()
            self.graph_requests -= 1

    @staticmethod
    def _dispatch(operation) -> Response:
        try:
            return operation()
        except (GraphValidationError, QueryInputError, StaleAuthorityError) as exc:
            return error_response(exc, public=True)
        except Exception:
            LOG.error("PaperGraph could not complete an HTTP operation.")
            return _problem(HTTPStatus.INTERNAL_SERVER_ERROR, "PaperGraph could not complete the request.")


def main() -> None:
    import uvicorn

    try:
        hosts = allowed_hosts()
        port = int(os.environ.get("PORT", "10000"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SystemExit("Set a valid PORT and exact PaperGraph hostnames.") from None
    uvicorn.run(ProductionApp(hosts), host="0.0.0.0", port=port, workers=1, lifespan="on",
                http="h11", ws="none", proxy_headers=False, access_log=False, server_header=False,
                backlog=64, limit_concurrency=96, timeout_keep_alive=3, timeout_graceful_shutdown=10,
                h11_max_incomplete_event_size=16384)


if __name__ == "__main__":
    main()
