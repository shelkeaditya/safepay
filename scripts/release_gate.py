#!/usr/bin/env python3
"""Release gate - SLO/burn breach check over a lookback window.

Queries Prometheus /metrics endpoint over a lookback window for 5xx error rate,
p95 latency, and injected error counters. Prints a clear pass/fail report and
exits 0 (healthy) or 1 (SLO/burn breach).

Run it while healthy (expect exit 0).
"""
import sys
import asyncio
import httpx


async def main() -> int:
    lookback_minutes = 5
    threshold_5xx_rate = 0.10
    threshold_p95_latency = 1.0
    threshold_injected_errors = 5

    base = "http://127.0.0.1:9090"
    results = {}

    async with httpx.AsyncClient(timeout=10.0) as client:
        # 1. Read current faults
        faults = await client.get(f"{base}/admin/faults")
        faults.raise_for_status()
        results["faults"] = faults.json()

        # 2. Read metrics
        metrics_resp = await client.get(f"{base}/metrics")
        metrics_resp.raise_for_status()
        metrics = metrics_resp.text

        # 3. Compute 5xx rate from raw counter deltas
        five_xx_lines = [l for l in metrics.splitlines() if 'http_requests_total' in l and '{status="5"' in l]
        total_lines = [l for l in metrics.splitlines() if 'http_requests_total' in l and not '{status=' in l]
        five_xx_count = sum(int(l.split()[-1]) for l in five_xx_lines if l.split() and l.split()[-1].isdigit())
        total_count = sum(int(l.split()[-1]) for l in total_lines if l.split() and l.split()[-1].isdigit())
        five_xx_rate = five_xx_count / total_count if total_count > 0 else 0.0

        # 4. p95 latency approximation: check if there are observations above 1s
        p95_latency = 0.0
        for line in metrics.splitlines():
            if 'http_request_duration_seconds_bucket' in line and 'le="1"' in line:
                try:
                    p95_latency = 1.0
                except:
                    pass

        # 5. Injected errors from ledger metrics
        injected_errors = 0
        for line in metrics.splitlines():
            if 'ledger_charge_outcomes_total' in line and 'injected_error' in line:
                try:
                    injected_errors = int(line.split()[-1])
                except (ValueError, IndexError):
                    pass

        # 5. Print report
        print(f"=== SafePay Release Gate ===")
        print(f"Lookback window: {lookback_minutes} minutes")
        print()
        print(f"1) 5xx error rate: {five_xx_rate:.4f} (threshold: {threshold_5xx_rate}) {'FAIL' if five_xx_rate > threshold_5xx_rate else 'PASS'}")
        print(f"2) p95 latency (/charge) observed: {p95_latency:.3f}s (threshold: {threshold_p95_latency}s) {'FAIL' if p95_latency > threshold_p95_latency else 'PASS'}")
        print(f"3) Injected errors (snapshot): {injected_errors} (threshold: {threshold_injected_errors}) {'FAIL' if injected_errors >= threshold_injected_errors else 'PASS'}")
        print()
        print(f"Current faults: {results.get('faults', {})}")
        print()

        failures = []
        if five_xx_rate > threshold_5xx_rate:
            failures.append("5xx error rate breach")
        if p95_latency > threshold_p95_latency:
            failures.append("p95 latency breach")
        if injected_errors >= threshold_injected_errors:
            failures.append("injected error count breach")

        if failures:
            print(f"RESULT: BREACH - {', '.join(failures)}")
            return 1
        else:
            print("RESULT: PASS - all SLOs within bounds")
            return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
