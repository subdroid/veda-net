import { useEffect, useMemo, useState } from "react";
import "./ontology.css";

// Read-only view of the ontology the ontology agent built: the type taxonomy, the relation vocabulary, the coverage
// check, and the hymn descriptions it was built from. Nothing here is edited: if the ontology is not what you want,
// change the agent's prompts and build again from the Pipeline tab.

const RESERVED = ["is_a", "member_of", "part_of", "epithet_of"];

async function load(apiUrl) {
  const res = await fetch(`${apiUrl}/extraction/ontology`);
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
  return data;
}

// The entity types as a forest: [{...type, children: [...]}]
function buildForest(types) {
  const byName = new Map(types.map((t) => [t.name, { ...t, children: [] }]));
  const roots = [];
  for (const node of byName.values()) {
    const parent = node.parent && byName.get(node.parent);
    (parent ? parent.children : roots).push(node);
  }
  return roots;
}

function TypeNode({ node, depth }) {
  const body = (
    <>
      <strong>{node.name}</strong> <span className="ov-def">{node.definition}</span>
    </>
  );
  if (node.children.length === 0) return <li className="ov-leaf">{body}</li>;
  return (
    <li>
      <details open={depth < 2}>
        <summary>
          {body} <em className="ov-count">{node.children.length}</em>
        </summary>
        <ul>
          {node.children.map((c) => (
            <TypeNode key={c.name} node={c} depth={depth + 1} />
          ))}
        </ul>
      </details>
    </li>
  );
}

function Chips({ names }) {
  return (
    <span className="ov-chips">
      {names.map((n) => (
        <span key={n} className="ov-chip">{n}</span>
      ))}
    </span>
  );
}

export default function OntologyView({ apiUrl }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    load(apiUrl).then(setData).catch((e) => setError(e.message));
  }, [apiUrl]);

  const forest = useMemo(() => buildForest(data?.entity_types ?? []), [data]);
  const byVeda = useMemo(() => {
    const out = {};
    for (const d of data?.descriptions ?? []) (out[d.veda] ??= []).push(d);
    return out;
  }, [data]);

  if (error) {
    return (
      <div className="ontology">
        <p className="status err">{error}</p>
        <p className="ov-muted">Build the ontology from the Ontology panel on the Pipeline tab. It takes a few minutes.</p>
      </div>
    );
  }
  if (!data) return <div className="ontology"><p className="ov-muted">Loading...</p></div>;

  const build = data.build ?? {};
  const gaps = new Set(build.gaps_after ?? []);
  const custom = data.relation_types.filter((r) => !RESERVED.includes(r.name));
  const reserved = data.relation_types.filter((r) => RESERVED.includes(r.name));

  return (
    <div className="ontology">
      <section className="ov-card">
        <h2>Ontology</h2>
        <p className="ov-muted">
          {build.built_at && <>Built {build.built_at.replace("T", " ").replace("+00:00", " UTC")}. </>}
          Single pass from the descriptions of {build.sample ?? "?"} hymns
          {build.per_veda && <> ({Object.entries(build.per_veda).map(([v, n]) => `${v}: ${n}`).join(", ")})</>}.{" "}
          {data.entity_types.length} entity types, {custom.length} relation types plus {reserved.length} reserved.
        </p>
        {data.instruction && <blockquote>{data.instruction}</blockquote>}
        {(build.categories ?? []).length > 0 && (
          <p>
            Coverage of what the instruction names:{" "}
            {build.categories.map((c) => (
              <span key={c} className={gaps.has(c) ? "ov-flag bad" : "ov-flag ok"}>
                {gaps.has(c) ? "missing" : "covered"}: {c}
              </span>
            ))}
          </p>
        )}
        {build.merge && build.merge !== "model" && <p className="status err">The merge step used a fallback: {build.merge}</p>}
        {(build.failed_vedas ?? []).length > 0 && (
          <p className="status err">No proposal could be made for: {build.failed_vedas.map((f) => f.veda).join(", ")}</p>
        )}
      </section>

      <div className="ov-grid">
        <section className="ov-card">
          <h3>Entity types</h3>
          <p className="ov-muted">A type under another is a kind of it. Click a type with a number to fold what is under it.</p>
          <ul className="ov-tree">
            {forest.map((n) => (
              <TypeNode key={n.name} node={n} depth={0} />
            ))}
          </ul>
        </section>

        <section className="ov-card">
          <h3>Relations</h3>
          <p className="ov-muted">The source does it to the target. The types show what each relation connects.</p>
          <table className="ov-table">
            <tbody>
              {custom.map((r) => (
                <tr key={r.name}>
                  <td>
                    <strong>{r.name}</strong>
                    <div className="ov-flow">
                      <Chips names={r.source_types} /> → <Chips names={r.target_types} />
                    </div>
                  </td>
                  <td className="ov-def">{r.definition}</td>
                </tr>
              ))}
              {reserved.map((r) => (
                <tr key={r.name} className="ov-reserved">
                  <td>
                    <strong>{r.name}</strong> <span className="ov-flag">reserved</span>
                  </td>
                  <td className="ov-def">{r.definition}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>

      {build.drafts && (
        <section className="ov-card">
          <h3>What each text proposed</h3>
          <p className="ov-muted">The first step proposes types separately for each Veda; the second merges them into the ontology above.</p>
          {Object.entries(build.drafts).map(([veda, d]) => (
            <p key={veda} className="ov-draft">
              <strong>{veda}</strong>: {d.entity_types.join(", ")}
              <br />
              <span className="ov-muted">relations: {d.relation_types.join(", ")}</span>
            </p>
          ))}
        </section>
      )}

      <section className="ov-card">
        <h3>The descriptions it was built from ({data.descriptions.length})</h3>
        {Object.entries(byVeda).map(([veda, items]) => (
          <details key={veda} className="ov-desc">
            <summary>
              {veda} ({items.length})
            </summary>
            {items.map((d) => (
              <div key={d.hymn_id} className="ov-item">
                <b>{d.label} {d.title}</b>: {d.kind}. About {d.about || "nothing in particular"}; {d.purpose}.
                <div className="ov-muted">{d.summary}</div>
                <div className="ov-muted">
                  Taking part: {(d.participants ?? []).map((p) => `${p.name} (${p.what_it_is})`).join("; ") || "-"}
                </div>
              </div>
            ))}
          </details>
        ))}
      </section>
    </div>
  );
}
