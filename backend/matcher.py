import bisect
import math
from fractions import Fraction

import numpy as np
from scipy import signal as sps

import audio_processor
import database
import fingerprint_engine

HASH_CHUNK = 500
OFFSET_BIN = 10          # 0.1 s offset bins
MIN_Z = 5.5
CONFIDENT_Z = 9.0
MIN_HITS = 12
MAX_RESULTS = 5

# Query-side normalisation: resample the clip before peak detection to
# undo pitch and tempo shifts (external rips, YouTube speed-ups). The
# fingerprint's log-spaced delta bins absorb a few percent of tempo drift
# after that, so only a handful of scales are needed.
QUERY_VARIANTS = (1.0, 1.02, 0.98, 1.05, 0.95, 1.04, 0.96)


def search_file(path, cfg, max_results=MAX_RESULTS):
    conn = database.connect()
    try:
        stored = database.get_meta(conn, "fingerprint_version")
        has_rows = conn.execute("SELECT 1 FROM fingerprints LIMIT 1").fetchone() is not None
    finally:
        conn.close()
    if stored != str(fingerprint_engine.FINGERPRINT_VERSION):
        if has_rows:
            raise RuntimeError("Index uses an older fingerprint algorithm. Reindex required.")
        return []

    samples = audio_processor.load_vocal_samples(path, cfg)
    if len(samples) == 0:
        return []
    duration = len(samples) / audio_processor.SAMPLE_RATE

    best = None
    for resample in QUERY_VARIANTS:
        variant = samples if resample == 1.0 else _resample(samples, resample)
        peaks = fingerprint_engine.detect_peaks(variant)
        if len(peaks) == 0:
            continue
        hashes, times = fingerprint_engine.fingerprint_peaks(peaks)
        if len(hashes) == 0:
            continue
        # The resample maps clip content back onto original timing, so the
        # voted offset is already the original file's timestamp.
        results = _search_hashes(hashes, times, duration, max_results)
        if results and (best is None or results[0]["z"] > best[0]["z"]):
            best = results
        if results and results[0]["z"] >= CONFIDENT_Z:
            break
    return best or []


def _resample(samples, scale):
    ratio = Fraction(scale).limit_denominator(100)
    return sps.resample_poly(samples, ratio.numerator, ratio.denominator).astype(np.float32)


def _search_hashes(hashes, times, duration, max_results):
    query = {}
    for h, t in zip(hashes.tolist(), times.tolist()):
        query.setdefault(int(h), []).append(float(t))
    if not query:
        return []

    conn = database.connect()
    try:
        counts = {}
        unique = list(query)
        for i in range(0, len(unique), HASH_CHUNK):
            chunk = unique[i:i + HASH_CHUNK]
            marks = ",".join("?" * len(chunk))
            rows = conn.execute(
                f"SELECT fingerprint_hash, recording_id, timestamp FROM fingerprints "
                f"WHERE fingerprint_hash IN ({marks})",
                chunk,
            )
            for fp_hash, rid, db_time in rows:
                for q_time in query.get(fp_hash, ()):
                    offset = db_time - q_time
                    key = (rid, int(round(offset * OFFSET_BIN)))
                    entry = counts.get(key)
                    if entry is None:
                        counts[key] = [1, offset, q_time, q_time * q_time, q_time * offset]
                    else:
                        entry[0] += 1
                        entry[1] += offset
                        entry[2] += q_time
                        entry[3] += q_time * q_time
                        entry[4] += q_time * offset

        by_recording = {}
        for (rid, off_bin), values in counts.items():
            by_recording.setdefault(rid, {})[off_bin] = values

        half_window = max(3, min(10, int(duration * 0.1)))
        span = 2 * half_window + 1
        candidates = []
        for rid, bins in by_recording.items():
            keys = sorted(bins)
            prefix_count = [0]
            prefix_offset = [0.0]
            prefix_qtime = [0.0]
            prefix_qtime2 = [0.0]
            prefix_cross = [0.0]
            for k in keys:
                values = bins[k]
                prefix_count.append(prefix_count[-1] + values[0])
                prefix_offset.append(prefix_offset[-1] + values[1])
                prefix_qtime.append(prefix_qtime[-1] + values[2])
                prefix_qtime2.append(prefix_qtime2[-1] + values[3])
                prefix_cross.append(prefix_cross[-1] + values[4])

            best = 0
            best_lo = best_hi = 0
            for k in keys:
                lo = bisect.bisect_left(keys, k - half_window)
                hi = bisect.bisect_right(keys, k + half_window)
                total = prefix_count[hi] - prefix_count[lo]
                if total > best:
                    best = total
                    best_lo, best_hi = lo, hi
            if best < MIN_HITS:
                continue

            total_hits = prefix_count[-1]
            n_bins = len(keys)
            background = max((total_hits - best) / max(1, n_bins - span), 0.01)
            z = (best - background * span) / math.sqrt(background * span)
            if z < MIN_Z:
                continue

            n = prefix_count[best_hi] - prefix_count[best_lo]
            sum_off = prefix_offset[best_hi] - prefix_offset[best_lo]
            sum_t = prefix_qtime[best_hi] - prefix_qtime[best_lo]
            sum_t2 = prefix_qtime2[best_hi] - prefix_qtime2[best_lo]
            sum_to = prefix_cross[best_hi] - prefix_cross[best_lo]
            timestamp = sum_off / n
            denom = n * sum_t2 - sum_t * sum_t
            if n >= 4 and denom > 1e-6:
                slope = (n * sum_to - sum_t * sum_off) / denom
                if abs(slope) <= 0.25:
                    intercept = (sum_off - slope * sum_t) / n
                    if math.isfinite(intercept):
                        timestamp = intercept
            timestamp = max(0.0, timestamp)
            confidence = min(99.9, 100.0 * (1.0 - math.exp(-z / 8.0)))
            candidates.append((z, rid, best, timestamp, confidence))

        candidates.sort(reverse=True)
        results = []
        for z, rid, best, timestamp, confidence in candidates[:max_results]:
            row = conn.execute(
                "SELECT id, relative_path, filename, extension FROM recordings WHERE id = ?",
                (rid,),
            ).fetchone()
            if row is None:
                continue
            results.append({
                "id": row["id"],
                "relative_path": row["relative_path"],
                "filename": row["filename"],
                "extension": row["extension"],
                "timestamp": timestamp,
                "confidence": round(confidence, 1),
                "score": best,
                "z": round(z, 2),
                "query_hashes": len(hashes),
            })
        return results
    finally:
        conn.close()
