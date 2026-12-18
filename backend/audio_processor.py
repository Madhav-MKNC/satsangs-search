import os
import shutil
import subprocess

import numpy as np
from scipy import signal

SAMPLE_RATE = 11025
VOCAL_BAND = (80.0, 4000.0)
VOCAL_STFT = 1024
VOCAL_HOP = 256
VOCAL_CHUNK_SECONDS = 60
VOCAL_CONTEXT = 1.0


def ffmpeg_bin(cfg):
    if cfg.get("ffmpeg_path"):
        return cfg["ffmpeg_path"]
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def decode_pcm(path, cfg, start=None, duration=None, sample_rate=SAMPLE_RATE, channels=1):
    out = _run_decode(path, cfg, start, duration, sample_rate,
                      ["-err_detect", "ignore_err", "-fflags", "+discardcorrupt"], channels)
    if out:
        return out
    # Fallback for oddly muxed or truncated files: force generic demuxing.
    out = _run_decode(path, cfg, start, duration, sample_rate,
                      ["-err_detect", "ignore_err", "-fflags", "+discardcorrupt,ignidx"], channels)
    if out:
        return out
    raise RuntimeError("Could not decode audio from the uploaded clip")


def _run_decode(path, cfg, start, duration, sample_rate, flags, channels=1):
    cmd = [ffmpeg_bin(cfg), "-nostdin", "-loglevel", "error", *flags, "-i", path]
    if start is not None and start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", str(channels), "-ar", str(sample_rate),
            "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True)
    return proc.stdout if proc.stdout else b""


def pcm_to_samples(pcm, channels=1):
    frame = 2 * channels
    if len(pcm) < frame:
        return np.zeros(0, dtype=np.float32)
    data = np.frombuffer(pcm[:len(pcm) - (len(pcm) % frame)], dtype="<i2")
    samples = data.astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels)
    return samples


def _vocal_chunk(mid, side, sample_rate):
    stft_kw = dict(fs=sample_rate, window="hann", nperseg=VOCAL_STFT,
                   noverlap=VOCAL_STFT - VOCAL_HOP, boundary="zeros", padded=True)
    istft_kw = dict(fs=sample_rate, window="hann", nperseg=VOCAL_STFT,
                    noverlap=VOCAL_STFT - VOCAL_HOP, boundary=True)
    _, _, z_mid = signal.stft(mid, **stft_kw)
    mag = np.abs(z_mid)
    if np.any(side):
        _, _, z_side = signal.stft(side, **stft_kw)
        mag_side = np.abs(z_side)
        # Center-channel extraction: keep bins that dominate over the stereo
        # side signal (background music is usually wider than centered vocals).
        center = np.clip((mag - 0.85 * mag_side) / (mag + 1e-8), 0.0, 1.0)
        center = center ** 2
    else:
        center = 1.0

    # Spectral noise gate: suppress bins below the per-band noise floor.
    floor = np.percentile(mag, 15, axis=1, keepdims=True)
    gate = np.clip((mag - 1.5 * floor) / (mag + 1e-8), 0.0, 1.0)

    _, out = signal.istft(z_mid * (center * gate), **istft_kw)
    if len(out) < len(mid):
        out = np.pad(out, (0, len(mid) - len(out)))
    return out[:len(mid)]


def isolate_vocals(stereo, sample_rate=SAMPLE_RATE):
    if stereo.ndim == 1:
        stereo = np.column_stack([stereo, stereo])
    if len(stereo) == 0:
        return np.zeros(0, dtype=np.float32)
    left = stereo[:, 0]
    right = stereo[:, 1]
    mid = (left + right) * 0.5
    side = (left - right) * 0.5

    n = len(mid)
    chunk = max(VOCAL_CHUNK_SECONDS * sample_rate, VOCAL_STFT * 4)
    context = int(VOCAL_CONTEXT * sample_rate)
    out = np.zeros(n, dtype=np.float32)
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        a = max(0, start - context)
        b = min(n, end + context)
        chunk_out = _vocal_chunk(mid[a:b], side[a:b], sample_rate)
        out[start:end] = chunk_out[start - a:start - a + (end - start)]

    sos = signal.butter(4, VOCAL_BAND, btype="band", fs=sample_rate, output="sos")
    if n > 3 * (2 * len(sos) + 1):
        out = signal.sosfiltfilt(sos, out)
    else:
        out = signal.sosfilt(sos, out)
    return out.astype(np.float32)


def load_samples(path, cfg, start=None, duration=None):
    return pcm_to_samples(decode_pcm(path, cfg, start, duration))


def load_vocal_samples(path, cfg, start=None, duration=None):
    stereo = pcm_to_samples(decode_pcm(path, cfg, start, duration, channels=2), channels=2)
    if len(stereo) == 0:
        return np.zeros(0, dtype=np.float32)
    return isolate_vocals(stereo)
