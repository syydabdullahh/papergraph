"""Exercise the public release in an isolated, resource-limited Linux container."""

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from src.verify_release import MANIFEST, ROOT, verify_release


PYTHON_VERSION = "3.13.18"
BASE_IMAGE = f"python:{PYTHON_VERSION}-slim-bookworm"
MEMORY_BYTES = 512_000_000
CPU_COUNT = "0.1"
SERVICE_PORT = 18765
HOST = "papergraph-ci.example"
CUSTOM_HOST = "papergraph-custom.example"
DEMONSTRATIONS = "outputs/query_results.json"
INSTANCE = "X-PaperGraph-Instance"


class VerificationError(Exception):
    """A deployment check did not meet its expected result."""


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def docker(*args, timeout=30, log=None, check=True, stdin=None):
    result = subprocess.run(["docker", *args], input=stdin, text=True, encoding="utf-8", errors="replace",
                            capture_output=True, timeout=timeout)
    if log is not None:
        log.write_text(result.stdout + result.stderr, encoding="utf-8")
    if check and result.returncode:
        raise VerificationError(f"Docker {args[0]} failed with exit code {result.returncode}.")
    return result.stdout.strip()


def copy_release(destination):
    count = verify_release(ROOT)
    manifest = json.loads((ROOT / MANIFEST).read_bytes())
    for name in (*manifest["sha256"], MANIFEST):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    require(verify_release(destination) == count, "The copied release failed checksum verification.")
    return count, manifest


def build_image(work, release, output):
    require((release / ".python-version").read_text().strip() == PYTHON_VERSION.rsplit(".", 1)[0],
            "The container Python version must match the project's pinned minor version.")
    context = work / "build"
    context.mkdir()
    shutil.copyfile(release / "requirements-deploy.txt", context / "requirements-deploy.txt")
    dockerfile = f"""FROM {BASE_IMAGE}
COPY requirements-deploy.txt /tmp/requirements-deploy.txt
RUN python -m pip --isolated --disable-pip-version-check install --no-cache-dir \\
    --index-url https://pypi.org/simple --only-binary=:all: -r /tmp/requirements-deploy.txt \\
    && python -m pip check
"""
    tag = f"papergraph-linux-verification:{work.name}"
    docker("build", "--progress=plain", "--tag", tag, "-f", "-", str(context),
           timeout=360, log=output / "build.log", stdin=dockerfile)
    return docker("image", "inspect", "--format", "{{.Id}}", tag)


def run_regressions(image, mount, output):
    log = output / "python-regressions.log"
    docker("run", "--rm", "--network", "none", "--mount", mount, "--workdir", "/release", image,
           "sh", "-ec", "python --version && python -m pip check && python -B -m src.verify_release"
                        " && python -B -m unittest discover -s tests",
           timeout=480, log=log)
    text = log.read_text(encoding="utf-8")
    count = re.search(r"^Ran (\d+) tests? in ", text, re.MULTILINE)
    require(f"Python {PYTHON_VERSION}\n" in text and count is not None,
            "Expected Python version and regression test count were missing.")
    return int(count[1])


@contextmanager
def production_container(image, mount, output):
    cid = docker("create", "--init", "--read-only", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges", "--mount", mount, "--workdir", "/release",
                 "--memory", str(MEMORY_BYTES), "--memory-swap", str(MEMORY_BYTES),
                 "--cpus", CPU_COUNT, "--publish", f"127.0.0.1::{SERVICE_PORT}",
                 "--env", f"PORT={SERVICE_PORT}", "--env", f"RENDER_EXTERNAL_HOSTNAME={HOST}",
                 "--env", f"PAPERGRAPH_ALLOWED_HOSTS={CUSTOM_HOST}", image, "python", "-Bu", "-m", "src.deploy")
    try:
        yield cid
    finally:
        try:
            docker("logs", cid, log=output / "production-server.log", check=False)
        finally:
            docker("rm", "-f", cid, check=False)


def inspect(cid):
    return json.loads(docker("inspect", cid))[0]


def counters(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def verify_limits(info):
    config = info["HostConfig"]
    require((config["Memory"], config["MemorySwap"], config["NanoCpus"]) ==
            (MEMORY_BYTES, MEMORY_BYTES, 100_000_000), "Docker reported unexpected container limits.")
    memberships = Path(f"/proc/{info['State']['Pid']}/cgroup").read_text().splitlines()
    group = next((line[3:] for line in memberships if line.startswith("0::")), None)
    require(group is not None, "The runner must expose the container's cgroup v2 metrics.")
    cgroup = Path("/sys/fs/cgroup") / group.lstrip("/")
    require(int((cgroup / "memory.max").read_text()) == MEMORY_BYTES and
            int((cgroup / "memory.swap.max").read_text()) == 0, "The kernel memory limits did not match.")
    quota, period = map(int, (cgroup / "cpu.max").read_text().split())
    require(quota * 10 == period, "The kernel did not enforce a 0.1 CPU quota.")
    return cgroup, {"memory_bytes": MEMORY_BYTES, "swap_bytes": 0, "cpu_quota": quota, "cpu_period": period}


class LoopbackClient:
    def __init__(self, port):
        self.port = port

    def request(self, route, body=None, *, host=HOST, headers=None, timeout=15):
        started = monotonic()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        request_headers = {"Host": host, "Connection": "close", **(headers or {})}
        payload = None
        if body is not None:
            request_headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode()
        try:
            connection.request("GET" if body is None else "POST", route, payload, request_headers)
            response = connection.getresponse()
            raw = response.read()
            headers = {name.lower(): value for name, value in response.getheaders()}
            return response.status, headers, raw, (monotonic() - started) * 1000
        finally:
            connection.close()


def wait_ready(client, container):
    deadline = monotonic() + 420
    while monotonic() < deadline:
        try:
            status, _, body, _ = client.request("/healthz", timeout=2)
        except OSError:
            pass
        else:
            if status == 200:
                require(json.loads(body) == {"status": "ready"}, "Unexpected readiness response.")
                return
        sleep(0.5)
        if not inspect(container)["State"]["Running"]:
            raise VerificationError("The production container exited before readiness.")
    raise VerificationError("The production container did not become ready within the startup budget.")


def check_response(result, expected, label):
    status, headers, body, elapsed = result
    require(status == expected, f"{label} returned HTTP {status}, expected {expected}.")
    if expected in {429, 503}:
        require(headers.get("retry-after") == "1" and isinstance(json.loads(body).get("error"), str),
                f"{label} did not return the expected JSON overload response.")
    return body, elapsed


def verify_queries(client, release, report):
    demos = json.loads((release / DEMONSTRATIONS).read_bytes())["demonstrations"]
    require(len(demos) == 15 and len({row["query_id"] for row in demos}) == 13,
            "Expected 15 saved demonstrations across 13 scenarios.")
    timings = report["queries"] = []
    for row in demos:
        body, elapsed = check_response(client.request("/api/query", {
            "query_id": row["query_id"], "parameters": row["input"],
        }), 200, row["scenario"])
        actual = json.loads(body)
        require(actual["matches"] == row["matches"] and actual["result_count"] == row["result_count"],
                f"Query demonstration {row['scenario']} differed from the saved result.")
        timings.append({"scenario": row["scenario"], "query_id": row["query_id"],
                        "results": row["result_count"], "http_ms": round(elapsed, 2)})
    samples = [row["http_ms"] for row in timings]
    report["query_summary"] = {"count": len(samples), "median_http_ms": median(samples), "max_http_ms": max(samples)}


def verify_api(client, release, report):
    check_response(client.request("/healthz", host=CUSTOM_HOST), 200, "Custom hostname")
    check_response(client.request("/healthz", host="invalid.example", headers={"X-Forwarded-Host": HOST}),
                   421, "Unapproved hostname with a spoofed forwarded host")
    check_response(client.request("/healthz", headers={"X-Forwarded-Host": "invalid.example"}),
                   200, "Approved hostname with an ignored forwarded host")
    check_response(client.request("/", host="127.0.0.1"), 421, "Hostname outside the allowlist")
    for page in ("/", "/graph", "/library", "/queries", "/paper", "/analytics", "/evidence"):
        check_response(client.request(page), 200, page)
    bootstrap = json.loads(check_response(client.request("/api/bootstrap"), 200, "Bootstrap")[0])
    require(bootstrap["graph_totals"]["collected"] == 100, "The collected paper count differed.")
    seed = bootstrap["default"]["seed"]
    cases = [
        ("/api/library/options", None), ("/api/profile", {"node": seed}),
        ("/api/neighborhood", {"seed": seed}), ("/api/inspect", {"node": seed}),
    ]
    with ThreadPoolExecutor(max_workers=4) as executor:
        elapsed = list(executor.map(
            lambda case: check_response(client.request(*case), 200, case[0])[1], cases))
    report["concurrent_api"] = {"clients": 4, "response_ms": dict(zip((case[0] for case in cases),
                                                                      map(lambda ms: round(ms, 2), elapsed)))}
    check_response(client.request("/api/export", {"nodes": [seed], "edges": []}), 200, "Visible graph export")
    ledger = json.loads((release / "data/method_review_ledger.json").read_bytes())
    withheld = ledger["public_release"]["withheld_reviews"]
    require(len(withheld) == 5, "The withheld-review inventory differed.")
    for row in withheld:
        paper, method = row["paper_id"], ["method", row["method_id"]]
        edge = [paper, row["predicate"], method]
        check_response(client.request("/api/inspect", {"edge": edge}), 404, "Withheld relationship inspection")
        check_response(client.request("/api/export", {"nodes": [paper, method], "edges": [edge]}),
                       404, "Withheld relationship export")
    report["api_checks"] = {"pages": 7, "collected_papers": 100, "withheld_relationships": len(withheld),
                            "hostname_validation": "pass"}


def verify_rate_limit(client, report):
    def attempt(_):
        # A stale instance exits before graph computation, isolating the request budget.
        result = client.request("/api/evidence", headers={INSTANCE: "verification-stale-instance"})
        require(result[0] in {409, 429}, f"Rate-limit probe returned HTTP {result[0]}.")
        if result[0] == 429:
            check_response(result, 429, "Rate limit")
        return result[0]

    counts = Counter()
    with ThreadPoolExecutor(max_workers=8) as executor:
        for _ in range(5):
            counts.update(executor.map(attempt, range(24)))
            if counts[429]:
                break
    report["rate_limit_statuses"] = dict(sorted(counts.items()))
    require(counts[409] and counts[429], "The bounded loopback probe did not observe the rate limiter.")
    check_response(client.request("/healthz"), 200, "Health after rate limiting")


def status_line(stream):
    parts = stream.readline().split()
    require(len(parts) >= 2 and parts[0].startswith(b"HTTP/"), "Expected an HTTP response from the body probe.")
    while (line := stream.readline()) not in {b"", b"\r\n", b"\n"}:
        pass
    return int(parts[1])


def verify_overload(client, report):
    with ExitStack() as sockets:
        readers = []
        oldest = monotonic()
        for _ in range(8):
            sock = sockets.enter_context(socket.create_connection(("127.0.0.1", client.port), timeout=10))
            stream = sockets.enter_context(sock.makefile("rb"))
            sock.sendall(f"POST /api/library HTTP/1.1\r\nHost: {HOST}\r\nContent-Type: application/json\r\n"
                         "Content-Length: 2\r\nExpect: 100-continue\r\n\r\n{".encode("ascii"))
            require(status_line(stream) == 100, "The body probe was not admitted.")
            readers.append(stream)
        check_response(client.request("/api/library", {}), 503, "Body-reader saturation")
        check_response(client.request("/healthz"), 200, "Health during body-reader saturation")
        require(status_line(readers[0]) == 408, "The incomplete request did not hit the body deadline.")
        report["overload"] = {"admitted_body_readers": len(readers), "overflow_status": 503,
                              "incomplete_body_status": 408, "health_during_overload": 200,
                              "first_body_elapsed_seconds": round(monotonic() - oldest, 3)}
    check_response(client.request("/api/library", {}), 200, "API recovery after overload")


def verify(output, report):
    require(sys.platform == "linux", "This verifier requires a Linux Docker runner.")
    with TemporaryDirectory(prefix="papergraph-linux-") as tmp:
        work = Path(tmp)
        release = work / "release"
        count, manifest = copy_release(release)
        report["release"] = {"sha256_files": count,
                             "manifest_sha256": hashlib.sha256((release / MANIFEST).read_bytes()).hexdigest()}
        report["stage"] = "dependency installation"
        image = build_image(work, release, output)
        report["environment"] = {"base_image": BASE_IMAGE, "image_id": image,
                                 "kernel": os.uname().release, "python": PYTHON_VERSION}
        mount = f"type=bind,source={release},target=/release,readonly"
        report["stage"] = "Python regressions"
        report["python_regressions_passed"] = run_regressions(image, mount, output)
        report["stage"] = "cold startup"
        with production_container(image, mount, output) as cid:
            started = monotonic()
            docker("start", cid)
            info = inspect(cid)
            cgroup, report["limits"] = verify_limits(info)
            bindings = info["NetworkSettings"]["Ports"][f"{SERVICE_PORT}/tcp"]
            require(len(bindings) == 1 and bindings[0]["HostIp"] == "127.0.0.1",
                    "The test port must be published only on host loopback.")
            report["container_port"] = SERVICE_PORT
            client = LoopbackClient(int(bindings[0]["HostPort"]))
            wait_ready(client, cid)
            report["cold_start_seconds"] = round(monotonic() - started, 3)
            report["startup_peak_memory_bytes"] = int((cgroup / "memory.peak").read_text())
            sleep(2)
            report["idle_memory_bytes"] = int((cgroup / "memory.current").read_text())
            report["stage"] = "API and query demonstrations"
            verify_queries(client, release, report)
            verify_api(client, release, report)
            report["stage"] = "rate limits and overload"
            verify_rate_limit(client, report)
            verify_overload(client, report)
            report["peak_memory_bytes"] = int((cgroup / "memory.peak").read_text())
            report["memory_events"] = counters(cgroup / "memory.events")
            report["cpu_stats"] = counters(cgroup / "cpu.stat")
            require(not report["memory_events"]["oom_kill"] and inspect(cid)["State"]["Running"],
                    "The constrained service did not remain available without an OOM kill.")
        report["stage"] = "release recheck"
        require(verify_release(release) == verify_release(ROOT) == count,
                "The release failed checksum verification after testing.")
        report["release"]["protected_sha256"] = {
            name: digest for name, digest in manifest["sha256"].items()
            if name.startswith(("data/", "outputs/"))
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    report = {"status": "fail", "revision": os.environ.get("GITHUB_SHA"), "stage": "release preparation"}
    try:
        verify(output, report)
        report["status"], report["stage"] = "pass", "complete"
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
