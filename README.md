# Satsang Finder

Offline clip matching for the local satsang collection. Upload a short audio or video clip (including external / YouTube-derived audio); the app returns the original recording, its relative path, the exact timestamp, confidence, and playback from that point.

Python + Flask, React (vendored, no build step), SQLite, FFmpeg, and a Shazam-style landmark fingerprint engine built for re-encoded and pitch/tempo-shifted audio.

## Requirements

- System Python 3.10+ (no virtual environment)
- FFmpeg. The app uses a system `ffmpeg` if present, otherwise the binary bundled with `imageio-ffmpeg`.

## Install

```
python -m pip install -r requirements.txt
```

## Run

```
python backend/app.py
```

Open http://127.0.0.1:5000.

1. Indexing tab: set the master directory (defaults to `D:\bhakti\satsangs`), choose parallel workers (0 = auto, up to 12), start indexing.
2. Dashboard shows totals, indexed duration and fingerprint count.
3. Search tab: upload a clip and search. Clips of 10-30 seconds work best; 5 seconds is the lower limit.

The fingerprint format is versioned. If the index was built by an older version, the app reports that a reindex is required; starting indexing then discards the old database file and builds a fresh one.

## Storage

- `database/fingerprints.db` - SQLite index (created on first run)
- `config/config.json` - master directory, optional ffmpeg path, worker count
- `temp/` - transient uploads

Original recordings are never modified. Indexing is resumable and incremental: unchanged files are skipped, modified files are re-indexed, deleted files are removed, and per-file errors do not stop the run.

## How matching works

`backend/fingerprint_engine.py`:

- mono 11025 Hz spectrogram, 1024-sample frames, ~93 ms hop;
- local spectral peaks, up to 3 per frame;
- each peak is paired with its next 6 peaks and hashed by absolute frequency plus a log-spaced time delta. High entropy keeps posting lists small (a few dozen rows per hash even on a 193M-fingerprint collection), so lookups stay in the millisecond range.

`backend/matcher.py`:

- looks up query hashes in SQLite (clustered `WITHOUT ROWID` table, primary-key scan only);
- votes on `database_timestamp - query_timestamp` with 0.1 s bins;
- scores the strongest offset window with a Poisson z-score against that recording's background collisions;
- retries the clip resampled at 0.95-1.05 to absorb pitch / speed differences in external rips and YouTube downloads;
- fits a line through matching offsets to return the timestamp at the clip's start;
- requires a minimum hit count and z-score; otherwise returns "No reliable match found" instead of a weak guess.

No original media is decoded during a search. Searches take about 0.2 s at any index size.

## Validated behavior

On local recordings, with 10-30 second clips:

- exact clips, 32-64 kbps re-encodes, low-pass filtering, added noise and 30% volume: matched.
- 2% and 5% pitch+speed shifts: matched, timestamp within ~0.05 s.
- 2% tempo-only change: matched.
- Unrelated recordings: no match.
- Search time: ~0.2 s (20-hour test index).

## Limitations

- Matching is acoustic: it identifies the **same underlying recording** despite encoding, quality, volume, pitch and speed differences.
- A separately recorded performance of the same speech is a different recording; it will not match acoustically. The follow-up spec allows an optional local transcript fallback for that case, which is not implemented.
- Extremely short clips or very large pitch/tempo changes can fall below the confidence threshold and return "No reliable match found" rather than a false positive.
