"""checkout-gateway: public API. Stateless; the ledger enforces idempotency. Owns timeouts, retries, correlation IDs."""
import asyncio, json, os, random, time, uuid
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

LEDGER_URL = os.getenv("LEDGER_URL", "http://ledger-service:8001")
ATTEMPT_TIMEOUT = float(os.getenv("UPSTREAM_TIMEOUT_MS", "800")) / 1000   # per-attempt cap
DEADLINE = float(os.getenv("CHECKOUT_DEADLINE_MS", "2500")) / 1000         # total budget across all attempts
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "2"))
BACKOFF = os.getenv("RETRY_BACKOFF", "jitter")                             # jitter | none (naive, for drill 2)
BASE = float(os.getenv("RETRY_BASE_MS", "50")) / 1000
CAP = float(os.getenv("RETRY_CAP_MS", "400")) / 1000

REQS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"])
LAT = Histogram("http_request_duration_seconds", "HTTP latency", ["route"],
                buckets=(.005, .01, .025, .05, .1, .2, .3, .5, .75, 1, 2, 5))
ATTEMPTS = Counter("gateway_upstream_attempts_total", "Ledger call attempts", ["outcome"])
RETRIES = Counter("gateway_upstream_retries_total", "Retries issued to the ledger")

client: httpx.AsyncClient


@asynccontextmanager
async def lifespan(app):
    global client
    client = httpx.AsyncClient(limits=httpx.Limits(max_connections=200))
    yield
    await client.aclose()


class MetricsRoute(APIRoute):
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


app = FastAPI(title="checkout-gateway", lifespan=lifespan)
app.router.route_class = MetricsRoute


def log(event, **kw):
    print(json.dumps({"ts": round(time.time(), 3), "svc": "checkout-gateway", "event": event, **kw}), flush=True)


class CheckoutRequest(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)
    merchant_id: str = Field(min_length=1, max_length=64)
    amount_minor: int = Field(gt=0, le=10_000_000)
    currency: str = Field(min_length=3, max_length=3)


async def call_ledger(payload: dict, idem: str, rid: str):
    """Bounded retries: per-attempt timeout, overall deadline, optional full-jitter backoff.
    Retries only timeouts / connection errors / 5xx / 409-in-progress. The SAME Idempotency-Key is reused, so
    a retry after a lost ack replays the stored result instead of charging again."""
    start, outcome, resp = time.monotonic(), "none", None
    for attempt in range(MAX_RETRIES + 1):
        remaining = DEADLINE - (time.monotonic() - start)
        if remaining <= 0:
            break
        if attempt:
            RETRIES.inc()
            if BACKOFF == "jitter":
                await asyncio.sleep(min(random.uniform(0, min(CAP, BASE * 2 ** attempt)), max(remaining - 0.01, 0)))
        try:
            resp = await client.post(f"{LEDGER_URL}/charge", json=payload, timeout=min(ATTEMPT_TIMEOUT, remaining),
                                     headers={"Idempotency-Key": idem, "X-Request-ID": rid})
            if resp.status_code == 409:
                outcome = "in_progress"
            elif resp.status_code >= 500:
                outcome = "http_5xx"
            else:
                ATTEMPTS.labels("ok" if resp.status_code == 200 else "client_error").inc()
                return resp, attempt + 1, "done"
        except httpx.TimeoutException:
            outcome, resp = "timeout", None
        except httpx.TransportError:
            outcome, resp = "conn_error", None
        ATTEMPTS.labels(outcome).inc()
        log("upstream_attempt_failed", request_id=rid, attempt=attempt + 1, outcome=outcome)
    return resp, attempt + 1, outcome


@app.post("/checkout")
async def checkout(body: CheckoutRequest, request: Request):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex
    idem = request.headers.get("idempotency-key")
    hdr = {"X-Request-ID": rid}
    if not idem or len(idem) > 128:
        return JSONResponse({"error": "missing_or_invalid_idempotency_key", "request_id": rid}, 400, hdr)

    resp, attempts, outcome = await call_ledger(body.model_dump(), idem, rid)
    hdr["X-Attempts"] = str(attempts)
    if outcome == "done":
        data = resp.json()
        if resp.headers.get("idempotent-replay") == "true":
            hdr["Idempotent-Replay"] = "true"
        log("checkout_done", request_id=rid, idempotency_key=idem, status=resp.status_code, attempts=attempts)
        return JSONResponse({**data, "request_id": rid}, resp.status_code, hdr)

    status, err = {"timeout": (504, "upstream_timeout"), "in_progress": (409, "request_in_progress")}.get(
        outcome, (502, "upstream_unavailable"))
    log("checkout_failed", request_id=rid, idempotency_key=idem, outcome=outcome, attempts=attempts)
    return JSONResponse({"error": err, "request_id": rid}, status, hdr)


async def healthz(request):
    return JSONResponse({"status": "ok"})


async def health(request):
    return JSONResponse({"status": "ok"})

async def metrics(request):
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

app.add_route("/healthz", healthz)
app.add_route("/health", health)
