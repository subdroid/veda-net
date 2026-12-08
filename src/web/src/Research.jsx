import { useEffect, useMemo, useState } from "react";
import "./research.css";

// Ask the Veda research agent a question. The agent searches the knowledge graph and answers; this page shows
// the answer and, as it happens, every step the agent took, so that an answer can be traced to its evidence.

const POLL_MS = 1500;

const STEP_LABEL = {
  knowledge_base_overview: () => "Checked what the knowledge base covers",
  search_entities: (a) => `Searched for "${a.query ?? ""}"`,
  list_entities: (a) => `Listed the entities of type ${a.entity_type ?? ""}`,
  get_entity: (a) => `Read what the texts say about ${a.entity ?? ""}`,
  read_hymn: (a) => `Read the hymn ${String(a.passage_id ?? "").replace("Vedas:", "")}`,
  write_todos: () => "Planned the work",
  task: () => "Handed a sub-task to a helper agent",
};

async function request(base, path, options) {
  const res = await fetch(`${base}${path}`, options);
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
  return data;
}

// **bold** inside a line
function Inline({ text }) {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : part
  );
}

// A small, safe renderer for the answer: headings, bullet lists, bold and paragraphs (no raw HTML)
function Answer({ text }) {
  const blocks = [];
  let list = null;
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*]\s+(.*)$/);
    if (bullet) {
      if (!list) blocks.push((list = { type: "ul", items: [] }));
      list.items.push(bullet[1]);
      continue;
    }
    list = null;
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (heading) blocks.push({ type: "h", text: heading[1] });
    else if (line.trim()) blocks.push({ type: "p", text: line });
  }
  return (
    <div className="rs-answer">
      {blocks.map((b, i) =>
        b.type === "ul" ? (
          <ul key={i}>{b.items.map((it, j) => <li key={j}><Inline text={it} /></li>)}</ul>
        ) : b.type === "h" ? (
          <h4 key={i}><Inline text={b.text} /></h4>
        ) : (
          <p key={i}><Inline text={b.text} /></p>
        )
      )}
    </div>
  );
}

export default function Research({ apiUrl }) {
  const [question, setQuestion] = useState("");
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const running = job?.state === "running";

  // Show the last question again after a reload, and pick up a run that is still going
  useEffect(() => {
    request(apiUrl, "/research/latest")
      .then((d) => d.job && setJob(d.job))
      .catch(() => {}); // the research service may simply not be running yet
  }, [apiUrl]);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      request(apiUrl, `/research/jobs/${job.id}`)
        .then(setJob)
        .catch((e) => setError(e.message));
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [apiUrl, running, job?.id]);

  async function ask(text) {
    const q = (text ?? question).trim();
    if (q.length < 3) return;
    setError(null);
    try {
      const res = await request(apiUrl, "/research/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q }),
      });
      if (res.message) setError(res.message); // another question is already being researched: follow that one
      setJob(await request(apiUrl, `/research/jobs/${res.job_id}`));
    } catch (e) {
      setError(`Could not start: ${e.message}`);
    }
  }

  // One row per tool call; its result is attached to it
  const rows = useMemo(() => {
    const out = [];
    for (const s of job?.steps ?? []) {
      if (s.kind === "result") {
        const open = [...out].reverse().find((r) => r.tool === s.tool && r.result == null);
        if (open) open.result = s.text;
        else out.push({ tool: s.tool, label: s.tool, result: s.text });
      } else {
        const label = (STEP_LABEL[s.tool] ?? (() => `Used ${s.tool}`))(s.args ?? {});
        out.push({ tool: s.tool, label: s.kind === "plan" ? `Planned: ${s.text}` : label, result: null });
      }
    }
    return out;
  }, [job]);

  return (
    <div className="research">
      <p className="rs-intro">
        Ask about the Vedas. The agent searches the knowledge graph and answers only from what it finds there.
      </p>
      <textarea
        className="rs-input"
        rows={3}
        placeholder="For example: How do the Rig Veda and the Atharva Veda describe Agni?"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask();
        }}
        maxLength={1000}
      />
      <div className="rs-row">
        <button className="rs-btn" onClick={() => ask()} disabled={running || question.trim().length < 3}>
          {running ? "Researching..." : "Ask"}
        </button>
        <span className="rs-muted">Cmd/Ctrl + Enter also asks</span>
      </div>

      {error && <p className="status err">{error}</p>}

      {job && (
        <section className="rs-result">
          <h3>{job.question}</h3>
          <p className="rs-muted">
            {running ? `Researching... ${job.seconds ?? 0} s, ${rows.length} step${rows.length === 1 ? "" : "s"} so far` : `${job.state === "done" ? "Answered" : "Failed"} in ${job.seconds} s, ${rows.length} step${rows.length === 1 ? "" : "s"}`}
          </p>

          {rows.length > 0 && (
            <details className="rs-steps" open={running}>
              <summary>How the agent searched ({rows.length})</summary>
              <ol>
                {rows.map((r, i) => (
                  <li key={i}>
                    {r.label}
                    {r.result != null && (
                      <details>
                        <summary>what it found</summary>
                        <pre>{r.result}</pre>
                      </details>
                    )}
                  </li>
                ))}
              </ol>
            </details>
          )}

          {job.state === "done" && <Answer text={job.answer} />}
          {job.state === "failed" && <p className="status err">Failed: {job.error}</p>}
        </section>
      )}
    </div>
  );
}
