"""ledger-service: simulated payment processor with Redis-backed idempotency + fault injection."""
import asyncio, hashlib, json, os, random, time, uuid
import redis.asyncio as redis
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field
from redis.exceptions import WatchError

r = redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), decode_responses=True)
LOCK_TTL = int(os.getenv("IDEMPOTENCY_LOCK_TTL_S", "30"))      # max time a request may stay IN_PROGRESS
RESULT_TTL = int(os.getenv("IDEMPOTENCY_RESULT_TTL_S", "86400"))
QUEUE_MAX = int(os.getenv("QUEUE_MAX_DEPTH", "1000"))          # 0 = never shed
# Fault flags (env = boot defaults; POST /admin/faults changes them at runtime for chaos drills)
FAULTS = {
    "delay_ms": int(os.getenv("SIMULATE_DELAY_MS", "0")),
    "error_rate": float(os.getenv("SIMULATE_ERROR_RATE", "0")),
    "error_mode": os.getenv("SIMULATE_ERROR_MODE", "before_commit"),  # before_commit | after_commit
}

REQS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"])
LAT = Histogram("http_request_duration_seconds", "HTTP latency", ["route"],
                buckets=(.005, .01, .025, .05, .1, .2, .3, .5, .75, 1, 2, 5))
CHARGES = Counter("ledger_charge_outcomes_total", "Charge outcomes", ["outcome"])

# Lua script: only delete the lock if we still own it (token matches)
_LUA_RELEASE_LOCK = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class MetricsRoute(APIRoute):  # route-level (not BaseHTTPMiddleware) so client disconnects can't cancel work
    def get_route_handler(self):
        inner = super().get_route_handler()
        async def handler(request: Request):
            t0, status = time.perf_counter(), 500
            try:
                resp = await inner(request); status = resp.status_code; return resp
            except RequestValidationError:
                status = 422; raise
            finally:
                REQS.labels(request.method, self.path, str(status)).inc()
                LAT.labels(self.path).observe(time.perf_counter() - t0)
        return handler


app = FastAPI(title="ledger-service")
app.router.route_class = MetricsRoute


def log(event, **kw):
    print(json.dumps({"ts": round(time.time(), 3), "svc": "ledger-service", "event": event, **kw}), flush=True)


class ChargeRequest(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)
    merchant_id: str = Field(min_length=1, max_length=64)
    amount_minor: int = Field(gt=0, le=10_000_000)   # integer minor units (paise/cents): never floats
    currency: str = Field(min_length=3, max_length=3)


def reply(status, body, **headers):
    return JSONResponse(body, status_code=status, headers=headers)


@app.post("/charge")
async def charge(body: ChargeRequest, request: Request):
    rid = request.headers.get("x-request-id", "-")
    idem = request.headers.get("idempotency-key")
    if not idem or len(idem) > 128:
        return reply(400, {"error": "missing_or_invalid_idempotency_key"})

    fp = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    key, token = f"idem:{idem}", uuid.uuid4().hex
    claim = json.dumps({"state": "in_progress", "fp": fp, "token": token})

    # 1) Atomically claim the key. Exactly one concurrent request wins SET NX.
    if not await r.set(key, claim, nx=True, ex=LOCK_TTL):
        raw = await r.get(key)
        rec = json.loads(raw) if raw else None
        if rec is None:                                   # lock expired between SET and GET; caller should retry
            CHARGES.labels("in_progress").inc()
            return reply(409, {"error": "request_in_progress"}, **{"Retry-After": "1"})
        if rec["fp"] != fp:                               # same key, different payload = client bug
            CHARGES.labels("key_reuse").inc()
            return reply(422, {"error": "idempotency_key_reuse"})
        if rec["state"] == "in_progress":                 # original still running: don't run a second one
            CHARGES.labels("in_progress").inc()
            return reply(409, {"error": "request_in_progress"}, **{"Retry-After": "1"})
        CHARGES.labels("replayed").inc()                  # completed: return the cached result, no side effect
        log("replay", request_id=rid, idempotency_key=idem, charge_id=rec["response"]["charge_id"])
        return reply(rec["status"], rec["response"], **{"Idempotent-Replay": "true"})

    # 2) We own the key. Anything that fails BEFORE commit releases it so a retry can run cleanly.
    f = dict(FAULTS)
    try:
        if f["delay_ms"]:
            await asyncio.sleep(f["delay_ms"] / 1000)
        if f["error_mode"] == "before_commit" and random.random() < f["error_rate"]:
            raise RuntimeError("injected_failure")
        if QUEUE_MAX and await r.llen("queue:tasks") >= QUEUE_MAX:
            CHARGES.labels("shed").inc()
            await r.eval(_LUA_RELEASE_LOCK, 1, key, token)
            return reply(503, {"error": "queue_full"}, **{"Retry-After": "2"})

        # 3) Commit atomically: ledger entry + follow-up tasks (outbox) + COMPLETED record, all or nothing.
        #    WATCH guards against our lock having expired (slow request) and another request taking over.
        charge_id = "ch_" + uuid.uuid4().hex[:12]
        response = {"charge_id": charge_id, "status": "succeeded", "order_id": body.order_id,
                    "amount_minor": body.amount_minor, "currency": body.currency}
        entry = {**response, "merchant_id": body.merchant_id, "idempotency_key": idem, "ts": time.time()}
        async with r.pipeline(transaction=True) as p:
            await p.watch(key)
            if await p.get(key) != claim:
                raise WatchError("lost_lock")
            p.multi()
            p.rpush("ledger:entries", json.dumps(entry))
            for kind in ("settlement", "notification"):
                p.lpush("queue:tasks", json.dumps({"task_id": f"{charge_id}:{kind}", "type": kind,
                                                   "charge_id": charge_id, "enqueued_at": time.time()}))
            p.set(key, json.dumps({"state": "completed", "fp": fp, "status": 200, "response": response}),
                  ex=RESULT_TTL)
            await p.execute()
    except WatchError:
        CHARGES.labels("lost_lock").inc()
        return reply(409, {"error": "request_in_progress"}, **{"Retry-After": "1"})
    except RuntimeError:
        CHARGES.labels("injected_error").inc()
        await r.eval(_LUA_RELEASE_LOCK, 1, key, token)
        log("injected_error", request_id=rid, mode="before_commit")
        return reply(500, {"error": "injected_failure"})

    CHARGES.labels("committed").inc()
    log("committed", request_id=rid, idempotency_key=idem, charge_id=charge_id)
    # after_commit: the charge is durable but the caller sees a 500 ("lost ack"). The retry must replay, not re-charge.
    if f["error_mode"] == "after_commit" and random.random() < f["error_rate"]:
        CHARGES.labels("injected_error").inc()
        log("injected_error", request_id=rid, mode="after_commit")
        return reply(500, {"error": "injected_failure"})
    return reply(200, response)


@app.get("/admin/faults")
async def get_faults():
    return FAULTS


@app.post("/admin/faults")
async def set_faults(update: dict):
    for k, cast in (("delay_ms", int), ("error_rate", float), ("error_mode", str)):
        if k in update:
            FAULTS[k] = cast(update[k])
    if FAULTS["error_mode"] not in ("before_commit", "after_commit"):
        FAULTS["error_mode"] = "before_commit"
    log("faults_updated", **FAULTS)
    return FAULTS


@app.get("/admin/entries")
async def entries(idempotency_key: str | None = None):
    """Ground truth for drills: how many times did the side effect actually run?"""
    rows = [json.loads(x) for x in await r.lrange("ledger:entries", 0, -1)]
    if idempotency_key:
        rows = [x for x in rows if x["idempotency_key"] == idempotency_key]
    return {"count": len(rows), "entries": rows[-50:]}


async def healthz(request):
    try:
        await r.ping(); return JSONResponse({"status": "ok"})
    except Exception:
        return JSONResponse({"status": "redis_unreachable"}, status_code=503)


async def metrics(request):
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

app.add_route("/healthz", healthz)
app.add_route("/metrics", metrics)
