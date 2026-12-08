import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D from "react-force-graph-2d";
import "./explorer.css";

// Explorer for the knowledge graph. It talks to the read-only /graph API of the extraction service.
//   * the canvas shows entities (colour = type, size = number of hymns) and the claims between them
//   * click an entity to see everything the texts say about it, grouped by Veda, with the quotes
//   * "Focus" shows an entity and its neighbours, "Expand" adds the neighbours to what is on screen

const TYPE_COLORS = [
  "#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#ff9da7", "#9c755f",
  "#86bcb6", "#d37295", "#a0cbe8", "#8cd17d", "#b6992d", "#499894", "#d4a6c8", "#bab0ac", "#f1ce63",
];
const VEDA_COLORS = { "Rig Veda": "#e15759", "Yajur Veda": "#4e79a7", "Sama Veda": "#59a14f", "Atharva Veda": "#f28e2b" };
const NEUTRAL = "#a8a29e";

// A gentle pull of every entity toward the centre (d3 force: a function of alpha with an initialize method)
function gravity(strength) {
  let nodes = [];
  const force = (alpha) => {
    for (const n of nodes) {
      n.vx -= n.x * strength * alpha;
      n.vy -= n.y * strength * alpha;
    }
  };
  force.initialize = (ns) => {
    nodes = ns;
  };
  return force;
}

const radius = (n) => 3 + 1.6 * Math.sqrt(n.hymns || 1);
const nice = (relation) => relation.toLowerCase().replaceAll("_", " ");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const endId = (x) => (typeof x === "object" ? x.id : x);

async function api(base, path, params = {}) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
  const res = await fetch(`${base}/graph/${path}?${qs}`);
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
  return data;
}

export default function Explorer({ apiUrl }) {
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState(null);

  const [selVedas, setSelVedas] = useState(null); // Set of Vedas shown (null until meta is loaded)
  const [selTypes, setSelTypes] = useState(new Set()); // empty = every type
  const [relation, setRelation] = useState("");
  const [limit, setLimit] = useState(80);

  const [graph, setGraph] = useState({ nodes: [], links: [] });
  const [focus, setFocus] = useState(null); // entity id the view is centred on, or null for the overview
  const [selected, setSelected] = useState(null);
  const [hover, setHover] = useState(null);
  const [detail, setDetail] = useState(null);
  const [passage, setPassage] = useState(null);

  const [query, setQuery] = useState("");
  const [results, setResults] = useState([]);

  const nodeStore = useRef(new Map()); // node objects are kept while a view is expanded, so nothing jumps
  const fgRef = useRef(null);
  const boxRef = useRef(null);
  const fitNext = useRef(true);
  const [size, setSize] = useState({ w: 800, h: 560 });
  const [dark, setDark] = useState(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);

  const typeColor = useMemo(() => {
    const map = {};
    (meta?.entity_types ?? []).forEach((t, i) => (map[t.name] = TYPE_COLORS[i % TYPE_COLORS.length]));
    return (type) => map[type] ?? NEUTRAL;
  }, [meta]);

  // ---------------------------------------------------------------- environment
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    const on = (e) => setDark(e.matches);
    mq?.addEventListener("change", on);
    return () => mq?.removeEventListener("change", on);
  }, []);

  useEffect(() => {
    if (!boxRef.current) return;
    const ro = new ResizeObserver(([entry]) => {
      setSize({ w: Math.max(300, entry.contentRect.width), h: Math.max(420, entry.contentRect.height) });
    });
    ro.observe(boxRef.current);
    return () => ro.disconnect();
  }, []);

  // ---------------------------------------------------------------- data
  useEffect(() => {
    api(apiUrl, "meta")
      .then((m) => {
        setMeta(m);
        setSelVedas(new Set(m.vedas.map((v) => v.name)));
      })
      .catch((e) => setError(e.message));
  }, [apiUrl]);

  const filters = useMemo(
    () => ({
      vedas: meta && selVedas && selVedas.size < meta.vedas.length ? [...selVedas].join(",") : "",
      types: [...selTypes].join(","),
      relation,
    }),
    [meta, selVedas, selTypes, relation]
  );

  // Put new data on screen. replace=true swaps the view, false adds to it. Existing node objects are reused.
  const ingest = useCallback((data, replace) => {
    const prev = nodeStore.current;
    const next = new Map(replace ? [] : prev);
    for (const n of data.nodes) {
      const old = replace ? null : prev.get(n.id); // expanding keeps what is on screen where it is
      next.set(n.id, old ? Object.assign(old, n) : { ...n });
    }
    nodeStore.current = next;
    setGraph((g) => {
      const links = new Map();
      for (const l of replace ? [] : g.links) links.set(`${endId(l.source)}|${endId(l.target)}`, { ...l, source: endId(l.source), target: endId(l.target) });
      for (const l of data.links) links.set(`${l.source}|${l.target}`, { ...l });
      const ids = new Set(next.keys());
      return { nodes: [...next.values()], links: [...links.values()].filter((l) => ids.has(l.source) && ids.has(l.target)) };
    });
    if (replace) fitNext.current = true;
  }, []);

  const loadOverview = useCallback(async () => {
    try {
      setError(null);
      ingest(await api(apiUrl, "overview", { ...filters, limit }), true);
      setFocus(null);
    } catch (e) {
      setError(e.message);
    }
  }, [apiUrl, filters, limit, ingest]);

  const loadFocus = useCallback(
    async (id, replace = true) => {
      try {
        setError(null);
        ingest(await api(apiUrl, "neighborhood", { id, vedas: filters.vedas, relation: filters.relation }), replace);
        if (replace) setFocus(id);
        setSelected(id);
      } catch (e) {
        setError(e.message);
      }
    },
    [apiUrl, filters, ingest]
  );

  // Reload when a filter changes: the overview, or the focused entity's neighbourhood
  const filterKey = JSON.stringify([filters, limit]);
  useEffect(() => {
    if (!meta || !selVedas) return;
    if (focus) loadFocus(focus, true);
    else loadOverview();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meta, filterKey]);

  // Details of the selected entity
  useEffect(() => {
    setPassage(null);
    if (!selected) return setDetail(null);
    let live = true;
    api(apiUrl, "entity", { id: selected })
      .then((d) => live && setDetail(d))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [apiUrl, selected]);

  // Search as you type
  useEffect(() => {
    if (!query.trim()) return setResults([]);
    const t = setTimeout(() => {
      api(apiUrl, "search", { q: query.trim() })
        .then((d) => setResults(d.results))
        .catch((e) => setError(e.message));
    }, 250);
    return () => clearTimeout(t);
  }, [apiUrl, query]);

  async function openPassage(id) {
    try {
      setPassage(await api(apiUrl, "passage", { id }));
    } catch (e) {
      setError(e.message);
    }
  }

  const toggle = (set, setter, value) => {
    const next = new Set(set);
    next.has(value) ? next.delete(value) : next.add(value);
    setter(next);
  };

  // ---------------------------------------------------------------- drawing
  const neighbours = useMemo(() => {
    const s = new Set();
    if (!selected) return s;
    for (const l of graph.links) {
      if (endId(l.source) === selected) s.add(endId(l.target));
      if (endId(l.target) === selected) s.add(endId(l.source));
    }
    return s;
  }, [graph, selected]);

  const drawNode = useCallback(
    (n, ctx, scale) => {
      const r = radius(n);
      const dim = selected && n.id !== selected && !neighbours.has(n.id);
      ctx.globalAlpha = dim ? 0.25 : 1;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r, 0, 2 * Math.PI);
      ctx.fillStyle = typeColor(n.type);
      ctx.fill();
      if (n.id === selected || n.id === focus) {
        ctx.lineWidth = 2 / scale;
        ctx.strokeStyle = dark ? "#fafaf9" : "#1c1917";
        ctx.stroke();
      }
      const labelled = graph.nodes.length <= 45 || scale > 1.4 || n.id === selected || n.id === hover || neighbours.has(n.id) || (n.hymns || 0) >= 8;
      if (labelled) {
        ctx.font = `${(n.id === selected ? 12 : 10.5) / scale}px system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.fillStyle = dark ? "#e7e5e4" : "#292524";
        ctx.fillText(n.name, n.x, n.y + r + 1.5 / scale);
      }
      ctx.globalAlpha = 1;
    },
    [selected, focus, hover, neighbours, typeColor, dark, graph.nodes.length]
  );

  const linkColor = (l) => {
    const touches = selected && (endId(l.source) === selected || endId(l.target) === selected);
    const base = l.vedas.length === 1 ? VEDA_COLORS[l.vedas[0]] ?? NEUTRAL : NEUTRAL;
    if (selected && !touches) return base + "30";
    return base + (touches ? "ff" : "aa");
  };

  const linkTip = (l) => {
    const from = nodeStore.current.get(endId(l.source))?.name ?? "";
    const to = nodeStore.current.get(endId(l.target))?.name ?? "";
    const lines = l.claims.slice(0, 6).map((c) => `${esc(nice(c.relation))} <span style="opacity:.7">(${esc(c.veda)})</span>`);
    const more = l.count > 6 ? `<br/>and ${l.count - 6} more` : "";
    return `<b>${esc(from)}</b> → <b>${esc(to)}</b><br/>${lines.join("<br/>")}${more}`;
  };

  useEffect(() => {
    const fg = fgRef.current;
    if (!fg) return;
    fg.d3Force("charge")?.strength(-150);
    fg.d3Force("link")?.distance(70);
    fg.d3Force("gravity", gravity(0.15)); // keeps small disconnected groups from drifting far away
    // Safety net: if the layout never reports that it stopped, still fit the new view after a while
    if (!fitNext.current) return;
    const late = setTimeout(() => {
      fg.zoomToFit(400, 70);
      fitNext.current = false;
    }, 8000);
    return () => clearTimeout(late);
  }, [graph]);

  // ---------------------------------------------------------------- detail panel pieces
  const claimsByVeda = useMemo(() => {
    const out = {};
    for (const c of detail?.claims ?? []) (out[c.veda] ??= []).push(c);
    return out;
  }, [detail]);

  if (error && !meta) {
    return (
      <div className="ex-empty">
        <p className="status err">Could not reach the graph: {error}</p>
        <p>Start the graph database (<code>graph/</code>) and the extraction service, then build the graph.</p>
      </div>
    );
  }
  if (meta && meta.entities === 0) {
    return (
      <div className="ex-empty">
        <p>The graph is empty. Run the <b>Knowledge graph</b> panel on the Pipeline page first.</p>
      </div>
    );
  }

  return (
    <div className="explorer">
      <aside className="ex-side">
        <div className="ex-block">
          <input className="ex-input" placeholder="Search an entity (Indra, Soma, ...)" value={query} onChange={(e) => setQuery(e.target.value)} />
          {results.length > 0 && (
            <ul className="ex-results">
              {results.map((r) => (
                <li key={r.id}>
                  <button
                    onClick={() => {
                      setQuery("");
                      loadFocus(r.id, true);
                    }}
                  >
                    <span className="ex-dot" style={{ background: typeColor(r.type) }} />
                    {r.name} <em>{r.type}, {r.hymns} hymns</em>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="ex-block">
          <h3>Texts</h3>
          {meta?.vedas.map((v) => (
            <label key={v.name} className="ex-check">
              <input type="checkbox" checked={selVedas?.has(v.name) ?? false} onChange={() => toggle(selVedas, setSelVedas, v.name)} />
              <span className="ex-dot" style={{ background: VEDA_COLORS[v.name] ?? NEUTRAL }} />
              {v.name} <em>{v.translator}</em>
            </label>
          ))}
        </div>

        <div className="ex-block">
          <h3>Entity types {selTypes.size > 0 && <button className="ex-link" onClick={() => setSelTypes(new Set())}>clear</button>}</h3>
          <ul className="ex-types">
            {meta?.entity_types.map((t) => (
              <li key={t.name}>
                <button className={selTypes.size === 0 || selTypes.has(t.name) ? "on" : "off"} onClick={() => toggle(selTypes, setSelTypes, t.name)}>
                  <span className="ex-dot" style={{ background: typeColor(t.name) }} />
                  {t.name} <em>{t.count}</em>
                </button>
              </li>
            ))}
          </ul>
        </div>

        <div className="ex-block">
          <h3>Relation</h3>
          <select className="ex-input" value={relation} onChange={(e) => setRelation(e.target.value)}>
            <option value="">All relations</option>
            {meta?.relation_types.map((r) => (
              <option key={r.name} value={r.name}>
                {nice(r.name)} ({r.count})
              </option>
            ))}
          </select>
        </div>

        <div className="ex-block">
          <h3>Entities in the overview: {limit}</h3>
          <input type="range" min="20" max="300" step="10" value={limit} onChange={(e) => setLimit(Number(e.target.value))} disabled={!!focus} />
        </div>
      </aside>

      <section className="ex-main">
        <div className="ex-bar">
          <span>
            {meta?.entities} entities, {meta?.claims} claims, {meta?.hymns} hymns extracted. On screen: {graph.nodes.length} entities, {graph.links.length} links.
          </span>
          {focus && (
            <button className="ex-btn" onClick={() => { setSelected(null); loadOverview(); }}>
              Back to overview
            </button>
          )}
        </div>
        {error && <p className="status err">{error}</p>}
        <div className="ex-canvas" ref={boxRef}>
          <ForceGraph2D
            ref={fgRef}
            graphData={graph}
            width={size.w}
            height={size.h}
            backgroundColor={dark ? "#1c1917" : "#faf7f2"}
            nodeRelSize={1}
            nodeCanvasObject={drawNode}
            nodePointerAreaPaint={(n, color, ctx) => {
              ctx.fillStyle = color;
              ctx.beginPath();
              ctx.arc(n.x, n.y, radius(n) + 2, 0, 2 * Math.PI);
              ctx.fill();
            }}
            linkColor={linkColor}
            linkWidth={(l) => 1 + Math.log2(l.count)}
            linkDirectionalArrowLength={4}
            linkDirectionalArrowRelPos={1}
            linkLabel={linkTip}
            onNodeClick={(n) => setSelected(n.id)}
            onNodeHover={(n) => setHover(n?.id ?? null)}
            onBackgroundClick={() => setSelected(null)}
            warmupTicks={60}
            cooldownTicks={120}
            onEngineStop={() => {
              // The layout has settled: fit the new view to the canvas (once per loaded view)
              if (fitNext.current) {
                fgRef.current?.zoomToFit(400, 70);
                fitNext.current = false;
              }
            }}
          />
        </div>
        <p className="ex-hint">Click an entity for details. Line colour shows the text a claim comes from; grey lines combine several texts.</p>
      </section>

      <aside className="ex-detail">
        {!detail && <p className="ex-muted">Select an entity to see what the texts say about it.</p>}
        {detail && (
          <>
            <h2>{detail.entity.name}</h2>
            <p className="ex-sub">
              <span className="ex-dot" style={{ background: typeColor(detail.entity.type) }} />
              {detail.type_chain.length > 1 ? detail.type_chain.join(" › ") : detail.entity.type}
            </p>
            {detail.entity.aliases?.length > 0 && <p className="ex-muted">Also written: {detail.entity.aliases.join(", ")}</p>}
            <p className="ex-chips">
              {detail.entity.vedas.map((v) => (
                <span key={v} className="ex-chip" style={{ borderColor: VEDA_COLORS[v] ?? NEUTRAL }}>
                  {v}
                </span>
              ))}
            </p>
            <p className="ex-muted">
              Mentioned in {detail.entity.hymns} hymn{detail.entity.hymns === 1 ? "" : "s"}, {detail.claims.length} claim{detail.claims.length === 1 ? "" : "s"}.
            </p>
            <div className="ex-actions">
              <button className="ex-btn" onClick={() => loadFocus(detail.entity.id, true)}>Focus</button>
              <button className="ex-btn" onClick={() => loadFocus(detail.entity.id, false)}>Expand</button>
            </div>

            {Object.keys(claimsByVeda).length > 1 && <p className="ex-note">Several texts make claims about this entity. Compare them below.</p>}
            {Object.entries(claimsByVeda).map(([veda, claims]) => (
              <div key={veda} className="ex-veda" style={{ borderLeftColor: VEDA_COLORS[veda] ?? NEUTRAL }}>
                <h4>{veda}</h4>
                {claims.map((c, i) => (
                  <div key={i} className="ex-claim">
                    <div>
                      {c.direction === "out" ? "→" : "←"} <b>{nice(c.relation)}</b>{" "}
                      <button className="ex-link" onClick={() => loadFocus(c.other_id, true)}>{c.other}</button>
                    </div>
                    <blockquote>{c.quote}</blockquote>
                    <button className="ex-link" onClick={() => openPassage(c.passage_id)}>{c.hymn || "source hymn"}</button>
                  </div>
                ))}
              </div>
            ))}
            {detail.claims.length === 0 && <p className="ex-muted">No claims yet. Extract more hymns to find some.</p>}

            <details className="ex-mentions">
              <summary>Appears in {detail.mentions.length} hymns</summary>
              <ul>
                {detail.mentions.map((m) => (
                  <li key={m.passage_id}>
                    <button className="ex-link" onClick={() => openPassage(m.passage_id)}>
                      {m.veda}: {m.label} {m.title}
                    </button>
                    {m.description && <em> {m.description}</em>}
                  </li>
                ))}
              </ul>
            </details>

            {passage && (
              <div className="ex-passage">
                <div className="ex-passage-head">
                  <b>{passage.veda}, {passage.label} {passage.title}</b>
                  <button className="ex-link" onClick={() => setPassage(null)}>close</button>
                </div>
                <p className="ex-muted">{passage.division} (page {passage.page})</p>
                {passage.summary && (
                  <p className="ex-muted">
                    <b>{passage.kind}</b>{passage.about ? `, about ${passage.about}` : ""}. {passage.summary}
                  </p>
                )}
                <pre>{passage.text}</pre>
              </div>
            )}
          </>
        )}
      </aside>
    </div>
  );
}
