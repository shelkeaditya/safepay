#!/usr/bin/env python3
"""Load generator for SafePay: steady traffic to POST /checkout.

Flags:
  --rps       requests per second (default 10)
  --duration  run duration in seconds (default until Ctrl-C)
  --repeat-ratio (default 0.1, reuse earlier idempotency keys to exercise replays)
"""
import argparse
import asyncio
import time
import uuid
import sys

import httpx


def main():
    parser = argparse.ArgumentParser(description="SafePay load generator")
    parser.add_argument("--rps", type=float, default=10, help="requests per second")
    parser.add_argument("--duration", type=float, default=0, help="run duration in seconds (0 = until Ctrl-C)")
    parser.add_argument("--repeat-ratio", type=float, default=0.1, help="fraction of requests that reuse earlier keys")
    args = parser.parse_args()

    rps = args.rps
    duration = args.duration
    repeat_ratio = args.repeat_ratio

    base = "http://127.0.0.1:8000"
    body = {"order_id": "o-1", "merchant_id": "m-1", "amount_minor": 49900, "currency": "INR"}

    sent = 0
    status_2xx = 0
    status_4xx = 0
    status_5xx = 0
    replays = 0
    start_time = time.monotonic()
    key_pool = []

    async def send_request(key=None):
        nonlocal sent, status_2xx, status_4xx, status_5xx, replays
        sent += 1
        headers = {"Idempotency-Key": key} if key else {}
        try:
            resp = await httpx.AsyncClient(timeout=10).post(f"{base}/checkout", json=body, headers=headers)
            if resp.status_code == 200:
                status_2xx += 1
            elif resp.status_code == 409:
                status_4xx += 1
                replays += 1
            elif resp.status_code >= 500:
                status_5xx += 1
            else:
                status_4xx += 1
        except Exception:
            pass

    async def generate_and_send():
        nonlocal rps, repeat_ratio
        i = 0
        while True:
            key = uuid.uuid4().hex[:128]
            key_pool.append(key)
            i += 1
            await asyncio.sleep(1.0 / rps)
            if i > 20:
                repeat_count = int(len(key_pool) * repeat_ratio)
                for _ in range(min(repeat_count, len(key_pool))):
                    old_key = key_pool.pop(0)
                    await send_request(old_key)

    try:
        asyncio.run(generate_and_send())
    except KeyboardInterrupt:
        pass
    elapsed = time.monotonic() - start_time
    print(f"\nSummary (elapsed: {elapsed:.1f}s):")
    print(f"  sent: {sent}")
    print(f"  2xx: {status_2xx}")
    print(f"  4xx: {status_4xx}")
    print(f"  5xx: {status_5xx}")
    print(f"  replays: {replays}")


if __name__ == "__main__":
    main()