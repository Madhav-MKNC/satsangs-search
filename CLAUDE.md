# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Fully local app that identifies a satsang recording from a short audio/video clip (often downloaded from YouTube and re-encoded): returns original relative path, exact timestamp, confidence, and playback from that point. Spec: `overview.md` plus `overview_2.md` (must work like Shazam on external audio). Media corpus: `satsangs/` (~36 GB, ~1,974 files, 27 collections, mostly MP3).

## Commands

```
python -m pip install -r requirements.txt
python backend/app.py          # API + React UI at http://127.0.0.1:5000
```

Indexing is triggered from the UI or `POST /api/index/start`, and runs in parallel worker threads. It is resumable and incremental. FFmpeg comes from PATH or from `imageio-ffmpeg`; `config/config.json` may set `ffmpeg_path` and `workers` (0 = auto).

## Architecture

Backend modules under `backend/` (flat imports; run `python backend/app.py` from repo root):

- `app.py` - Flask API/static serving. Endpoints: `/api/status`, `/api/config`, `/api/index/start` (accepts `master_dir`, `workers`), `/api/index/status`, `/api/recordings`, `/api/media/<id>` (Range playback), `/api/search` (multipart `clip`). Status exposes `needs_reindex`.
- `scanner.py` - recursive scan; relative paths with forward slashes are the recording identifier.
- `audio_processor.py` - FFmpeg decode to mono 11025 Hz s16le PCM, float32 samples. One decode per search/index task.
- `fingerprint_engine.py` - versioned algorithm (`FINGERPRINT_VERSION = 4`). Spectrogram (N_FFT 1024, hop 1024), local maxima at -70 dB after peak normalization, top 3 peaks/frame. Pairs each anchor with next 6 peaks within 1-63 frames and hashes absolute frequencies plus a **log2 time delta**: `(f1//2) << 13 | (f2//2) << 5 | log2(dt)*4`. High entropy is deliberate: the earlier ratio-based hash collapsed to ~67k distinct values over 193M fingerprints (12.8k rows per lookup, 10+ minute searches). Absolute hashes give ~10M distinct values at full scale. `detect_peaks` is separate so the matcher can re-hash resampled variants.
- `matcher.py` - decodes the clip, detects peaks once per variant, and retries resampling at `QUERY_VARIANTS = (1.0, 1.02, 0.98, 1.05, 0.95, 1.04, 0.96)` to undo pitch/tempo shifts (stops early at `CONFIDENT_Z=9`). Log-spaced delta bins absorb a few percent of tempo drift after resampling. Each attempt queries SQLite by hash, votes offsets at 0.1 s, picks the strongest window (half-window `max(3, min(10, int(duration*0.1)))` bins), scores with a Poisson z-score against background collisions, requires `MIN_HITS=12` and `MIN_Z=5.5`, and fits offset-vs-query-time to return the timestamp at clip start. Never decodes originals during search.
- `indexer.py` - scans, skips unchanged size+mtime+indexed files, processes changed/new files in a `ThreadPoolExecutor` (auto workers = min(CPU, 12)), writes to SQLite from the main thread, removes stale recordings, records per-file errors. On fingerprint-version mismatch it deletes the DB file and starts a clean index.
- `database.py` - SQLite `database/fingerprints.db`, WAL, `mmap_size` 1 GB. `fingerprints` is a `WITHOUT ROWID` table clustered on `(fingerprint_hash, recording_id, timestamp)` so lookups read the primary key directly with no separate index or extra table copy. Also `recordings` and `meta (key, value)` holding `fingerprint_version`. Indexing connections use `synchronous=OFF`.
- `config.py` - `config/config.json` (`master_dir`, `ffmpeg_path`, `workers`).

Frontend has no build step: `frontend/index.html` loads vendored React/Babel from `frontend/vendor/` and compiles `frontend/app.jsx` in-browser. Tabs: Dashboard, Indexing, Search. Playback uses `/api/media/<id>` and seeks to the returned timestamp. Search warns when a reindex is needed.

## Validated behavior

Tested on local recordings with 10-30 s clips: exact clips, 32-64 kbps re-encodes, low-pass, noise, 30% volume, 2% tempo change, and 2-5% pitch+speed shifts matched with timestamp within ~0.05 s. Unrelated recordings returned no match. Search is ~0.2 s at any index size; a 20-hour, 2.6M-row index finds the right recording in 10/10 cases with posting lists of at most ~76 rows per hash (old ratio hashes: 41,450). Index build rate measured at ~1150x realtime on 4 worker threads.

## Hard constraints

- Fully local: no cloud, external APIs, or hosted AI models at runtime.
- No venv, Docker, Redis, Celery, background worker infrastructure, or DB server.
- No test suites or test infrastructure.
- No overengineering or unnecessary abstractions.
- Never move, rename, or modify files under `satsangs/`; preserve names and hierarchy.
- Searches must never reprocess the collection.
- Keep the existing Flask + React + SQLite architecture.
