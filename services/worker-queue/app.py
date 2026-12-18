"""worker-queue: consumes settlement/notification tasks with a capped pool so depth + backpressure are observable."""
import asyncio, json, os, time
from contextlib import asynccontextmanager
import redis.asyncio as redis
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

r = redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), decode_responses=True)
CONCURRENCY = int(os.getenv("WORKER_CONCURRENCY", "4"))      # the cap: more tasks than this wait in the queue
TASK_MS = int(os.getenv("TASK_DURATION_MS", "200"))          # simulated downstream (bank / notifier) latency
QUEUE, PROCESSING = "queue:tasks", "queue:processing"

DEPTH = Gauge("worker_queue_depth", "Tasks waiting")
PROC_DEPTH = Gauge("worker_processing_depth", "Tasks claimed (in flight, or orphaned by a crash)")
INFLIGHT = Gauge("worker_tasks_in_flight", "Tasks running in this process")
TASKS = Counter("worker_tasks_total", "Tasks handled", ["type", "result"])
AGE = Histogram("worker_task_age_seconds", "Enqueue -> completion", buckets=(.25, .5, 1, 2, 5, 10, 30, 60, 120))
bg: set = set()


def log(event, **kw):
    print(json.dumps({"ts": round(time.time(), 3), "svc": "worker-queue", "event": event, **kw}), flush=True)


async def handle(raw: str, sem: asyncio.Semaphore):
    task = json.loads(raw)
    INFLIGHT.inc()
    try:
        done_key = f"task_done:{task['task_id']}"
        if await r.exists(done_key):                         # at-least-once delivery -> idempotent handling
            TASKS.labels(task["type"], "duplicate").inc()
        else:
            await asyncio.sleep(TASK_MS / 1000)              # pretend to settle / notify
            await r.set(done_key, 1, ex=86400)
            AGE.observe(time.time() - task["enqueued_at"])
            TASKS.labels(task["type"], "done").inc()
        await r.lrem(PROCESSING, 1, raw)                     # ack only after the work is done
    except Exception as e:                                   # left in PROCESSING; recovery sweep is a Phase 2 item
        TASKS.labels(task["type"], "failed").inc()
        log("task_failed", task_id=task["task_id"], error=str(e))
    finally:
        INFLIGHT.dec(); sem.release()


async def consumer():
    sem = asyncio.Semaphore(CONCURRENCY)
    while True:
        await sem.acquire()                                  # take a slot BEFORE dequeuing -> real backpressure
        try:
            raw = await r.blmove(QUEUE, PROCESSING, 1, src="RIGHT", dest="LEFT")   # reliable queue (FIFO)
        except Exception as e:
            sem.release(); log("redis_error", error=str(e)); await asyncio.sleep(1); continue
        if raw is None:
            sem.release(); continue
        t = asyncio.create_task(handle(raw, sem)); bg.add(t); t.add_done_callback(bg.discard)


async def sampler():
    while True:
        try:
            DEPTH.set(await r.llen(QUEUE)); PROC_DEPTH.set(await r.llen(PROCESSING))
        except Exception:
            pass
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    app.state.tasks = [asyncio.create_task(consumer()), asyncio.create_task(sampler())]
    yield
    for t in app.state.tasks:
        t.cancel()


app = FastAPI(title="worker-queue", lifespan=lifespan)


async def healthz(request):
    alive = not request.app.state.tasks[0].done()
    return JSONResponse({"status": "ok" if alive else "consumer_dead"}, status_code=200 if alive else 503)


async def metrics(request):
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

app.add_route("/healthz", healthz)
app.add_route("/metrics", metrics)
