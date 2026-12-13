"""Read-only production smoke checks and optional bounded loopback performance gate."""

import argparse
import http.client
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

ROUTES = ("/api/live", "/api/ready", "/api/agents", "/login")
METRICS = "/api/operations/metrics"


def origin(url: str, load: bool) -> SplitResult:
    target = urlsplit(url)
    local = target.hostname in ("127.0.0.1", "::1")
    if (
        not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or target.path not in ("", "/")
        or target.scheme not in ("http", "https")
        or not (target.scheme == "https" or local)
        or (load and not local)
        or target.port == 0
    ):
        raise ValueError("Use an HTTPS origin or a loopback IP. Load requires a loopback IP.")
    return target


def request(target: SplitResult, path: str, token: str = "", expected: int = 200) -> None:
    connection = (
        http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    )
    client = connection(target.hostname or "", target.port, timeout=5)
    try:
        client.request("GET", path, headers={"Authorization": f"Bearer {token}"} if token else {})
        response = client.getresponse()
        body = response.read(2_000_001)
        if response.status != expected or len(body) > 2_000_000:
            raise ValueError(f"Unexpected response (HTTP {response.status})")
        if not response.getheader("x-request-id"):
            raise ValueError("Missing request ID")
        if expected != 200:
            return
        if not response.getheader("strict-transport-security"):
            raise ValueError("Production headers missing")
        if path.startswith("/api/") and "no-store" not in (
            response.getheader("cache-control") or ""
        ):
            raise ValueError("Cache policy missing")
        if path == METRICS:
            if (
                b"afq_http_requests_total{" not in body
                or b"afq_automation_store_readable 1.0" not in body
            ):
                raise ValueError("Metrics or job storage unavailable")
        elif path == "/login":
            if b"<form" not in body:
                raise ValueError("Login page unavailable")
        else:
            data = json.loads(body)
            if path == "/api/live" and data != {"ok": True}:
                raise ValueError("Liveness failed")
            if path == "/api/ready" and (
                not isinstance(data, dict) or data.get("ready") is not True
            ):
                raise ValueError("Readiness failed")
            if path == "/api/agents" and (not isinstance(data, list) or not data):
                raise ValueError("Agent registry unavailable")
            if path == "/api/health" and data != {
                "ok": True,
                "execution_host": "local-fastapi-uvicorn",
            }:
                raise ValueError("Unexpected anonymous health response")
    finally:
        client.close()


def summary(samples: list[tuple[float, bool]], budget: int) -> dict[str, float | bool]:
    values = sorted(ms for ms, _ in samples)
    errors = sum(not ok for _, ok in samples)
    p95 = values[math.ceil(0.95 * len(values)) - 1]
    return {
        "samples": len(values),
        "errors": errors,
        "p50_ms": round(values[(len(values) - 1) // 2], 2),
        "p95_ms": round(p95, 2),
        "max_ms": round(values[-1], 2),
        "passed": not errors and p95 <= budget,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--load", action="store_true")
    parser.add_argument("--samples", type=int, default=40, help="Measured requests per route")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--p95-ms", type=int, default=750)
    parser.add_argument("--report", type=Path, default=Path("output/deployment.json"))
    args = parser.parse_args()
    if not (1 <= args.workers <= 10 and 20 <= args.samples <= 250 and args.p95_ms > 0):
        parser.error("Require 1–10 workers, 20–250 samples per route and a positive budget")
    try:
        target = origin(args.url, args.load)
    except ValueError as error:
        parser.error(str(error))
    api = os.environ.get("API_AUTH_TOKEN", "")
    metrics = os.environ.get("METRICS_TOKEN", "")
    if not api or not metrics or api == metrics:
        parser.error("Set distinct API_AUTH_TOKEN and METRICS_TOKEN environment variables")
    checks: dict[str, str] = {}
    results: dict[str, dict[str, float | bool]] = {}
    for name, path, credential, expected in [
        ("live", "/api/live", "", 200),
        ("ready", "/api/ready", "", 200),
        ("health", "/api/health", "", 200),
        ("login", "/login", "", 200),
        ("workspace_protected", "/api/agents", "", 401),
        ("metrics_protected", METRICS, "", 401),
        ("metrics_scope", "/api/agents", metrics, 401),
        ("agents", "/api/agents", api, 200),
        ("metrics", METRICS, metrics, 200),
    ]:
        try:
            request(target, path, credential, expected)
            checks[name] = "passed"
        except (OSError, http.client.HTTPException, ValueError) as exc:
            checks[name] = type(exc).__name__
    passed = all(value == "passed" for value in checks.values())
    elapsed = 0.0
    if passed and args.load:

        def sample(path: str) -> tuple[str, float, bool]:
            start = time.perf_counter()
            try:
                request(target, path, api if path == "/api/agents" else "")
                ok = True
            except (OSError, http.client.HTTPException, ValueError):
                ok = False
            return path, (time.perf_counter() - start) * 1000, ok

        timings: dict[str, list[tuple[float, bool]]] = {path: [] for path in ROUTES}
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for path, ms, ok in pool.map(sample, ROUTES * args.samples):
                timings[path].append((ms, ok))
        elapsed = time.perf_counter() - start
        results = {path: summary(samples, args.p95_ms) for path, samples in timings.items()}
        passed = all(row["passed"] for row in results.values())
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "passed": passed,
        "checks": checks,
        "load_requested": args.load,
        "workers": args.workers,
        "p95_budget_ms": args.p95_ms,
        "requests_per_second": round(args.samples * len(ROUTES) / elapsed, 2) if elapsed else None,
        "routes": results,
    }
    content = json.dumps(report, indent=2)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(content + "\n", encoding="utf-8")
    print(content)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
