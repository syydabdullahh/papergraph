# Deploying PaperGraph on Render

PaperGraph serves its bundled public snapshot through a single Uvicorn worker. The offline command, `python -B -m src.run_explorer`, continues to listen on loopback and runs with NetworkX alone.

## Render web service settings

Create a Python web service with the repository root as its working directory. The [Python version file](../.python-version) selects the current Python 3.13 patch release. The [deployment requirements](../requirements-deploy.txt) pin the runtime packages, including Uvicorn's dependencies.

| Setting | Value |
| --- | --- |
| Build command | `python -m pip install -r requirements-deploy.txt && python -B -m src.verify_release` |
| Start command | `python -B -m src.deploy` |
| Health check path | `/healthz` |
| Port | Render's `PORT` variable. Local default is `10000`. |
| Custom domains | Add the exact hostnames as a comma-separated `PAPERGRAPH_ALLOWED_HOSTS` value if using custom domains. |

The start command binds to `0.0.0.0` with one worker. Render supplies `RENDER_EXTERNAL_HOSTNAME` for the service domain. Render can send health checks with a verified custom domain as the `Host` header, so include every hostname that should serve traffic. Host rules accept exact ASCII DNS names, IPv4 hostnames and valid optional ports in request headers. Local development defaults to `localhost` and `127.0.0.1` when no hostname is configured outside Render. A dashboard configuration is sufficient for this service. [Render web services](https://render.com/docs/web-services) · [Render health checks](https://render.com/docs/health-checks)

## Limits and reverse proxy

- One graph operation runs at a time. Up to 12 can wait for two seconds, allowing short bursts from graph controls. Excess requests receive HTTP `503`.
- Queries, JSON exports, analytics, and evidence summaries share a service-wide token bucket with a 36-request burst and 12 requests per second of refill. Requests above the budget receive HTTP `429`. Interactive graph filters and navigation use the bounded graph queue and traversal limits. Both overload responses include `Retry-After` when issued by PaperGraph. The shared budget works without relying on forwarded client addresses.
- At most eight JSON request bodies are read concurrently. POST requests require a declared length of at most 128 KiB and have a five-second total body-read deadline. Page and asset requests remain outside the graph queue. Uvicorn also applies a transport concurrency limit and short keep-alive timeout.
- The launcher disables Uvicorn access logs and forwarded-header interpretation. Render provides public HTTPS. PaperGraph validates the actual `Host` header and does not use `Forwarded` or `X-Forwarded-*` headers for identity, host selection, or rate limits.

## Integrity and rollout checks

Both the build command and the serving process verify the [public release manifest](../outputs/public_release_verification.json) against the listed files in binary mode. The deployment uses those existing artifacts directly. The manifest excludes itself from hashing, so review it together with the intended source revision. Keep the release files read-only at runtime.

The worker then validates the snapshot against the approved graph authority before reporting readiness. Health checks confirm the validated snapshot is still current without rehashing every file on each probe. The build uses the bundled release artifacts and requires no OpenAlex credentials.

### Linux verification on GitHub Actions

Once the [workflow](../.github/workflows/linux-deployment-verification.yml) is on the repository's default branch, open **Actions → Linux deployment verification → Run workflow**. Choose the branch to verify and start the run. Download **papergraph-linux-verification** from the run's **Artifacts** section. The artifact includes the JSON report and available build, server, and regression logs. The workflow has a 30-minute timeout and uses GitHub's read-only checkout permission without repository secrets. [GitHub manual workflow instructions](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)

The workflow installs the pinned production dependencies in a Python 3.13 image, verifies the approved files, and runs the Python suite in a network-isolated container. It starts the production server in a separate container with a hard 512,000,000-byte memory limit, swap disabled, and a 0.1 CPU quota. The report includes kernel limits, cold-start time to readiness, idle and peak container memory, timings for all 15 saved query demonstrations, and the HTTP checks for hostname validation, concurrency, rate limiting, and overload recovery.

Before a public rollout, run the browser checks from the [README](../README.md). Verify the public HTTPS hostname, all seven pages, the 13 query scenarios, and JSON, SVG, and PNG downloads on Render after deployment approval. Render Free spins down on idle, so measure cold starts separately from warm request latency. [Render Free service behavior](https://render.com/docs/free)
