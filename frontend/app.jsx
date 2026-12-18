const { useState, useEffect, useRef } = React;

const VIDEO_EXTS = [".mp4", ".mkv", ".avi", ".mov", ".webm"];

function fmtTime(seconds) {
  if (seconds == null || isNaN(seconds)) return "-";
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${p(m)}:${p(sec)}` : `${m}:${p(sec)}`;
}

function fmtHours(seconds) {
  return (seconds / 3600).toFixed(1) + " h";
}

function Stat({ label, value }) {
  return (
    <div className="stat">
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
    </div>
  );
}

function Dashboard({ status }) {
  if (!status) return <p className="muted">Loading...</p>;
  return (
    <div>
      <div className="stats">
        <Stat label="Recordings found" value={status.total} />
        <Stat label="Indexed" value={status.indexed} />
        <Stat label="Indexed duration" value={fmtHours(status.duration)} />
        <Stat label="Fingerprints" value={status.fingerprints.toLocaleString()} />
      </div>
      <div className="panel">
        <div className="row">
          <span className="muted">Master directory</span>
          <code>{status.master_dir || "not set"}</code>
        </div>
        {!status.master_dir_exists && (
          <p className="warn">Master directory is missing. Set it under Indexing.</p>
        )}
        {status.needs_reindex && (
          <p className="warn">This index uses an older fingerprint algorithm. Run indexing again to rebuild it.</p>
        )}
      </div>
    </div>
  );
}

function Indexing({ status }) {
  const [dir, setDir] = useState(status?.master_dir || "");
  const [workers, setWorkers] = useState(0);
  const [recordings, setRecordings] = useState([]);
  const [notice, setNotice] = useState("");
  const idx = status?.indexing || {};

  useEffect(() => {
    if (status?.master_dir && !dir) setDir(status.master_dir);
  }, [status?.master_dir]);

  useEffect(() => {
    fetch("/api/recordings?limit=200")
      .then((r) => r.json())
      .then(setRecordings)
      .catch(() => {});
  }, [idx.processed, idx.running, idx.phase]);

  async function start() {
    setNotice("");
    const resp = await fetch("/api/index/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ master_dir: dir, workers: Number(workers) || 0 }),
    });
    const data = await resp.json();
    if (!resp.ok) setNotice(data.error || "Failed to start");
  }

  const pct = idx.total ? Math.round((idx.processed / idx.total) * 100) : 0;

  return (
    <div>
      <div className="panel">
        <label className="muted">Master directory</label>
        <div className="inline">
          <input value={dir} onChange={(e) => setDir(e.target.value)} placeholder="D:\path\to\satsangs" />
          <input
            className="workers"
            type="number"
            min="0"
            value={workers}
            onChange={(e) => setWorkers(e.target.value)}
            title="Parallel workers (0 = auto)"
          />
          <button onClick={start} disabled={!!idx.running}>
            {idx.running ? "Indexing..." : "Save & start indexing"}
          </button>
        </div>
        <p className="muted">
          Workers: {Number(workers) > 0 ? workers : `auto (${status?.workers || 0})`}. Raise it above auto only if CPU and disk keep up.
        </p>
        {notice && <p className="warn">{notice}</p>}
      </div>

      <div className="panel">
        <div className="row">
          <strong>{idx.running ? "Indexing in progress" : idx.phase === "done" ? "Idle (last run finished)" : "Idle"}</strong>
          <span className="muted">{idx.processed || 0} / {idx.total || 0}</span>
        </div>
        <div className="bar"><div className="bar-fill" style={{ width: pct + "%" }} /></div>
        <div className="counters">
          <span>Indexed: {idx.indexed || 0}</span>
          <span>Skipped: {idx.skipped || 0}</span>
          <span>Failed: {idx.failed || 0}</span>
        </div>
        {idx.current && <p className="muted mono">{idx.current}</p>}
        {idx.errors?.length > 0 && (
          <details>
            <summary className="warn">{idx.errors.length} errors</summary>
            <ul className="errors">{idx.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>
          </details>
        )}
      </div>

      <div className="panel">
        <div className="row"><strong>Library</strong><span className="muted">{recordings.length} shown</span></div>
        <table>
          <thead><tr><th>Path</th><th>Status</th><th>Duration</th></tr></thead>
          <tbody>
            {recordings.map((r) => (
              <tr key={r.id}>
                <td className="mono path">{r.relative_path}</td>
                <td className={r.fingerprint_status === "indexed" ? "ok" : r.fingerprint_status === "failed" ? "warn" : ""}>
                  {r.fingerprint_status}
                </td>
                <td>{fmtTime(r.duration)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Player({ result }) {
  const ref = useRef(null);
  const isVideo = VIDEO_EXTS.includes(result.extension);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const seek = () => {
      el.currentTime = result.timestamp;
      el.play().catch(() => {});
    };
    el.addEventListener("loadedmetadata", seek, { once: true });
    el.load();
    return () => el.removeEventListener("loadedmetadata", seek);
  }, [result.id, result.timestamp]);
  return isVideo
    ? <video ref={ref} controls src={`/api/media/${result.id}`} />
    : <audio ref={ref} controls src={`/api/media/${result.id}`} />;
}

function Search({ cfgOk, needsReindex }) {
  const [file, setFile] = useState(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [playing, setPlaying] = useState(null);

  async function submit(e) {
    e.preventDefault();
    const link = url.trim();
    if (!file && !link) return;
    setBusy(true);
    setError("");
    setResult(null);
    setPlaying(null);
    const fd = new FormData();
    if (link) fd.append("url", link);
    else fd.append("clip", file);
    try {
      const resp = await fetch("/api/search", { method: "POST", body: fd });
      const data = await resp.json();
      if (!resp.ok) setError(data.error || "Search failed");
      else setResult(data);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <form className="panel" onSubmit={submit}>
        <label className="muted">Upload a short audio or video clip</label>
        <div className="inline">
          <input type="file" onChange={(e) => setFile(e.target.files[0] || null)} />
        </div>
        <label className="muted">Or paste a YouTube, Instagram or Facebook link</label>
        <div className="inline">
          <input
            type="text"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://www.youtube.com/watch?v=..."
          />
          <button type="submit" disabled={(!file && !url.trim()) || busy}>
            {busy ? (url.trim() ? "Fetching & searching..." : "Searching...") : "Search"}
          </button>
        </div>
        {needsReindex && (
          <p className="warn">This index uses an older fingerprint algorithm. Run indexing again to rebuild it.</p>
        )}
        {!cfgOk && !needsReindex && <p className="warn">Index recordings first for matching to work.</p>}
        {error && <p className="warn">{error}</p>}
      </form>

      {result && result.results.length === 0 && (
        <div className="panel"><p className="warn">No confident match found.</p></div>
      )}

      {result && result.results.length > 0 && (
        <div className="panel">
          <div className="row">
            <strong>{result.confident ? "Match found" : "Possible matches (low confidence)"}</strong>
            <span className="muted">{result.results.length} result(s)</span>
          </div>
          <div className="results">
            {result.results.map((r, i) => (
              <div className="result" key={r.id}>
                <div className="row">
                  <span className="rank">#{i + 1}</span>
                  <strong className="mono path">{r.relative_path}</strong>
                </div>
                <div className="row">
                  <span>Timestamp <strong>{fmtTime(r.timestamp)}</strong></span>
                  <span className={r.confidence >= 60 ? "ok" : "warn"}>
                    Confidence {r.confidence}% ({r.score} matching fingerprints)
                  </span>
                  <button onClick={() => setPlaying(r)}>Play from here</button>
                  {r.web_url && (
                    <a className="btn" href={r.web_url} target="_blank" rel="noopener noreferrer">Open on web</a>
                  )}
                </div>
              </div>
            ))}
          </div>
          {playing && (
            <div className="panel player">
              <div className="muted mono">{playing.relative_path} at {fmtTime(playing.timestamp)}</div>
              <Player result={playing} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function App() {
  const [tab, setTab] = useState("dashboard");
  const [status, setStatus] = useState(null);

  useEffect(() => {
    let active = true;
    const load = () =>
      fetch("/api/status")
        .then((r) => r.json())
        .then((data) => { if (active) setStatus(data); })
        .catch(() => {});
    load();
    const id = setInterval(load, 1500);
    return () => { active = false; clearInterval(id); };
  }, []);

  return (
    <div className="app">
      <header>
        <h1>Satsang Finder</h1>
        <nav>
          {["dashboard", "indexing", "search"].map((t) => (
            <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
              {t}
            </button>
          ))}
        </nav>
      </header>
      <main>
        {tab === "dashboard" && <Dashboard status={status} />}
        {tab === "indexing" && <Indexing status={status} />}
        {tab === "search" && (
          <Search
            cfgOk={!!status && status.indexed > 0 && !status.needs_reindex}
            needsReindex={!!status?.needs_reindex}
          />
        )}
      </main>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
