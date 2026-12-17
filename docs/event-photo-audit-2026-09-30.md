# Event Photo audit — 30 September 2026

Scope: Main and Dummy Event Photo processing. No change to models, thresholds,
live identity decisions, privacy policy, video experiments, Drive originals,
user photos/databases/results, or migration 006. No commit/push.

## Runtime and models

At initial inspection Main was `main` at `4e986178f9ed02c964ccc20007d91cfe01516c70`.
Only unrelated `.vscode/` was untracked. Dummy is a directory copy, not a Git
repository. Event pipeline, detector, engine, mask and destination services
were identical; recognition-index differences were line endings only.

Main frontend: PID 23220, Vite, Main/frontend working directory, port 5173,
proxy `/api` to 127.0.0.1:8000. Main backend: PID 2208, Uvicorn
`app.main:app`, Main/backend working directory. Database resolves to
`Main/backend/database/app.db`, storage to `Main/backend/storage` from the
relative `.env` settings. Dummy was stopped. Its launcher uses Main's Python
environment with Dummy/backend as working directory; its `.env` points to
`Dummy/backend/database/app.db` and `Dummy/backend/storage`, ports 5180/8010.
No credentials were changed. See final handoff for any later service changes.

Both use InsightFace `buffalo_l`, with only detection and recognition enabled:

| File in `%USERPROFILE%/.insightface/models/buffalo_l` | SHA-256 |
|---|---|
| `det_10g.onnx` (16,923,827 bytes; SCRFD detector) | `5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91` |
| `w600k_r50.onnx` (174,383,860 bytes; recognition) | `4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43` |

Installed versions: InsightFace 1.0.1, ONNX Runtime GPU 1.29.0,
OpenCV 5.0.0.93, NumPy 2.5.2. Detector input 320×320, detector threshold 0.5;
cosine match threshold 0.45. No DB threshold override was present in either
environment. Event device setting defaults to `auto`.

Provider evidence: Main startup logged CUDA initialization and warm inference.
An isolated Dummy synthetic run loaded these exact files; both detector and
recognizer sessions reported CUDA first, CPU fallback second, and inference
produced GPU activity. TensorRT was advertised but unusable (runtime DLLs
missing), and the engine explicitly selects CUDA/CPU, not TensorRT. Dummy had
no live backend at audit start, so there was no live Dummy provider to claim.
The synthetic run confirms what its current code actually loaded on this PC.

Evidence: `face_recognition/engine.py:get_face_app`, `detect_faces`,
`inference_lock`; `face_recognition/index.py:RecognitionIndex.match_batch`;
`services/event_photo_detection_service.py:collect_candidates`,
`detect_event_faces`; `main.py:on_startup`; `services/settings_cache.py`.

`event_identity_gallery.py` is a separate multi-reference scorer used for
offline candidate metadata. Automatic Event results still use
`recognition_index.match_batch`; harvested candidates are not trusted matches.
The kiosk path is unchanged.

## Concurrency and the slowdown

Both DBs contain `use_concurrent_pipeline=true`; startup loads this setting
into the cache. Each inspected batch froze `workflow_version=2`, so its path
is the concurrent pipeline regardless of later flag edits. There was no
authenticated runtime-cache probe; the creation flag is supported by DB and
startup code, and the inspected batch's execution path by its frozen version.

Hardware: 12 logical CPUs, 31.71 GiB RAM; NVIDIA RTX 4050 Laptop GPU,
6141 MiB VRAM, driver 610.78. With the observed available RAM, the computed
profile is fetch 4, decode 3, inference 1, render 4, commit 1, global admission
10. All five queues are bounded to the admission size. The original runs did
not persist their worker profile or stage timings; their exact historical
free-RAM-derived admission size cannot be reconstructed.

Stages and serialization:

* Fetch: independent service-account Drive clients, up to four downloads.
* Decode: up to three image decodes plus ORIGINAL writes.
* Inference: exactly one photo worker. The shared process-wide inference lock
  covers the global detector, all tiles and all face embeddings; kiosk and
  enrollment share it. Matching is a vectorized CPU matrix operation. Consent
  and identity reads occur here, on one photo at a time.
* Render: up to four workers; privacy masks, logo, encoding, candidate metadata,
  SORTED/MEDIA/AMBIENCE writes and thumbnails. These can overlap the next photo's
  inference. Candidate cache has a short lock; DB reads occur here too.
* Commit: one SQLite result writer, one atomic transaction per photo; progress
  bookkeeping also writes SQLite. SQLite serializes writers. Pause admission
  and registry/control locks are additional coordination points.
* Drive export: separate explicit destination operation after local results,
  sequential upload loop guarded per batch; not an automatic sixth overlapping
  stage. No real Drive timing was measured.

The inference lock is per process, not a cross-process GPU scheduler. Running
Main and Dummy together can compete for the same GPU/RAM.

For 6000×4000 images, `_starts` produces 13×9 tiles: **117 tiled detector calls
plus one global call**, followed by one embedding per deduplicated face.
This crowd-recall behavior intentionally stays unchanged. Multiple photos in
flight therefore do not mean multiple simultaneous GPU inferences. UI counters
advance at commit, which can look sequential while other stages overlap.

**Proven regression:** `run()` retained a list of every `PhotoWorkItem` until
batch completion. Each completed item retained compressed bytes, a full decoded
image, render bytes and possible exception traceback frames. The semaphore
bounded unfinished work, but not retained completed photos. A 24-megapixel BGR
image alone is 68.7 MiB. This explains sustained RAM growth and the observed
allocation failures; it is not evidence of a changed model or CPU fallback.

The fix creates work items only upon admission and releases heavy payloads
after commit/failure/cancellation, before releasing the slot. Worker-local
scratch images remain bounded by worker count. It does not reduce resolution,
remove crowd tiles, raise inference concurrency or alter matching.

## Measurements and limitations

Read-only original job evidence:

| Environment | Job ID | Initial completed / total | Failure evidence | Median interval between saved successes |
|---|---|---:|---|---:|
| Main | `fa717bd1568d4de4bfa0127a24d4ec57` | 513 / 916 | OpenCV allocation failure; 14 failed, 11 rejected | 3.612 s |
| Dummy | `9dabc3045aa24d1a9df1b2f4ebfc347c` | 175 / 916 | NumPy unable to allocate 68.7 MiB; 1 failed | 3.926 s |

Main's initial last output preceded the currently running backend's startup;
Dummy was stopped. These persisted `processing` labels initially represented
interrupted runs, not active workers. Later in this audit the app received user
Pause/Resume requests. Main then finished its pass with **891 processed,
14 failed, 11 rejected**, status `needs_retry`, finished 00:40:47 on September
30; its October 6 retention deadline did not move. The agent did not initiate
these requests, rerun user photos or alter these records.

Bounded synthetic pipeline comparison: 80 black 1920×1080 JPEGs, isolated DB
and storage, real decode/render/output/commit, simulated fetch 20 ms and
inference 40 ms, same 4/3/1/4/1 profile and admission 6. Instrumentation uses
plain fake functions: mocking with call-history retention would itself retain
every image and invalidate the RSS measurement.

| Metric | Before | After |
|---|---:|---:|
| Completed outputs | 80 | 80 |
| Time | 5.474 s | 5.148 s |
| Throughput | 14.61 photos/s | 15.54 photos/s |
| Peak unfinished photos | 6 | 6 |
| Peak decoded work-item payloads retained | 80 | 6 |
| Additional peak process RSS | 527.0 MiB | 85.0 MiB |
| Process CPU (100% = one logical core) | 93.3% | 111.7% |
| Peak fetch/decode/inference/render/commit workers | 4/3/1/4/1 | 4/3/1/4/1 |
| Mean fetch / decode / inference service time | 26.2 / 69.9 / 49.5 ms | 23.9 / 66.1 / 47.4 ms |
| Mean render (including output) / commit | 152.3 / 42.9 ms | 142.1 / 41.0 ms |

This demonstrates bounded memory, not a promised 6% production speedup. The
small throughput difference is within host scheduling/load variation. Fake
inference does not exercise the GPU or estimate real Drive throughput.

Separate real-model synthetic benchmark: three 6000×4000 gradient images,
zero faces, 118 detector calls each. Detection 4.481 / 3.868 / 6.572 s; decode
453 / 521 / 562 ms; JPEG encode 209 / 562 / 300 ms; single temporary file write
2.7 / 5.0 / 3.7 ms. A deliberately full-image synthetic Gaussian blur took
581 / 1040 / 979 ms; this is a CPU stress measurement, **not the usual per-face
privacy-render duration**. Warm recognition on synthetic pixels/landmarks
averaged 24.3 ms; matching 30 synthetic embeddings against 130 synthetic people
averaged 17.0 ms. Process CPU 68.0%; sampled GPU utilization ranged 1–82%,
total-device VRAM peaked 917 MiB (includes the existing Main process/display).
No real photos, downloaded media or enrollment embeddings were used.

Exact historical decode, detection, matching, render and Drive timings were
not recorded. Commit gaps cannot separate these stages. No claim about actual
recognition accuracy or production before/after throughput is justified here.

## Output completeness and lifecycle

Finalization now requires `processed == total - rejected` AND zero failures
before `ready`. Missing or overcounted accepted photos remain incomplete. Local
staging is retained if accepted items are unaccounted for. Existing manifest
validation separately checks each recorded MEDIA file, safe paths, nonempty
bytes and required SORTED copies before export. No human Review gate is added.

Pause/Resume, queued cancellation, staged-source reuse, restart recovery,
retry idempotency, atomic result commits, expiry deadlines and delete isolation
are covered by the existing `test_stop_delete`, `test_retry_idempotency`,
`test_replace_retry`, `test_photo_batch_retention`, `test_workflow_v2_lifecycle`
and output-completeness suites. All real records remain untouched.

## REVISION 2 status

“Done” below means code plus automated evidence, not an invented live-cloud or
physical-machine acceptance result.

| Item | Status and evidence |
|---|---|
| D1 | Done in both: `BoxEditor.tsx`, `boxGeometry.ts`, `face_geometry_service.py`, regeneration/thumbnail tests. Large MEDIA-only SVG editor, original-coordinate geometry, zoom/pan; declined box cannot shrink outside the detected region; rollback and thumbnail revision safeguards. |
| D2 | Done in both: `mask_style_service.py`, `_apply_privacy_mask`, batch form and mask tests. Gaussian default, four built-ins, validated PNG, padded blur underneath and failure fallback. |
| F1 | Done for candidate capture/backfill: per-photo transactional, deterministic bounded buckets, model/version metadata, lifecycle cleanup; promotion hard-disabled. No labeling or trusted-candidate UI added. |
| F2 | Partial overall: evaluation infrastructure already exists in Dummy (`event_identity_eval.py`, tests and CLI), deliberately absent from Main. Grouped calibration/holdout and quality/false-match/privacy metrics exist. Human labels and privacy/data-handling decision remain pending; no thresholds/strategy selected from synthetic evidence. |
| H | Partial acceptance: destination folder Picker and metadata/capability revalidation, shared-drive flags, account handling, token origin/header/no-store protections and mocked tests exist. Independent of video source listing. Actual connected-account Picker consent/upload is still a manual cloud check; no real cloud action performed. |
| P0 | Pending physical Machine 2 test. Exact steps below. |
| P1 | Done in code/tests: `refuse_if_event_work_in_flight` checks persisted pending/processing/uploading, active pipeline registry and upload reservations. Do not bypass it for an active job. |
| J2 | Done in both: full-resolution MEDIA-only `ImageViewer.tsx`, zoom/pan, next/previous, no ORIGINAL UI URL. |
| L1 | Done in both: People add form fetches the next participant ID as a non-reserving prefill. |
| O | Done in both: one `ExportSelectionPanel` used by ZIP and Drive; `export_selection_service` shares eligibility. MEDIA/SORTED/AMBIENCE only, including selected people. Existing test loader repaired; no export behavior changed. |
| I1/I2/I3 | Done in both: server-side People/PDPA/Attendees pages and whole-dataset counts, compatibility tests. |
| I5 | New in Dummy, pending visual/manual acceptance: preview bounded to 50 by the UI; 20/50/100 row pages; result errors filtered before pagination; whole-job PDPA summaries; non-overlapping polling and visible request errors. Old unpaged API callers remain compatible. Main Import unchanged. |
| Local upload / crowd resolution | Existing implementation and regression tests pass: selection summary/progress, decode validation, full-resolution outputs, tiling/deduplication, safe writes. No new gap found requiring architecture changes. |
| E2/E3/E4 | Removed; no new UI, category or READY gate. Historical rows, old export compatibility and migration 006 retained. |

Import pagination changes retrieval only. It does not change enrollment,
duplicate strategy, consent precedence or import execution. The list-of-jobs
endpoint keeps its legacy response because the audited Import page does not
consume it; row payloads are the active UI bottleneck addressed here.

## Machine 2 — physical acceptance still required

1. Use another computer with its own clone, `.env`, DB, storage and model cache.
   Do not share a working tree, SQLite file or storage folder with Main. Use
   synthetic people/media and record its baseline HEAD/tag, OS, Python/Node,
   provider, ports and free disk. Do not copy Main data/credentials.
2. Configure the existing GitHub updater through the normal account setup.
   Check `git remote -v`, branch/tracking and published release/tag. No commit,
   release or push is authorized by this audit; test only an existing approved
   release. Never disable TLS or globally trust arbitrary Git directories.
3. Run preflight first. Record each failure verbatim and fix that specific
   machine issue (permissions, safe-directory ownership, dependency, connectivity
   or missing release), rather than treating one machine's pass as universal.
4. Start a synthetic Event batch; request update preflight while processing and
   during a synthetic Drive-upload reservation test. It must refuse without
   stopping work. Pause must drain workers before any maintenance operation.
5. Once all work is idle, snapshot that machine's own test DB/storage using its
   supported backup flow; record retention deadline/output manifest. Apply the
   approved existing update and verify health, version, settings, identities,
   Event output and deadlines, then repeat to prove no duplicate update.
6. On that disposable installation test rollback after a failed startup/health
   check. Verify previous code and the matching local test-data snapshot return;
   verify no missing/duplicate outputs and no changed retention deadline. Never
   force-reset a dirty production tree to make a test pass.
7. Save sanitized preflight/update/rollback logs and both HEADs. Until someone
   performs these physical steps, P0 remains pending.

## Manual checks

* Main Event batch: after the verified backend fix is loaded, use its existing
  **Retry unresolved** action for the 14 failed photos; do not create a new
  batch or reprocess the 891 completed outputs. Verify 905 accepted MEDIA
  outputs when retries succeed, with 11 separately listed rejections. The agent
  has not clicked Retry. Preserve the original retention deadline.
* Dummy Import: use only a synthetic CSV with more than 100 rows. Check 20/50/100
  page sizes, last page, stable summary totals, visible request-error banner,
  confirmation once, bounded result-error pages and unchanged error CSV.
* Destination Picker: manually use the connected account, select an authorized
  destination folder, confirm writable metadata and upload a small synthetic
  selection. Verify MEDIA/SORTED/AMBIENCE selection parity with ZIP and idempotent
  retry. Do not change the video source flow or permissions.
* D1/D2: on synthetic completed MEDIA, zoom/pan and enlarge a declined face box;
  save, confirm thumbnail refresh and full padded blur under emoji/custom PNG.
  ORIGINAL must never appear in the browser. No new Review screen should exist.

Browser automation was unavailable in this session (empty browser inventory;
opening the in-app browser reported unavailable). The Import change stays in
Dummy for visual review rather than claiming a browser pass.

## Verification, files and handoff

| Check | Result |
|---|---|
| New memory test against old pipeline | Failed as expected: 30 retained images at admission cap 3 |
| Focused Dummy pipeline/completeness/atomicity | 21 passed |
| Focused Dummy import pagination/completion guards | 6 passed |
| Focused frontend import/export | 7 passed |
| Full Dummy backend | 779 passed (224.454 s) |
| All Dummy frontend tests | 25 passed |
| Full Main backend after backend promotion | 735 passed (197.793 s) |
| All Main frontend tests | 40 passed |
| Typecheck / production build | Passed in both environments |
| Isolated Dummy HTTP integration | Normal QA login; synthetic 125-row preview returns 50; page 3 returns 25; no import started |
| Browser visual check | Blocked: no browser provider available |

The five pre-existing frontend export-test failures were an outdated dependency
loader (`ExportSelectionPanel` missing), not export failures. The repaired tests
load the real helper. Main build retains the existing >500 kB chunk warning.
Expected injected failures/warnings in backend logs are not failed tests.

Changed in both environments:

* `backend/app/services/event_pipeline_service.py`
* `backend/app/services/photo_processing_service.py`
* `backend/tests/test_event_pipeline_memory.py` (new)
* `backend/tests/test_event_completion_guard.py` (new)
* `frontend/tests/photo-batch-download.test.mjs`

Additional Dummy-only implementation/tests:

* `backend/app/api/imports.py`
* `backend/tests/test_import_pagination.py` (new)
* `frontend/src/pages/Import.tsx`
* `frontend/tests/import-pagination.test.mjs` (new)

Main documentation: this report, `CURRENT_TASK.md`, `PROJECT_CONTEXT.md`.
Dummy receives this report and its own current-task handoff. Backups, benchmark
scripts and local QA artifacts remain under ignored `patch/2026-09-30_event-audit`;
they are not app storage and are not staged. Unrelated `.vscode/` is untouched.

Main remains **http://localhost:5173**, using Main backend 8000. After tests,
the exact Main backend PID/path was checked immediately before stopping it.
The first attempt refused because CPU activity was present; no process stopped.
A later check showed only result-page reads, 0% CPU and no active Event/import/
video job metadata. Only Main backend PID 2208 was restarted, not a process
tree or frontend. New server PID 26872, CUDA warm-up successful, health OK.
Read-only post-restart metadata confirms counts and deadline unchanged. No
automatic Event resume or retry occurred. The existing record remains
`needs_retry`, awaiting the user's explicit action.

For Import visual review, an **isolated Dummy QA instance** is running at
**http://127.0.0.1:5410** with backend 8010. Windows reserves TCP 5174–5373,
including the usual Dummy 5180; no reservation/configuration was changed.
Its DB/storage are under Dummy's ignored
`patch/2026-09-30_event-audit/manual-test/`, not Dummy's existing data.
All cloud credentials are blank in this QA process; its video storage is also
redirected into that QA directory so startup cannot modify existing experiments.

Use the test-only account **eventqa / Synthetic-491-only**. Select Import and
upload `patch/2026-09-30_event-audit/synthetic-import-125.csv` from Main's audit
folder. Confirm 50 rows first, 25 on page 3, page-size changes and global total
125. The file has no face photos; select “no photo column” if prompted. Import
execution is optional and affects only this disposable QA installation. This
account is not a Main login. Do not enter real participant data in this QA run.

No commit, push, tag, VERSION change or model/dependency installation occurred.
