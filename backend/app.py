import json
import os
import tempfile

from flask import Flask, jsonify, request, send_file, send_from_directory

import config
import database
import fingerprint_engine
import indexer
import link_fetcher
import matcher
import scanner
import shutil

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
TEMP_DIR = os.path.join(BASE_DIR, "temp")
URL_MAPPING_PATH = os.path.join(BASE_DIR, "url_mapping.json")


def load_url_mapping():
    try:
        with open(URL_MAPPING_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}
UPLOAD_EXTS = scanner.AUDIO_EXTS | scanner.VIDEO_EXTS
MIME_TYPES = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac",
    ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
    ".wma": "audio/x-ms-wma", ".mp4": "video/mp4", ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo", ".mov": "video/quicktime", ".webm": "video/webm",
}

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
database.init_db()


@app.get("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.get("/api/status")
def api_status():
    conn = database.connect()
    try:
        data = database.stats(conn)
        stored_version = database.get_meta(conn, "fingerprint_version")
    finally:
        conn.close()
    cfg = config.load()
    data["master_dir"] = cfg.get("master_dir", "")
    data["master_dir_exists"] = bool(data["master_dir"]) and os.path.isdir(data["master_dir"])
    data["workers"] = indexer.worker_count(cfg)
    data["workers_setting"] = cfg.get("workers", 0)
    data["fingerprint_version"] = fingerprint_engine.FINGERPRINT_VERSION
    data["needs_reindex"] = (data["indexed"] > 0
                             and stored_version != str(fingerprint_engine.FINGERPRINT_VERSION))
    data["indexing"] = indexer.status()
    return jsonify(data)


@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}
    master_dir = (body.get("master_dir") or "").strip()
    if not master_dir or not os.path.isdir(master_dir):
        return jsonify({"error": "Directory does not exist"}), 400
    cfg = config.load()
    cfg["master_dir"] = master_dir
    config.save(cfg)
    return jsonify({"master_dir": master_dir})


@app.post("/api/index/start")
def api_index_start():
    body = request.get_json(silent=True) or {}
    cfg = config.load()
    master_dir = (body.get("master_dir") or cfg.get("master_dir") or "").strip()
    if not master_dir or not os.path.isdir(master_dir):
        return jsonify({"error": "Master directory does not exist"}), 400
    if body.get("master_dir"):
        cfg["master_dir"] = master_dir
        config.save(cfg)
    workers = body.get("workers")
    if workers is not None:
        try:
            workers = max(0, int(workers))
        except (TypeError, ValueError):
            return jsonify({"error": "workers must be an integer"}), 400
    started = indexer.start(master_dir, workers)
    return jsonify({"started": started, "status": indexer.status()})


@app.get("/api/index/status")
def api_index_status():
    return jsonify(indexer.status())


@app.get("/api/recordings")
def api_recordings():
    q = (request.args.get("q") or "").strip()
    limit = min(int(request.args.get("limit", 100)), 500)
    offset = max(int(request.args.get("offset", 0)), 0)
    conn = database.connect()
    try:
        if q:
            like = f"%{q}%"
            rows = conn.execute(
                "SELECT id, relative_path, filename, extension, duration, "
                "fingerprint_status, error FROM recordings "
                "WHERE relative_path LIKE ? ORDER BY relative_path LIMIT ? OFFSET ?",
                (like, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, relative_path, filename, extension, duration, "
                "fingerprint_status, error FROM recordings "
                "ORDER BY relative_path LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
    finally:
        conn.close()
    return jsonify([dict(r) for r in rows])


@app.get("/api/media/<int:recording_id>")
def api_media(recording_id):
    conn = database.connect()
    try:
        row = conn.execute(
            "SELECT relative_path, extension FROM recordings WHERE id = ?",
            (recording_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return jsonify({"error": "Not found"}), 404
    cfg = config.load()
    full_path = os.path.join(cfg.get("master_dir", ""), row["relative_path"].replace("/", os.sep))
    if not os.path.isfile(full_path):
        return jsonify({"error": "Original file missing"}), 404
    return send_file(full_path, conditional=True,
                     mimetype=MIME_TYPES.get(row["extension"]))


@app.post("/api/search")
def api_search():
    payload = request.get_json(silent=True) or {}
    url = (request.form.get("url") or payload.get("url") or "").strip()
    cfg = config.load()
    workdir = None
    try:
        if url:
            if not link_fetcher.is_supported_url(url):
                return jsonify({"error": "Unsupported link. Use a YouTube, Instagram or Facebook URL."}), 400
            try:
                tmp_path, workdir = link_fetcher.download_audio(url, cfg, TEMP_DIR)
                results = matcher.search_file(tmp_path, cfg)
            except Exception as exc:  # noqa: BLE001 - surface fetch errors to the client
                return jsonify({"error": str(exc)}), 500
        else:
            upload = request.files.get("clip")
            if upload is None or not upload.filename:
                return jsonify({"error": "No clip or link provided"}), 400
            ext = os.path.splitext(upload.filename)[1].lower()
            if ext not in UPLOAD_EXTS:
                return jsonify({"error": f"Unsupported format: {ext or 'unknown'}"}), 400
            os.makedirs(TEMP_DIR, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(dir=TEMP_DIR, suffix=ext)
            os.close(fd)
            try:
                upload.save(tmp_path)
                results = matcher.search_file(tmp_path, cfg)
            except Exception as exc:  # noqa: BLE001 - surface processing errors to the client
                return jsonify({"error": str(exc)}), 500
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    finally:
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)
    mapping = load_url_mapping()
    for r in results:
        base = mapping.get(r["relative_path"])
        r["web_url"] = f"{base}#t={int(r['timestamp'])}" if base else None
    return jsonify({
        "results": results,
        "confident": bool(results and results[0]["confidence"] >= 60),
    })


if __name__ == "__main__":
    database.init_db()
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
