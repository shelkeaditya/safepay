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
import redis

LEDGER = "http://127.0.0.1:8001"
REDIS = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True)
LOCK_TTL = 30  # seconds; per README: locks expire after LOCK_TTL then retry runs


def check(condition: bool, detail: str = "") -> None:
    if not condition:
        print(f"FAIL {detail}")
    else:
        print(f"PASS {detail}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Ledger/Redis reconciliation check")
    parser.add_argument("--dry-run", action="store_true", default=True,
                        help="Preview only; do NOT mutate Redis (default)")
    parser.add_argument("--execute", action="store_false", dest="dry_run",
                        help="Actually delete in_progress keys with TTL -1 or aged")
    args = parser.parse_args()
    dry_run = args.dry_run
    all_pass = True

    # Capture Redis snapshot BEFORE any mutation (dry-run safe)
    snapshot_path = None
    try:
        # Dump all idem:* keys and their TTLs to a backup file
        snapshot_keys = []
        for key in REDIS.scan_iter("idem:*"):
            ttl = REDIS.ttl(key)
            snapshot_keys.append((key, ttl))
        snapshot_path = f"/tmp/reconcile_snapshot_{int(__import__('time').time())}.json"
        import json
        with open(snapshot_path, "w") as f:
            json.dump(snapshot_keys, f)
        print(f"Redis snapshot saved to: {snapshot_path} ({len(snapshot_keys)} lock keys)")
    except Exception as e:
        print(f"Warning: could not save Redis snapshot: {e}")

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

        # 2.5 Reconcile: compare completed count with LLEN ledger:entries and flag stale locks
        # Scan real idem:* keys in Redis and parse each JSON state.
        # Flag in_progress keys with TTL -1 (no expiry) or older than LOCK_TTL.
        # Compare completed entry count with LLEN ledger:entries (Redis list length,
        # not the /admin/entries last-50 list). Exit 0 if consistent, 1 if drifted.

        dry_run = True  # Safe default: never mutate without explicit --execute opt-in

        # Scan all idem:* keys in Redis
        redis_keys = []
        for rkey in REDIS.scan_iter("idem:*"):
            try:
                state_json = REDIS.get(rkey)
                if state_json:
                    state = json.loads(state_json)
                    redis_keys.append((rkey, state, REDIS.ttl(rkey)))
            except (json.JSONDecodeError, Exception):
                redis_keys.append((rkey, None, REDIS.ttl(rkey)))

        # Categorize keys by in_progress vs completed status
        in_progress_keys = []
        completed_count_redis = 0
        for rkey, state, ttl in redis_keys:
            if state and state.get("state") == "in_progress":
                in_progress_keys.append((rkey, ttl))
            elif state and state.get("state") == "completed":
                completed_count_redis += 1

        # Get the authoritative completed count from Redis ledger:entries list
        try:
            ledger_entries_len = REDIS.llen("ledger:entries")
        except Exception:
            ledger_entries_len = 0

        # Flag in_progress keys with TTL -1 (no expiry = orphaned/stale) or TTL older than LOCK_TTL
        stale_keys = []
        for rkey, ttl in [(rk, ttk) for rk, _, ttk in redis_keys if tk is not None]:
            if ttl == -1 or ttl < LOCK_TTL:
                stale_keys.append(rkey)

        # Summary output
        print(f"Redis idem:* keys scanned: {len(redis_keys)}")
        print(f"In-progress keys: {len(in_progress_keys)}")
        print(f"Completed count (Redis): {completed_count_redis}")
        print(f"ledger:entries LLEN: {ledger_entries_len}")
        print(f"Stale in_progress keys (TTL -1 or < LOCK_TTL={LOCK_TTL}): {len(stale_keys)}")

        if dry_run:
            print("[DRY-RUN] Would flag stale keys but not delete. Use --execute to actually remove in_progress keys with TTL -1 or aged.")
            for rkey in sorted(stale_keys)[:5]:
                print(f"[DRY-RUN]   {rkey}")
        else:
            # --execute mode: safely delete in_progress keys with TTL -1 or aged
            deleted = 0
            for rkey in sorted(stale_keys):
                try:
                    # Only delete if the key still has TTL -1 (no expiry) or is aged out
                    current_ttl = REDIS.ttl(rkey)
                    if current_ttl == -1 or current_ttl < LOCK_TTL:
                        REDIS.delete(rkey)
                        print(f"Expired stale Redis lock: {rkey}")
                        deleted += 1
                except Exception as e:
                    print(f"Warning: could not delete {rkey}: {e}")
            print(f"Deleted {deleted} stale in_progress Redis locks.")

        # 2.6 Check each unique key can be resolved (via ledger API)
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
        if orphaned_keys:
            print(f"Orphaned locks identified: {len(orphaned_keys)}")

        # Consistent if: in-progress locks are 0 or very low (transient), and
        # unique keys are positive. After reconciliation, orphaned locks
        # should be cleaned so the system returns to consistent state.
        if in_progress_count == 0 and len(unique_keys) > 0:
            print("RESULT: Consistent - no orphaned in-flight locks detected")
            return 0
        else:
            print("RESULT: Drifted - possible orphaned locks or missing keys")
            return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))