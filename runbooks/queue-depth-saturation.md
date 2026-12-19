# Worker Queue Depth Saturation (QueueDepthSaturation)

## Symptom
`worker_queue_depth` is above 800, approaching `QUEUE_MAX_DEPTH` (1000). Settlement/notification tasks are backing up.

## How to confirm
- `worker_queue_depth > 800`
- `kubectl -n safepay get pods -l app=worker-queue` — check worker pod restarts/crashes.
- `kubectl -n safepay logs -l app=worker-queue` for processing errors.

## Likely causes
- Worker crash left tasks stuck in `queue:processing` with no recovery sweep (see G2 in docs/GAPS.md).
- Worker throughput too low for incoming charge volume (`WORKER_CONCURRENCY=4`, `TASK_DURATION_MS=200`).
- Ledger enqueueing tasks faster than workers can drain them.

## Mitigation
- Restart the worker-queue deployment so stuck processing tasks can be recovered/requeued.
- Increase `WORKER_CONCURRENCY` or reduce `TASK_DURATION_MS` if headroom allows.
- Throttle incoming load (stop loadgen) to let the queue drain.

## How to verify recovery
- `worker_queue_depth` falls below 800 and the alert resolves.
- `worker_processing_depth` trends to 0 (no stuck tasks).