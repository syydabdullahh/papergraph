"""Measure the validated PaperGraph server through repeatable local HTTP workloads."""

import argparse
import ctypes
import json
import os
import platform
import subprocess
import sys
from collections import defaultdict
from contextlib import contextmanager
from ctypes import wintypes
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from statistics import median
from threading import Thread
from time import perf_counter

import networkx

from .graph_explorer import GraphExplorer
from .run_explorer import REVIEW_PATH, ROOT, make_server


def memory() -> dict:
    """Read the current worker's Windows working set without another dependency."""
    if os.name != "nt":
        return {"working_set_bytes": None, "peak_working_set_bytes": None}

    class Counters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                    ("current", ctypes.c_size_t), ("other", ctypes.c_size_t * 6)]

    current_process = ctypes.windll.kernel32.GetCurrentProcess
    current_process.restype = wintypes.HANDLE
    read_counters = ctypes.windll.psapi.GetProcessMemoryInfo
    read_counters.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    counters = Counters(size=ctypes.sizeof(Counters))
    if not read_counters(current_process(), ctypes.byref(counters), counters.size):
        raise ctypes.WinError()
    return {"working_set_bytes": counters.current, "peak_working_set_bytes": counters.peak}


def serve() -> None:
    """Start an actual server and use the parent process's input to stop it cleanly."""
    start = perf_counter()
    explorer = GraphExplorer.open(ROOT, ROOT / REVIEW_PATH)
    graph_load_ms = (perf_counter() - start) * 1000
    with make_server(explorer, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(json.dumps({"port": server.server_port, "graph_load_ms": graph_load_ms, **memory()}), flush=True)
        sys.stdin.readline()
        server.shutdown()
        thread.join()
        print(json.dumps(memory()), flush=True)


@contextmanager
def worker():
    start = perf_counter()
    with subprocess.Popen(
        [sys.executable, "-B", "-m", "src.benchmark_system", "--worker"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT,
    ) as process:
        lines = Queue()

        def read_output() -> None:
            for line in process.stdout:
                lines.put(line)
            lines.put("")

        Thread(target=read_output, daemon=True).start()

        def receive() -> dict:
            line = lines.get(timeout=90)
            if not line:
                raise RuntimeError(f"Benchmark worker stopped before reporting (status {process.poll()})")
            return json.loads(line)

        try:
            ready = receive()
            ready["cold_start_ms"] = (perf_counter() - start) * 1000
            yield ready
            process.stdin.write("stop\n")
            process.stdin.flush()
            ready["final_memory"] = receive()
            if process.wait(timeout=10) != 0:
                raise RuntimeError("Benchmark worker failed during shutdown")
        finally:
            if process.poll() is None:
                process.kill()


def benchmark(cold_starts: int, repeats: int) -> dict:
    samples = defaultdict(list)
    sizes = {}
    worker_memory = []
    for cycle in range(cold_starts):
        with worker() as ready:
            for key in ("cold_start_ms", "graph_load_ms"):
                samples[key].append(ready[key])

            def request(name: str, route: str, body: dict | None = None) -> dict:
                data = json.dumps(body).encode() if body is not None else None
                connection = HTTPConnection("127.0.0.1", ready["port"], timeout=20)
                start = perf_counter()
                try:
                    connection.request("POST" if data is not None else "GET", "/api/" + route, data,
                                       {"Content-Type": "application/json"})
                    with connection.getresponse() as response:
                        payload = response.read()
                        if response.status != 200:
                            raise RuntimeError(f"{name}: HTTP {response.status}: {payload!r}")
                finally:
                    connection.close()
                samples[name].append((perf_counter() - start) * 1000)
                sizes[name] = len(payload)
                return json.loads(payload)

            analytics = request("analytics_first_ms", "analytics")
            if cycle == cold_starts - 1:
                boot = request("bootstrap_ms", "bootstrap")
                options = boot["default"]
                seed = options["seed"]
                view = request("neighborhood_ms", "neighborhood", options)
                anchor = next(node["key"] for node in view["nodes"] if node["kind"] == "Authorship")
                method = next(edge["key"] for edge in view["edges"] if edge["predicate"] == "USES_METHOD")
                dense_options = {**options, "predicates": [item["name"] for item in boot["predicates"]]}
                dense = request("dense_extraction_ms", "neighborhood", dense_options)
                export = {kind: [item["key"] for item in dense[kind]] for kind in ("nodes", "edges")}
                for index in range(repeats):
                    request("search_title_ms", "search?q=machine+learning+models+and+bankruptcy+prediction")
                    request("search_partial_ms", "search?q=bankruptcy")
                    request("search_id_ms", "search?q=W2606916050")
                    if index:
                        request("neighborhood_ms", "neighborhood", options)
                        request("dense_extraction_ms", "neighborhood", dense_options)
                    request("expansion_ms", "neighborhood", {**options, "expansions": [anchor]})
                    request("evidence_ms", "inspect", {"edge": method})
                    request("profile_ms", "profile", {"node": seed})
                    if request("analytics_repeat_ms", "analytics") != analytics:
                        raise RuntimeError("Analytics changed within a single server snapshot")
                    request("graph_export_ms", "export", export)
                    for spec in boot["queries"]:
                        query = spec["id"]
                        result = request(f"query_{query}_ms", "query", {"query_id": query, "parameters": spec["example"]})
                        if result["query_id"] != query:
                            raise RuntimeError(f"Unexpected scenario result: {query}")
        worker_memory.append({key: value for key, value in ready.items() if key.endswith("_bytes")
                              or key == "final_memory"})

    return {"environment": {"platform": platform.platform(), "processor": platform.processor(),
                            "logical_cpus": os.cpu_count(), "python": platform.python_version(),
                            "networkx": networkx.__version__},
            "protocol": {"cold_processes": cold_starts, "repeats_on_last_process": repeats,
                         "cold_start": "Fresh Python process to loopback readiness, with OS file cache intact",
                         "http": "Serial localhost requests to full body, excluding client JSON parsing",
                         "memory": "Python process working set and peak from Windows, in bytes"},
            "measurements": {key: {"samples_ms": [round(value, 3) for value in values],
                                   "median_ms": round(median(values), 3), "worst_ms": round(max(values), 3),
                                   **({"response_bytes": sizes[key]} if key in sizes else {})}
                             for key, values in samples.items()},
            "dense_graph": {kind: len(items) for kind, items in export.items()}, "memory": worker_memory}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.worker:
        serve()
        return
    if args.report is None:
        parser.error("--report is required")
    result = benchmark(cold_starts=3, repeats=7)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
