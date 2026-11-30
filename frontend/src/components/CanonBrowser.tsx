import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, assetUrl } from "../api";
import type { Entity, Hook, LedgerEntry, OpenQuestion } from "../types";
import { errMsg } from "../util";
import { SpecView } from "./SpecEditor";
import { StyleView } from "./StyleGuideEditor";

export type BrowseKind = "facts" | "questions" | "hooks" | "visuals";

const LABELS: Record<BrowseKind, string> = { facts: "Facts", questions: "Open questions", hooks: "Hooks", visuals: "Visual canon" };

/** Visual canon sections, in the order a look is built up: shared kits and marks first, then what uses them. */
const ENTITY_SECTIONS: [Entity["type"], string][] = [
  ["kit", "Culture kits"], ["mark", "Marks"], ["archetype", "Archetypes"], ["character", "Characters"],
  ["creature", "Creatures"], ["item", "Items"], ["style", "Styles"],
];

interface Section {
  title: string;
  items: { id: string; node: ReactNode }[];
}

/**
 * Groups items by topic in first-appearance order. Topics differing only in case merge ("tiye" from a run
 * title and "Tiye" from the archivist); the label is the first variant that isn't all lowercase.
 */
function groupByTopic<T>(items: T[], topicOf: (t: T) => string, render: (t: T, i: number) => Section["items"][number]): Section[] {
  const groups = new Map<string, Section>();
  items.forEach((t, i) => {
    const title = topicOf(t).trim() || "General";
    const key = title.toLowerCase();
    const g = groups.get(key);
    if (!g) groups.set(key, { title, items: [render(t, i)] });
    else {
      if (g.title === g.title.toLowerCase() && title !== title.toLowerCase()) g.title = title;
      g.items.push(render(t, i));
    }
  });
  return [...groups.values()];
}

interface Props {
  initial: BrowseKind;
  onClose: () => void;
  notify: (m: string) => void;
}

export default function CanonBrowser({ initial, onClose, notify }: Props) {
  const [kind, setKind] = useState<BrowseKind>(initial);
  const [facts, setFacts] = useState<LedgerEntry[] | null>(null);
  const [questions, setQuestions] = useState<OpenQuestion[] | null>(null);
  const [hooks, setHooks] = useState<Hook[] | null>(null);
  const [visuals, setVisuals] = useState<Entity[] | null>(null);
  const [active, setActive] = useState(0);
  const pane = useRef<HTMLDivElement>(null);
  const sectionRefs = useRef<(HTMLElement | null)[]>([]);
  const navRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const clicked = useRef<number | null>(null);

  useEffect(() => {
    api.present().then((p) => setFacts(p.entries)).catch((e) => notify(errMsg(e)));
    api.questions().then((q) => setQuestions(q.filter((i) => i.status === "open"))).catch((e) => notify(errMsg(e)));
    api.hooks().then(setHooks).catch((e) => notify(errMsg(e)));
    api.entities().then(setVisuals).catch((e) => notify(errMsg(e)));
  }, [notify]);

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

  const sections = useMemo<Section[] | null>(() => {
    if (kind === "facts") {
      return facts && groupByTopic(facts, (e) => e.entity, (e, i) => ({
        id: e.id ?? `f${i}`,
        node: (
          <>
            <span className={`tag ${e.source ?? ""}`}>{e.run_id ?? "manual"}</span>
            {e.edited && <span className="tag user">edited</span>}
            {e.change && <b>{e.change}: </b>}{e.detail}
          </>
        ),
      }));
    }
    if (kind === "questions") {
      return questions && groupByTopic(questions, (q) => q.about, (q) => ({ id: q.id, node: q.question }));
    }
    if (kind === "visuals") {
      if (!visuals) return null;
      const names = new Map(visuals.map((e) => [e.id, e.name]));
      const order = (e: Entity) => ENTITY_SECTIONS.findIndex(([t]) => t === e.type);
      const title = (e: Entity) => ENTITY_SECTIONS.find(([t]) => t === e.type)?.[1] ?? e.type;
      return groupByTopic([...visuals].sort((a, b) => order(a) - order(b)), title, (e) => ({
        id: e.id,
        node: (
          <div className="browse-entity">
            <div className="row">
              <b>{e.name}</b>
              <code className="small-text muted">{e.id}</code>
              <span className={`tag ${e.created_by}`}>{e.source_run ?? "manual"}</span>
              {e.parents.map((p) => <span key={p} className="tag">of {names.get(p) ?? p}</span>)}
            </div>
            {e.aliases.length > 0 && <div className="small-text muted">also called {e.aliases.join(", ")}</div>}
            {/* What it looks like after inheritance: the parents' palette, materials and marks are folded in. */}
            {e.type === "style"
              ? e.style ? <StyleView guide={e.style} samples={e.style.samples} /> : <p className="muted small-text">No guide yet.</p>
              : e.spec ? <SpecView spec={{ ...e.resolved, summary: e.spec.summary }} /> : <p className="muted small-text">No spec yet.</p>}
            {/* Its pictures in canon: the current ones only; a stale one was made from a spec that has changed since. */}
            {(e.images ?? []).some((i) => !i.superseded) && (
              <div className="thumb-row">
                {e.images.filter((i) => !i.superseded).map((i) => (
                  <a key={i.asset_id} href={assetUrl(i.asset_id, "full")} target="_blank" rel="noreferrer"
                     title={`${i.role} ${i.asset_id}${i.stale ? " (stale: the spec changed after this was made)" : ""}`}>
                    <img src={assetUrl(i.asset_id)} alt={`${i.role} of ${e.name}`} loading="lazy" />
                    {i.stale && <span className="tag warn-text">stale</span>}
                  </a>
                ))}
              </div>
            )}
          </div>
        ),
      }));
    }
    return hooks && groupByTopic(hooks, (h) => h.about, (h) => ({ id: h.id, node: h.text }));
  }, [kind, facts, questions, hooks, visuals]);

  useEffect(() => {
    setActive(0);
    clicked.current = null;
    pane.current?.scrollTo({ top: 0 });
  }, [kind]);

  useEffect(() => {
    navRefs.current[active]?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const onScroll = () => {
    const el = pane.current;
    if (!el || !sections) return;
    const top = el.getBoundingClientRect().top + 12;
    let current = 0;
    sectionRefs.current.slice(0, sections.length).forEach((s, i) => {
      if (s && s.getBoundingClientRect().top <= top) current = i;
    });
    // At the bottom the last few topics can never reach the top, so keep the one that was clicked.
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 2;
    if (atBottom && clicked.current !== null) current = Math.max(current, clicked.current);
    setActive(current);
  };

  const jump = (i: number) => {
    clicked.current = i;
    setActive(i);
    sectionRefs.current[i]?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const counts: Record<BrowseKind, number | null> = {
    facts: facts?.length ?? null,
    questions: questions?.length ?? null,
    hooks: hooks?.length ?? null,
    visuals: visuals?.length ?? null,
  };

  return (
    <div className="modal-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal browse" role="dialog" aria-modal="true" aria-label="Browse canon">
        <div className="modal-head">
          <h2>Browse canon</h2>
          <div className="pills">
            {(Object.keys(LABELS) as BrowseKind[]).map((k) => (
              <button key={k} className={`pill${kind === k ? " active" : ""}`} onClick={() => setKind(k)}>
                {LABELS[k]}{counts[k] !== null && ` (${counts[k]})`}
              </button>
            ))}
          </div>
          <button className="ghost" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div className="command-body">
          <nav className="command-list" aria-label="Topics">
            {sections?.map((s, i) => (
              <button key={s.title} ref={(el) => { navRefs.current[i] = el; }}
                      className={`command-item browse-topic${i === active ? " on" : ""}`} onClick={() => jump(i)}>
                <span className="browse-topic-title">{s.title}</span>
                <span className="small-text muted">{s.items.length}</span>
              </button>
            ))}
          </nav>
          <div className="command-detail" ref={pane} onScroll={onScroll}>
            {!sections ? <p className="hint">Loading…</p>
              : !sections.length ? <p className="muted">Nothing here yet.</p>
              : sections.map((s, i) => (
                <section key={s.title} className="entity browse-section" ref={(el) => { sectionRefs.current[i] = el; }}>
                  <h3>{s.title}</h3>
                  <ul>
                    {s.items.map((it) => <li key={it.id}>{it.node}</li>)}
                  </ul>
                </section>
              ))}
          </div>
        </div>
      </div>
    </div>
  );
}
