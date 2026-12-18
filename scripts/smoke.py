#!/usr/bin/env python3
"""Phase 1 smoke test: happy path, key reuse, concurrent duplicates, lost-ack replay. Needs: pip install httpx"""
import asyncio, sys, uuid
import httpx

GW, LEDGER = "http://localhost:8000", "http://localhost:8001"
BODY = {"order_id": "o-1", "merchant_id": "m-1", "amount_minor": 49900, "currency": "INR"}


async def entries(c, key):
    return (await c.get(f"{LEDGER}/admin/entries", params={"idempotency_key": key})).json()["count"]


async def faults(c, **kw):
    await c.post(f"{LEDGER}/admin/faults", json={"delay_ms": 0, "error_rate": 0, "error_mode": "before_commit", **kw})


async def main():
    ok = True
    def check(name, cond, detail=""):
        nonlocal ok; ok &= bool(cond); print(f"{'PASS' if cond else 'FAIL'}  {name} {detail}")

    async with httpx.AsyncClient(timeout=10) as c:
        await faults(c)
        k = uuid.uuid4().hex
        r1 = await c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k})
        r2 = await c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k})
        check("happy path + replay", r1.status_code == 200 and r2.json()["charge_id"] == r1.json()["charge_id"]
              and r2.headers.get("idempotent-replay") == "true" and await entries(c, k) == 1)
        r3 = await c.post(f"{GW}/checkout", json={**BODY, "amount_minor": 1}, headers={"Idempotency-Key": k})
        check("key reuse with different body -> 422", r3.status_code == 422)
        r4 = await c.post(f"{GW}/checkout", json=BODY)
        check("missing Idempotency-Key -> 400", r4.status_code == 400)

        await faults(c, delay_ms=400)                       # slow ledger, 30 concurrent duplicates
        k = uuid.uuid4().hex
        rs = await asyncio.gather(*[c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k}) for _ in range(30)])
        ids = {r.json().get("charge_id") for r in rs if r.status_code == 200}
        check("30 concurrent duplicates -> 1 ledger entry", await entries(c, k) == 1, f"ids={len(ids)} statuses={sorted({r.status_code for r in rs})}")

        await faults(c, delay_ms=1500)                      # gateway times out (800ms) while ledger still commits
        k = uuid.uuid4().hex
        r = await c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k})
        await asyncio.sleep(1.2)
        r5 = await c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k})
        check("timeout then retry -> still 1 entry", await entries(c, k) == 1, f"first={r.status_code} retry={r5.status_code}")

        await faults(c, error_rate=1.0, error_mode="after_commit")   # every ack lost after commit
        k = uuid.uuid4().hex
        r = await c.post(f"{GW}/checkout", json=BODY, headers={"Idempotency-Key": k})
        check("lost ack (after_commit) -> 1 entry", await entries(c, k) == 1, f"gateway={r.status_code} attempts={r.headers.get('x-attempts')}")
        await faults(c)
    sys.exit(0 if ok else 1)

asyncio.run(main())
