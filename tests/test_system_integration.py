"""Regression coverage for the browser-to-snapshot boundary."""

import io
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from unittest.mock import patch

from test_query_engine import P1, synthetic_integration

from src.graph_explorer import GraphExplorer
from src.knowledge_graph import sha256_bytes
from src.query_engine import QueryEngine
from src.research_discovery import ResearchDiscovery
from src.run_explorer import INSTANCE_HEADER, ROOT, make_server


@contextmanager
def listening(explorer):
    with make_server(explorer, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Loopback server did not shut down")


def json_request(port, route, *, body=None, instance=None, host=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if instance is not None:
        headers[INSTANCE_HEADER] = instance
    if host is not None:
        headers["Host"] = host
    try:
        connection.request("GET" if body is None else "POST", route, body, headers)
        with connection.getresponse() as response:
            return response.status, json.load(response), response.headers.get(INSTANCE_HEADER)
    finally:
        connection.close()


class SystemIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = synthetic_integration()
        cls.graph = fixture.graph
        cls.engine = QueryEngine(cls.graph, approved_methods=fixture.methods, approved_reviews=fixture.approvals)

    def test_malformed_requests_return_json_and_the_server_remains_available(self):
        cases = (
            (b'{"query_id":"Q8","parameters":{"query_id":"Q6"}}', "selected scenario"),
            (b'{"query_id":"Q8","parameters":{"self":0}}', "selected scenario"),
            (b'{"query_id":"Q8","query_id":"Q6","parameters":{}}', "Duplicate JSON property"),
            (b'{"query_id":"Q8","parameters":{"result_limit":NaN}}', "Invalid JSON constant"),
            (b'{"query_id":"Q8","parameters":{"result_limit":1e1000}}', "JSON number out of range"),
            (b'{"query_id":"\xff","parameters":{}}', "Request body"),
            (b'{"query_id":"Q8","parameters":[]}', "nonnegative result index"),
            (b'{"query_id":{},"parameters":{}}', "Expected Q1 through Q13"),
        )
        with listening(GraphExplorer(self.graph, self.engine)) as port:
            for body, message in cases:
                with self.subTest(body=body):
                    status, error, _ = json_request(port, "/api/query", body=body)
                    self.assertEqual(status, 400)
                    self.assertIn(message, error["error"])
            status, result, _ = json_request(port, "/api/query", body=b'{"query_id":"Q8","parameters":{}}')
            self.assertEqual(status, 200)
            self.assertEqual(result["query_id"], "Q8")

    def test_browser_instance_is_rejected_after_server_restart(self):
        explorer = GraphExplorer(self.graph, self.engine)
        with listening(explorer) as port:
            status, _, old = json_request(port, "/api/bootstrap")
            self.assertEqual(status, 200)
            self.assertTrue(old)
        with listening(explorer) as port:
            for path, body in (("/api/bootstrap", None), ("/api/export", b'{"nodes":[],"edges":[]}')):
                with self.subTest(path=path):
                    status, payload, current = json_request(port, path, body=body, instance=old)
                    self.assertEqual(status, 409)
                    self.assertIn("Reload this page", payload["error"])
                    self.assertNotEqual(old, current)
            status, _, _ = json_request(port, "/api/bootstrap", instance=current)
            self.assertEqual(status, 200)

    def test_only_loopback_hostnames_pass_before_request_dispatch(self):
        with listening(GraphExplorer(self.graph, self.engine)) as port:
            for host in ("papergraph.invalid", f"localhost:{port + 1}", "127.0.0.1, localhost"):
                for route, body in (("/api/bootstrap", None), ("/api/query", b"{malformed")):
                    with self.subTest(host=host, route=route):
                        status, error, instance = json_request(port, route, body=body, host=host)
                        self.assertEqual(status, 421)
                        self.assertEqual(error, {"error": "Use the local PaperGraph URL."})
                        self.assertIsNone(instance)
            status, _, _ = json_request(port, "/api/bootstrap", host=f"LOCALHOST:{port}")
            self.assertEqual(status, 200)

    def test_logs_redact_search_text_and_unknown_paths(self):
        with redirect_stderr(io.StringIO()) as logs, listening(GraphExplorer(self.graph, self.engine)) as port:
            status, _, _ = json_request(port, "/api/search?q=private-search-entry")
            self.assertEqual(status, 200)
            status, _, _ = json_request(port, "/private-path-entry")
            self.assertEqual(status, 404)
        self.assertIn("GET /api/search 200", logs.getvalue())
        self.assertIn("GET (other) 404", logs.getvalue())
        self.assertNotIn("private-", logs.getvalue())

    def test_cached_analytics_returns_isolated_results_and_rejects_stale_authority(self):
        authority = Path(self.enterContext(TemporaryDirectory())) / "authority.json"
        authority.write_bytes(b"{}")
        explorer = GraphExplorer(self.graph, self.engine, authority=(authority,))
        discovery = ResearchDiscovery(explorer)
        with patch.object(explorer, "bootstrap", wraps=explorer.bootstrap) as bootstrap:
            first = discovery.analytics()
            expected = first["years"].copy()
            first["years"].clear()
            self.assertEqual(discovery.analytics()["years"], expected)
            bootstrap.assert_called_once()
        with listening(explorer) as port:
            status, initial, instance = json_request(port, "/api/analytics")
            self.assertEqual(status, 200)
            self.assertEqual(json_request(port, "/api/analytics", instance=instance)[:2], (200, initial))
            authority.write_bytes(b'{"changed":true}')
            status, error, _ = json_request(port, "/api/analytics", instance=instance)
            self.assertEqual(status, 409)
            self.assertIn("authority file changed", error["error"])

    def test_unreadable_static_asset_returns_generic_error_and_server_recovers(self):
        with listening(GraphExplorer(self.graph, self.engine)) as port:
            with patch.object(Path, "read_bytes", side_effect=PermissionError("private Windows path")):
                status, error, _ = json_request(port, "/vendor/inter-4.1.woff2")
            self.assertEqual(status, 500)
            self.assertEqual(error, {"error": "PaperGraph static assets are unavailable."})
            status, _, _ = json_request(port, "/api/bootstrap")
            self.assertEqual(status, 200)

    def test_chromium_style_asset_burst_serves_the_exact_local_files(self):
        assets = ("appearance.js", "shell.css", "ui.css", "design.css", "research.css", "app.js", "components.js",
                  "shell.js", "search.js", "graph.js", "links.js", "inspector.js", "vendor/cytoscape-3.33.1.min.js",
                  "vendor/inter-4.1.woff2")
        start = Barrier(len(assets))
        with listening(GraphExplorer(self.graph, self.engine)) as port:
            def fetch(asset):
                connection = HTTPConnection("127.0.0.1", port, timeout=8)
                try:
                    start.wait(timeout=5)
                    connection.request("GET", "/" + asset)
                    with connection.getresponse() as response:
                        return response.status, response.headers.get_content_charset(), response.read()
                finally:
                    connection.close()

            with ThreadPoolExecutor(max_workers=len(assets)) as workers:
                responses = list(workers.map(fetch, assets))
        for asset, response in zip(assets, responses, strict=True):
            with self.subTest(asset=asset):
                charset = "utf-8" if Path(asset).suffix in {".css", ".js"} else None
                self.assertEqual(response, (200, charset, (ROOT / "web" / "explorer" / asset).read_bytes()))

    def test_profile_abstracts_come_from_the_servers_snapshot(self):
        raw = Path(self.enterContext(TemporaryDirectory())) / "raw_papers.json"
        raw.write_bytes(json.dumps([{"id": P1, "abstract_inverted_index": {"Fixture": [0], "abstract.": [1]}}]).encode())
        explorer = GraphExplorer(self.graph, self.engine, authority=(raw,), raw_path=raw)
        with listening(explorer) as port:
            body = json.dumps({"node": P1}).encode()
            status, profile, instance = json_request(port, "/api/profile", body=body)
            self.assertEqual(status, 200)
            self.assertEqual(profile["abstract"]["text"], "Fixture abstract.")
            self.assertEqual(profile["abstract"]["sha256"], sha256_bytes(raw.read_bytes()))
            raw.write_bytes(raw.read_bytes() + b"\n")
            status, error, _ = json_request(port, "/api/profile", body=body, instance=instance)
            self.assertEqual(status, 409)
            self.assertIn("authority file changed", error["error"])

    def test_cli_reports_missing_required_input_and_invalid_port_without_tracebacks(self):
        missing = Path(self.enterContext(TemporaryDirectory())) / "missing-ledger.json"
        command = [sys.executable, "-B", "-m", "src.run_explorer"]
        missing_result = subprocess.run([*command, "--reviews", str(missing)], cwd=ROOT, capture_output=True,
                                        text=True, timeout=20, check=False)
        self.assertEqual(missing_result.returncode, 1)
        self.assertIn(missing.name, missing_result.stderr)
        self.assertNotIn(str(missing.parent), missing_result.stderr)
        self.assertNotIn("Traceback", missing_result.stderr)
        invalid_result = subprocess.run([*command, "--port", "70000"], cwd=ROOT, capture_output=True,
                                        text=True, timeout=20, check=False)
        self.assertEqual(invalid_result.returncode, 2)
        self.assertIn("--port must be between 0 and 65535", invalid_result.stderr)
