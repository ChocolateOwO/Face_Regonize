# Mice Hub follow-ups after launch readiness (2026-12-01)

This covers five Face_Regonize gaps found after `docs/launch-readiness-2026-11-26.md`. They are C1-C5 below, from the Hub request `friend_requests_to_send_2026-11-26.md` (including Hub request 18) and a code audit of origin/main `e876e0c`.

**Isolation.** Everything was measured on this project's own PC, in a fresh clone of origin/main with its own venv:

- scratch database (a copy of the QA synthetic DB: 6 people, public InsightFace samples);
- scratch storage and `LOCALAPPDATA`;
- test login admin/admin123;
- Dummy port 8010 only.

**Hardware.** RTX 4050 Laptop GPU (6 GB), onnxruntime-gpu 1.29.0, buffalo_l, det_size 320, dual inference mode.

**Evidence labels:**
- **[real GPU]** the real model in-process or over HTTP on this PC;
- **[synthetic]** test fixtures (fake Drive, fake model);
- **[double]** a local stand-in for the Hub's camera routes.

## C1: idle video-scheduler CPU (Hub request 18)

**Cause.** `video_scheduler.dispatch()` ran `tick()` every 0.25 s. Each tick called `local_video_experiment.list_jobs()` once per free worker slot. That parsed every job's `state.json` under `video._lock`; the text was cached, the parse was not.

**Change:**
- A per-job summary (status, kind, scheduler version, render status) is keyed by the same file identity `(inode, mtime ns, size)` as the existing text cache. Any write, by this process or not, changes it.
- `tick()` parses only queued or running scheduler jobs.
- Telemetry, `decorate()` and the queue-size check use the summaries.
- Every change that can admit work already sets `_wake`, so the fallback poll is 2 s. It is only needed for waits on RAM or disk space freed elsewhere.

**Measurement** [synthetic]: `c1_measure.py`, one completed job with a 6.55 MB `state.json`, 30 s idle, then 5 enqueues; 2 rounds interleaved.

| | Pristine `e876e0c` | Candidate |
|---|---|---|
| `video-scheduler` thread CPU while idle | 20.5%, 24.2% of one core | 0.52%, 0.42% |
| Enqueue to source start | 126-330 ms | 58-231 ms |

**Tests:** `test_video_scheduler_idle.py`:
- no parse over 40 idle ticks;
- the summary follows a write, an outside replace and a delete;
- enqueue, finish and cancel wake the loop within 0.5 s while it is in its long wait;
- three threads calling `tick()` concurrently never dispatch a source twice.

All existing video suites pass.

## C2: `/api/look/batch` gave the live session a second shape

**Cause.** With hybrid off (the default), `detect_faces_batch` embedded all faces of a request in one call. The `/api/look` live session therefore saw a different batch size on almost every batch request. On onnxruntime 1.29 + CUDA each size change costs that session extra time: 120-270 ms on this GPU (2026-11-25).

**Change:** `_batch_feats()` uses `_embed_aligned` like `/api/look`:
- batch 1 per face;
- or, when hybrid is on, batch 8 on the hybrid session for 3+ faces.

F1 stays reverted; hybrid stays opt-in.

**Recognition equivalence** [real GPU]: `c2_equiv.py`, the same process, LIVE lane, 200 images in requests of 4 frames.

| Check | Result |
|---|---|
| Images | 200 |
| Faces | 213 |
| Faces within ±0.05 of the 0.45 threshold | 24 |
| Images whose count or boxes changed | 0 |
| Identity or threshold decisions changed | 0 |
| Lowest embedding cosine, old vs new | 0.9999995 |
| Largest best-score difference | 0.00011 |

**Latency** [real GPU, HTTP]: `c2_bench.py`, a fresh server per run, old/new interleaved, 3 rounds × 30 s per scenario.
- Both endpoints use the same changing face counts (1,1,1,2,1,0,1,1,3,1).
- `/api/look` takes one frame per request; `/api/look/batch` takes four consecutive frames (3-7 faces).

| Scenario (ranges over 3 rounds) | Old | New |
|---|---|---|
| `/api/look` alone, 10 req/s: p95 | 213-287 ms | 102-204 ms |
| Mixed (`/api/look` 10 req/s + batch 5 req/s): `/api/look` p95 | 1035-2305 ms | 343-370 ms |
| Mixed: `/api/look` p99 | 1041-2305 ms | 393-474 ms |
| Mixed: `/api/look` non-200 (429) per 30 s | 11-21 | 0 |
| Mixed: `/api/look/batch` p95 | 1137-2392 ms | 357-381 ms |
| `/api/look/batch` alone, closed loop: frames/s | 2.9-7.2 | 14.9-21.6 |
| `/api/look/batch` alone: p95 | 925-2246 ms | 231-457 ms |

**Decision:** keep.
- Decisions are preserved.
- The shared-session regression is demonstrated: `/api/look` p95 is 3-6× higher when batch requests run alongside.
- The batch endpoint gets faster, not slower.

**Variance:** round 0 old was the slowest (cold machine). The interleaved ranges do not overlap in any mixed or batch metric.

## C3: identity backfill and the GPU

**Path verified:**
- The backfill runs on its own dedicated InsightFace instance (`identity_backfill_service._build_face_app`). It deliberately never takes the kiosk inference lock; an existing test enforces this.
- `busy_reason()` pauses it between photos (Event batch, live lock held, recent kiosk scan).
- It had no yield and no Hub lease.

**Change:** each detector call (global pass or tile) and each chunk of 8 embeddings, as Event Photo does:
1. `inference_priority.yield_to_interactive()`;
2. then `hub_scheduler.lease("backfill")` (fail-open; a no-op unless `MICE_HUB_GPU_LEASE=1`).

There is still no local inference lock, so the Hub is never awaited while one is held. Same calls in the same order.

**Tests:** `test_identity_backfill_gpu.py`, with a fake Hub with the real contract:
- one lease per model call, held during the call;
- the lease is requested before the model runs, with the lock guard still active;
- yields once per model call;
- unreachable Hub → fails open with identical candidates;
- released when the model call fails.

## C4: cold first look after a start (experiment, not shipped)

**Cause.** The startup warm-up runs on a blank image. No face is found, so alignment (scikit-image, loaded lazily) and the recognition path with real input are first paid by a real request.

**What was tried:** `engine.warm_up_faces()` after `init_hybrid()`:
- one detect + align + embed per lane, on InsightFace's bundled public sample `t1.jpg` (6 faces), and on a one-face crop of it;
- nothing matched or stored;
- no Hub lease;
- a missing photo or any error left the old warm-up;
- `RECONIZE_FACE_WARMUP=0` turned it off.

**Measurement** [real GPU, HTTP]: `c4_bench.py`, 20 fresh starts, each with its own DB copy. The variants are interleaved, 5 per cell; the first request is either a 1-face or a 6-face frame.

| | Warm-up off | Warm-up on |
|---|---|---|
| First 1-face `/api/look` | 1566-2668 ms | 136-255 ms |
| First 6-face `/api/look` | 2133-5213 ms | 208-450 ms |
| Second request | 120-364 ms | 46-141 ms |
| Spawn → health 200 | 22.3-30.8 s | 27.8-32.7 s |
| The warm-up itself | n/a | 2.3-3.6 s |
| Whole-GPU memory after start | 715-745 MB | 793-825 MB (+~75 MB) |
| 12-image decision set (statuses, identities) | identical in all 20 starts | identical |

**Decision:** not shipped. It misses two of the agreed acceptance criteria:
- first 6-face look ≤ 150 ms on 5 of 5 starts (measured 208-450 ms);
- startup ≤ +1.5 s (the warm-up alone adds 2.3-3.6 s on this PC).

It does move about 2 s of the first look into startup. The code and its unit tests are kept outside Git in `Reconize_Dummy/patch/2026-12-01_hub-followups/dropped_c4/` in case the criteria are revisited.

Startup and first-look times on this PC were slower today than on 2026-11-26 (7.5 s start, 0.45-0.6 s first crowd look). Both variants were measured under the same conditions.

## C5: Hub camera list deadline

**Cause.** The Hub answers `/api/cameras` only after `ffmpeg -list_devices`, which takes up to 10 s when cold. Reconize gave up after 3 s, so a cold Hub showed no cameras. Simply waiting longer would also hold back the CCTV page's local cameras, because the page lists both together.

**Change:**
- `GET /api/hub/cameras` still answers within 3 s.
- One background fetch per Hub, with a 12 s deadline for connect, answer and body, keeps going. Concurrent requests share it.
- Until it answers, the page gets the last good list, marked `stale` with `age_seconds` (at most 60 s old), or an empty list marked `pending`.
- The CCTV page shows "Mice Hub cameras: showing the last known list from N s ago. <reason>", or the pending/failure reason.
- While the list is pending it looks again, up to 5 times 3 s apart, and starts saved Hub cameras that are not running.
- Stream timeouts (connect 3 s, read 10 s) and local cameras are unchanged.

**Tests:**
- `test_hub_camera_list.py` (13): cold discovery → pending then fresh; repeat requests share one Hub fetch; a Hub past the deadline gives the stale list; a failing Hub's reason is passed on; expiry; another Hub address does not inherit the list; the whole-fetch deadline; the HTTP route bounded.
- `hub-stream.test.mjs`: the notice texts.

**Browser smoke** [double]: `c5_smoke.mjs`, headless Chromium → candidate backend on 8010 (scratch data) → `c5_fixture_hub.py` on 18642, starting with a cold list cache.

| Step | Result |
|---|---|
| Cold discovery: the Hub takes 7 s to list | Camera section rendered at 3.6 s with "The Mice Hub is still listing its cameras." Local camera listed. "Hub · QA Cam" appeared without a reload at 7.9 s; the notice then cleared. |
| Repeat request (Hub fast) | Hub camera listed 0.28 s after a reload; API 22 ms, fresh |
| Hub past the 12 s deadline (20 s) | API answered in 3.03 s with the last good list (`stale`, `pending`). The page showed "showing the last known list from 6 s ago". |
| Hub answering HTTP 500 | Stale list + "The Mice Hub answered HTTP 500 …", 22 ms |
| 62 s after the last good list | Empty list; the notice shows the HTTP 500 reason |

The fixture Hub saw 8 list requests in all.

The only console errors were the CCTV page's probes of the Local Agent on `:8101`, which was not running in this test.

## Reproduce

The harness is in `Reconize_Dummy/patch/2026-12-01_hub-followups/harness/` (outside Git, local test assets):

```
python c1_measure.py --backend <backend> --out c1.json
python c2_equiv.py --backend <backend> --db <QA db copy> --images <F1 images> --images <F1 images_var> --out c2_equiv.json
python c2_bench.py --py <venv python> --backend <backend> --db <QA db> --out c2_bench.json --reps 3 --seconds 30
python c4_bench.py --py <venv python> --backend <backend> --db <QA db> --out c4_bench.json --starts 5
python c5_fixture_hub.py <QA faces dir>   # then the browser smoke c5_smoke.mjs against an isolated server on 8010
```
