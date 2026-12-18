#!/usr/bin/env python3
"""Release gate - SLO/burn breach check over a lookback window.

Queries Prometheus HTTP API (http://127.0.0.1:9090/api/v1/query) using the
same PromQL as observability/alerts.yml. Reads current fault state from the
ledger /admin/faults endpoint. Prints a clear pass/fail report and exits 0
(healthy) or 1 (SLO/burn breach).

Run it while healthy (expect exit 0). Usage: python3 scripts/release_gate.py
"""
import sys
import asyncio
import httpx


PROMETHEUS = "http://127.0.0.1:9090"
LEDGER = "http://127.0.0.1:8001"


def fetch_promql(client: httpx.AsyncClient, query: str) -> str | None:
    """Query Prometheus API and return the first sample value, or None on no data."""
    try:
        resp = await client.get(f"{PROMETHEUS}/api/v1/query", params={"query": query}, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        result = data["data"]["result"]
        if not result:
            return None
        # Return the value as string (could be int or float)
        return result[0]["value"][1]
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None


def parse_float_or_none(val) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


async def main() -> int:
    # Prometheus queries matching observability/alerts.yml
    queries = {
        "5xx_rate": sum(rate(http_requests_total{status=~"5.."}[1m])) / sum(rate(http_requests_total[1m])),
        "p95_latency": histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[1m])) by (le, route)),
        "injected_errors": increase(ledger_charge_outcomes_total{outcome="injected_error"}[5m]),
    }

    # Prometheus query strings (for human-readable reporting)
    promql_strings = {
        "5xx_rate": "sum(rate(http_requests_total{status=~\"5..\"}[1m])) / sum(rate(http_requests_total[1m]))",
        "p95_latency": 'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[1m])) by (le, route))',
        "injected_errors": 'increase(ledger_charge_outcomes_total{outcome="injected_error"}[5m])',
    }

    thresholds = {
        "5xx_rate": 0.10,
        "p95_latency": 1.0,
        "injected_errors": 5,
    }

    failures = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        # 1. Read current faults from ledger
        try:
            faults_resp = await client.get(f"{LEDGER}/admin/faults")
            faults_resp.raise_for_status()
            faults = faults_resp.json()
        except httpx.HTTPError as e:
            print(f"WARNING: Could not fetch ledger faults: {e}")
            faults = {}

        # 2. Query Prometheus for SLO metrics
        metrics = {}
        for key, promql in promql_strings.items():
            val = await fetch_promql(client, promql)
            metrics[key] = val
            if val is None:
                print(f"[WARN] Prometheus query returned no data: {promql_strings[key]}")

        # 3. Evaluate 5xx error rate
        five_xx_rate = parse_float_or_none(metrics.get("5xx_rate"))
        if five_xx_rate is None:
            failures.append("5xx error rate: no data available")
        elif five_xx_rate > thresholds["5xx_rate"]:
            failures.append(f"5xx error rate breach: {five_xx_rate:.4f} > {thresholds['5xx_rate']}")
        else:
            print(f"1) 5xx error rate: {five_xx_rate:.4f} (threshold: {thresholds['5xx_rate']}) PASS")

        # 4. Evaluate p95 latency
        p95_latency = parse_float_or_none(metrics.get("p95_latency"))
        if p95_latency is None:
            failures.append("p95 latency: no data available")
        elif p95_latency > thresholds["p95_latency"]:
            failures.append(f"p95 latency breach: {p95_latency:.3f}s > {thresholds['p95_latency']}s")
        else:
            print(f"2) p95 latency: {p95_latency:.3f}s (threshold: {thresholds['p95_latency']}s) PASS")

        # 5. Evaluate injected errors
        injected_errors = parse_float_or_none(metrics.get("injected_errors"))
        if injected_errors is None:
            failures.append("injected errors: no data available")
        elif injected_errors >= thresholds["injected_errors"]:
            failures.append(f"injected error count breach: {injected_errors:.0f} >= {thresholds['injected_errors']}")
        else:
            print(f"3) Injected errors: {injected_errors:.0f} (threshold: {thresholds['injected_errors']}) PASS")

        # 6. Report current faults
        print()
        print(f"Current faults: {faults}")
        print()

        # 7. Print result
        if failures:
            print(f"RESULT: BREACH - {', '.join(failures)}")
            return 1
        else:
            print("RESULT: PASS - all SLOs within bounds")
            return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
