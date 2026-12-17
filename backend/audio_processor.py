import os
import shutil
import subprocess

import numpy as np

SAMPLE_RATE = 11025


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


def decode_pcm(path, cfg, start=None, duration=None, sample_rate=SAMPLE_RATE):
    out = _run_decode(path, cfg, start, duration, sample_rate,
                      ["-err_detect", "ignore_err", "-fflags", "+discardcorrupt"])
    if out:
        return out
    # Fallback for oddly muxed or truncated files: force generic demuxing.
    out = _run_decode(path, cfg, start, duration, sample_rate,
                      ["-err_detect", "ignore_err", "-fflags", "+discardcorrupt,ignidx"])
    if out:
        return out
    raise RuntimeError("Could not decode audio from the uploaded clip")


def _run_decode(path, cfg, start, duration, sample_rate, flags):
    cmd = [ffmpeg_bin(cfg), "-nostdin", "-loglevel", "error", *flags, "-i", path]
    if start is not None and start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sample_rate),
            "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True)
    return proc.stdout if proc.stdout else b""


def pcm_to_samples(pcm):
    if len(pcm) < 2:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(pcm[:len(pcm) - (len(pcm) % 2)], dtype="<i2").astype(np.float32) / 32768.0


def load_samples(path, cfg, start=None, duration=None):
    return pcm_to_samples(decode_pcm(path, cfg, start, duration))
