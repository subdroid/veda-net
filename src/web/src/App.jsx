import { useEffect, useState } from "react";
import Explorer from "./Explorer.jsx";
import ProgressBar from "./ProgressBar.jsx";
import OntologyView from "./OntologyView.jsx";
import Research from "./Research.jsx";

const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const CHUNK_API_URL = import.meta.env.VITE_CHUNK_API_URL ?? "http://localhost:8100";
const EXTRACT_API_URL = import.meta.env.VITE_EXTRACT_API_URL ?? "http://localhost:8200";
const RESEARCH_API_URL = import.meta.env.VITE_RESEARCH_API_URL ?? "http://localhost:8300";
const HEALTH_TIMEOUT_MS = 2000;
const POLL_MS = 3000;

const SOURCES = [{ value: "Vedas", label: "Vedas" }];

// Comments by Sunit and not an AI
// This is a helper function to fetch with a timeout
async function fetchWithTimeout(url, options, ms) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}


// Comments by Sunit and not an AI
// This is a helper function to do health check of the ingest service
async function checkIngestHealth(baseUrl = API_URL) {
  try {
    const res = await fetchWithTimeout(`${baseUrl}/health`, { method: "GET" }, HEALTH_TIMEOUT_MS);
    if (!res.ok) throw new Error("500");
  } catch {
    throw new Error("500");
  }
}

// Turns the extraction service's /extraction/status answer into the text under a panel's button.
// `kind` is the job the panel starts: "ontology", "extract" or "graph".
function describe(st, kind) {
  const mine = st.kind === kind;
  if (mine && st.state === "running") return { ok: true, text: st.stage };
  if (mine && st.state === "failed") return { ok: false, text: `Failed: ${st.error}` };
  if (mine && st.state === "stopped") return { ok: true, text: st.stage };
  const fresh = mine && st.state === "done" ? st.result : null;

  if (kind === "ontology") {
    const r = fresh ?? st.last_result;
    if (!r) return null;
    const gaps = r.coverage_gaps?.length ? `; no type yet for: ${r.coverage_gaps.join(", ")}` : "";
    const from = r.sample ? ` from ${r.sample} hymns` : "";
    return {
      ok: !r.coverage_gaps?.length,
      text: `${fresh ? "Ontology built" : "Ontology"}${from}: ${r.entity_types} entity types, ${r.relation_types} relation types${gaps}`,
    };
  }
  if (kind === "extract") {
    const r = fresh ?? st.last_extraction;
    if (!r) return null;
    const failed = r.failed ? `, ${r.failed} failed` : "";
    const rest = r.complete ? "" : ". Not complete: run again to resume";
    return { ok: !r.failed, text: `${r.done}/${r.total} hymns extracted: ${r.entities} entities, ${r.relations} relations${failed}${rest}` };
  }
  const r = fresh ?? st.last_graph;
  if (!r) return null;
  return { ok: r.verified, text: `Graph: ${r.entities} entities, ${r.claims} claims from ${r.passages_extracted} hymns` };
}

// " , about 5 min left" for a job's progress, or "" when there is no estimate yet
function etaText(progress) {
  const s = progress?.eta_seconds;
  if (s == null) return "";
  const h = Math.floor(s / 3600);
  const m = Math.max(Math.round((s % 3600) / 60), 1);
  return h ? `, about ${h} h ${m} min left` : `, about ${m} min left`;
}

export default function App() {
  // Three pages: the pipeline (run the jobs), the explorer (look at the graph) and research (ask the agent).
  // The URL hash keeps the choice on reload.
  const [view, setView] = useState(() => (["#ontology", "#explorer", "#research"].includes(window.location.hash) ? window.location.hash.slice(1) : "pipeline"));
  function show(v) {
    window.location.hash = v === "pipeline" ? "" : v;
    setView(v);
  }

  const [source, setSource] = useState(SOURCES[0].value);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);

  const [chunkSource, setChunkSource] = useState(SOURCES[0].value);
  const [chunkStatus, setChunkStatus] = useState(null);
  const [chunkJob, setChunkJob] = useState(null);

  const [ontoSource, setOntoSource] = useState(SOURCES[0].value);
  const [extSource, setExtSource] = useState(SOURCES[0].value);
  const [graphSource, setGraphSource] = useState(SOURCES[0].value);

  // The extraction service runs one long job at a time (ontology, extraction or graph). Its status is
  // shared by the three panels below; startError holds a panel's own "could not start" message.
  const [ext, setExt] = useState(null);
  const [startError, setStartError] = useState({});
  const extRunning = ext?.state === "running";

  async function fetchExtStatus() {
    // Status is per dataset; there is only one dataset today
    const res = await fetchWithTimeout(
      `${EXTRACT_API_URL}/extraction/status?source=${SOURCES[0].value}`,
      { method: "GET" },
      HEALTH_TIMEOUT_MS
    );
    return res.json();
  }

  // On load: show what already exists, and pick up a job that is already in progress
  useEffect(() => {
    fetchExtStatus().then(setExt).catch(() => {}); // the extraction service may simply not be running
  }, []);

  // While a job is active, ask for its progress every few seconds
  useEffect(() => {
    if (!extRunning) return;
    const timer = setInterval(() => {
      fetchExtStatus().then(setExt).catch(() => {}); // a missed poll is fine, the next one will catch up
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [extRunning]);

  // The jobs take from minutes to hours: this only starts one, the effect above follows its progress
  async function startJob(kind, path, body) {
    setStartError((prev) => ({ ...prev, [kind]: null }));
    try {
      await checkIngestHealth(EXTRACT_API_URL);
      const res = await fetch(`${EXTRACT_API_URL}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        const detail = typeof data.detail === "string" ? data.detail : String(res.status);
        throw new Error(detail);
      }
      if (data.message) setStartError((prev) => ({ ...prev, [kind]: data.message })); // a job is already going
      setExt(await fetchExtStatus());
    } catch (e) {
      setStartError((prev) => ({ ...prev, [kind]: `Failed with error code: ${e.message}` }));
    }
  }

  async function stopExtraction() {
    await fetch(`${EXTRACT_API_URL}/extraction/stop`, { method: "POST" }).catch(() => {});
    fetchExtStatus().then(setExt).catch(() => {});
  }

  // The text under a panel: its own start error first, otherwise what the service says
  function panelText(kind) {
    if (startError[kind]) return { ok: false, text: startError[kind] };
    return ext ? describe(ext, kind) : null;
  }

  // Chunking is a background job on its own service: this starts it, the effect below follows its progress
  const chunkRunning = chunkJob?.state === "running";

  async function fetchChunkStatus() {
    const res = await fetchWithTimeout(
      `${CHUNK_API_URL}/chunking/status?source=${SOURCES[0].value}`,
      { method: "GET" },
      HEALTH_TIMEOUT_MS
    );
    return res.json();
  }

  useEffect(() => {
    fetchChunkStatus().then(setChunkJob).catch(() => {}); // the chunking service may simply not be running
  }, []);

  useEffect(() => {
    if (!chunkRunning) return;
    const timer = setInterval(() => {
      fetchChunkStatus().then(setChunkJob).catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [chunkRunning]);

  async function chunk() {
    setChunkStatus(null);
    try {
      await checkIngestHealth(CHUNK_API_URL);
      const res = await fetch(`${CHUNK_API_URL}/chunking`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: chunkSource }),
      });
      const data = await res.json();
      if (!res.ok) {
        const detail = typeof data.detail === "string" ? data.detail : String(res.status);
        throw new Error(detail);
      }
      if (data.message) setChunkStatus({ ok: false, text: data.message }); // a job is already going
      setChunkJob(await fetchChunkStatus());
    } catch (e) {
      setChunkStatus({ ok: false, text: `Failed with error code: ${e.message}` });
    }
  }

  // The text under the Chunking panel: a start error first, otherwise what the service says
  function chunkText() {
    if (chunkStatus) return chunkStatus;
    if (!chunkJob) return null;
    if (chunkJob.state === "running") return { ok: true, text: `${chunkJob.stage}${etaText(chunkJob.progress)}` };
    if (chunkJob.state === "failed") return { ok: false, text: `Failed: ${chunkJob.error}` };
    const r = chunkJob.state === "done" ? chunkJob.result : chunkJob.last_result;
    return r ? { ok: true, text: `Extracted ${r.hymns} hymns, made ${r.chunks} chunks from ${r.source}` } : null;
  }

  async function ingest() {
    setBusy(true);
    setStatus(null);
    try {
      await checkIngestHealth();
      const res = await fetch(`${API_URL}/ingest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source }),
      });
      const data = await res.json();
      if (!res.ok) {
        const detail = typeof data.detail === "string" ? data.detail : String(res.status);
        throw new Error(detail);
      }
      if (data.message) {
        setStatus({ ok: false, text: data.message });
        return;
      }
      setStatus({ ok: true, text: `Ingested ${data.pages} pages from ${data.source}` });
    } catch (e) {
      setStatus({ ok: false, text: `Failed with error code: ${e.message}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className={view === "pipeline" ? "app" : "app explorer-view"}>
      <h1>VANet</h1>
      <p className="subtitle">Veda Agent Net</p>

      <nav className="tabs">
        <button className={view === "pipeline" ? "on" : ""} onClick={() => show("pipeline")}>
          Pipeline
        </button>
        <button className={view === "ontology" ? "on" : ""} onClick={() => show("ontology")}>
          Ontology
        </button>
        <button className={view === "explorer" ? "on" : ""} onClick={() => show("explorer")}>
          Graph explorer
        </button>
        <button className={view === "research" ? "on" : ""} onClick={() => show("research")}>
          Research
        </button>
      </nav>

      {view === "ontology" && <OntologyView apiUrl={EXTRACT_API_URL} />}
      {view === "explorer" && <Explorer apiUrl={EXTRACT_API_URL} />}
      {view === "research" && <Research apiUrl={RESEARCH_API_URL} />}
      {view === "pipeline" && (
        <>

      <section className="panel">
        <label htmlFor="ingest-source">Ingest</label>
        <select id="ingest-source" value={source} onChange={(e) => setSource(e.target.value)}>
          {SOURCES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <button onClick={ingest} disabled={busy}>
          {busy ? "Ingesting..." : "Ingest"}
        </button>
        {busy && <ProgressBar />}
        {status && <p className={status.ok ? "status ok" : "status err"}>{status.text}</p>}
      </section>

      <section className="panel">
        <label htmlFor="chunk-source">Chunking</label>
        <select id="chunk-source" value={chunkSource} onChange={(e) => setChunkSource(e.target.value)}>
          {SOURCES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <button onClick={chunk} disabled={chunkRunning}>
          {chunkRunning ? "Running..." : "Chunk"}
        </button>
        {chunkRunning && <ProgressBar progress={chunkJob.progress} />}
        {chunkText() && <p className={chunkText().ok ? "status ok" : "status err"}>{chunkText().text}</p>}
      </section>

      <section className="panel">
        <label htmlFor="onto-source">Ontology</label>
        <select id="onto-source" value={ontoSource} onChange={(e) => setOntoSource(e.target.value)} disabled={extRunning}>
          {SOURCES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <button onClick={() => startJob("ontology", "/extraction/ontology", { source: ontoSource })} disabled={extRunning}>
          {extRunning && ext.kind === "ontology" ? "Running..." : "Build ontology"}
        </button>
        {extRunning && ext.kind === "ontology" && <ProgressBar progress={ext.progress} />}
        {panelText("ontology") && (
          <p className={panelText("ontology").ok ? "status ok" : "status err"}>{panelText("ontology").text}</p>
        )}
        {ext?.last_result && (
          <button className="secondary" onClick={() => show("ontology")}>
            View the ontology
          </button>
        )}
      </section>

      <section className="panel">
        <label htmlFor="extract-source">Extraction</label>
        <select id="extract-source" value={extSource} onChange={(e) => setExtSource(e.target.value)} disabled={extRunning}>
          {SOURCES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <button onClick={() => startJob("extract", "/extraction/run", { source: extSource })} disabled={extRunning}>
          {extRunning && ext.kind === "extract" ? "Running..." : "Extract all hymns"}
        </button>
        {extRunning && ext.kind === "extract" && (
          <button className="secondary" onClick={stopExtraction}>
            Stop
          </button>
        )}
        {extRunning && ext.kind === "extract" && <ProgressBar progress={ext.progress} />}
        {panelText("extract") && (
          <p className={panelText("extract").ok ? "status ok" : "status err"}>{panelText("extract").text}</p>
        )}
      </section>

      <section className="panel">
        <label htmlFor="graph-source">Knowledge graph</label>
        <select id="graph-source" value={graphSource} onChange={(e) => setGraphSource(e.target.value)} disabled={extRunning}>
          {SOURCES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <button onClick={() => startJob("graph", "/extraction/graph", { source: graphSource })} disabled={extRunning}>
          {extRunning && ext.kind === "graph" ? "Running..." : "Build graph"}
        </button>
        {extRunning && ext.kind === "graph" && <ProgressBar progress={ext.progress} />}
        {panelText("graph") && (
          <p className={panelText("graph").ok ? "status ok" : "status err"}>{panelText("graph").text}</p>
        )}
        {ext?.last_graph && (
          <a href={ext.last_graph.browser} target="_blank" rel="noreferrer">
            Open the graph in Neo4j Browser
          </a>
        )}
      </section>
        </>
      )}
    </main>
  );
}
