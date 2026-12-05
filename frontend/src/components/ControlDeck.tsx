import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import ModelSelect from "./ModelSelect";
import { EntityFields, useEntities } from "./SpecEditor";
import type { AppConfig, EntityDraft, EntityType, NewRunPrefill, RunMeta, RunState, RunType, StoryEvent } from "../types";
import { ENTITY_TYPE_LABELS, GATE_LABELS, NODE_LABELS, RESEARCHER_LABELS, RUN_TYPE_LABELS, entityId, slug, usd } from "../util";

const RUN_TYPES: RunType[] = ["chapter", "research", "plan_arc", "lore", "design", "style"];
const VISUAL_RUNS: RunType[] = ["design", "style"];
/** What a design run can create; styles come later from style runs. */
const DESIGN_TYPES: EntityType[] = ["kit", "archetype", "mark", "character", "creature", "item"];
/** Entity types a design run can draw: one subject to show. Kits and marks are text canon only. */
const IMAGE_TYPES: EntityType[] = ["archetype", "character", "creature", "item"];
const DESIGN_STAGES = ["sketch", "concept"];
const NEW_ENTITY: EntityDraft = { id: "", type: "kit", name: "", aliases: [], parents: [], marks: [], of: "" };

interface Props {
  config: AppConfig | null;
  runs: RunMeta[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  runState: RunState | null;
  act: (fn: () => Promise<unknown>, after?: (r: unknown) => void) => Promise<void>;
  notify: (m: string) => void;
  getEdits: () => Record<string, unknown>;
  prefill: NewRunPrefill | null;
  clearPrefill: () => void;
}

const DEFAULT_RESEARCHERS: Record<RunType, string[]> = {
  chapter: ["antiquarian", "psychologist"],
  research: ["antiquarian", "historian", "mythographer", "psychologist"],
  plan_arc: ["historian", "psychologist"],
  lore: ["antiquarian", "psychologist"],
  design: ["antiquarian"],
  style: [],
};

/** `base`, or `base-2`, `base-3`... when a run already has that id. */
function freeId(base: string, runs: RunMeta[]): string {
  const taken = new Set(runs.map((r) => r.id));
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(`${base}-${n}`)) n++;
  return `${base}-${n}`;
}

export default function ControlDeck(p: Props) {
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    if (p.prefill) setCreating(true);
  }, [p.prefill]);

  return (
    <>
      <div className="col-title">Control Deck</div>
      <div className="col-body stack">
        <RunPicker {...p} onNew={() => setCreating(true)} />
        {creating && (
          <NewRunForm {...p} onDone={(id) => {
            setCreating(false);
            p.clearPrefill();
            if (id) p.onSelect(id);
          }} />
        )}
        {p.runState && !creating && <RunControls {...p} />}
      </div>
    </>
  );
}

function RunPicker({ runs, selected, onSelect, onNew }: Props & { onNew: () => void }) {
  return (
    <div className="row">
      <select className="grow" value={selected ?? ""} onChange={(e) => onSelect(e.target.value || null)}>
        <option value="">Select a run…</option>
        {RUN_TYPES.map((t) => {
          const list = runs.filter((r) => r.type === t);
          return list.length ? (
            <optgroup key={t} label={RUN_TYPE_LABELS[t]}>
              {list.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id} · {r.title} [{r.status}{r.running ? ", running" : ""}]
                </option>
              ))}
            </optgroup>
          ) : null;
        })}
      </select>
      <button className="primary" onClick={onNew}>+ New run</button>
    </div>
  );
}

function NewRunForm({ config, runs, prefill, act, onDone }: Props & { onDone: (id: string | null) => void }) {
  const [type, setType] = useState<RunType>(prefill?.type ?? "chapter");
  const [title, setTitle] = useState(prefill?.title ?? "");
  const [id, setId] = useState("");
  const [idTouched, setIdTouched] = useState(false);
  const [pov, setPov] = useState("");
  const [brief, setBrief] = useState(prefill?.brief ?? "");
  const [researchers, setResearchers] = useState<string[]>(DEFAULT_RESEARCHERS[prefill?.type ?? "chapter"]);
  const [targetEvent, setTargetEvent] = useState(prefill?.target_event_id ?? "");
  const [events, setEvents] = useState<StoryEvent[]>([]);
  const [models, setModels] = useState<Record<string, string>>({});
  const modelFor = (node: string) => models[node] ?? config?.models[node] ?? "";
  const setModel = (node: string) => (m: string) => setModels((prev) => ({ ...prev, [node]: m }));
  // Design and style runs: revise an existing entity (its id) or describe a new one.
  const visualRun = VISUAL_RUNS.includes(type);
  const entities = useEntities([visualRun]);
  const [entityPick, setEntityPick] = useState("");
  const [newEntity, setNewEntity] = useState<EntityDraft>(NEW_ENTITY);
  const [styleName, setStyleName] = useState("");
  const newId = type === "style" ? entityId("style", styleName) : entityId(newEntity.type, newEntity.name);
  const idTaken = entities.some((e) => e.id === newId);
  const entityName = entityPick ? entities.find((e) => e.id === entityPick)?.name ?? ""
    : type === "style" ? styleName : newEntity.name;
  const [makeImages, setMakeImages] = useState(true);
  const designType = entityPick ? entities.find((e) => e.id === entityPick)?.type : newEntity.type;
  const canImage = type === "design" && !!designType && IMAGE_TYPES.includes(designType);
  const setEntityType = (t: EntityType) => setNewEntity((e) => ({
    ...e, type: t, of: t === "item" ? e.of : "", ...(t === "mark" ? { parents: [], marks: [] } : {}),
  }));

  useEffect(() => {
    api.events().then(setEvents).catch(() => setEvents([]));
  }, []);

  useEffect(() => {
    if (idTouched) return;
    const n = runs.filter((r) => r.type === "chapter").length + 1;
    if (type === "chapter") setId(`ch${String(n).padStart(2, "0")}`);
    else if (visualRun) setId(freeId(`${type}-${slug(title || entityName) || "untitled"}`, runs));
    else setId(`${{ research: "r", plan_arc: "arc", lore: "lore" }[type as "research" | "plan_arc" | "lore"]}-${slug(title) || "untitled"}`);
  }, [type, visualRun, title, entityName, runs, idTouched]);

  const changeType = (t: RunType) => {
    setType(t);
    setResearchers(DEFAULT_RESEARCHERS[t]);
    setEntityPick("");
  };

  const submit = () => {
    // Pin the research agents' models on the run; later steps are picked at each pause.
    const nodes = researchers.length ? [...researchers, "research_editor"] : [];
    const chosen = Object.fromEntries(nodes.map((n) => [n, modelFor(n)]).filter(([, m]) => m));
    const design = !visualRun ? {} : entityPick ? { entity_id: entityPick }
      : type === "style" ? { entity: { type: "style" as const, name: styleName.trim() } }
      : { entity: { ...newEntity, id: newId } };
    if (type === "design") Object.assign(design, { image_stages: canImage && makeImages ? DESIGN_STAGES : [] });
    return act(() => api.createRun({ id, type, title, brief, pov: type === "chapter" ? pov : "", researchers,
                                     target_event_id: type === "plan_arc" ? targetEvent : "", models: chosen, ...design }),
               (meta) => onDone((meta as RunMeta).id));
  };
  const designReady = !visualRun || !!entityPick || (!!entityName.trim() && !idTaken);

  const briefHint = {
    chapter: "What should this chapter do? Who, where, what must happen, what you're unsure about.",
    research: "A question or a need, e.g. 'The Sherden should behave like a praetorian guard. How did those guards gain and abuse power?' or 'Give X a backstory.'",
    plan_arc: "Constraints for the arc: what must stay true, characters to use, roughly how many chapters.",
    lore: "What document do you want? e.g. 'Write Tiye's backstory: her family, how she entered the harem, what she owes and to whom.' or 'Profile the Sherden guard as a faction.'",
    design: "What must it look like, and what must it not? e.g. 'Sherden in Ramesses III's guard: horned helmets with a disc, round shields, long swords. Nothing Roman or Viking.'",
    style: "How should images in this style be rendered, and what should the samples show? e.g. 'Baroque history painting, rendered realistically: one strong raking light, deep shadow, rich glazes. Samples: Sherden guards at a palace gate at dusk.'",
  }[type];

  return (
    <fieldset className="new-run">
      <legend>New run</legend>
      <div className="seg">
        {RUN_TYPES.map((t) => (
          <button key={t} className={type === t ? "active" : ""} onClick={() => changeType(t)}>{RUN_TYPE_LABELS[t]}</button>
        ))}
      </div>
      <p className="hint">
        {type === "chapter" && "Research → outline → prose with critique loop → lore ledger → commit."}
        {type === "research" && "Research only, then propose lore changes and answers. No prose. Use it for lore questions and backstories."}
        {type === "plan_arc" && "Propose the chain of milestones leading to a major event. Approved milestones become sub-events."}
        {type === "lore" && "Research → a lore document (backstory, profile, proposal) → lore ledger → commit. Adopt the approved document into prehistory with one click."}
        {type === "design" && <>Research → a visual spec (silhouette, palette, materials, parts, what to avoid) → concept sketches you
          pick, edit or remix → one locked concept made from your pick → ledger → commit. The spec and the concept become visual canon.
          Sketches and the concept are paid image calls{config?.images ? ` (caps: ${usd(config.images.max_run_usd)} and ${config.images.max_images} images per run, ${usd(config.images.max_day_usd)} a day)` : ""}.
          {config?.images.fake && " Images are faked right now: nothing is billed."}</>}
        {type === "style" && <>A style guide (treatment and direction) → sample images you pick, edit or remix → ledger → commit.
          Samples are paid image calls{config?.images ? ` (caps: ${usd(config.images.max_run_usd)} and ${config.images.max_images} images per run, ${usd(config.images.max_day_usd)} a day)` : ""}.
          {config?.images.fake && " Images are faked right now: nothing is billed."}</>}
      </p>
      {type === "style" && (
        <div className="stack design-entity">
          <select value={entityPick} onChange={(e) => setEntityPick(e.target.value)}>
            <option value="">New style…</option>
            {entities.filter((e) => e.type === "style").map((e) => (
              <option key={e.id} value={e.id}>Revise {e.name}{e.style ? "" : " (no guide yet)"}</option>
            ))}
          </select>
          {!entityPick && (
            <>
              <input placeholder="style name, e.g. Baroque" value={styleName} onChange={(e) => setStyleName(e.target.value)} />
              <span className={`small-text ${idTaken ? "warn-text" : "muted"}`}>
                id <code>{newId}</code>{idTaken ? ": already exists, pick it above to revise it" : " (permanent: renaming later keeps it)"}
              </span>
            </>
          )}
        </div>
      )}
      {type === "design" && (
        <div className="stack design-entity">
          <select value={entityPick} onChange={(e) => setEntityPick(e.target.value)}>
            <option value="">New entity…</option>
            {DESIGN_TYPES.map((t) => {
              const list = entities.filter((e) => e.type === t);
              return list.length ? (
                <optgroup key={t} label={`Revise a ${ENTITY_TYPE_LABELS[t].toLowerCase()}`}>
                  {list.map((e) => <option key={e.id} value={e.id}>{e.name}{e.spec ? "" : " (no spec yet)"}</option>)}
                </optgroup>
              ) : null;
            })}
          </select>
          {!entityPick && (
            <>
              <label className="field">
                <span>Type</span>
                <select value={newEntity.type} onChange={(e) => setEntityType(e.target.value as EntityType)}>
                  {DESIGN_TYPES.map((t) => <option key={t} value={t}>{ENTITY_TYPE_LABELS[t]}</option>)}
                </select>
              </label>
              <EntityFields entity={{ ...newEntity, id: newId }} entities={entities} editable fixed={false}
                            onChange={(e) => setNewEntity({ ...e, id: "" })} />
              <span className={`small-text ${idTaken ? "warn-text" : "muted"}`}>
                id <code>{newId}</code>{idTaken ? ": already exists, pick it above to revise it" : " (permanent: renaming later keeps it)"}
              </span>
            </>
          )}
          {canImage ? (
            <div className="checks">
              <label>
                <input type="checkbox" checked={makeImages} onChange={(e) => setMakeImages(e.target.checked)} />
                Make images: concept sketches, then a locked concept from the one you pick
              </label>
              {!makeImages && <span className="muted small-text">Unticked: the run writes the spec only, as text.</span>}
            </div>
          ) : (
            <span className="muted small-text">A {designType === "mark" ? "mark" : "culture kit"} is text only: there is no single subject to draw. Images are made for archetypes, characters, creatures and items.</span>
          )}
        </div>
      )}
      <input placeholder={visualRun ? `title (defaults to the ${type === "style" ? "style" : "entity"}'s name)` : "title"} value={title}
             onChange={(e) => setTitle(e.target.value)} />
      <input placeholder="run id" value={id} onChange={(e) => { setId(e.target.value); setIdTouched(true); }} />
      {type === "chapter" && <input placeholder="POV character" value={pov} onChange={(e) => setPov(e.target.value)} />}
      {type === "plan_arc" && (
        <select value={targetEvent} onChange={(e) => setTargetEvent(e.target.value)}>
          <option value="">Target event…</option>
          {events.filter((e) => e.scope === "arc").map((e) => <option key={e.id} value={e.id}>{e.title}</option>)}
        </select>
      )}
      <textarea className="brief" placeholder={briefHint} value={brief} onChange={(e) => setBrief(e.target.value)} />
      <div className="checks">
        <span className="muted">Researchers (run in parallel; none skips research):</span>
        {(config?.researchers ?? Object.keys(RESEARCHER_LABELS)).map((r) => (
          <div key={r} className="agent-row">
            <label>
              <input type="checkbox" checked={researchers.includes(r)}
                     onChange={(e) => setResearchers(e.target.checked ? [...researchers, r] : researchers.filter((x) => x !== r))} />
              {RESEARCHER_LABELS[r] ?? r}
            </label>
            {config && <ModelSelect config={config} node={r} value={modelFor(r)} onChange={setModel(r)}
                                    disabled={!researchers.includes(r)} />}
          </div>
        ))}
        {config && (
          <div className="agent-row">
            <span className={researchers.length ? "" : "muted"}>
              Research editor <span className="muted small-text">(trims the proposals)</span>
            </span>
            <ModelSelect config={config} node="research_editor" value={modelFor("research_editor")}
                         onChange={setModel("research_editor")} disabled={!researchers.length} />
          </div>
        )}
      </div>
      <div className="row">
        <button className="primary" disabled={!id || (type === "plan_arc" && !targetEvent) || !designReady} onClick={submit}>Create</button>
        <button className="ghost" onClick={() => onDone(null)}>Cancel</button>
      </div>
    </fieldset>
  );
}

function RunControls({ runState, act, getEdits, config, onSelect }: Props) {
  const s = runState!;
  const id = s.meta.id;
  const gate = !s.running ? s.next[0] : undefined;
  const [notes, setNotes] = useState("");
  const logRef = useRef<HTMLDivElement>(null);

  // Models for the agents that run after Start/Resume. Preselected from the run's earlier choice,
  // then the configured default; reset whenever the run moves to another pause.
  const nextNodes = s.running ? [] : s.next_nodes ?? [];
  const [picked, setPicked] = useState<Record<string, string>>({});
  const pauseKey = `${id}:${s.next[0] ?? (s.started ? "" : "start")}`;
  useEffect(() => setPicked({}), [pauseKey]);
  const runModels = s.values.models ?? s.meta.models ?? {};
  const modelFor = (n: string) => picked[n] ?? runModels[n] ?? config?.models[n] ?? "";
  const nextModels = Object.fromEntries(nextNodes.map((n) => [n, modelFor(n)]).filter(([, m]) => m));

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [s.log.length]);

  let status: { text: string; cls: string };
  if (s.running) status = { text: "Working…", cls: "running" };
  else if (s.error) status = { text: "Error", cls: "error" };
  else if (gate) status = { text: `Paused · ${GATE_LABELS[gate] ?? gate}`, cls: "gate" };
  else if (!s.started) status = { text: "Not started", cls: "idle" };
  else status = { text: s.meta.status === "reverted" ? "Reverted" : "Committed", cls: s.meta.status };

  const resumeLabel = gate === "human_gate_ledger" ? "Commit run" : gate === "human_gate_final" ? "Approve prose"
    : gate === "human_gate_image" ? "Approve picks"
    : gate === "human_gate_outline" && (s.meta.image_stages ?? []).length ? "Approve and generate" : "Resume pipeline";
  // Visual runs build their ledger in code, so the ledger gate steps back instead of regenerating.
  const stepBack = gate === "human_gate_ledger" && VISUAL_RUNS.includes(s.meta.type);
  const backTo = (s.meta.image_stages ?? []).length ? "images" : "spec";

  return (
    <div className="stack">
      <div className="run-head">
        <div>
          <div className="run-title">{s.meta.title}</div>
          <div className="muted small-text">
            {RUN_TYPE_LABELS[s.meta.type]} · {id}{s.meta.pov ? ` · POV ${s.meta.pov}` : ""}
          </div>
        </div>
        <span className={`status-badge ${status.cls}`}>{status.text}</span>
      </div>
      {s.values.review_status && <div className="muted small-text">state: {s.values.review_status}
        {typeof s.values.revision_count === "number" && s.values.revision_count > 0 ? ` · revisions ${s.values.revision_count}/${config?.max_revisions ?? 3}` : ""}</div>}

      {s.error && <div className="error-box">{s.error}</div>}

      {config && nextNodes.length > 0 && (!s.started || gate) && (
        <div className="next-models">
          <span className="muted small-text">Next:</span>
          {nextNodes.map((n) => (
            <label key={n}>
              {NODE_LABELS[n] ?? n}
              <ModelSelect config={config} node={n} value={modelFor(n)}
                           onChange={(m) => setPicked((prev) => ({ ...prev, [n]: m }))} />
            </label>
          ))}
        </div>
      )}

      <div className="actions">
        {!s.started && <button className="primary big" onClick={() => act(() => api.start(id, nextModels))}>Start</button>}
        {gate && (
          <button className="primary big" onClick={() => act(() => api.resume(id, getEdits(), nextModels))}>{resumeLabel}</button>
        )}
        {s.error && !s.running && <button className="big" onClick={() => act(() => api.retry(id))}>Retry failed step</button>}
        {s.running && <button className="ghost" onClick={() => act(() => api.cancel(id))}>Cancel</button>}
      </div>

      {stepBack && (
        <fieldset>
          <legend>Back to the {backTo}</legend>
          <button onClick={() => act(() => api.regenerate(id, ""))}>Back to the {backTo}</button>
          <p className="hint">
            {backTo === "images"
              ? "These rows are built from the approved guide and your picks. This returns to the image gate to pick again; ledger edits are discarded."
              : "These rows are built from the approved spec. This returns to the outline gate with that spec to edit it again; ledger edits are discarded."}
          </p>
        </fieldset>
      )}
      {gate === "human_gate_image" && VISUAL_RUNS.includes(s.meta.type) && (
        <fieldset>
          <legend>Back to the {s.meta.type === "style" ? "guide" : "spec"}</legend>
          <button onClick={() => act(() => api.regenerate(id, "", true))}>Change the {s.meta.type === "style" ? "guide" : "spec"}</button>
          <p className="hint">
            The images show the {s.meta.type === "style" ? "guide" : "spec"} is wrong? This returns to it for editing. Approving it again
            makes a new batch from the new text (paid); the images already here stay pickable.
          </p>
        </fieldset>
      )}
      {gate && !stepBack && (
        <fieldset>
          <legend>{gate === "human_gate_final" ? "Force rewrite" : gate === "human_gate_image" ? "New prompt for this stage" : "Regenerate this step"}</legend>
          <textarea placeholder={gate === "human_gate_final"
            ? "Direction for the rewrite, e.g. 'the Prince betrays his mother in scene 3, not later'"
            : gate === "human_gate_image" ? "Direction for the art director, e.g. 'a night scene by torchlight, fewer figures'"
            : "Optional direction, e.g. 'focus on the Sherden's pay and loyalty'"}
                    value={notes} onChange={(e) => setNotes(e.target.value)} />
          <button onClick={() => act(() => api.regenerate(id, notes), () => setNotes(""))}>
            {gate === "human_gate_final" ? "Force rewrite" : gate === "human_gate_image" ? "Write a new prompt" : "Regenerate"}
          </button>
          <p className="hint">
            {gate === "human_gate_image"
              ? "The art director writes a new prompt and a new batch is generated (paid). The images already here stay pickable."
              : "Discards unsaved edits in the sandbox for this step."}
          </p>
        </fieldset>
      )}

      <div className="row">
        {s.meta.status === "committed" && (
          <button className="ghost danger" onClick={() => {
            if (window.confirm(`Revert ${id}? Its lore changes, answers, events and prose are removed from the present.`))
              act(() => api.revert(id), (r) => {
                const w = (r as { warnings: string[] }).warnings;
                if (w.length) window.alert("Reverted. Check these:\n\n" + w.join("\n"));
              });
          }}>Revert run</button>
        )}
        {s.meta.status === "reverted" && (
          <button className="ghost" onClick={() => act(() => api.restore(id), (r) => {
            const w = (r as { warnings?: string[] }).warnings ?? [];
            if (w.length) window.alert("Restored, with these left as they are:\n\n" + w.join("\n"));
          })}>Restore run</button>
        )}
        {s.meta.status !== "committed" && (
          <button className="ghost danger" onClick={() => {
            if (window.confirm(`Delete ${id} and its checkpoint?`)) act(() => api.deleteRun(id), () => onSelect(null));
          }}>Delete run</button>
        )}
      </div>

      <div className="usage">
        <div className="row spread"><b>Usage</b><span>{s.cost_usd ? `$${s.cost_usd.toFixed(2)} equiv.` : "—"}</span></div>
        {s.images && (
          <div className="row spread image-spend" title="Billed by Google, unlike Claude usage">
            <span>Images <span className="muted">{s.values.image_count ?? 0} made{s.images.fake ? ", fake" : ""}</span></span>
            <span>{usd(s.values.image_spend_usd)} {s.images.fake ? "(not billed)" : "billed"}</span>
          </div>
        )}
        {s.usage.map((u, i) => (
          <div key={i} className="small-text row spread">
            <span>{u.node} <span className="muted">{u.model.replace("claude-", "")}</span></span>
            <span className="muted">{u.duration_ms ? `${Math.round(u.duration_ms / 1000)}s` : ""}{u.num_turns ? ` · ${u.num_turns}t` : ""}</span>
          </div>
        ))}
      </div>

      <div className="log" ref={logRef}>
        {s.log.map((l, i) => (
          <div key={i} className={`log-line ${l.kind}`}>
            <span className="muted">{new Date(l.t * 1000).toLocaleTimeString()}</span> {l.msg}
          </div>
        ))}
        {!s.log.length && <div className="muted">Log appears here while the run works.</div>}
      </div>
    </div>
  );
}
