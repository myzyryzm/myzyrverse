import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { ArcPlan, EntityDraft, LedgerEntry, Proposal, RunState, RunType, StyleGuide, VisualSpec } from "../types";
import { GATE_LABELS, errMsg } from "../util";
import ProposalReview, { RESEARCHER_SHORT, normalizeDecision } from "./ProposalReview";
import ResearchReader from "./ResearchReader";
import LedgerReview, { LEDGER_GROUPS } from "./LedgerReview";
import ArcPlanEditor, { asPlan } from "./ArcPlanEditor";
import SpecEditor, { asSpec, useEntities } from "./SpecEditor";
import StyleGuideEditor, { asStyle } from "./StyleGuideEditor";
import ImageReview from "./ImageReview";
import { QuestionsContext, useQuestionMap } from "../questions";
import { loadUnsent, saveUnsent } from "../unsent";

type TextField = "research_notes" | "chapter_outline" | "lore_doc" | "draft_prose" | "critique_notes" | "summary"
  | "author_research_notes";
type EditableField = TextField | "arc_plan" | "visual_spec" | "style_guide" | "images" | "ledger";
type TabId = EditableField | "sources" | `history-${number}`;

const GATE_FIELD: Record<string, TextField | "ledger" | "images"> = {
  human_gate_research: "research_notes",
  human_gate_final: "draft_prose",
  human_gate_ledger: "ledger",
  human_gate_image: "images",
};

const TAB_LABELS: Record<string, string> = {
  research_notes: "Research",
  chapter_outline: "Outline",
  arc_plan: "Arc plan",
  visual_spec: "Visual spec",
  style_guide: "Style guide",
  images: "Images",
  lore_doc: "Lore doc",
  draft_prose: "Prose",
  critique_notes: "Critique",
  summary: "Summary",
  ledger: "Ledger",
  sources: "Sources",
};

// What the outline gate edits, per run type.
const OUTLINE_FIELD: Partial<Record<RunType, EditableField>> = {
  plan_arc: "arc_plan", lore: "lore_doc", design: "visual_spec", style: "style_guide",
};

/** The gate edits not yet sent with Resume. Saved per run (see unsent.ts) so switching runs doesn't lose them. */
interface Unsent {
  drafts: Partial<Record<TextField, string>>;
  ledger: LedgerEntry[] | null;
  arcPlan: ArcPlan | null;
  spec: VisualSpec | null;
  guide: StyleGuide | null;
  selection: string[] | null;
  entityDraft: EntityDraft | null;
  chars: string | null;
  proposals: Proposal[] | null;
}

interface Props {
  runState: RunState | null;
  registerEdits: (fn: () => Record<string, unknown>) => void;
  act: (fn: () => Promise<unknown>, after?: (r: unknown) => void) => Promise<void>;
}

export default function Sandbox({ runState, registerEdits, act }: Props) {
  const v = runState?.values ?? {};
  const gate = runState && !runState.running ? runState.next[0] : undefined;
  const runType = runState?.meta.type;
  const editable: EditableField | undefined = gate
    ? gate === "human_gate_outline" ? (runType && OUTLINE_FIELD[runType]) ?? "chapter_outline" : GATE_FIELD[gate]
    : undefined;
  const canAdopt = runType === "lore" && (gate === "human_gate_ledger" || runState?.meta.status === "committed");

  // Start from the edits left unsent the last time this run was open (App remounts this per run).
  const [saved] = useState(() => loadUnsent<Unsent>(runState));
  const [drafts, setDrafts] = useState<Unsent["drafts"]>(saved.drafts ?? {});
  const [ledger, setLedger] = useState<LedgerEntry[] | null>(saved.ledger ?? null);
  const [arcPlan, setArcPlan] = useState<ArcPlan | null>(saved.arcPlan ?? null);
  const [spec, setSpec] = useState<VisualSpec | null>(saved.spec ?? null);
  const [guide, setGuide] = useState<StyleGuide | null>(saved.guide ?? null);
  const [selection, setSelection] = useState<string[] | null>(saved.selection ?? null);
  const [entityDraft, setEntityDraft] = useState<EntityDraft | null>(saved.entityDraft ?? null);
  // The visual canon, for a design run's parents and marks; refetched when the run moves.
  const entities = useEntities([runType === "design", runState?.meta.status, runState?.running]);
  const [chars, setChars] = useState<string | null>(saved.chars ?? null);
  const [tab, setTab] = useState<TabId | null>(null);
  const [proposals, setProposals] = useState<Proposal[] | null>(saved.proposals ?? null);
  const [reviewAt, setReviewAt] = useState<number | null>(null);
  const [ledgerGroup, setLedgerGroup] = useState<string | null>(null);
  const [flashSrc, setFlashSrc] = useState<number | null>(null);
  // Refetch when the run moves (a gate or commit can add or answer questions).
  const questions = useQuestionMap([runState?.meta.status, runState?.running]);

  // Drop local edits once the run moves on (they were sent with Resume, or discarded by Regenerate).
  useEffect(() => {
    if (runState?.running) {
      setDrafts({});
      setLedger(null);
      setArcPlan(null);
      setSpec(null);
      setGuide(null);
      setSelection(null);
      setEntityDraft(null);
      setChars(null);
      setProposals(null);
      setReviewAt(null);
      setLedgerGroup(null);
    }
  }, [runState?.running]);

  // Keep the unsent edits in the browser as they are made; forget them once there are none or the run moves on.
  useEffect(() => {
    if (!runState) return;
    const unsent: Unsent = { drafts, ledger, arcPlan, spec, guide, selection, entityDraft, chars, proposals };
    const any = Object.values(unsent).some((x) => x !== null && (Array.isArray(x) || typeof x !== "object" || Object.keys(x).length > 0));
    saveUnsent(runState, any ? unsent : null);
  }, [runState, drafts, ledger, arcPlan, spec, guide, selection, entityDraft, chars, proposals]);

  useEffect(() => {
    if (editable) setTab(editable);
  }, [editable, gate]);

  const textValue = (f: TextField) => drafts[f] ?? (v[f] as string | undefined) ?? "";
  const ledgerValue = ledger ?? v.proposed_ledger ?? [];
  const charsValue = chars ?? (v.characters_present ?? []).join(", ");
  const proposalsValue = useMemo(() => (proposals ?? v.research_proposals ?? []).map(normalizeDecision), [proposals, v.research_proposals]);
  const undecided = proposalsValue.filter((p) => p.decision === "pending").length;
  const sources = v.research_sources ?? [];
  const structured = !!(v.research_background?.length || v.research_proposals?.length);
  const canDecide = gate === "human_gate_research";

  useEffect(() => {
    registerEdits(() => {
      const edits: Record<string, unknown> = {};
      for (const [k, val] of Object.entries(drafts)) {
        if (val !== undefined && val !== v[k]) edits[k] = val;
      }
      if (ledger) edits.proposed_ledger = ledger;
      if (arcPlan) edits.arc_plan = arcPlan;
      if (spec) edits.visual_spec = spec;
      if (guide) edits.style_guide = guide;
      // Only the image gate takes picks (the backend refuses them anywhere else, and uses the saved ones if none are sent).
      if (gate === "human_gate_image" && selection) edits.image_selection = selection;
      if (entityDraft) edits.entity_draft = entityDraft;
      if (proposals) edits.research_proposals = proposals;
      if (chars !== null) edits.characters_present = chars.split(",").map((s) => s.trim()).filter(Boolean);
      return edits;
    });
  }, [drafts, ledger, arcPlan, spec, guide, selection, gate, entityDraft, chars, proposals, v, registerEdits]);

  // A superscript was clicked: show the Sources tab and bring that source into view.
  useEffect(() => {
    if (flashSrc === null || tab !== "sources") return;
    document.getElementById(`src-${flashSrc}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    const t = setTimeout(() => setFlashSrc(null), 1600);
    return () => clearTimeout(t);
  }, [flashSrc, tab]);
  const showSource = (n: number) => { setTab("sources"); setFlashSrc(n); };

  const tabs = useMemo(() => {
    const t: TabId[] = [];
    const has = (f: string) => typeof v[f] === "string" && (v[f] as string).length > 0;
    // Always present at a gate: your notes on the research live on this tab and stay editable at every gate.
    if (has("research_notes") || editable === "research_notes" || gate) t.push("research_notes");
    if (v.research_sources?.length) t.push("sources");
    if (v.arc_plan || editable === "arc_plan") t.push("arc_plan");
    if ((v.visual_spec && Object.keys(v.visual_spec).length) || editable === "visual_spec") t.push("visual_spec");
    if ((v.style_guide && Object.keys(v.style_guide).length) || editable === "style_guide") t.push("style_guide");
    if (v.image_candidates?.length || editable === "images") t.push("images");
    if (has("lore_doc") || editable === "lore_doc") t.push("lore_doc");
    if (has("chapter_outline") || editable === "chapter_outline") t.push("chapter_outline");
    if (has("draft_prose") || editable === "draft_prose") t.push("draft_prose");
    if (has("critique_notes")) t.push("critique_notes");
    if (v.proposed_ledger?.length || editable === "ledger") t.push("ledger");
    (v.draft_history ?? []).forEach((_, i) => t.push(`history-${i}`));
    return t;
  }, [v, editable, gate]);

  const active: TabId | undefined = tab && tabs.includes(tab) ? tab : tabs[tabs.length - 1];

  if (!runState) {
    return (
      <>
        <div className="col-title">The Sandbox</div>
        <div className="col-body empty-state">
          <p>Select or create a run in the control deck.</p>
          <p className="muted">When a run pauses at a gate, its output appears here for you to edit before resuming.</p>
        </div>
      </>
    );
  }

  const openGroup = LEDGER_GROUPS.find((g) => g.id === ledgerGroup);

  return (
    <QuestionsContext.Provider value={questions}>
      <div className="col-title">
        The Sandbox
        {gate && <span className="badge gate">{GATE_LABELS[gate]} · editable</span>}
        {runState.running && <span className="badge running">working…</span>}
      </div>
      <nav className="tabs">
        {tabs.map((t) => (
          <button key={t} className={`${active === t ? "active" : ""}${t === editable ? " editable" : ""}`} onClick={() => setTab(t)}>
            {t.startsWith("history-") ? `Draft ${Number(t.split("-")[1]) + 1}` : TAB_LABELS[t]}
            {t === editable ? " ✎" : ""}
          </button>
        ))}
      </nav>
      <div className="col-body">
        {!active && (
          <div className="empty-state">
            {runState.started ? <p className="muted">Waiting for the first output…</p>
              : <p>Not started. Press <b>Start</b> in the control deck.</p>}
          </div>
        )}


        {active === "sources" && (
          <ol className="sources">
            {sources.map((s) => (
              <li key={s.n} id={`src-${s.n}`} value={s.n} className={flashSrc === s.n ? "flash" : ""}>
                {s.url && /^https?:/.test(s.url)
                  ? <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.url}</a>
                  : <span>{s.title}{s.url && s.url !== s.title ? ` (${s.url})` : ""}</span>}
                {" "}{s.researchers.map((r) => <span key={r} className="tag">{RESEARCHER_SHORT[r] ?? r}</span>)}
              </li>
            ))}
          </ol>
        )}

        {active === "arc_plan" && (
          <>
            <ArcPlanEditor plan={arcPlan ?? asPlan(v.arc_plan)} editable={editable === "arc_plan"} onChange={setArcPlan} />
            {arcPlan && editable === "arc_plan" && <div className="hint">Edited. Your version is sent when you press Resume.</div>}
          </>
        )}

        {active === "visual_spec" && v.entity_draft && (
          <>
            <SpecEditor spec={spec ?? asSpec(v.visual_spec)} entity={entityDraft ?? v.entity_draft} entities={entities}
                        editable={editable === "visual_spec"} onChange={setSpec} onEntityChange={setEntityDraft} />
            {(spec || entityDraft) && editable === "visual_spec" && (
              <div className="hint">Edited. Your version is sent when you press Resume.</div>
            )}
          </>
        )}

        {active === "style_guide" && v.entity_draft && (
          <>
            <StyleGuideEditor guide={guide ?? asStyle(v.style_guide)} entity={entityDraft ?? v.entity_draft}
                              editable={editable === "style_guide"} onChange={setGuide} onEntityChange={setEntityDraft} />
            {(guide || entityDraft) && editable === "style_guide" && (
              <div className="hint">Edited. Your version is sent when you press Resume.</div>
            )}
          </>
        )}

        {active === "images" && (
          <ImageReview runId={runState.meta.id} values={v} images={runState.images} editable={editable === "images"}
                       selection={selection ?? v.image_selection ?? []} onSelection={setSelection} act={act} />
        )}

        {active && !["ledger", "sources", "arc_plan", "visual_spec", "style_guide", "images"].includes(active)
          && !active.startsWith("history-") && (
          <>
            {active === "lore_doc" && canAdopt && (
              <AdoptLore runId={runState.meta.id} adoptedTo={runState.meta.adopted_to ?? null} act={act} />
            )}
            {active === "draft_prose" && v.critique_notes && (
              <details className="critique-peek" open={v.critique_verdict === "FAILED"}>
                <summary>Critic: {v.critique_verdict || "n/a"} after {(v.revision_count ?? 0) + 1} draft(s)</summary>
                <pre>{v.critique_notes}</pre>
              </details>
            )}
            {active === "research_notes" && structured ? (
              <ResearchReader background={v.research_background ?? []} proposals={proposalsValue} sources={sources}
                              cut={v.research_proposals_cut ?? []} editable={canDecide} onOpen={setReviewAt} onRef={showSource}
                              onChange={setProposals} />
            ) : (
              <textarea
                className={`editor prose${active === editable ? "" : " readonly"}${active === "research_notes" ? " research" : ""}`}
                readOnly={active !== editable}
                value={textValue(active as TextField)}
                placeholder={active === "research_notes" && !textValue("research_notes") ? "(no research for this run)" : undefined}
                onChange={(e) => setDrafts({ ...drafts, [active]: e.target.value })}
              />
            )}
            {active === editable && drafts[active as TextField] !== undefined && drafts[active as TextField] !== v[active] && (
              <div className="hint">Edited. Your version is sent when you press Resume.</div>
            )}
            {active === "lore_doc" && editable === "lore_doc" && (
              <div className="hint">
                Edit or delete bullets here if you like. After you press Resume, each bullet under Proposed open
                questions and Hooks becomes a ticked row on the Ledger tab, where you untick the ones you don't want.
              </div>
            )}
            {active === "research_notes" && canDecide && undecided > 0 && (
              <div className="hint warn-text">
                {undecided} proposal{undecided > 1 ? "s" : ""} still need{undecided > 1 ? "" : "s"} a decision before you can resume.
              </div>
            )}
            {active === "research_notes" && proposals && canDecide && !undecided && (
              <div className="hint">Proposal decisions edited. They are sent when you press Resume.</div>
            )}
            {active === "research_notes" && (
              <>
                <label className="field author-notes">
                  <span>Your notes on the research: answers, decisions, corrections. They steer every later step.</span>
                  <textarea
                    className={`editor notes${gate ? "" : " readonly"}`}
                    readOnly={!gate}
                    placeholder={gate ? "e.g. Tiye's lover is the Sherden captain, not the noble. Drop the Knossos idea: Jon trains at Tyre."
                      : "Editable while the run is paused at a gate."}
                    value={textValue("author_research_notes")}
                    onChange={(e) => setDrafts({ ...drafts, author_research_notes: e.target.value })}
                  />
                </label>
                <div className="hint">
                  {drafts.author_research_notes !== undefined && drafts.author_research_notes !== (v.author_research_notes ?? "")
                    ? "Edited. Sent when you press Resume, then placed above every later agent's task."
                    : "Editable at any gate. Sent on Resume and placed above every later agent's task."}
                </div>
              </>
            )}
          </>
        )}

        {reviewAt !== null && proposalsValue.length > 0 && (
          <ProposalReview proposals={proposalsValue} start={reviewAt} sources={sources} editable={canDecide}
                          onChange={setProposals} onClose={() => setReviewAt(null)} />
        )}

        {active?.startsWith("history-") && (
          <textarea className="editor prose readonly" readOnly value={(v.draft_history ?? [])[Number(active.split("-")[1])] ?? ""} />
        )}

        {active === "ledger" && (
          <div className="stack">
            <p className="hint">
              Proposed changes to the present lore, open questions, hooks and events. Everything starts kept: open a group,
              step through its cards and drop what you don't want. Click ✎ on a card to edit it.
              Changes to existing lore (facts revised or removed, prehistory passages rewritten) appear only when your
              brief or notes order them, each shown as was → becomes. Commit writes the kept rows, linked to this run.
            </p>
            <div className="field">
              <span>Brief (the run's initial input)</span>
              <div className="run-brief">{v.brief?.trim() || <span className="muted">(no brief)</span>}</div>
            </div>
            <label className="field">
              <span>Summary (feeds later chapters)</span>
              <textarea readOnly={editable !== "ledger"} value={drafts.summary ?? v.summary ?? ""}
                        onChange={(e) => setDrafts({ ...drafts, summary: e.target.value })} />
            </label>
            <label className="field">
              <span>Characters present (timeline)</span>
              <input readOnly={editable !== "ledger"} value={charsValue} onChange={(e) => setChars(e.target.value)} />
            </label>
            <div className="ledger-groups">
              {LEDGER_GROUPS.map((g) => {
                const rows = ledgerValue.filter((e) => g.kinds.includes(e.kind));
                // Lore, questions and hooks are always offered at the gate so you can add your own.
                const always = editable === "ledger" && ["lore", "questions", "hooks"].includes(g.id);
                if (!rows.length && !always) return null;
                const keptN = rows.filter((e) => e.accepted !== false).length;
                const answeredN = rows.filter((e) => e.accepted !== false && e.answer?.trim()).length;
                return (
                  <button key={g.id} className="ledger-group-btn" onClick={() => setLedgerGroup(g.id)}>
                    <span className="label">Review {g.label.toLowerCase()}</span>
                    <span className="count">{rows.length ? `${keptN} of ${rows.length} kept${answeredN ? `, ${answeredN} answered` : ""}` : "none yet"}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {openGroup && (
          <LedgerReview group={openGroup} entries={ledgerValue} editable={editable === "ledger"}
                        onChange={setLedger} onClose={() => setLedgerGroup(null)} />
        )}
      </div>
    </QuestionsContext.Provider>
  );
}

const NEW_FILE = "__new__";

/** Append the approved lore document to a prehistory file. The AI never does this on its own. */
function AdoptLore({ runId, adoptedTo, act }: { runId: string; adoptedTo: string | null; act: Props["act"] }) {
  const [files, setFiles] = useState<string[]>([]);
  const [choice, setChoice] = useState("");
  const [newName, setNewName] = useState("");
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.prehistory().then((f) => {
      const names = Object.keys(f);
      setFiles(names);
      setChoice((c) => c || adoptedTo || names[0] || NEW_FILE);
    }).catch((e) => setErr(errMsg(e)));
  }, [adoptedTo]);

  const target = choice === NEW_FILE ? newName.trim() : choice;
  const adopt = () => act(() => api.adoptLore(runId, target), () => setNewName(""));

  return (
    <div className="stack">
      <div className="row">
        <span className="hint">Adopt into prehistory:</span>
        <select value={choice} onChange={(e) => setChoice(e.target.value)}>
          {files.map((f) => <option key={f} value={f}>{f}.md</option>)}
          <option value={NEW_FILE}>new file…</option>
        </select>
        {choice === NEW_FILE && <input placeholder="file name" value={newName} onChange={(e) => setNewName(e.target.value)} />}
        <button className="primary" disabled={!target} onClick={adopt}>{adoptedTo ? "Adopt again" : "Adopt"}</button>
        {adoptedTo && <span className="badge">adopted to {adoptedTo}.md</span>}
      </div>
      <p className="hint">Appends the approved document (with your outline-gate edits) to the end of the file. Edit it there afterwards.</p>
      {err && <p className="hint">{err}</p>}
    </div>
  );
}
