import os

AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm"}
SUPPORTED_EXTS = AUDIO_EXTS | VIDEO_EXTS


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS


def scan(master_dir):
    entries = []
    for root, dirs, files in os.walk(master_dir):
        dirs.sort()
        for name in sorted(files):
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTS:
                continue
            full = os.path.join(root, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, master_dir).replace(os.sep, "/")
            entries.append({
                "relative_path": rel,
                "filename": name,
                "extension": ext,
                "file_size": st.st_size,
                "modified_time": st.st_mtime,
                "full_path": full,
            })
    return entries
