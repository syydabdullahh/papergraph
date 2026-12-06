"""Serve PaperGraph and its read-only research API on loopback."""

import argparse
import json
from dataclasses import dataclass
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from inspect import signature
from os import sep
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .graph_explorer import GraphExplorer, StaleAuthorityError, timed
from .graph_schema import Record
from .knowledge_graph import parse_json
from .query_engine import (
    AmbiguousEntityError, EntityNotFoundError, InvalidIdentifierError, QueryInputError,
)
from .research_discovery import ResearchDiscovery
from .research_library import ResearchLibrary
from .run_queries import REVIEW_PATH

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web" / "explorer"
MAX_BODY = 131_072
INSTANCE_HEADER = "X-PaperGraph-Instance"
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}


class ExplorerServer(ThreadingHTTPServer):
    """Accept short Chromium connection bursts during module and asset loading."""

    request_queue_size = 64


@dataclass(frozen=True)
class Page:
    """Describe a route's fragment and browser entry points."""

    name: str
    title: str
    stylesheet: str
    module: str
    navigation_label: str | None = None
    main: str = "main-content"
    vendor: str | None = None
    fragment: str | None = None


PAGES = {
    "/": Page("home", "PaperGraph · Research discovery", "home.css", "home.js", navigation_label="Home",
              vendor="cytoscape-3.33.1.min.js"),
    "/library": Page("library", "Research Library · PaperGraph", "library.css", "library.js",
                     navigation_label="Research Library", fragment="research"),
    "/graph": Page("graph", "Graph Explorer · PaperGraph", "design.css", "app.js", navigation_label="Graph Explorer",
                   main="workspace", vendor="cytoscape-3.33.1.min.js"),
    "/queries": Page("studio", "Query Studio · PaperGraph", "design.css", "app.js", navigation_label="Query Studio",
                     main="workspace", vendor="cytoscape-3.33.1.min.js", fragment="graph"),
    "/analytics": Page("analytics", "Research Analytics · PaperGraph", "research.css", "analytics.js",
                       navigation_label="Research Analytics", fragment="research"),
    "/evidence": Page("evidence", "Evidence Inspector · PaperGraph", "research.css", "evidence.js",
                      navigation_label="Evidence Inspector", fragment="research"),
    "/paper": Page("paper", "Research paper · PaperGraph", "research.css", "paper.js", fragment="research"),
}
PAGE_ALIASES = {"/graph/": "/graph", "/index.html": "/"}


def _page(web: Path, route: str) -> bytes:
    page = PAGES[route]
    links = []
    for path, item in PAGES.items():
        if item.navigation_label:
            current = ' aria-current="page"' if path == route else ""
            links.append(f'<a href="{escape(path)}"{current}>{escape(item.navigation_label)}</a>')
    vendor = f'<script defer src="/vendor/{escape(page.vendor)}"></script>' if page.vendor else ""
    return Template((web / "index.html").read_text(encoding="utf-8")).substitute(
        page=escape(page.name), title=escape(page.title), main=escape(page.main), navigation="\n        ".join(links),
        vendor=vendor, stylesheet=escape(page.stylesheet), entry=escape(page.module),
        content=(web / "pages" / f"{page.fragment or page.name}.html").read_text(encoding="utf-8"),
    ).encode("utf-8")


SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
}


@dataclass(frozen=True)
class Response:
    status: HTTPStatus
    body: bytes
    content_type: str
    api: bool = False

    @classmethod
    def json(cls, status: HTTPStatus, value: Record) -> "Response":
        return cls(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                   "application/json; charset=utf-8", api=True)

    def headers(self, instance: str | None) -> dict[str, str]:
        headers = {"Content-Type": self.content_type, "Content-Length": str(len(self.body)), **SECURITY_HEADERS}
        if self.api and instance is not None:
            headers[INSTANCE_HEADER] = instance
        return headers


def error_response(error: Exception, *, public: bool = False) -> Response:
    status = HTTPStatus.BAD_REQUEST
    if isinstance(error, (StaleAuthorityError, AmbiguousEntityError)):
        status = HTTPStatus.CONFLICT
    if isinstance(error, EntityNotFoundError):
        status = HTTPStatus.NOT_FOUND

    if not public or isinstance(error, StaleAuthorityError):
        message = str(error)
    elif isinstance(error, InvalidIdentifierError):
        message = "Supply a valid structured identifier for this selection."
    elif isinstance(error, QueryInputError):
        message = error.public_message
    else:
        message = "PaperGraph could not read the request parameters."
    details = {"error": message}
    if isinstance(error, AmbiguousEntityError):
        details["candidates"] = error.candidates
        if error.parameter is not None:
            details["parameter"] = error.parameter
    return Response.json(status, details)


def post_length(value: str, content_type: str) -> int:
    try:
        length = int(value)
    except ValueError:
        length = 0
    if not 0 < length <= MAX_BODY or content_type != "application/json":
        raise QueryInputError("Send an application/json request within the size limit")
    return length


class ExplorerHTTP:
    """Shared pages, API dispatch and snapshot validation for both HTTP transports."""

    def __init__(self, explorer: GraphExplorer, web: Path = WEB) -> None:
        self.explorer = explorer
        self.web = web.resolve()
        self.instance = uuid4().hex
        discovery = ResearchDiscovery(explorer)
        library = ResearchLibrary(discovery)
        self.queries = {
            "/api/bootstrap": explorer.bootstrap,
            "/api/analytics": discovery.analytics,
            "/api/evidence": discovery.evidence_examples,
            "/api/library/options": library.options,
        }
        self.search = {
            "/api/search": explorer.search_page,
            "/api/library/suggestions": library.suggestions,
        }
        self.operations = {
            "/api/neighborhood": explorer.neighborhood,
            "/api/inspect": explorer.inspect,
            "/api/connections": explorer.connections,
            "/api/query": explorer.query,
            "/api/export": explorer.export,
            "/api/profile": discovery.profile,
            "/api/library": library.search,
        }

    def check_instance(self, expected: str | None) -> None:
        if expected is not None and expected != self.instance:
            raise StaleAuthorityError("PaperGraph was restarted. Reload this page to use the current snapshot.")
        self.explorer.assert_current()

    def get(self, path: str, query: str, instance: str | None, *, public: bool = False) -> Response:
        if not path.startswith("/api/"):
            return self.asset(path)
        self.check_instance(instance)
        if path in self.queries:
            result = self.queries[path]()
        elif path in self.search:
            try:
                term = parse_qs(query, max_num_fields=64 if public else None).get("q", [""])[0]
            except ValueError as exc:
                raise QueryInputError("Too many search parameters") from exc
            if path == "/api/search" and len(term) > 240:
                raise QueryInputError("Search text is limited to 240 characters")
            result = self.search[path](term)
        else:
            raise EntityNotFoundError("Unknown endpoint")
        self.explorer.assert_current()
        return Response.json(HTTPStatus.OK, result)

    def asset(self, path: str) -> Response:
        route = PAGE_ALIASES.get(path, path)
        if route in PAGES:
            try:
                return Response(HTTPStatus.OK, _page(self.web, route), "text/html; charset=utf-8")
            except OSError:
                return Response.json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                     {"error": "PaperGraph page assets are unavailable."})
        try:
            asset = (self.web / path.lstrip("/")).resolve()
            if not asset.is_relative_to(self.web) or asset.suffix not in STATIC_TYPES or not asset.is_file():
                raise EntityNotFoundError("Asset not found")
            content = asset.read_bytes()
        except OSError:
            return Response.json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                 {"error": "PaperGraph static assets are unavailable."})
        return Response(HTTPStatus.OK, content, STATIC_TYPES[asset.suffix])

    def post(self, path: str, body: bytes, instance: str | None) -> Response:
        operation = self.operations.get(path)
        if operation is None:
            raise EntityNotFoundError("Unknown endpoint")
        value = parse_json(body, "Request body")
        if not isinstance(value, dict):
            raise QueryInputError("Request parameters must be a JSON object")
        try:
            signature(operation).bind(**value)
        except TypeError as exc:
            raise QueryInputError(str(exc), public_message="Supply the parameters expected by this operation.") from exc
        self.check_instance(instance)
        result = timed(operation, **value)
        self.explorer.assert_current()
        return Response.json(HTTPStatus.OK, result)


def make_server(explorer: GraphExplorer, port: int, web: Path = WEB) -> ThreadingHTTPServer:
    """Bind the API and bundled assets to the local machine."""
    application = ExplorerHTTP(explorer, web)

    class Handler(BaseHTTPRequestHandler):
        def parse_request(self) -> bool:
            if not super().parse_request():
                return False
            hosts = self.headers.get_all("Host", [])
            allowed = LOOPBACK_HOSTS | {f"{name}:{self.server.server_port}" for name in LOOPBACK_HOSTS}
            if len(hosts) == 1 and hosts[0].lower() in allowed:
                return True
            self._send(Response(HTTPStatus.MISDIRECTED_REQUEST, b'{"error":"Use the local PaperGraph URL."}',
                                "application/json; charset=utf-8"))
            return False

        def send_error(self, code, message=None, explain=None) -> None:
            # The HTTP parser can supply the raw request line as its error message.
            super().send_error(code)

        def log_request(self, code="-", size="-") -> None:
            path = getattr(self, "path", "").partition("?")[0]
            known = path in application.queries or path in application.search or path in application.operations
            route = path if known or path in PAGES else "(other)"
            method = self.command if self.command in {"GET", "POST"} else "HTTP"
            self.log_message("%s %s %s %s", method, route, code, size)

        def _send(self, response: Response) -> None:
            self.send_response(response.status)
            for name, value in response.headers(application.instance).items():
                self.send_header(name, value)
            try:
                self.end_headers()
                self.wfile.write(response.body)
            except ConnectionError:
                self.close_connection = True

        def do_GET(self) -> None:
            try:
                url = urlsplit(self.path)
            except ValueError:
                self._send(error_response(QueryInputError("Invalid request URL")))
                return
            try:
                self._send(application.get(url.path, url.query, self.headers.get(INSTANCE_HEADER)))
            except (ValueError, StaleAuthorityError) as exc:
                self._send(error_response(exc))

        def do_POST(self) -> None:
            try:
                path = urlsplit(self.path).path
                if path not in application.operations:
                    raise EntityNotFoundError("Unknown endpoint")
                length = post_length(self.headers.get("Content-Length", "0"), self.headers.get_content_type())
                body = self.rfile.read(length)
                if len(body) != length:
                    raise QueryInputError("The request body is incomplete")
                self._send(application.post(path, body, self.headers.get(INSTANCE_HEADER)))
            except (ValueError, StaleAuthorityError) as exc:
                self._send(error_response(exc))

    return ExplorerServer(("127.0.0.1", port), Handler)


def _startup_message(error: Exception, review: Path) -> str:
    if isinstance(error, OSError):
        name = Path(error.filename).name if error.filename else None
        return (f"{name}: " if name else "") + (error.strerror or "The local server could not access a required resource.")
    return str(error).replace(str(review.absolute()), review.name).replace(str(ROOT) + sep, "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Loopback HTTP port")
    parser.add_argument("--reviews", type=Path, default=ROOT / REVIEW_PATH, help="Current approved review ledger")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        explorer = GraphExplorer.open(ROOT, args.reviews)
        if not (WEB / "vendor/cytoscape-3.33.1.min.js").is_file():
            parser.exit(1, "The bundled Cytoscape.js asset is missing. Restore web/explorer/vendor.\n")
        with make_server(explorer, args.port) as server:
            print(f"PaperGraph at http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError, StaleAuthorityError) as exc:
        parser.exit(1, f"Could not start PaperGraph: {_startup_message(exc, args.reviews)}\n")


if __name__ == "__main__":
    main()
