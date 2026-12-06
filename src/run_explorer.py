"""Serve PaperGraph and its read-only research API on loopback."""

import argparse
import json
import mimetypes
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
from .query_engine import AmbiguousEntityError, EntityNotFoundError, QueryInputError
from .research_discovery import ResearchDiscovery
from .research_library import ResearchLibrary
from .run_queries import REVIEW_PATH

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web" / "explorer"
MAX_BODY = 131_072
INSTANCE_HEADER = "X-PaperGraph-Instance"
STATIC_TYPES = {".css", ".js", ".woff2"}
READ_ENDPOINTS = {"/api/bootstrap", "/api/analytics", "/api/evidence", "/api/search",
                  "/api/library/options", "/api/library/suggestions"}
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


def make_server(explorer: GraphExplorer, port: int, web: Path = WEB) -> ThreadingHTTPServer:
    """Bind the API and bundled assets to the local machine."""
    home = web.resolve()
    discovery = ResearchDiscovery(explorer)
    library = ResearchLibrary(discovery)
    instance = uuid4().hex
    operations = {
        "/api/neighborhood": explorer.neighborhood,
        "/api/inspect": explorer.inspect,
        "/api/connections": explorer.connections,
        "/api/query": explorer.query,
        "/api/export": explorer.export,
        "/api/profile": discovery.profile,
        "/api/library": library.search,
    }

    class Handler(BaseHTTPRequestHandler):
        def parse_request(self) -> bool:
            if not super().parse_request():
                return False
            hosts = self.headers.get_all("Host", [])
            allowed = LOOPBACK_HOSTS | {f"{name}:{self.server.server_port}" for name in LOOPBACK_HOSTS}
            if len(hosts) == 1 and hosts[0].lower() in allowed:
                return True
            self._send(HTTPStatus.MISDIRECTED_REQUEST, b'{"error":"Use the local PaperGraph URL."}',
                       "application/json; charset=utf-8")
            return False

        def send_error(self, code, message=None, explain=None) -> None:
            # The HTTP parser can supply the raw request line as its error message.
            super().send_error(code)

        def log_request(self, code="-", size="-") -> None:
            path = getattr(self, "path", "").partition("?")[0]
            route = path if path in READ_ENDPOINTS or path in operations or path in PAGES else "(other)"
            method = self.command if self.command in {"GET", "POST"} else "HTTP"
            self.log_message("%s %s %s %s", method, route, code, size)

        def _send(self, status: HTTPStatus, data: bytes, content_type: str, *, api: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if api:
                self.send_header(INSTANCE_HEADER, instance)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
            try:
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:
                self.close_connection = True

        def _json(self, status: HTTPStatus, value: Record) -> None:
            self._send(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                       "application/json; charset=utf-8", api=True)

        def _check_instance(self) -> None:
            expected = self.headers.get(INSTANCE_HEADER)
            if expected is not None and expected != instance:
                raise StaleAuthorityError("PaperGraph was restarted. Reload this page to use the current snapshot.")
            explorer.assert_current()

        def _error(self, error: Exception) -> None:
            status = HTTPStatus.BAD_REQUEST
            details = {"error": str(error)}
            if isinstance(error, (StaleAuthorityError, AmbiguousEntityError)):
                status = HTTPStatus.CONFLICT
            if isinstance(error, AmbiguousEntityError):
                details["candidates"] = error.candidates
            if isinstance(error, EntityNotFoundError):
                status = HTTPStatus.NOT_FOUND
            self._json(status, details)

        def do_GET(self) -> None:
            try:
                url = urlsplit(self.path)
            except ValueError:
                self._error(QueryInputError("Invalid request URL"))
                return
            if url.path.startswith("/api/"):
                try:
                    self._check_instance()
                    if url.path == "/api/bootstrap":
                        result = explorer.bootstrap()
                    elif url.path == "/api/analytics":
                        result = discovery.analytics()
                    elif url.path == "/api/evidence":
                        result = discovery.evidence_examples()
                    elif url.path == "/api/library/options":
                        result = library.options()
                    elif url.path == "/api/library/suggestions":
                        result = library.suggestions(parse_qs(url.query).get("q", [""])[0])
                    elif url.path == "/api/search":
                        term = parse_qs(url.query).get("q", [""])[0]
                        if len(term) > 240:
                            raise QueryInputError("Search text is limited to 240 characters")
                        result = explorer.search_page(term)
                    else:
                        raise EntityNotFoundError("Unknown endpoint")
                    explorer.assert_current()
                    self._json(HTTPStatus.OK, result)
                except (ValueError, StaleAuthorityError) as exc:
                    self._error(exc)
                return
            route = PAGE_ALIASES.get(url.path, url.path)
            if route in PAGES:
                try:
                    content = _page(home, route)
                except OSError:
                    self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "PaperGraph page assets are unavailable."})
                    return
                self._send(HTTPStatus.OK, content, "text/html; charset=utf-8")
                return
            try:
                asset = (home / url.path.lstrip("/")).resolve()
                if not asset.is_relative_to(home) or asset.suffix not in STATIC_TYPES or not asset.is_file():
                    self._error(EntityNotFoundError("Asset not found"))
                    return
                content = asset.read_bytes()
            except OSError:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "PaperGraph static assets are unavailable."})
                return
            mime = mimetypes.guess_type(asset)[0] or "application/octet-stream"
            if asset.suffix in {".css", ".js"}:
                mime += "; charset=utf-8"
            self._send(HTTPStatus.OK, content, mime)

        def do_POST(self) -> None:
            try:
                operation = operations.get(urlsplit(self.path).path)
                if operation is None:
                    raise EntityNotFoundError("Unknown endpoint")
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BODY or self.headers.get_content_type() != "application/json":
                    raise QueryInputError("Send an application/json request within the size limit")
                body = self.rfile.read(length)
                if len(body) != length:
                    raise QueryInputError("The request body is incomplete")
                value = parse_json(body, "Request body")
                if not isinstance(value, dict):
                    raise QueryInputError("Request parameters must be a JSON object")
                try:
                    signature(operation).bind(**value)
                except TypeError as exc:
                    raise QueryInputError(str(exc)) from exc
                self._check_instance()
                result = timed(operation, **value)
                explorer.assert_current()
                self._json(HTTPStatus.OK, result)
            except (ValueError, StaleAuthorityError) as exc:
                self._error(exc)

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
