#!/usr/bin/env python3
"""
Resumable recursive downloader for jagatgururampalji.org satsang files.

- Crawls nested directory listings on download.jagatgururampalji.org
- Downloads every file, mirroring the remote folder structure locally
- All progress is stored in a SQLite file (state.db) inside the output folder,
  so you can Ctrl+C / crash / lose internet and simply run it again: it
  continues exactly where it stopped (partial files are resumed with HTTP Range).
- Failed items are retried automatically (several times now, and again on the
  next run) without redoing anything that already succeeded.

Usage:
    pip install requests
    python satsang_downloader.py                     # downloads to ./satsang_downloads
    python satsang_downloader.py -o D:\\Satsangs -w 4
"""
import argparse
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, quote, unquote

import requests

MAIN_PAGE = "https://www.jagatgururampalji.org/en/downloads/"
DOWNLOAD_HOST = "download.jagatgururampalji.org"
MEDIA_EXT = (".mp3", ".mp4", ".m4a", ".wav", ".ogg", ".aac", ".pdf", ".zip", ".rar")
# Extra seeds, in case the main page changes. (url, kind) kind = dir | file
EXTRA_SEEDS = []

UA = "Mozilla/5.0 (X11; Linux x86_64) satsang-downloader/1.0"
RETRIES = 5            # attempts per item inside one pass
CHUNK = 1024 * 256
TIMEOUT = (20, 60)     # connect, read

stop_event = threading.Event()
log = logging.getLogger("dl")


# ----------------------------------------------------------------- helpers
def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.1f}{u}"
        n /= 1024


def norm_url(url, is_dir=False):
    """Drop query/fragment, normalise percent-encoding, optional trailing slash."""
    p = urlparse(url)
    path = quote(unquote(p.path), safe="/")
    if is_dir and not path.endswith("/"):
        path += "/"
    return f"{p.scheme}://{p.netloc}{path}"


def local_path(root, url):
    p = urlparse(url)
    parts = [x for x in unquote(p.path).split("/") if x]
    clean = []
    for part in parts:
        part = re.sub(r'[<>:"|?*\x00-\x1f]', "_", part).rstrip(". ") or "_"
        clean.append(part)
    return os.path.join(root, p.netloc, *clean)


_tls = threading.local()


def session():
    if not hasattr(_tls, "s"):
        s = requests.Session()
        s.headers["User-Agent"] = UA
        _tls.s = s
    return _tls.s


def backoff(attempt):
    # 2, 4, 8, 16, 30 ... seconds, interruptible
    stop_event.wait(min(30, 2 ** attempt))


# ----------------------------------------------------------------- parsing
class LinkParser(HTMLParser):
    """Collects (href, is_dir_hint). Understands the table-style directory index."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.row = None
        self.href_open = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = {"hrefs": [], "text": ""}
        elif tag == "a":
            href = dict(attrs).get("href")
            if href:
                if self.row is not None:
                    self.row["hrefs"].append(href)
                else:
                    self.links.append((href, href.endswith("/")))

    def handle_data(self, data):
        if self.row is not None:
            self.row["text"] += data

    def handle_endtag(self, tag):
        if tag == "tr" and self.row is not None:
            if self.row["hrefs"]:
                is_dir = "<directory>" in self.row["text"].lower() or \
                    self.row["hrefs"][0].endswith("/")
                self.links.append((self.row["hrefs"][0], is_dir))
            self.row = None


def parse_links(html, base):
    p = LinkParser()
    p.feed(html)
    out = []
    for href, is_dir in p.links:
        href = href.strip()
        if not href or href.startswith(("#", "mailto:", "javascript:", "tel:", "callto:")):
            continue
        if "?" in href and re.search(r"[?&]C=", href):  # sort links
            continue
        out.append((norm_url(urljoin(base, href), is_dir), is_dir))
    return out


# ------------------------------------------------------------------- state
class State:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS items(url TEXT PRIMARY KEY, kind TEXT, "
                "status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, "
                "error TEXT, size INTEGER)")
            self.db.commit()

    def add(self, url, kind):
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO items(url,kind) VALUES(?,?)", (url, kind))
            self.db.commit()
            return cur.rowcount > 0

    def pending(self, kind):
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT url FROM items WHERE kind=? AND status='pending' ORDER BY url", (kind,))]

    def mark(self, url, status, error=None, size=None, kind=None):
        with self.lock:
            self.db.execute(
                "UPDATE items SET status=?, error=?, size=COALESCE(?,size), "
                "kind=COALESCE(?,kind), attempts=attempts+? WHERE url=?",
                (status, error, size, kind, 1 if status == "failed" else 0, url))
            self.db.commit()

    def reset_failed(self):
        with self.lock:
            n = self.db.execute("UPDATE items SET status='pending' WHERE status='failed'").rowcount
            self.db.commit()
            return n

    def counts(self):
        with self.lock:
            rows = self.db.execute("SELECT kind,status,COUNT(*),COALESCE(SUM(size),0) "
                                   "FROM items GROUP BY kind,status").fetchall()
        return {(k, s): (c, z) for k, s, c, z in rows}


# ------------------------------------------------------------------- crawl
def fetch_html(url):
    last = None
    for attempt in range(1, RETRIES + 1):
        if stop_event.is_set():
            raise KeyboardInterrupt
        try:
            r = session().get(url, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.content.decode(r.encoding or "utf-8", "replace")
            last = f"HTTP {r.status_code}"
            if r.status_code in (403, 404, 410):
                break
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        log.debug("listing retry %d/%d %s (%s)", attempt, RETRIES, url, last)
        backoff(attempt)
    raise RuntimeError(last)


def crawl(state, root):
    todo = state.pending("dir")
    while todo:
        for url in todo:
            if stop_event.is_set():
                return
            base_path = urlparse(url).path
            try:
                html = fetch_html(url)
            except KeyboardInterrupt:
                return
            except Exception as e:
                state.mark(url, "failed", error=str(e))
                log.error("[CRAWL FAIL] %s -> %s", unquote(base_path), e)
                continue
            new_d = new_f = 0
            for link, is_dir in parse_links(html, url):
                lp = urlparse(link)
                if lp.netloc != DOWNLOAD_HOST or not lp.path.startswith(base_path) \
                        or lp.path == base_path:
                    continue  # parent link / other site
                if state.add(link, "dir" if is_dir else "file"):
                    new_d += is_dir
                    new_f += not is_dir
            os.makedirs(local_path(root, url), exist_ok=True)
            state.mark(url, "done")
            log.info("[DIR] %s  (+%d folders, +%d files)", unquote(base_path), new_d, new_f)
        todo = state.pending("dir")  # newly discovered folders


# ---------------------------------------------------------------- download
class NotAFile(Exception):
    pass


def download_one(url, dest):
    """Returns file size. Resumes from .part. Raises on failure."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return os.path.getsize(dest)  # finished earlier (we only rename when complete)
    part = dest + ".part"
    last = None
    for attempt in range(1, RETRIES + 1):
        if stop_event.is_set():
            raise KeyboardInterrupt
        pos = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"Range": f"bytes={pos}-"} if pos else {}
        try:
            with session().get(url, headers=headers, stream=True, timeout=TIMEOUT) as r:
                if r.status_code == 416:  # bad/finished range -> start clean
                    if os.path.exists(part):
                        os.remove(part)
                    last = "HTTP 416"
                    continue
                if r.status_code in (404, 403, 410):
                    raise RuntimeError(f"HTTP {r.status_code}")
                if r.status_code not in (200, 206):
                    last = f"HTTP {r.status_code}"
                    backoff(attempt)
                    continue
                ctype = r.headers.get("Content-Type", "").lower()
                if "text/html" in ctype and not url.lower().endswith((".htm", ".html")):
                    raise NotAFile()
                if r.status_code == 200 and pos:
                    pos = 0  # server ignored Range -> rewrite from scratch
                clen = int(r.headers.get("Content-Length", 0) or 0)
                expected = clen + pos if clen else None
                with open(part, "ab" if pos else "wb") as f:
                    for chunk in r.iter_content(CHUNK):
                        if stop_event.is_set():
                            raise KeyboardInterrupt
                        f.write(chunk)
            size = os.path.getsize(part)
            if expected and size != expected:
                last = f"incomplete ({size}/{expected} bytes)"
                backoff(attempt)
                continue
            os.replace(part, dest)
            return size
        except (NotAFile, KeyboardInterrupt):
            raise
        except RuntimeError:
            raise
        except (requests.RequestException, OSError) as e:
            last = f"{type(e).__name__}: {e}"
        log.debug("download retry %d/%d %s (%s)", attempt, RETRIES, url, last)
        backoff(attempt)
    raise RuntimeError(last or "unknown error")


def download_all(state, root, workers):
    files = state.pending("file")
    if not files:
        return
    total = len(files)
    done = 0
    log.info("---- downloading %d file(s) with %d worker(s) ----", total, workers)

    def job(url):
        dest = local_path(root, url)
        try:
            size = download_one(url, dest)
            state.mark(url, "done", size=size)
            return url, "ok", size
        except NotAFile:
            state.mark(url, "pending", kind="dir")  # it was a folder in disguise
            return url, "dir", 0
        except KeyboardInterrupt:
            return url, "stopped", 0
        except Exception as e:
            state.mark(url, "failed", error=str(e))
            return url, "fail", str(e)

    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = [ex.submit(job, u) for u in files]
        for fut in as_completed(futs):
            url, res, info = fut.result()
            if res == "stopped":
                continue
            done += 1
            name = unquote(urlparse(url).path)
            if res == "ok":
                log.info("[%d/%d] OK   %s (%s)", done, total, name, human(info))
            elif res == "dir":
                log.info("[%d/%d] DIR  %s (will crawl)", done, total, name)
            else:
                log.error("[%d/%d] FAIL %s -> %s", done, total, name, info)
    except KeyboardInterrupt:
        stop_event.set()
        log.warning("Interrupted - waiting for active downloads to pause...")
    finally:
        ex.shutdown(wait=True, cancel_futures=True)


# -------------------------------------------------------------------- seed
def seed(state):
    try:
        r = session().get(MAIN_PAGE, timeout=TIMEOUT)
        r.raise_for_status()
        links = parse_links(r.text, MAIN_PAGE)
    except Exception as e:
        log.warning("Could not read main page (%s). Using extra seeds / saved state only.", e)
        links = []
    added = 0
    for link, _ in links:
        lp = urlparse(link)
        if lp.netloc == DOWNLOAD_HOST:
            added += state.add(norm_url(link, True), "dir")
        elif lp.netloc.endswith("jagatgururampalji.org") and lp.path.lower().endswith(MEDIA_EXT):
            added += state.add(link, "file")
    for url, kind in EXTRA_SEEDS:
        added += state.add(norm_url(url, kind == "dir"), kind)
    log.info("Seeded %d new top-level item(s) from main page.", added)


def summary(state):
    c = state.counts()
    g = lambda k, s: c.get((k, s), (0, 0))
    log.info("==== SUMMARY ====")
    log.info("Folders: %d crawled, %d pending, %d failed",
             g("dir", "done")[0], g("dir", "pending")[0], g("dir", "failed")[0])
    log.info("Files  : %d downloaded (%s), %d pending, %d failed",
             g("file", "done")[0], human(g("file", "done")[1]),
             g("file", "pending")[0], g("file", "failed")[0])
    return g("dir", "failed")[0] + g("file", "failed")[0] + \
        g("dir", "pending")[0] + g("file", "pending")[0]


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default="satsang_downloads", help="output folder")
    ap.add_argument("-w", "--workers", type=int, default=4, help="parallel downloads")
    ap.add_argument("-p", "--passes", type=int, default=3, help="retry rounds for failed items")
    args = ap.parse_args()

    root = os.path.abspath(args.out)
    os.makedirs(root, exist_ok=True)

    fmt = "%(asctime)s %(levelname)-7s %(message)s"
    fh = logging.FileHandler(os.path.join(root, "download.log"), encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(fmt))
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    log.setLevel(logging.DEBUG)
    log.addHandler(fh)
    log.addHandler(ch)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    state = State(os.path.join(root, "state.db"))
    log.info("Output: %s  (Ctrl+C is safe; re-run to resume)", root)

    retried = state.reset_failed()
    if retried:
        log.info("Resuming: %d previously failed item(s) queued for retry.", retried)

    try:
        seed(state)
        for rnd in range(1, args.passes + 1):
            log.info("######## round %d/%d ########", rnd, args.passes)
            crawl(state, root)
            if stop_event.is_set():
                break
            download_all(state, root, args.workers)
            if stop_event.is_set():
                break
            # files that turned out to be folders need another crawl
            if state.pending("dir"):
                crawl(state, root)
                download_all(state, root, args.workers)
            left = state.reset_failed()
            if not left and not state.pending("dir") and not state.pending("file"):
                break
            log.info("%d failed item(s) will be retried in 10s...", left)
            stop_event.wait(10)
    except KeyboardInterrupt:
        stop_event.set()

    if stop_event.is_set():
        log.warning("Stopped by user. Progress saved - run the script again to continue.")
    remaining = summary(state)
    if remaining and not stop_event.is_set():
        log.info("Some items are still failing; re-run later to retry them (see download.log).")
    elif not remaining:
        log.info("All done!")


if __name__ == "__main__":
    main()
