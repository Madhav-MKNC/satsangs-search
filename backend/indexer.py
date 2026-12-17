import os
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import audio_processor
import config
import database
import fingerprint_engine
import scanner

_lock = threading.Lock()
_state = {
    "running": False,
    "phase": "idle",
    "total": 0,
    "processed": 0,
    "indexed": 0,
    "skipped": 0,
    "failed": 0,
    "workers": 0,
    "current": "",
    "started_at": None,
    "finished_at": None,
    "errors": [],
}


def _update(**kwargs):
    with _lock:
        _state.update(kwargs)


def status():
    with _lock:
        return dict(_state)


def worker_count(cfg):
    try:
        n = int(cfg.get("workers") or 0)
    except (TypeError, ValueError):
        n = 0
    if n > 0:
        return min(n, 64)
    return max(1, min(os.cpu_count() or 4, 12))


def start(master_dir=None, workers=None):
    cfg = config.load()
    database.init_db()
    master_dir = master_dir or cfg.get("master_dir") or ""
    if not master_dir or not os.path.isdir(master_dir):
        raise ValueError("Master directory does not exist")
    if workers is not None:
        cfg["workers"] = max(0, int(workers))
        config.save(cfg)
    with _lock:
        if _state["running"]:
            return False
        _state.update({
            "running": True, "phase": "scanning", "total": 0, "processed": 0,
            "indexed": 0, "skipped": 0, "failed": 0, "workers": worker_count(cfg),
            "current": "", "started_at": _now(), "finished_at": None, "errors": [],
        })
    threading.Thread(target=_run, args=(master_dir, cfg), daemon=True).start()
    return True


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _error(msg):
    with _lock:
        _state["errors"].append(msg)
        if len(_state["errors"]) > 50:
            del _state["errors"][:-50]


def _remove_recording(conn, recording_id):
    cur = conn.execute("DELETE FROM fingerprints WHERE recording_id = ?", (recording_id,))
    database.adjust_fingerprint_count(conn, -cur.rowcount)
    conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))


def _process(entry, cfg):
    samples = audio_processor.load_samples(entry["full_path"], cfg)
    duration = len(samples) / audio_processor.SAMPLE_RATE
    hashes, times = fingerprint_engine.fingerprint_samples(samples)
    if len(hashes) == 0:
        raise RuntimeError("no fingerprints generated")
    return hashes, times, duration


def _store(conn, entry, old, hashes, times, duration):
    with conn:
        if old:
            _remove_recording(conn, old["id"])
        cur = conn.execute(
            "INSERT INTO recordings (relative_path, filename, extension, "
            "file_size, modified_time, duration, indexed_at, "
            "fingerprint_status, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry["relative_path"], entry["filename"], entry["extension"],
             entry["file_size"], entry["modified_time"], duration, _now(),
             "indexed", None),
        )
        rid = cur.lastrowid
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO fingerprints (recording_id, fingerprint_hash, timestamp) "
            "VALUES (?, ?, ?)",
            zip((rid for _ in range(len(hashes))), hashes.tolist(), times.tolist()),
        )
        database.adjust_fingerprint_count(conn, conn.total_changes - before)


def _store_failure(conn, entry, old, exc):
    with conn:
        if old:
            _remove_recording(conn, old["id"])
        conn.execute(
            "INSERT INTO recordings (relative_path, filename, extension, "
            "file_size, modified_time, indexed_at, fingerprint_status, error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (entry["relative_path"], entry["filename"], entry["extension"],
             entry["file_size"], entry["modified_time"], _now(), "failed",
             str(exc)[:500]),
        )


def _run(master_dir, cfg):
    database.init_db()
    conn = database.connect(fast=True)
    try:
        stored = database.get_meta(conn, "fingerprint_version")
        has_rows = conn.execute("SELECT 1 FROM fingerprints LIMIT 1").fetchone() is not None
        if has_rows and stored != str(fingerprint_engine.FINGERPRINT_VERSION):
            # Old rows are unusable and may be many GB: drop the file and
            # start a clean index. If another connection holds it (Windows
            # file lock), fall back to clearing the rows in place.
            conn.close()
            _update(phase="rebuilding", processed=0, total=0,
                    indexed=0, skipped=0, failed=0, errors=[])
            conn = database.connect(fast=True)
            if not database.reset_files():
                with conn:
                    conn.execute("DELETE FROM fingerprints")
                    database.set_meta(conn, database.FP_COUNT_KEY, 0)
                    conn.execute(
                        "UPDATE recordings SET fingerprint_status = 'pending', "
                        "error = 'fingerprint algorithm changed; reindex required'"
                    )
            else:
                database.init_db()
                conn.close()
                conn = database.connect(fast=True)
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('fingerprint_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(fingerprint_engine.FINGERPRINT_VERSION),),
        )
        database.ensure_fingerprint_count(conn)
        conn.commit()

        entries = scanner.scan(master_dir)
        total = len(entries)
        _update(phase="indexing", total=total)

        existing = {}
        for row in conn.execute(
            "SELECT id, relative_path, file_size, modified_time, fingerprint_status "
            "FROM recordings"
        ):
            existing[row["relative_path"]] = dict(row)

        seen = set()
        todo = []
        skipped = 0
        for entry in entries:
            rel = entry["relative_path"]
            seen.add(rel)
            old = existing.get(rel)
            if (old and old["fingerprint_status"] == "indexed"
                    and old["file_size"] == entry["file_size"]
                    and abs(old["modified_time"] - entry["modified_time"]) < 0.001):
                skipped += 1
            else:
                todo.append((entry, old))

        todo.sort(key=lambda pair: pair[0]["file_size"], reverse=True)
        workers = worker_count(cfg)
        _update(skipped=skipped, processed=skipped, workers=workers)

        indexed = 0
        failed = 0
        processed = skipped
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {}
            queue = iter(todo)

            def fill():
                while len(pending) < workers * 2:
                    try:
                        entry, old = next(queue)
                    except StopIteration:
                        return
                    pending[pool.submit(_process, entry, cfg)] = (entry, old)

            fill()
            while pending:
                done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
                for fut in done:
                    entry, old = pending.pop(fut)
                    try:
                        hashes, times, duration = fut.result()
                        _store(conn, entry, old, hashes, times, duration)
                        indexed += 1
                    except Exception as exc:  # noqa: BLE001 - per-file isolate
                        _error(f"{entry['relative_path']}: {exc}")
                        try:
                            _store_failure(conn, entry, old, exc)
                        except Exception as db_exc:  # noqa: BLE001
                            _error(f"{entry['relative_path']}: db error {db_exc}")
                        failed += 1
                    processed += 1
                    _update(processed=processed, indexed=indexed, failed=failed,
                            current=entry["relative_path"])
                fill()

        stale = set(existing) - seen
        if stale:
            with conn:
                for rel in stale:
                    _remove_recording(conn, existing[rel]["id"])

        _update(phase="done", current="", processed=total)
    except Exception as exc:
        _error(f"indexing aborted: {exc}")
        _update(phase="error")
    finally:
        conn.close()
        _update(running=False, finished_at=_now())
