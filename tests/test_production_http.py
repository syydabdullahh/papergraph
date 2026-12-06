import asyncio
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.deploy import ProductionApp, _open_snapshot, allowed_hosts, main
from src.graph_explorer import StaleAuthorityError
from src.run_explorer import PAGES, ROOT, Response
from src.verify_release import MANIFEST, REQUIRED, IntegrityError, verify_release


HOST = (b"host", b"papergraph.example")
DEFAULT_PAPER = "https://openalex.org/W2020786104"


async def request(app, target="/", *, method="GET", headers=(HOST,), data=None, receive=None):
    if data is not None:
        headers = (*headers, (b"content-type", b"application/json"),
                   (b"content-length", str(len(data)).encode("ascii")))
    path, _, query = target.partition("?")
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": query.encode(), "headers": headers, "client": ("127.0.0.1", 1234)}
    messages = []

    async def send(message):
        messages.append(message)

    async def body():
        return {"type": "http.request", "body": data or b""}

    await app(scope, receive or body, send)
    response, payload = messages
    return response["status"], dict(response["headers"]), payload["body"]


class ProductionHttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = ProductionApp(frozenset({"papergraph.example"}))

    async def test_exact_host_and_forwarded_headers(self):
        for headers in ((), (HOST, HOST), ((b"host", b"papergraph.example."),),
                        ((b"host", b"papergraph.example:99999"),),
                        ((b"host", b"another.example"), (b"x-forwarded-host", HOST[1]))):
            with self.subTest(headers=headers):
                self.assertEqual((await request(self.app, "/healthz", headers=headers))[0], 421)
        status, headers, body = await request(self.app, "/healthz", headers=(
            (b"host", b"PAPERGRAPH.EXAMPLE:443"), (b"forwarded", b"host=another.example")))
        self.assertEqual(status, 503)
        self.assertEqual(headers[b"retry-after"], b"1")
        self.assertIn(b"snapshot is unavailable", body)

    async def test_lifespan_readiness_and_failure_are_safe(self):
        service = Mock(spec=["instance", "explorer"])
        service.instance = "test"
        service.explorer = Mock(spec=["assert_current"])
        self.app.load_snapshot = lambda: service
        events = asyncio.Queue()
        results = asyncio.Queue()
        manage = asyncio.create_task(self.app({"type": "lifespan"}, events.get, results.put))
        try:
            self.assertEqual((await request(self.app, "/healthz"))[0], 503)
            await events.put({"type": "lifespan.startup"})
            self.assertEqual(await results.get(), {"type": "lifespan.startup.complete"})
            status, headers, body = await request(self.app, "/healthz")
            self.assertEqual((status, json.loads(body)), (200, {"status": "ready"}))
            self.assertNotIn(b"x-papergraph-instance", headers)
            service.explorer.assert_current.side_effect = StaleAuthorityError("Stale snapshot")
            self.assertEqual((await request(self.app, "/healthz"))[0], 503)
        finally:
            await events.put({"type": "lifespan.shutdown"})
            await manage
        self.assertEqual(await results.get(), {"type": "lifespan.shutdown.complete"})
        self.assertIsNone(self.app.service)
        self.app.load_snapshot = Mock(side_effect=ValueError("private startup detail"))
        await events.put({"type": "lifespan.startup"})
        await self.app({"type": "lifespan"}, events.get, results.put)
        failure = await results.get()
        self.assertEqual(failure, {"type": "lifespan.startup.failed",
                                   "message": "PaperGraph snapshot validation failed."})

    async def test_body_limits_and_deadline(self):
        self.app.body_timeout = 0.02
        self.app.service = SimpleNamespace(instance="test", operations={"/api/query"})
        length = (b"content-length", b"12")
        content = (b"content-type", b"application/json")
        for headers in ((HOST, content, (b"content-length", b"131073")),
                        (HOST, content, length, length),
                        (HOST, content, length, (b"transfer-encoding", b"chunked")),
                        (HOST, (b"content-type", b"text/plain"), length)):
            self.assertEqual((await request(self.app, "/api/query", method="POST", headers=headers))[0], 400)
        self.assertEqual((await request(self.app, "/api/query", method="POST",
                                        headers=(HOST, content, length)))[0], 400)

        async def slow():
            await asyncio.sleep(1)

        status, headers, _ = await request(self.app, "/api/query", method="POST",
                                           headers=(HOST, content, length), receive=slow)
        self.assertEqual((status, headers[b"connection"]), (408, b"close"))
        self.assertEqual(self.app.body_readers, 0)

    async def test_rate_limit_ignores_forwarded_identity(self):
        self.app.burst, self.app.refill, self.app.tokens = 1, 1, 1.0
        self.app.service = SimpleNamespace(instance="test", get=Mock(return_value=Response.json(200, {})))
        from src import deploy
        with patch.object(deploy, "monotonic", return_value=self.app.token_time) as clock:
            self.assertEqual((await request(self.app, "/api/analytics"))[0], 200)
            status, headers, _ = await request(self.app, "/api/evidence", headers=(
                HOST, (b"x-forwarded-for", b"192.0.2.10"), (b"x-real-ip", b"192.0.2.11")))
            self.assertEqual((status, headers[b"retry-after"]), (429, b"1"))
            self.assertEqual((await request(self.app, "/api/bootstrap"))[0], 200)
            self.assertEqual((await request(self.app, "/api/search?q=bank"))[0], 200)
            clock.return_value += 1
            self.assertEqual((await request(self.app, "/api/analytics"))[0], 200)

    async def test_queue_is_bounded_and_health_and_static_stay_available(self):
        entered, release = threading.Event(), threading.Event()
        self.app.queue_size = 1
        self.app.queue_timeout = 0.3

        def get(path, *args, **kwargs):
            if path.startswith("/api/"):
                entered.set()
                release.wait(3)
            return Response.json(200, {})

        self.app.service = SimpleNamespace(instance="test", explorer=Mock(spec=["assert_current"]), get=get)
        running = asyncio.create_task(request(self.app, "/api/bootstrap"))
        queued = None
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            running.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await running
            queued = asyncio.create_task(request(self.app, "/api/bootstrap"))
            async with asyncio.timeout(2):
                while self.app.graph_requests < 2:
                    await asyncio.sleep(0)
            status, headers, body = await request(self.app, "/api/bootstrap")
            self.assertEqual((status, headers[b"retry-after"]), (503, b"1"))
            self.assertIn(b"queue is full", body)
            self.assertEqual((await request(self.app, "/healthz"))[0], 200)
            self.assertEqual((await request(self.app, "/"))[0], 200)
            self.assertIn(b"queue timed out", (await queued)[2])
        finally:
            release.set()
            if queued is not None:
                await queued
            async with asyncio.timeout(2):
                while self.app.graph_requests:
                    await asyncio.sleep(0)

    async def test_unexpected_failure_is_generic_in_response_and_logs(self):
        self.app.service = SimpleNamespace(instance="test", get=Mock(
            side_effect=RuntimeError("private internal detail")))
        with self.assertLogs("uvicorn.error", "ERROR") as logged:
            status, _, body = await request(self.app, "/api/bootstrap")
        self.assertEqual(status, 500)
        self.assertNotIn(b"private", body)
        self.assertNotIn("private", str(logged.output))


class PublishedSnapshotHttpTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = _open_snapshot()

    def setUp(self):
        self.app = ProductionApp(frozenset({"papergraph.example"}))
        self.app.service = self.service

    async def test_pages_assets_and_graph_results_use_the_existing_contract(self):
        for route in (*PAGES, "/index.html", "/graph/"):
            status, headers, body = await request(self.app, route)
            self.assertEqual(status, 200, route)
            self.assertIn(b"Syed Abdullah Bin Masood", body)
            self.assertIn(b"default-src 'self'", headers[b"content-security-policy"])
        for route in ("/vendor/inter-4.1.woff2", "/shell.css", "/vendor/cytoscape-3.33.1.min.js"):
            self.assertEqual((await request(self.app, route))[0], 200)
        for route in ("/pages/graph.html", "/data/raw_papers.json", "/../README.md", "/api/invalid"):
            self.assertEqual((await request(self.app, route))[0], 404)
        status, headers, bootstrap = await request(self.app, "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(headers[b"x-papergraph-instance"], self.service.instance.encode())
        self.assertEqual(json.loads(bootstrap), json.loads(self.service.get("/api/bootstrap", "", None).body))
        for route in ("/api/analytics", "/api/evidence", "/api/library/options",
                      "/api/library/suggestions?q=bank", "/api/search?q=bank"):
            self.assertEqual((await request(self.app, route))[0], 200)
        for route, values in (("neighborhood", {"seed": DEFAULT_PAPER}),
                              ("library", {"q": "bankruptcy"}), ("profile", {"node": DEFAULT_PAPER}),
                              ("inspect", {"node": DEFAULT_PAPER}), ("export", {"nodes": [DEFAULT_PAPER], "edges": []})):
            self.assertEqual((await self.post(route, values))[0], 200)
        expected = json.loads((ROOT / "outputs/query_results.json").read_bytes())["demonstrations"]
        for case in expected:
            status, _, body = await self.post("query", {"query_id": case["query_id"], "parameters": case["input"]})
            self.assertEqual(status, 200)
            matches = json.loads(body)["matches"]
            self.assertEqual(matches, case["matches"], case["query_id"])

    async def post(self, name, data):
        return await request(self.app, "/api/" + name, method="POST", data=json.dumps(data).encode())

    async def test_public_errors_keep_status_and_avoid_echoing_request_data(self):
        status, _, body = await self.post("query", {"query_id": "private-fragment", "parameters": {}})
        self.assertEqual(status, 400)
        self.assertNotIn(b"private-fragment", body)
        status, _, body = await self.post("query", {"query_id": "Q1", "parameters": {"category": "Social Sciences"}})
        self.assertEqual(status, 409)
        problem = json.loads(body)
        self.assertEqual(problem["parameter"], "category")
        self.assertEqual(len(problem["candidates"]), 2)
        self.assertNotIn("Social Sciences", problem["error"])
        status, _, body = await request(self.app, "/api/bootstrap",
                                        headers=(HOST, (b"x-papergraph-instance", b"stale")))
        self.assertEqual(status, 409)
        self.assertIn(b"restarted", body)
        status, _, body = await request(self.app, "/api/query", method="POST",
                                        data=b'{"private-fragment":1,"private-fragment":2}')
        self.assertEqual(status, 400)
        self.assertNotIn(b"private-fragment", body)


class DeploymentConfigurationTests(unittest.TestCase):
    def test_launcher_uses_one_worker_and_disables_proxy_headers(self):
        run = Mock()
        with (patch.dict(os.environ, {"PORT": "12345", "RENDER_EXTERNAL_HOSTNAME": "papergraph.example",
                                      "PAPERGRAPH_ALLOWED_HOSTS": "custom.example", "WEB_CONCURRENCY": "8"}),
              patch.dict(sys.modules, {"uvicorn": SimpleNamespace(run=run)})):
            main()
        (app,), options = run.call_args
        self.assertEqual(app.hosts, {"papergraph.example", "custom.example"})
        self.assertEqual((options["host"], options["port"], options["workers"]), ("0.0.0.0", 12345, 1))
        self.assertFalse(options["proxy_headers"])
        self.assertFalse(options["access_log"])

    def test_host_configuration_rejects_invalid_values(self):
        for value in ("*.example.com", "https://papergraph.example", "papergraph.example/path"):
            with self.subTest(value=value), patch.dict(os.environ, {"PAPERGRAPH_ALLOWED_HOSTS": value}):
                with self.assertRaises(ValueError):
                    allowed_hosts()

    def test_release_checksums_detect_modified_and_unlisted_required_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = b"exact\r\nbytes\r\n"
            digest = hashlib.sha256(payload).hexdigest()
            checksums = {name: digest for name in REQUIRED}
            manifest = root / MANIFEST
            for name in checksums:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)

            def write_manifest():
                manifest.write_text(json.dumps({"sha256": checksums, "publication_set": {
                    "checksummed_file_count": len(checksums), "file_count": len(checksums) + 1,
                }}), encoding="utf-8")

            write_manifest()
            self.assertEqual(verify_release(root), len(REQUIRED))
            (root / "data/raw_papers.json").write_bytes(payload.replace(b"\r\n", b"\n"))
            with self.assertRaisesRegex(IntegrityError, "SHA-256 verification"):
                verify_release(root)
            checksums.pop("data/raw_papers.json")
            write_manifest()
            with self.assertRaisesRegex(IntegrityError, "checksum scope"):
                verify_release(root)
