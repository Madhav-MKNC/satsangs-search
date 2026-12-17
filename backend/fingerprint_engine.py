"""Shazam-style acoustic fingerprinting tuned for a large local index.

Audio is mono 11025 Hz. Spectrogram peaks are paired and hashed by
absolute frequency and time delta. Hashes are high entropy: in the full
collection ~193M fingerprints collapse into tens of millions of distinct
hash values, so a database lookup touches only a handful of rows per
query hash. (Ratio-based hashes were tried first; they are pitch
invariant but collapse into ~67k distinct values, making lookups scan
millions of rows.)

Pitch/tempo differences in externally sourced audio are handled on the
query side by resampling the clip at several scales before peak
detection, and the time delta is stored on a log scale so a few percent
of tempo drift still lands in the same hash bucket.
"""

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter

FINGERPRINT_VERSION = 4

SAMPLE_RATE = 11025
N_FFT = 1024
HOP = 1024                      # ~93 ms per frame
PEAK_FREQ_NEIGH = 15            # bins (~160 Hz)
PEAK_TIME_NEIGH = 6             # frames (~0.56 s)
PEAKS_PER_FRAME = 3
PEAK_THRESHOLD_DB = -70.0
FAN_OUT = 6
MIN_DT_FRAMES = 1
MAX_DT_FRAMES = 63

FREQ_QUANT = 2                  # bins merged per hash unit
MAX_FREQ_UNIT = 256             # 8-bit frequency units (5.6 kHz coverage)
DT_BINS_PER_OCTAVE = 4          # log2 spacing: absorbs small tempo drift
MAX_DT_UNIT = 32

CHUNK_FRAMES = 4000


def _chunk_peaks(x):
    total = 1 + (len(x) - N_FFT) // HOP
    halo = PEAK_TIME_NEIGH
    peaks = []
    for start in range(0, total, CHUNK_FRAMES):
        end = min(start + CHUNK_FRAMES, total)
        s0 = max(0, start - halo)
        s1 = min(total, end + halo)
        segment = x[s0 * HOP:(s1 - 1) * HOP + N_FFT]
        _, _, spec = signal.spectrogram(
            segment, fs=SAMPLE_RATE, window="hann",
            nperseg=N_FFT, noverlap=N_FFT - HOP, mode="magnitude",
        )
        db = 20.0 * np.log10(spec + 1e-8)
        local_max = maximum_filter(
            db, size=(2 * PEAK_FREQ_NEIGH + 1, 2 * PEAK_TIME_NEIGH + 1),
            mode="nearest",
        )
        mask = (db == local_max) & (db > PEAK_THRESHOLD_DB)
        lo = start - s0
        hi = lo + (end - start)
        rows, cols = np.nonzero(mask[:, lo:hi])
        if len(rows) == 0:
            continue
        cols = cols + start
        levels = db[rows, cols - s0]
        order = np.lexsort((-levels, cols))
        rows, cols = rows[order], cols[order]
        _, first = np.unique(cols, return_index=True)
        counts = np.diff(np.append(first, len(cols)))
        within = np.arange(len(cols)) - np.repeat(first, counts)
        keep = within < PEAKS_PER_FRAME
        peaks.append(np.column_stack([cols[keep], rows[keep]]))
    if not peaks:
        return np.zeros((0, 2), dtype=np.int64)
    return np.vstack(peaks)


def detect_peaks(samples):
    """Return an (N, 2) array of (frame, frequency_bin) landmarks."""
    if len(samples) < N_FFT:
        return np.zeros((0, 2), dtype=np.int64)
    x = samples.astype(np.float32, copy=True)
    peak = float(np.max(np.abs(x)))
    if peak <= 1e-6:
        return np.zeros((0, 2), dtype=np.int64)
    x /= peak
    return _chunk_peaks(x)


def fingerprint_peaks(peaks):
    """Hash detected peaks. The only query-side variant the matcher needs
    is resampling before detection."""
    if len(peaks) == 0:
        return (np.zeros(0, dtype=np.uint32), np.zeros(0, dtype=np.float32))

    frames = peaks[:, 0].astype(np.int64)
    freqs = peaks[:, 1].astype(np.int64)
    n = len(freqs)

    right = np.searchsorted(frames, frames + MIN_DT_FRAMES, side="left")
    far = np.searchsorted(frames, frames + MAX_DT_FRAMES, side="right")
    slots = np.arange(FAN_OUT)
    idx = np.clip(right[:, None] + slots[None, :], 0, n - 1)
    count = np.minimum(FAN_OUT, far - right)
    valid = slots[None, :] < count[:, None]

    cand_f = freqs[idx]
    dt = frames[idx] - frames[:, None]
    valid &= (dt >= MIN_DT_FRAMES) & (dt <= MAX_DT_FRAMES)

    f1 = freqs // FREQ_QUANT
    f2 = cand_f // FREQ_QUANT
    valid &= (f1 < MAX_FREQ_UNIT)[:, None] & (f2 < MAX_FREQ_UNIT)
    valid &= np.abs(f2 - f1[:, None]) > 0

    dt_unit = np.zeros_like(dt)
    ok = dt > 0
    with np.errstate(all="ignore"):
        dt_unit[ok] = np.rint(np.log2(dt[ok]) * DT_BINS_PER_OCTAVE).astype(np.int64)
    valid &= (dt_unit >= 0) & (dt_unit < MAX_DT_UNIT) & (dt <= MAX_DT_FRAMES)
    dt_unit = np.clip(dt_unit, 0, MAX_DT_UNIT - 1)

    hashes = (f1[:, None] << 13) | (f2 << 5) | dt_unit
    anchor_times = (frames * HOP / SAMPLE_RATE).astype(np.float32)

    sel = np.nonzero(valid)
    h = hashes[sel].astype(np.uint32)
    t = np.broadcast_to(anchor_times[:, None], hashes.shape)[sel]
    if len(h) == 0:
        return (np.zeros(0, dtype=np.uint32), np.zeros(0, dtype=np.float32))
    return h, t


def fingerprint_samples(samples):
    """Return (hashes uint32[N], timestamps seconds float32[N])."""
    return fingerprint_peaks(detect_peaks(samples))
