import { useEffect, useMemo, useState } from "react";
import { api, assetUrl, type ImageActionOp } from "../api";
import type { AssetRecord, ImageCandidate, RunImages, RunValues } from "../types";
import { errMsg, usd } from "../util";

type Act = (fn: () => Promise<unknown>, after?: (r: unknown) => void) => Promise<void>;

interface Props {
  runId: string;
  values: RunValues;
  images: RunImages | null;
  /** Paused at the image gate: picks and actions are live. */
  editable: boolean;
  selection: string[];
  /** null drops the local picks so the run's saved ones show again. */
  onSelection: (ids: string[] | null) => void;
  act: Act;
}

/** "style-baroque-i007" -> "i007" */
const shortId = (id: string) => id.replace(/^.*-(i\d+)$/, "$1");

function jobTitle(c: ImageCandidate): string {
  const from = c.parents.map(shortId).join(" + ");
  const said = c.instruction ? `: “${c.instruction}”` : "";
  if (c.op === "edit") return `Edit of ${from}${said}`;
  if (c.op === "mix") return `Mix of ${from}${said}`;
  if (c.op === "more") return from ? `Variations of ${from}${said}` : `More from the prompt${said}`;
  return c.by === "art_director" ? "From the art director's prompt" : "Generated";
}

/** The image gate: candidates grouped by job, newest first, with picks, a lightbox and the paid actions. */
export default function ImageReview({ runId, values, images, editable, selection, onSelection, act }: Props) {
  const stage = values.image_stage ?? "";
  const all = values.image_candidates ?? [];
  const fresh = new Set(values.image_fresh ?? []);
  const picksDone = values.image_picks ?? {};
  const [showDiscarded, setShowDiscarded] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [moreN, setMoreN] = useState(2);
  const [moreTier, setMoreTier] = useState<"mid" | "premium">("premium");
  const [nudge, setNudge] = useState("");
  const [mixText, setMixText] = useState("");

  // At the gate: this stage only. Afterwards: every stage, so the record of the run stays browsable.
  const shown = all.filter((c) => (!editable || c.stage === stage) && (showDiscarded || !c.discarded));
  const discardedN = all.filter((c) => (!editable || c.stage === stage) && c.discarded).length;
  const groups = useMemo(() => {
    const by = new Map<string, ImageCandidate[]>();
    for (const c of shown) {
      const k = `${c.stage}:${c.job_id}`;
      by.set(k, [...(by.get(k) ?? []), c]);
    }
    return [...by.values()].reverse();
  }, [shown]);
  const viewable = groups.flat().filter((c) => c.status === "ok");
  const picked = new Set(editable ? selection : Object.values(picksDone).flat());
  const togglePick = (id: string) =>
    onSelection(picked.has(id) ? selection.filter((x) => x !== id) : [...selection, id]);

  const stageInfo = images?.stages[stage];
  const estimate = (tier: string) => images?.estimate_usd[tier] ?? 0;
  const run = (op: ImageActionOp, body: { assets?: string[]; instruction?: string; n?: number; tier?: "mid" | "premium" }) =>
    act(() => api.imageAction(runId, { op, selection, ...body }), () => {
      if (op === "discard" || op === "restore") onSelection(null);
    });

  return (
    <div className="stack image-review">
      <div className="row spread">
        <b className="image-stage">{stageInfo?.label ?? stage}</b>
        {stageInfo && <span className="muted small-text">{stageInfo.size} · {stageInfo.aspect} · {stageInfo.tier} tier</span>}
      </div>
      {images && <SpendMeter values={values} images={images} />}
      {values.image_notice && <div className="warn-box">{values.image_notice}</div>}
      {values.image_prompt && (
        <details className="image-prompt">
          <summary>Prompt sent for this stage</summary>
          <pre>{values.image_prompt}</pre>
        </details>
      )}

      {editable && (
        <div className="card image-actions">
          <div className="row">
            <span className="small-text">More from the prompt:</span>
            <select value={moreN} onChange={(e) => setMoreN(Number(e.target.value))}>
              {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
            <select value={moreTier} onChange={(e) => setMoreTier(e.target.value as "mid" | "premium")}
                    title="mid: cheaper and quicker, good for exploring; premium: the final look">
              <option value="premium">premium</option>
              <option value="mid">mid</option>
            </select>
            <input className="grow" placeholder="optional nudge, e.g. 'closer on the faces'" value={nudge}
                   onChange={(e) => setNudge(e.target.value)} />
            <button onClick={() => run("more", { n: moreN, tier: moreTier, instruction: nudge }).then(() => setNudge(""))}>
              Generate · about {usd(moreN * estimate(moreTier))}
            </button>
          </div>
          {selection.length >= 2 && (
            <div className="row">
              <span className="small-text">Mix the {selection.length} picked:</span>
              <input className="grow" placeholder="how to combine them, e.g. 'the gate from the first, the light of the second'"
                     value={mixText} onChange={(e) => setMixText(e.target.value)} />
              <button disabled={!mixText.trim() || selection.length > 6}
                      onClick={() => run("mix", { assets: selection, instruction: mixText }).then(() => setMixText(""))}>
                Mix · about {usd(estimate("premium"))}
              </button>
            </div>
          )}
        </div>
      )}

      {groups.length === 0 && <p className="muted">No images yet.</p>}
      {groups.map((g) => (
        <section key={`${g[0].stage}:${g[0].job_id}`} className="image-group">
          <div className="image-group-head">
            <span>{jobTitle(g[0])}</span>
            {!editable && <span className="tag">{images?.stages[g[0].stage]?.label ?? g[0].stage}</span>}
            <span className="muted small-text">{g[0].job_id} · {usd(g.reduce((n, c) => n + c.cost_usd, 0))}</span>
          </div>
          <div className="image-grid">
            {g.map((c) => (
              <div key={c.id} className={`img-card${picked.has(c.id) ? " picked" : ""}${c.discarded ? " discarded" : ""}`}>
                {c.status === "ok" ? (
                  <button className="img-thumb" onClick={() => setOpen(c.id)} title="Open">
                    <img src={assetUrl(c.id)} alt={c.subject || c.id} loading="lazy" />
                  </button>
                ) : (
                  <div className="img-thumb failed">
                    <b>{c.status === "blocked" ? "Blocked" : "Failed"}</b>
                    <span>{c.reason || "no reason given"}</span>
                  </div>
                )}
                <div className="img-meta">
                  <code>{shortId(c.id)}</code>
                  <span className="tag">{c.tier}</span>
                  <span className="muted">{usd(c.cost_usd)}</span>
                  {fresh.has(c.id) && <span className="badge">new</span>}
                  {editable && c.status === "ok" && !c.discarded && (
                    <label className="img-pick">
                      <input type="checkbox" checked={picked.has(c.id)} onChange={() => togglePick(c.id)} /> Pick
                    </label>
                  )}
                  {!editable && picked.has(c.id) && <span className="badge ok">picked</span>}
                  {editable && (
                    <button className="small ghost" onClick={() => run(c.discarded ? "restore" : "discard", { assets: [c.id] })}>
                      {c.discarded ? "Restore" : "Discard"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      ))}
      {discardedN > 0 && (
        <button className="small ghost" onClick={() => setShowDiscarded(!showDiscarded)}>
          {showDiscarded ? "Hide" : "Show"} {discardedN} discarded
        </button>
      )}
      {editable && (
        <p className="hint">
          Pick the images to keep, then press <b>Approve picks</b>. Open an image to edit it or make variations.
          Each action is a paid call (about {usd(estimate("premium"))} premium, {usd(estimate("mid"))} mid) and
          comes back to this gate. Regenerate writes a new prompt; the images here stay.
        </p>
      )}

      {open && (
        <Lightbox id={open} list={viewable} editable={editable} picked={picked.has(open)} estimate={estimate}
                  onPick={() => togglePick(open)} onNav={setOpen} onClose={() => setOpen(null)}
                  onAction={(op, body) => { setOpen(null); return run(op, { assets: [open], ...body }); }} />
      )}
    </div>
  );
}

function SpendMeter({ values, images }: { values: RunValues; images: RunImages }) {
  const spent = values.image_spend_usd ?? 0;
  const pct = Math.min(100, (spent / Math.max(images.max_run_usd, 0.01)) * 100);
  return (
    <div className="spend-meter" title="Image calls are billed by Google; this is separate from Claude usage.">
      <div className="spend-bar"><i style={{ width: `${pct}%` }} className={pct > 80 ? "hot" : ""} /></div>
      <div className="small-text muted">
        {usd(spent)} of {usd(images.max_run_usd)} this run · {values.image_count ?? 0} of {images.max_images} images ·{" "}
        {usd(images.spent_today_usd)} of {usd(images.max_day_usd)} today
        {images.fake && <span className="badge warn">fake images: priced as real, nothing billed</span>}
      </div>
    </div>
  );
}

function Lightbox({ id, list, editable, picked, estimate, onPick, onNav, onClose, onAction }: {
  id: string; list: ImageCandidate[]; editable: boolean; picked: boolean; estimate: (tier: string) => number;
  onPick: () => void; onNav: (id: string) => void; onClose: () => void;
  onAction: (op: ImageActionOp, body: { instruction?: string; n?: number }) => Promise<void>;
}) {
  const [rec, setRec] = useState<AssetRecord | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [edit, setEdit] = useState("");
  const [n, setN] = useState(2);
  const i = list.findIndex((c) => c.id === id);
  const c = list[i];

  useEffect(() => {
    setRec(null);
    setErr(null);
    api.assetRecord(id).then(setRec).catch((e) => setErr(errMsg(e)));
  }, [id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.tagName === "SELECT") return;
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight" && i < list.length - 1) onNav(list[i + 1].id);
      else if (e.key === "ArrowLeft" && i > 0) onNav(list[i - 1].id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [i, list, onClose, onNav]);

  const tier = c?.tier ?? "premium";
  return (
    <div className="modal-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal lightbox" role="dialog" aria-modal="true" aria-label={`Image ${id}`}>
        <div className="modal-head">
          <h2>{shortId(id)}</h2>
          <span className="muted small-text">{i + 1} of {list.length} · ← → to move, Esc to close</span>
          <button className="ghost" onClick={onClose}>Close</button>
        </div>
        <div className="lightbox-body">
          <a className="lightbox-img" href={assetUrl(id, "full")} target="_blank" rel="noreferrer" title="Open the full-size file">
            <img src={assetUrl(id, "preview")} alt={c?.subject || id} />
          </a>
          <div className="lightbox-side stack">
            {editable && (
              <>
                <button className={picked ? "primary" : ""} onClick={onPick}>{picked ? "✓ Picked" : "Pick"}</button>
                <label className="field">
                  <span>Edit: change only this, keep everything else</span>
                  <textarea placeholder="e.g. 'make the shield round with a bronze boss'" value={edit}
                            onChange={(e) => setEdit(e.target.value)} />
                </label>
                <button disabled={!edit.trim()} onClick={() => onAction("edit", { instruction: edit })}>
                  Edit · about {usd(estimate(tier))}
                </button>
                <div className="row">
                  <select value={n} onChange={(e) => setN(Number(e.target.value))}>
                    {[1, 2, 3, 4].map((k) => <option key={k} value={k}>{k}</option>)}
                  </select>
                  <button className="grow" onClick={() => onAction("more", { n })}>
                    Variations · about {usd(n * estimate(tier))}
                  </button>
                </div>
                <button className="ghost danger" onClick={() => onAction("discard", {})}>Discard</button>
              </>
            )}
            {err && <div className="error-box">{err}</div>}
            {rec && (
              <div className="spec-view">
                {c?.subject && <p className="spec-summary">{c.subject}</p>}
                <div className="spec-line"><span>Made by</span>{rec.op}{rec.parents.length ? ` of ${rec.parents.map(shortId).join(" + ")}` : ""}</div>
                {rec.instruction && <div className="spec-line"><span>Instruction</span>{rec.instruction}</div>}
                <div className="spec-line"><span>Model</span>{rec.model} ({rec.tier})</div>
                <div className="spec-line"><span>Format</span>{rec.params.size} · {rec.params.aspect}
                  {rec.width ? ` · ${rec.width}×${rec.height}` : ""}</div>
                <div className="spec-line"><span>Cost</span>{usd(rec.cost_usd)} ({rec.cost_basis.replace("_", " ")})
                  · {Math.round(rec.duration_ms / 1000)}s</div>
                {rec.file_missing && <div className="warn-text small-text">The image file is missing on this machine.</div>}
                {rec.text && <div className="spec-line"><span>Model's note</span>{rec.text}</div>}
                <details>
                  <summary className="small-text">Prompt sent</summary>
                  <pre className="image-prompt-text">{rec.prompt}</pre>
                </details>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
