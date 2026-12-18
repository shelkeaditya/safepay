#!/usr/bin/env python3
"""Repeatable ledger idempotency, fault-injection, and telemetry checks."""
import asyncio
import sys
import uuid

import httpx

LEDGER = "http://127.0.0.1:8001"
BODY = {
    "order_id": "fault-matrix-order",
    "merchant_id": "fault-matrix-merchant",
    "amount_minor": 1299,
    "currency": "INR",
}


def sample(metrics: str, name: str, **labels: str) -> float:
    """Read one labeled Prometheus text-format sample, returning zero if absent."""
    prefix = f"{name}{'{'}"
    for line in metrics.splitlines():
        if not line.startswith(prefix):
            continue
        rendered_labels = line[len(prefix):].split("}", 1)[0]
        if all(f'{key}="{value}"' in rendered_labels for key, value in labels.items()):
            try:
                return float(line.rsplit(None, 1)[1])
            except (IndexError, ValueError):
                return 0.0
    return 0.0


async def faults(client: httpx.AsyncClient, *, delay_ms=0, error_rate=0.0,
                 error_mode="before_commit") -> None:
    response = await client.post(
        f"{LEDGER}/admin/faults",
        json={"delay_ms": delay_ms, "error_rate": error_rate, "error_mode": error_mode},
    )
    response.raise_for_status()


async def ledger_metrics(client: httpx.AsyncClient) -> str:
    response = await client.get(f"{LEDGER}/metrics")
    response.raise_for_status()
    return response.text


async def entry_count(client: httpx.AsyncClient, key: str) -> int:
    response = await client.get(f"{LEDGER}/admin/entries", params={"idempotency_key": key})
    response.raise_for_status()
    return int(response.json()["count"])


async def charge(client: httpx.AsyncClient, key: str, body=None) -> httpx.Response:
    return await client.post(
        f"{LEDGER}/charge",
        json=body or BODY,
        headers={"Idempotency-Key": key},
    )


async def main() -> int:
    failures = []
    total_checks = 0

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal total_checks
        total_checks += 1
        print(f"{'PASS' if condition else 'FAIL'}  {name}{(': ' + detail) if detail else ''}")
        if not condition:
            failures.append(name)

    async with httpx.AsyncClient(timeout=10.0) as client:
        await faults(client)
        try:
            # Concurrent claims: one request owns the key; a subsequent request replays it.
            duplicate_key = f"fault-matrix-duplicate-{uuid.uuid4().hex}"
            await faults(client, delay_ms=300)
            before = await ledger_metrics(client)
            concurrent = await asyncio.gather(
                *(charge(client, duplicate_key) for _ in range(8)),
            )
            initial_successes = [r for r in concurrent if r.status_code == 200]
            replay = await charge(client, duplicate_key)
            count = await entry_count(client, duplicate_key)
            after = await ledger_metrics(client)
            replayed_delta = (
                sample(after, "ledger_charge_outcomes_total", outcome="replayed")
                - sample(before, "ledger_charge_outcomes_total", outcome="replayed")
            )
            check(
                "concurrent duplicate charge commits once and replays",
                count == 1 and len(initial_successes) == 1
                and replay.status_code == 200
                and replay.headers.get("idempotent-replay") == "true"
                and replay.json().get("charge_id") == initial_successes[0].json().get("charge_id")
                and replayed_delta >= 1,
                f"entries={count}, initial_200={len(initial_successes)}, replay={replay.status_code}",
            )

            # A key is bound to the request fingerprint, not merely the response cache.
            reuse = await charge(client, duplicate_key, {**BODY, "amount_minor": BODY["amount_minor"] + 1})
            check(
                "different payload with same key returns 422",
                reuse.status_code == 422 and await entry_count(client, duplicate_key) == 1,
                f"status={reuse.status_code}",
            )

            # A slow direct ledger call completes; both the outcome counter and latency histogram advance.
            await faults(client, delay_ms=1200)
            delay_key = f"fault-matrix-delay-{uuid.uuid4().hex}"
            before = await ledger_metrics(client)
            delayed = await charge(client, delay_key)
            after = await ledger_metrics(client)
            delay_count_delta = (
                sample(after, "http_request_duration_seconds_count", route="/charge")
                - sample(before, "http_request_duration_seconds_count", route="/charge")
            )
            delay_sum_delta = (
                sample(after, "http_request_duration_seconds_sum", route="/charge")
                - sample(before, "http_request_duration_seconds_sum", route="/charge")
            )
            committed_delta = (
                sample(after, "ledger_charge_outcomes_total", outcome="committed")
                - sample(before, "ledger_charge_outcomes_total", outcome="committed")
            )
            check(
                "delay drill updates charge counter and latency histogram",
                delayed.status_code == 200 and await entry_count(client, delay_key) == 1
                and delay_count_delta >= 1 and delay_sum_delta >= 1.0 and committed_delta >= 1,
                f"status={delayed.status_code}, count_delta={delay_count_delta:g}, latency_delta={delay_sum_delta:.3f}s",
            )

            # Before-commit failures release the claim, so the same key can later commit once.
            await faults(client, error_rate=1.0, error_mode="before_commit")
            before_key = f"fault-matrix-before-{uuid.uuid4().hex}"
            before = await ledger_metrics(client)
            failed = await charge(client, before_key)
            after_failure = await ledger_metrics(client)
            injected_delta = (
                sample(after_failure, "ledger_charge_outcomes_total", outcome="injected_error")
                - sample(before, "ledger_charge_outcomes_total", outcome="injected_error")
            )
            failed_count = await entry_count(client, before_key)
            await faults(client)
            retried = await charge(client, before_key)
            check(
                "before-commit failure is metered and leaves no entry until retry",
                failed.status_code == 500 and injected_delta >= 1 and failed_count == 0
                and retried.status_code == 200 and await entry_count(client, before_key) == 1,
                f"first={failed.status_code}, injected_error_delta={injected_delta:g}, retry={retried.status_code}",
            )

            # After-commit failures lose only the acknowledgement; retry must return cached data.
            await faults(client, error_rate=1.0, error_mode="after_commit")
            after_key = f"fault-matrix-after-{uuid.uuid4().hex}"
            before = await ledger_metrics(client)
            lost_ack = await charge(client, after_key)
            after_failure = await ledger_metrics(client)
            committed_delta = (
                sample(after_failure, "ledger_charge_outcomes_total", outcome="committed")
                - sample(before, "ledger_charge_outcomes_total", outcome="committed")
            )
            injected_delta = (
                sample(after_failure, "ledger_charge_outcomes_total", outcome="injected_error")
                - sample(before, "ledger_charge_outcomes_total", outcome="injected_error")
            )
            replay = await charge(client, after_key)
            check(
                "after-commit lost ack is metered and replay stays single-entry",
                lost_ack.status_code == 500 and committed_delta == 1 and injected_delta == 1
                and await entry_count(client, after_key) == 1
                and replay.status_code == 200
                and replay.headers.get("idempotent-replay") == "true"
                and await entry_count(client, after_key) == 1,
                f"first={lost_ack.status_code}, replay={replay.status_code}, entries={await entry_count(client, after_key)}",
            )
        finally:
            await faults(client)

        restored = (await client.get(f"{LEDGER}/admin/faults")).json()
        check(
            "fault settings reset",
            restored == {"delay_ms": 0, "error_rate": 0.0, "error_mode": "before_commit"},
            f"faults={restored}",
        )
        final_metrics = await ledger_metrics(client)
        check(
            "charge latency histogram has observations",
            sample(final_metrics, "http_request_duration_seconds_count", route="/charge") >= 1
            and sample(final_metrics, "http_request_duration_seconds_sum", route="/charge") > 0,
            "http_request_duration_seconds_count and _sum are nonzero",
        )

    print(f"RESULT  {total_checks - len(failures)}/{total_checks} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
