# PaperGraph Step 52 performance report

These measurements describe the historical academic snapshot. The metadata-first public snapshot has its own [integration verification](../outputs/public_integration_report.json).

The Windows 11 test host ran Python 3.13.2, NetworkX 3.7 and Chrome 158.0.8127.38 on four logical CPUs. Each phase timed three fresh server processes with the OS file cache left intact. The final process in each phase served seven serial repetitions of each warm operation. Each HTTP sample covers the full loopback response, excluding client JSON parsing. Working set measures resident Python process memory on Windows.

Run the same protocol from the project root.

```powershell
.\.venv\Scripts\python.exe -B -m src.benchmark_system --report outputs/step52/performance-final.json
```

## Server results

| Operation | Before median / worst (ms) | After median / worst (ms) |
| --- | ---: | ---: |
| Fresh process to loopback readiness | 12,286.930 / 12,873.657 | 11,856.086 / 11,987.149 |
| Graph load and validation | 11,359.549 / 11,952.890 | 10,913.253 / 11,047.869 |
| Paper title search | 17.262 / 36.025 | 14.929 / 127.270 |
| Partial search | 14.682 / 20.761 | 14.468 / 28.693 |
| Canonical ID search | 18.055 / 28.099 | 16.030 / 23.474 |
| Default neighborhood | 4.117 / 7.654 | 5.903 / 7.557 |
| Neighborhood expansion | 3.564 / 6.242 | 4.328 / 76.348 |
| Dense neighborhood extraction | 7.701 / 10.339 | 7.841 / 11.576 |
| Evidence inspection | 4.431 / 7.104 | 3.197 / 44.520 |
| Paper profile | 8.144 / 9.200 | 6.439 / 20.802 |
| First Analytics request in each process | 65.046 / 78.250 | 77.913 / 79.251 |
| Repeated Analytics requests | 66.198 / 127.524 | 7.342 / 15.459 |
| Dense graph JSON export | 13.755 / 65.056 | 12.356 / 43.383 |

Analytics now computes from the graph on the first request and serves an isolated copy for later requests. The repeat median fell by 88.9%. The API still validates snapshot authority before and after every operation. The first request still performs graph aggregation. The test saw a slower first-request median and several warm outliers in unmodified operations. Graph authority validation remains the largest part of startup.

| Query | Before median / worst (ms) | After median / worst (ms) |
| --- | ---: | ---: |
| Q1 | 7.500 / 45.900 | 6.441 / 8.087 |
| Q2 | 4.321 / 57.410 | 5.276 / 7.154 |
| Q3 | 7.070 / 42.808 | 5.323 / 6.844 |
| Q4 | 4.606 / 10.477 | 4.528 / 6.925 |
| Q5 | 5.310 / 11.112 | 5.660 / 6.359 |
| Q6 | 7.978 / 17.632 | 6.775 / 18.509 |
| Q7 | 6.699 / 11.021 | 7.275 / 8.771 |
| Q8 | 4.733 / 7.232 | 4.274 / 6.523 |
| Q9 | 5.303 / 11.134 | 4.943 / 7.502 |
| Q10 | 4.334 / 7.433 | 5.206 / 6.614 |
| Q11 | 11.693 / 33.268 | 10.882 / 15.793 |
| Q12 | 4.239 / 7.080 | 4.860 / 6.606 |
| Q13 | 4.959 / 14.887 | 4.519 / 41.741 |

The worker that served the full workload finished at 135.96 MiB before and 136.35 MiB after. Its peak was 200.88 MiB before and 200.00 MiB after.

## Chromium results

Each phase recorded 45 graph renders across navigation and updates. Median render time was 14.4 ms before and 11.7 ms after. The dense view displayed 90 nodes and 90 relationships with 16 labels and zero semantic-layout node-body overlaps in both runs. Its semantic layout render measured 337.6 ms before and 295.7 ms after. Its force-layout render measured 279.0 ms before and 274.3 ms after. Layout samples include fit and animation where they run. The browser workflow also verifies downloaded PNG, SVG, graph JSON and query results JSON.

These timings describe the local test runs. Browser layout behavior and citation traversal were unchanged. Three startups and seven warm samples per operation give a useful classroom baseline, with observed maxima subject to scheduling noise.

The underlying historical performance captures are outside the public bundle.
