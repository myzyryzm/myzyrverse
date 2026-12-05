import { useContext, useEffect, useState } from "react";
import type { ChangeData, LedgerEntry } from "../types";
import BeforeAfter from "./BeforeAfter";
import { QuestionsContext } from "../questions";
import { ENTITY_TYPE_LABELS } from "../util";
import { QRef } from "./Rich";
import { SpecView } from "./SpecEditor";
import { StyleView } from "./StyleGuideEditor";
import { assetUrl } from "../api";

export interface LedgerGroup {
  id: string;
  /** Button and popup title, e.g. "Lore". */
  label: string;
  /** What one row is called, e.g. "question". */
  noun: string;
  kinds: LedgerEntry["kind"][];
}

/** The ledger popups, one per group. Rows of other kinds are not shown here. */
export const LEDGER_GROUPS: LedgerGroup[] = [
  { id: "changes", label: "Changes to canon", noun: "change", kinds: ["revise", "retire", "prehistory_edit"] },
  { id: "lore", label: "Lore", noun: "lore entry", kinds: ["lore"] },
  { id: "questions", label: "Questions", noun: "question", kinds: ["new_question"] },
  { id: "hooks", label: "Hooks", noun: "hook", kinds: ["hook"] },
  { id: "answers", label: "Answers", noun: "answer", kinds: ["answer"] },
  { id: "events", label: "Events", noun: "event", kinds: ["event_update", "sub_event"] },
  { id: "visuals", label: "Visual canon", noun: "visual canon row", kinds: ["entity", "visual_spec", "style_guide"] },
  { id: "images", label: "Images", noun: "image", kinds: ["asset"] },
];

/** Rows that change what canon already says: proposed only when the brief or the author's notes order it. */
const CHANGES: LedgerEntry["kind"][] = ["revise", "retire", "prehistory_edit"];

/** Rows built in code from an approved spec, guide or picks: kept or dropped here, edited at an earlier gate. */
const STRUCTURED: LedgerEntry["kind"][] = ["entity", "visual_spec", "style_guide", "asset"];

const KIND_LABELS: Record<LedgerEntry["kind"], string> = {
  lore: "lore",
  answer: "answer",
  new_question: "open question",
  hook: "hook (not canon)",
  event_update: "event progress",
  sub_event: "milestone",
  entity: "entity",
  visual_spec: "visual spec",
  style_guide: "style guide",
  asset: "image",
  revise: "revises a fact",
  retire: "removes",
  prehistory_edit: "prehistory edit",
};

const DETAIL_LABEL: Partial<Record<LedgerEntry["kind"], string>> = {
  lore: "What is now true",
  answer: "Answer",
  new_question: "Question",
  hook: "Hook",
  event_update: "What happened",
  sub_event: "Description",
};

const ENTITY_LABEL: Partial<Record<LedgerEntry["kind"], string>> = {
  lore: "Entity",
  sub_event: "Milestone title",
};

interface Props {
  group: LedgerGroup;
  /** The whole ledger; the popup shows only this group's rows and hands back the whole ledger on change. */
  entries: LedgerEntry[];
  editable: boolean;
  onChange: (next: LedgerEntry[]) => void;
  onClose: () => void;
}

/** One card per ledger row: read the full text, keep or drop it, and click ✎ to edit. */
export default function LedgerReview({ group, entries, editable, onChange, onClose }: Props) {
  const idxs = entries.map((e, i) => (group.kinds.includes(e.kind) ? i : -1)).filter((i) => i >= 0);
  const n = idxs.length;
  const [pos, setPos] = useState(0);
  const [editing, setEditing] = useState(false);
  const at = Math.min(pos, Math.max(n - 1, 0));
  const i = idxs[at];
  const e = i === undefined ? undefined : entries[i];
  const questions = useContext(QuestionsContext);
  const refQ = e?.kind === "answer" ? questions.get(e.ref_id?.trim() ?? "") : undefined;
  const kept = (x: LedgerEntry) => x.accepted !== false;
  const answered = (x: LedgerEntry) => x.kind === "new_question" && !!x.answer?.trim();

  const go = (d: number) => { if (n) { setPos((at + d + n) % n); setEditing(false); } };
  const patch = (change: Partial<LedgerEntry>) => onChange(entries.map((x, j) => (j === i ? { ...x, ...change } : x)));

  const decide = (accepted: boolean) => {
    patch({ accepted });
    if (at < n - 1) { setPos(at + 1); setEditing(false); }
  };

  const add = () => {
    onChange([...entries, {
      kind: group.kinds[0], entity: "", change: "", detail: "", ref_id: "", characters: [], source: "user", accepted: true,
    }]);
    setPos(n);
    setEditing(true);
  };

  const remove = () => {
    onChange(entries.filter((_, j) => j !== i));
    setEditing(false);
  };

  const setAll = (accepted: boolean) =>
    onChange(entries.map((x) => (group.kinds.includes(x.kind) ? { ...x, accepted } : x)));

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const typing = ev.target instanceof HTMLElement && ev.target.closest("input, textarea, select");
      if (ev.key === "Escape") { if (typing) (ev.target as HTMLElement).blur(); else onClose(); return; }
      if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
      if (ev.key === "ArrowLeft") go(-1);
      if (ev.key === "ArrowRight") go(1);
      if (!editable || !e) return;
      const key = ev.key.toLowerCase();
      if (key === "k") decide(true);
      if (key === "d") decide(false);
      if (key === "e" && !STRUCTURED.includes(e.kind)) { ev.preventDefault(); setEditing((x) => !x); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const keptCount = idxs.filter((j) => kept(entries[j])).length;
  const answeredCount = idxs.filter((j) => kept(entries[j]) && answered(entries[j])).length;
  const structured = !!e && STRUCTURED.includes(e.kind);
  const canEdit = editable && editing && !structured;
  // Changes are tied to an entry in canon, so they come from the run and are edited in place, never added.
  const canAdd = editable && !group.kinds.every((k) => STRUCTURED.includes(k) || CHANGES.includes(k));

  return (
    <div className="modal-overlay" onMouseDown={(ev) => { if (ev.target === ev.currentTarget) onClose(); }}>
      <div className="modal review" role="dialog" aria-modal="true" aria-label={`Review ${group.label.toLowerCase()}`}>
        <div className="modal-head">
          <h2>{group.label}</h2>
          <span className="hint">
            {editable ? `${keptCount} of ${n} kept${group.id === "questions" ? `, ${answeredCount} answered` : ""} · K keep, D drop, E edit, ← → to move, Esc to close`
              : "read-only: the ledger is edited at the ledger gate"}
          </span>
          {editable && n > 0 && (
            <>
              <button className="small" onClick={() => setAll(true)}>Keep all</button>
              <button className="small" onClick={() => setAll(false)}>Drop all</button>
            </>
          )}
          {canAdd && <button className="small" onClick={add}>+ Add {group.noun}</button>}
          <button className="ghost" onClick={onClose} aria-label="Close">✕</button>
        </div>

        {!e ? (
          <div className="review-body empty-state">
            <p className="muted">No {group.noun}s in this run.{canAdd ? ` Use + Add ${group.noun} to write one.` : ""}</p>
          </div>
        ) : (
          <>
            <div className="review-nav">
              <button className="ghost" onClick={() => go(-1)} aria-label="Previous">←</button>
              <div className="review-dots">
                {idxs.map((j, k) => (
                  <button key={j} className={`dot ${!kept(entries[j]) ? "rejected" : answered(entries[j]) ? "answered" : "accepted"}${k === at ? " current" : ""}`}
                          title={`${k + 1}. ${entries[j].entity || entries[j].detail.slice(0, 60)}`}
                          onClick={() => { setPos(k); setEditing(false); }} />
                ))}
              </div>
              <span className="review-count">{at + 1} / {n}</span>
              <button className="ghost" onClick={() => go(1)} aria-label="Next">→</button>
            </div>

            <div className={`review-body${kept(e) ? "" : " rejected"}`}>
              <div className="review-title">
                <span className="tag">{KIND_LABELS[e.kind] ?? e.kind}</span>
                <span className={`tag ${e.source ?? "ai"}`}>{e.source ?? "ai"}{e.confidence ? ` · ${e.confidence}` : ""}</span>
                <span className={`decision-chip ${kept(e) ? "accepted" : "rejected"}`}>
                  {!kept(e) ? "Dropped" : answered(e) ? "Kept, answered" : "Kept"}
                </span>
                {editable && !structured && (
                  <button className={`ghost small pencil${editing ? " on" : ""}`} onClick={() => setEditing(!editing)}
                          title={editing ? "Stop editing" : "Edit this row"} aria-pressed={editing}>
                    {editing ? "✓ Done" : "✎ Edit"}
                  </button>
                )}
              </div>
              {!kept(e) && (
                <div className="rejected-banner">
                  Dropped. Commit will not write this {group.noun}.
                  {editable && <button className="small" onClick={() => patch({ accepted: true })}>Undo</button>}
                </div>
              )}

              {canEdit && group.kinds.length > 1 && !CHANGES.includes(e.kind) && (
                <label className="field">
                  <span>Kind</span>
                  <select value={e.kind} onChange={(ev) => patch({ kind: ev.target.value as LedgerEntry["kind"] })}>
                    {group.kinds.map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
                  </select>
                </label>
              )}

              {structured ? <StructuredRow e={e} /> : CHANGES.includes(e.kind) ? (
                <ChangeRow e={e} editing={canEdit} patch={patch} />
              ) : (<>
              <Field label={ENTITY_LABEL[e.kind] ?? "About"} value={e.entity} editing={canEdit}
                     onChange={(entity) => patch({ entity })} />
              {(e.kind === "lore" || e.kind === "event_update" || e.kind === "sub_event" || (canEdit && e.change)) && (
                <Field label={e.kind === "lore" ? "Change" : e.kind === "sub_event" ? "Order" : "Status"} value={e.change}
                       editing={canEdit} onChange={(change) => patch({ change })} />
              )}
              {(e.kind === "answer" || e.kind === "event_update") && (
                <Field label={e.kind === "answer" ? "Question id" : "Event id"} value={e.ref_id} editing={canEdit}
                       onChange={(ref_id) => patch({ ref_id })} />
              )}
              {refQ && (
                <div className="field">
                  <span>Question <QRef q={refQ} /></span>
                  <div className="ledger-text q-text">{refQ.question}</div>
                </div>
              )}

              <div className="field">
                <span>{DETAIL_LABEL[e.kind] ?? "Detail"}</span>
                {canEdit
                  ? <textarea className="ledger-detail" value={e.detail} autoFocus onChange={(ev) => patch({ detail: ev.target.value })} />
                  : <div className="ledger-text">{e.detail || <span className="muted">(empty)</span>}</div>}
              </div>

              {e.kind === "new_question" && (editable || answered(e)) && (
                <label className="field">
                  <span>Your answer</span>
                  <textarea className="ledger-answer" value={e.answer ?? ""} readOnly={!editable}
                            placeholder="Leave blank to keep it open. An answer is committed with the question and becomes canon."
                            onChange={(ev) => patch({ answer: ev.target.value, accepted: true })} />
                </label>
              )}

              {(e.kind === "sub_event" || (e.characters?.length ?? 0) > 0) && (
                <div className="field">
                  <span>{e.kind === "sub_event" ? "Characters on whose timelines this lands" : "Characters"}</span>
                  {canEdit
                    ? <CharactersInput key={i} value={e.characters ?? []} onChange={(characters) => patch({ characters })} />
                    : <div className="chips">{(e.characters ?? []).length
                        ? (e.characters ?? []).map((c) => <span key={c} className="tag">{c}</span>)
                        : <span className="muted">none</span>}</div>}
                </div>
              )}
              </>)}
            </div>

            {editable && (
              <div className="review-foot">
                <div className="row decisions">
                  <button className={`decide accepted${kept(e) ? " on" : ""}`} onClick={() => decide(true)}>Keep</button>
                  <button className={`decide rejected${kept(e) ? "" : " on"}`} onClick={() => decide(false)}>Drop</button>
                  {editing && <button className="ghost small danger" onClick={remove}>Delete row</button>}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

const factText = (x: { change?: string; detail?: string }) => (x.change ? `${x.change}: ` : "") + (x.detail ?? "");

/** A revise, retire or prehistory edit: what canon says now, what it becomes, and why. */
function ChangeRow({ e, editing, patch }: { e: LedgerEntry; editing: boolean; patch: (c: Partial<LedgerEntry>) => void }) {
  const d = (e.data ?? {}) as ChangeData;
  const why = <Field label="Why" value={e.detail} editing={editing} onChange={(detail) => patch({ detail })} />;
  if (e.kind === "prehistory_edit") {
    // Any edit makes the archivist's "can't be found" stale; the gate checks the passage again on Commit.
    const setData = (k: "old" | "new", v: string) => patch({ data: { ...d, [k]: v, problem: undefined } });
    return (
      <>
        {d.problem && (
          <div className="rejected-banner">Can't be applied as it stands: {d.problem}. Fix the passage below, or leave it dropped.</div>
        )}
        <Field label="File" value={e.entity || `prehistory/${e.ref_id}.md`} editing={false} onChange={() => {}} />
        <div className="field">
          <span>{d.new?.trim() ? "Rewrites the passage" : "Removes the passage"}</span>
          <BeforeAfter was={d.old ?? ""} becomes={d.new ?? ""} />
        </div>
        {editing && (
          <>
            <label className="field">
              <span>Passage in the file (quoted exactly, as it appears once)</span>
              <textarea className="ledger-detail" value={d.old ?? ""} onChange={(ev) => setData("old", ev.target.value)} />
            </label>
            <label className="field">
              <span>Replace with (leave empty to remove it)</span>
              <textarea className="ledger-detail" value={d.new ?? ""} onChange={(ev) => setData("new", ev.target.value)} />
            </label>
          </>
        )}
        {why}
        <p className="hint">Commit writes kept edits into the file. Reverting the run puts the passage back.</p>
      </>
    );
  }
  const was = d.was ?? {};
  const question = was.question !== undefined;
  const wasText = question ? was.question + (was.answer ? ` → ${was.answer}` : "") : factText(was);
  const target = `${was.entity || (question ? "open question" : "fact")} (${e.ref_id}${was.run_id ? `, from ${was.run_id}` : ""})`;
  if (e.kind === "retire") {
    return (
      <>
        <Field label={question ? "Removes the open question" : "Removes the fact"} value={target} editing={false} onChange={() => {}} />
        <div className="field"><span>Canon says now</span><BeforeAfter was={wasText} becomes="" /></div>
        {why}
      </>
    );
  }
  return (
    <>
      <Field label="Replaces the fact" value={target} editing={false} onChange={() => {}} />
      <div className="field"><span>Was → becomes</span><BeforeAfter was={wasText} becomes={factText(e)} /></div>
      {editing && (
        <>
          <Field label="Entity" value={e.entity} editing onChange={(entity) => patch({ entity })} />
          <Field label="Change" value={e.change} editing onChange={(change) => patch({ change })} />
          <label className="field">
            <span>What is now true</span>
            <textarea className="ledger-detail" value={e.detail} autoFocus onChange={(ev) => patch({ detail: ev.target.value })} />
          </label>
        </>
      )}
      <p className="hint">Commit puts this version in the old fact's place. Reverting the run brings the old one back.</p>
    </>
  );
}

/** An entity or visual-spec row: what Commit writes to the visual canon. */
function StructuredRow({ e }: { e: LedgerEntry }) {
  const d = (e.data ?? {}) as Record<string, unknown>;
  const list = (k: string) => (Array.isArray(d[k]) ? (d[k] as string[]) : []);
  if (e.kind === "visual_spec") {
    return (
      <>
        <Field label="Spec of" value={`${e.entity} (${e.ref_id})`} editing={false} onChange={() => {}} />
        <SpecView spec={d} />
        <p className="hint">The spec as approved at the outline gate. To change it, close this and press Back to the spec.</p>
      </>
    );
  }
  if (e.kind === "style_guide") {
    return (
      <>
        <Field label={e.change === "update" ? "Updates the guide of" : "Guide of"} value={`${e.entity} (${e.ref_id})`}
               editing={false} onChange={() => {}} />
        <StyleView guide={d} samples={list("samples")} />
        <p className="hint">The guide as approved at the outline gate, with the samples picked at the image gate.
          Images in this ledger can only be kept with their guide.</p>
      </>
    );
  }
  if (e.kind === "asset") {
    const id = String(d.asset_id ?? "");
    const parents = Array.isArray(d.parents) ? (d.parents as { asset_id: string }[]).map((p) => p.asset_id) : [];
    return (
      <>
        <a className="ledger-image" href={assetUrl(id, "full")} target="_blank" rel="noreferrer" title="Open the full-size file">
          <img src={assetUrl(id, "preview")} alt={id} />
        </a>
        <Field label={`${e.change.replace(/_/g, " ")} of`} value={`${e.entity} (${e.ref_id})`} editing={false} onChange={() => {}} />
        <Field label="Image" value={id} editing={false} onChange={() => {}} />
        {parents.length > 0 && <Field label="Made from" value={parents.join(", ")} editing={false} onChange={() => {}} />}
        <p className="hint">Commit copies kept images into the run's assets folder (Git LFS). Dropped ones stay as candidates.</p>
      </>
    );
  }
  return (
    <>
      <Field label={e.change === "update" ? "Updates entity" : "New entity"} value={`${e.entity} (${e.ref_id})`}
             editing={false} onChange={() => {}} />
      <Field label="Type" value={ENTITY_TYPE_LABELS[String(d.type)] ?? String(d.type ?? "")} editing={false} onChange={() => {}} />
      {(["aliases", "parents", "marks"] as const).map((k) => list(k).length > 0 && (
        <div key={k} className="field">
          <span>{{ aliases: "Also called", parents: "Inherits from", marks: "Marks" }[k]}</span>
          <div className="chips">{list(k).map((x) => <span key={x} className="tag">{x}</span>)}</div>
        </div>
      ))}
      {d.of ? <Field label="Belongs to" value={String(d.of)} editing={false} onChange={() => {}} /> : null}
      <p className="hint">Keep this with its spec or guide: a new entity's rows can't be committed without the entity.</p>
    </>
  );
}

function Field({ label, value, editing, onChange }: {
  label: string; value: string; editing: boolean; onChange: (v: string) => void;
}) {
  if (!editing && !value) return null;
  return (
    <label className="field">
      <span>{label}</span>
      {editing ? <input value={value} onChange={(ev) => onChange(ev.target.value)} />
        : <div className="ledger-value">{value}</div>}
    </label>
  );
}

/** Comma-separated names; keeps the raw text while typing so commas and spaces are not swallowed. */
function CharactersInput({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [text, setText] = useState(value.join(", "));
  return (
    <input placeholder="comma separated" value={text}
           onChange={(ev) => {
             setText(ev.target.value);
             onChange(ev.target.value.split(",").map((x) => x.trim()).filter(Boolean));
           }} />
  );
}
