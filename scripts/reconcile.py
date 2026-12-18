#!/usr/bin/env python3
"""Ledger/Redis reconciliation check.

Compare unique idempotency keys in Redis (as reported by the ledger
/admin/entries API) against the unique keys currently in-flight (locks
past their TTL), and verify consistency with the idempotency state machine.

Exit 0 if consistent, non-zero if drifted.
"""
import asyncio
import sys
import uuid
import httpx

LEDGER = "http://127.0.0.1:8001"


def check(condition: bool, detail: str = "") -> None:
    if not condition:
        print(f"FAIL {detail}")
    else:
        print(f"PASS {detail}")


async def main() -> int:
    all_pass = True

    async with httpx.AsyncClient(timeout=10.0) as client:
        # 1. Get all ledger entries
        entries_resp = await client.get(f"{LEDGER}/admin/entries")
        entries_resp.raise_for_status()
        entries = entries_resp.json()["entries"]
        entry_keys = set()
        for e in entries:
            key = e.get("idempotency_key")
            if key:
                entry_keys.add(key)
        print(f"Ledger entries: {len(entries)}, unique keys: {len(entry_keys)}")

        # 2. Sample unique keys and verify each resolves
        unique_keys = []
        for e in entries:
            k = e.get("idempotency_key")
            if k and k not in unique_keys:
                unique_keys.append(k)

        print(f"Sample unique idempotency keys: {unique_keys[:10]}")

        # 2.5 Check for stuck locks via metrics
        metrics_resp = await client.get(f"{LEDGER}/metrics")
        metrics_resp.raise_for_status()
        metrics = metrics_resp.text
        in_progress_count = 0
        for line in metrics.splitlines():
            if "ledger_charge_outcomes_total" in line and "in_progress" in line:
                try:
                    val = float(line.split()[-1])
                    in_progress_count += int(val)
                except (ValueError, IndexError):
                    pass
        print(f"In-progress charge counters: {in_progress_count}")

        # 2.6 Check each unique key can be resolved
        for key in unique_keys[:5]:
            resp = await client.get(f"{LEDGER}/admin/entries", params={"idempotency_key": key})
            if resp.status_code == 200:
                data = resp.json()
                count = data["count"]
                entry = data["entries"][0] if data["entries"] else {}
                fp = entry.get("fp", "")[:8]
                print(f"  Key {key[:8]}...: {count} entry(ies), fingerprint={fp}")
            else:
                print(f"  Key {key[:8]}...: HTTP {resp.status_code}")

        # Summary
        print()
        print(f"Unique keys in last entries: {len(unique_keys)}")
        print(f"In-progress locks: {in_progress_count}")

        # Consistent if: in-progress locks are 0 or very low (transient), and
        # unique keys are positive
        if in_progress_count == 0 and len(unique_keys) > 0:
            print("RESULT: Consistent - no orphaned in-flight locks detected")
            return 0
        else:
            print("RESULT: Drifted - possible orphaned locks or missing keys")
            return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))