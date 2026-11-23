import { useEffect, useState } from "react";
import { api } from "../api";
import type { Command, CommandChange, CommandStatus, DiffHunk } from "../types";
import { errMsg, shortModel } from "../util";
import Rich from "./Rich";

export const COMMAND_STATUS: Record<CommandStatus, { text: string; cls: string }> = {
  running: { text: "Working…", cls: "running" },
  done: { text: "Done", cls: "committed" },
  error: { text: "Failed", cls: "error" },
  cancelled: { text: "Cancelled", cls: "idle" },
  undone: { text: "Undone", cls: "idle" },
};

/** "3 files and 2 run fields changed", for a command's one-line summary. */
export function changeSummary(c: Command): string {
  const files = c.changes.filter((x) => !x.in_progress).length;
  const fields = c.changes.length - files;
  if (!c.changes.length) return "No changes";
  const parts = [files && `${files} file${files === 1 ? "" : "s"}`, fields && `${fields} run field${fields === 1 ? "" : "s"}`];
  return `${parts.filter(Boolean).join(" and ")} changed`;
}

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }) : "");

function Diff({ hunks, truncated }: { hunks: DiffHunk[]; truncated: boolean }) {
  const cls = { " ": "", "-": " del", "+": " add" } as const;
  return (
    <div className="diff">
      {hunks.map((h, hi) => (
        <div key={hi} className="diff-hunk">
          <div className="diff-head">{h.header}</div>
          {h.lines.map((l, li) => (
            <div key={li} className={`diff-line${cls[l.op]}`}>
              <span className="diff-op" aria-hidden>{l.op}</span>
              <span className="diff-text">
                {l.segs.map(([t, hl], si) => (hl ? <mark key={si}>{t}</mark> : <span key={si}>{t}</span>))}
              </span>
            </div>
          ))}
        </div>
      ))}
      {truncated && <p className="hint">Diff cut short; the file has more changes.</p>}
    </div>
  );
}

/** "lore" for lore files, "runs/<id>" for a run's files and state, so a big rename reads run by run. */
function groupChanges(changes: CommandChange[]): [string, CommandChange[]][] {
  const groups = new Map<string, CommandChange[]>();
  for (const c of changes) {
    const parts = c.path.split("/");
    const key = parts[0] === "runs" ? parts.slice(0, 2).join("/") : parts[0];
    groups.set(key, [...(groups.get(key) ?? []), c]);
  }
  return [...groups.entries()];
}

function Change({ c, label, open }: { c: CommandChange; label: string; open: boolean }) {
  return (
    <details className="critique-peek change" open={open}>
      <summary>
        <span className="change-path" title={c.path}>{label}</span>
        {c.in_progress && <span className="tag" title="The run's working state, which the Sandbox shows">run state</span>}
        {c.kind !== "modified" && <span className="tag">{c.kind}</span>}
        <span className="diff-count add">+{c.added}</span>
        <span className="diff-count del">−{c.removed}</span>
      </summary>
      {c.hunks ? <Diff hunks={c.hunks} truncated={c.truncated} /> : <p className="hint">Loading…</p>}
    </details>
  );
}

interface Props {
  id: string;
  recent: Command[];
  /** Changes when the tracked command updates, so an open result refetches. */
  refreshKey: string;
  onSelect: (id: string) => void;
  onUndo: (id: string) => Promise<Command | undefined>;
  onClose: () => void;
  notify: (m: string) => void;
}

export default function CommandResult({ id, recent, refreshKey, onSelect, onUndo, onClose, notify }: Props) {
  const [cmd, setCmd] = useState<Command | null>(null);

  useEffect(() => {
    let live = true;
    api.command(id).then((c) => live && setCmd(c)).catch((e) => notify(errMsg(e)));
    return () => { live = false; };
  }, [id, refreshKey, notify]);

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", h);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", h);
      document.body.style.overflow = prev;
    };
  }, [onClose]);

  const shown = cmd?.id === id ? cmd : null;
  const status = shown ? COMMAND_STATUS[shown.status] : null;
  return (
    <div className="modal-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal command-modal" role="dialog" aria-modal="true" aria-label="Commands">
        <div className="modal-head">
          <h2>Commands</h2>
          <span className="hint">Edits the command bar made to lore and runs. Undo restores what a command changed.</span>
          <button className="ghost" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div className="command-body">
          <nav className="command-list" aria-label="Recent commands">
            {recent.map((c) => (
              <button key={c.id} className={`command-item${c.id === id ? " on" : ""}`} onClick={() => onSelect(c.id)}>
                <span className="command-item-text">{c.text}</span>
                <span className="small-text muted">
                  <span className={`dot-status ${COMMAND_STATUS[c.status].cls}`} /> {COMMAND_STATUS[c.status].text} · {when(c.started_at)}
                </span>
              </button>
            ))}
          </nav>
          {!shown || !status ? <p className="hint command-detail">Loading…</p> : (
            <div className="command-detail">
              <div className="row">
                <span className={`status-badge ${status.cls}`}>{status.text}</span>
                <span className="small-text muted grow">
                  {shortModel(shown.model)} · {when(shown.started_at)}
                  {shown.cost_usd != null && ` · $${shown.cost_usd.toFixed(2)}`}
                  {shown.num_turns != null && ` · ${shown.num_turns} turns`}
                </span>
                {shown.can_undo && (
                  <button className="ghost danger small" onClick={() => onUndo(shown.id).then((c) => c && setCmd(c))}>Undo</button>
                )}
              </div>
              <blockquote className="command-prompt">{shown.text}</blockquote>
              {shown.error && <div className="error-box">{shown.error}</div>}
              {shown.warnings.map((w, i) => <div key={i} className="warn-box">{w}</div>)}
              {shown.summary && <Rich text={shown.summary} />}
              {shown.denied.length > 0 && (
                <details className="critique-peek">
                  <summary>{shown.denied.length} write{shown.denied.length === 1 ? "" : "s"} refused</summary>
                  <ul className="small-text">
                    {shown.denied.map((d, i) => <li key={i}><code>{d.path}</code>: {d.reason}</li>)}
                  </ul>
                </details>
              )}
              {shown.status === "running" ? (
                <div className="log">
                  {(shown.log ?? []).map((l, i) => <div key={i} className={`log-line ${l.kind}`}>{l.msg}</div>)}
                </div>
              ) : (
                <>
                  <h3 className="command-h3">
                    {changeSummary(shown)}
                    {shown.status === "undone" && <span className="hint"> (since undone)</span>}
                  </h3>
                  {groupChanges(shown.changes).map(([group, cs], gi) => (
                    <section key={group} className="change-group">
                      <h4>{group}/ <span className="small-text muted">{cs.length} change{cs.length === 1 ? "" : "s"}</span></h4>
                      {cs.map((c, i) => (
                        <Change key={c.path} c={c} label={c.path.slice(group.length + 1)}
                                open={shown.changes.length <= 3 || (gi === 0 && i === 0)} />
                      ))}
                    </section>
                  ))}
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
