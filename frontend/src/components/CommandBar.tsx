import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { AppConfig, Command } from "../types";
import { errMsg } from "../util";
import CommandResult, { COMMAND_STATUS, changeSummary } from "./CommandResult";
import ModelSelect from "./ModelSelect";

interface Props {
  config: AppConfig | null;
  bump: () => void;
  notify: (m: string) => void;
  /** True when the open run has unsaved edits at its review step, which a command would discard. */
  hasUnsavedEdits: () => boolean;
  /** Lore and run state changed underneath the panels (a command finished or was undone). */
  onChanged: () => void;
}

const DISCARD_WARNING =
  "The open run has unsaved edits at its review step. When the command finishes the run is reloaded, so those edits would be lost. Continue?";

/** One line, always visible: type an instruction and the commander edits lore and runs in the background. */
export default function CommandBar({ config, bump, notify, hasUnsavedEdits, onChanged }: Props) {
  const [text, setText] = useState("");
  const [model, setModel] = useState("");
  const [current, setCurrent] = useState<Command | null>(null);
  const [recent, setRecent] = useState<Command[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const running = current?.status === "running";

  useEffect(() => {
    if (config && !model) setModel(config.models.commander ?? config.available_models[0]?.id ?? "");
  }, [config, model]);

  const loadRecent = useCallback(async () => {
    try {
      const r = await api.commands();
      setRecent(r.commands);
      return r;
    } catch (e) {
      notify(errMsg(e));
      return null;
    }
  }, [notify]);

  // On load, pick up a command that is still running (say, after a page reload).
  useEffect(() => {
    loadRecent().then((r) => {
      const live = r?.commands.find((c) => c.id === r.running);
      if (live) setCurrent(live);
    });
  }, [loadRecent]);

  const finished = useCallback((c: Command) => {
    bump();
    if (c.status === "done") onChanged();
    loadRecent();
    if (c.status === "done") notify(`Command done: ${changeSummary(c).toLowerCase()}.`);
    else if (c.status === "error") notify("Command failed; nothing was changed. See its details.");
  }, [bump, onChanged, loadRecent, notify]);

  // Poll the running command. Keyed on its id, not the object, so each poll's result doesn't restart the timer.
  const runningId = running ? current?.id : undefined;
  useEffect(() => {
    if (!runningId) return;
    const id = runningId;
    const t = window.setInterval(async () => {
      try {
        const c = await api.command(id);
        setCurrent(c);
        if (c.status !== "running") finished(c);
      } catch (e) {
        notify(errMsg(e));
      }
    }, 1500);
    return () => window.clearInterval(t);
  }, [runningId, finished, notify]);

  const submit = async () => {
    const t = text.trim();
    if (!t || running || submitting) return;
    if (hasUnsavedEdits() && !window.confirm(DISCARD_WARNING)) return;
    setSubmitting(true);
    try {
      const c = await api.runCommand(t, model);
      setCurrent(c);
      setText("");
      loadRecent();
    } catch (e) {
      notify(errMsg(e));
    } finally {
      setSubmitting(false);
    }
  };

  const cancel = async () => {
    if (!current) return;
    try {
      await api.cancelCommand(current.id);
      setCurrent(await api.command(current.id));
    } catch (e) {
      notify(errMsg(e));
    }
  };

  const undo = useCallback(async (id: string) => {
    if (hasUnsavedEdits() && !window.confirm(DISCARD_WARNING)) return undefined;
    try {
      const c = await api.undoCommand(id);
      setCurrent((cur) => (cur?.id === id ? c : cur));
      bump();
      onChanged();
      loadRecent();
      notify("Command undone.");
      return c;
    } catch (e) {
      notify(errMsg(e));
      return undefined;
    }
  }, [hasUnsavedEdits, bump, onChanged, loadRecent, notify]);

  const closeResult = useCallback(() => setOpen(null), []);
  const lastLog = current?.log?.length ? current.log[current.log.length - 1].msg : "Starting…";
  const status = current ? COMMAND_STATUS[current.status] : null;
  const rows = Math.min(6, text.split("\n").length);

  return (
    <div className="command-bar">
      <div className="command-input row">
        <span className="command-label" aria-hidden>⌘</span>
        <textarea
          className="grow" rows={rows} value={text} disabled={running}
          placeholder={running ? "Wait for the command to finish…" : "Tell the archive what to change, e.g. “rename Pentawer to Pentaweret everywhere”"}
          aria-label="Command"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
        />
        {config && <ModelSelect config={config} node="commander" value={model} onChange={setModel} disabled={running} />}
        <button className="primary" onClick={submit} disabled={!text.trim() || running || submitting}>Run</button>
        {recent.length > 0 && (
          <button className="ghost small" onClick={() => setOpen(current?.id ?? recent[0].id)}>History</button>
        )}
      </div>

      {current && status && (
        <div className="command-status row">
          <span className={`status-badge ${status.cls}`}>{current.cancelling ? "Cancelling…" : status.text}</span>
          <span className="command-status-text" title={current.text}>{current.text}</span>
          <span className="small-text muted command-status-detail">
            {running ? lastLog : current.status === "error" ? current.error : current.status === "done" ? changeSummary(current) : status.text}
          </span>
          {running ? (
            <button className="ghost small" onClick={cancel} disabled={current.cancelling}>Cancel</button>
          ) : (
            <>
              <button className="small" onClick={() => setOpen(current.id)}>
                {current.status === "done" && current.changes.length ? "View changes" : "Details"}
              </button>
              {current.can_undo && <button className="ghost danger small" onClick={() => undo(current.id)}>Undo</button>}
              <button className="ghost small" aria-label="Dismiss" onClick={() => setCurrent(null)}>✕</button>
            </>
          )}
        </div>
      )}

      {open && (
        <CommandResult id={open} recent={recent} refreshKey={`${current?.id}:${current?.status}`}
                       onSelect={setOpen} onUndo={undo} onClose={closeResult} notify={notify} />
      )}
    </div>
  );
}
