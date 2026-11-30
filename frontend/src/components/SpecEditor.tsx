import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import type { ComponentRow, Entity, EntityDraft, MaterialRow, PaletteRow, VisualSpec } from "../types";
import { ENTITY_TYPE_LABELS } from "../util";

const HEX = /^#[0-9a-fA-F]{6}$/;

/** Every field present, whatever the run's state held. */
export function asSpec(raw: unknown): VisualSpec {
  const s = (raw && typeof raw === "object" ? raw : {}) as Partial<VisualSpec>;
  return {
    summary: s.summary ?? "", silhouette: s.silhouette ?? "", height_cm: Number(s.height_cm) || 0, build: s.build ?? "",
    palette: s.palette ?? [], materials: s.materials ?? [], motifs: s.motifs ?? [], components: s.components ?? [],
    marks: s.marks ?? [], avoid: s.avoid ?? [],
  };
}

/** The visual canon, refetched whenever one of `deps` changes. */
export function useEntities(deps: unknown[] = []): Entity[] {
  const [list, setList] = useState<Entity[]>([]);
  useEffect(() => {
    api.entities().then(setList).catch(() => setList([]));
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  return list;
}

/** Types an entity may inherit from (kits, archetypes, creatures, characters). */
export const PARENT_TYPES = ["kit", "archetype", "creature", "character"];

/** Read-only spec, compact: for ledger cards, the canon browser and inherited specs. */
export function SpecView({ spec }: { spec: unknown }) {
  const s = asSpec(spec);
  const line = (label: string, text: string) => text && <div className="spec-line"><span>{label}</span>{text}</div>;
  return (
    <div className="spec-view">
      {s.summary && <p className="spec-summary">{s.summary}</p>}
      {line("Silhouette", s.silhouette)}
      {line("Build", s.build)}
      {s.height_cm > 0 && line("Height", `${s.height_cm} cm`)}
      {s.palette.length > 0 && (
        <div className="spec-line"><span>Palette</span>
          <span className="chips">{s.palette.map((p, i) => (
            <span key={i} className="tag swatch-tag" title={p.where}>
              {HEX.test(p.hex) && <i className="swatch" style={{ background: p.hex }} />}{p.name}{p.where && <em> · {p.where}</em>}
            </span>
          ))}</span>
        </div>
      )}
      {line("Materials", s.materials.map((m) => m.where ? `${m.name} (${m.where})` : m.name).join("; "))}
      {line("Motifs", s.motifs.join("; "))}
      {s.components.length > 0 && (
        <div className="spec-line"><span>Components</span>
          <ul>{s.components.map((c, i) => <li key={i}><b>{c.name}</b>{c.description && `: ${c.description}`}</li>)}</ul>
        </div>
      )}
      {line("Marks", s.marks.join("; "))}
      {line("Avoid", s.avoid.join("; "))}
    </div>
  );
}

interface Props {
  spec: VisualSpec;
  entity: EntityDraft;
  entities: Entity[];
  editable: boolean;
  onChange: (spec: VisualSpec) => void;
  onEntityChange: (entity: EntityDraft) => void;
}

/** The visual spec at a design run's outline gate, with the entity it describes. */
export default function SpecEditor({ spec, entity, entities, editable, onChange, onEntityChange }: Props) {
  const ro = !editable;
  const set = <K extends keyof VisualSpec>(k: K) => (v: VisualSpec[K]) => onChange({ ...spec, [k]: v });
  const known = new Map(entities.map((e) => [e.id, e]));
  // A kit or a mark is not a whole figure: hide the figure fields unless they already hold something.
  const figure = !["kit", "mark"].includes(entity.type);
  const show = (filled: boolean) => figure || filled;
  const inherited = [...entity.parents, ...entity.marks].filter((id) => known.has(id));

  return (
    <div className="stack spec-editor">
      <EntityFields entity={entity} entities={entities} editable={editable} onChange={onEntityChange} />

      {inherited.length > 0 && (
        <details className="spec-inherited">
          <summary>Inherited from {inherited.map((id) => known.get(id)!.name).join(", ")} (already canon; write only what differs)</summary>
          {inherited.map((id) => {
            const e = known.get(id)!;
            return (
              <div key={id} className="card">
                <div className="card-head"><b>{e.name}</b><span className="tag">{ENTITY_TYPE_LABELS[e.type]}</span></div>
                {e.spec ? <SpecView spec={e.resolved} /> : <span className="muted small-text">No spec yet.</span>}
              </div>
            );
          })}
        </details>
      )}

      <label className="field">
        <span>Summary: two or three sentences the Writer can reuse</span>
        <textarea className={`editor notes${ro ? " readonly" : ""}`} readOnly={ro} value={spec.summary}
                  onChange={(e) => set("summary")(e.target.value)} />
      </label>
      {show(!!spec.silhouette) && (
        <label className="field">
          <span>Silhouette: the outline at a distance</span>
          <textarea readOnly={ro} value={spec.silhouette} onChange={(e) => set("silhouette")(e.target.value)} />
        </label>
      )}
      {show(!!spec.build || spec.height_cm > 0) && (
        <div className="row">
          <label className="field grow">
            <span>Build and posture</span>
            <input readOnly={ro} value={spec.build} onChange={(e) => set("build")(e.target.value)} />
          </label>
          <label className="field spec-height">
            <span>{entity.type === "item" ? "Largest dimension (cm)" : "Height (cm)"}</span>
            <input type="number" min={0} readOnly={ro} value={spec.height_cm || ""}
                   onChange={(e) => set("height_cm")(Math.max(0, parseInt(e.target.value, 10) || 0))} />
          </label>
        </div>
      )}

      <Rows<PaletteRow> label="Palette: colours the period could make, and where each appears" rows={spec.palette}
                        empty={{ name: "", hex: "", where: "" }} editable={editable} add="+ Add colour" onChange={set("palette")}
                        render={(r, patch) => (
                          <>
                            {editable
                              ? <input type="color" className="swatch-input" value={HEX.test(r.hex) ? r.hex : "#000000"}
                                       title="Pick a colour" onChange={(e) => patch({ hex: e.target.value })} />
                              : <i className="swatch" style={{ background: HEX.test(r.hex) ? r.hex : "transparent" }} />}
                            <input readOnly={ro} placeholder="name, e.g. madder red" value={r.name} onChange={(e) => patch({ name: e.target.value })} />
                            <input readOnly={ro} className="spec-hex" placeholder="#9b2d20" value={r.hex} onChange={(e) => patch({ hex: e.target.value.trim() })} />
                            <input readOnly={ro} placeholder="where, e.g. kilt border" value={r.where} onChange={(e) => patch({ where: e.target.value })} />
                          </>
                        )} />
      <Rows<MaterialRow> label="Materials" rows={spec.materials} empty={{ name: "", where: "" }} editable={editable}
                         add="+ Add material" onChange={set("materials")}
                         render={(r, patch) => (
                           <>
                             <input readOnly={ro} placeholder="material, e.g. bronze" value={r.name} onChange={(e) => patch({ name: e.target.value })} />
                             <input readOnly={ro} placeholder="where, e.g. helmet and blade" value={r.where} onChange={(e) => patch({ where: e.target.value })} />
                           </>
                         )} />
      {show(spec.components.length > 0) && (
        <Rows<ComponentRow> label="Components: separable parts that can get their own design later" rows={spec.components}
                            empty={{ name: "", description: "", item_id: "" }} editable={editable} add="+ Add component"
                            onChange={set("components")} stacked
                            render={(r, patch) => (
                              <>
                                <div className="row">
                                  <input readOnly={ro} placeholder="name, e.g. horned helmet" value={r.name} onChange={(e) => patch({ name: e.target.value })} />
                                  <select disabled={ro} value={r.item_id} onChange={(e) => patch({ item_id: e.target.value })}
                                          title="The item entity this part is designed as, once it exists">
                                    <option value="">no item entity yet</option>
                                    {entities.filter((e) => e.type === "item").map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                                  </select>
                                </div>
                                <textarea readOnly={ro} placeholder="what it looks like" value={r.description}
                                          onChange={(e) => patch({ description: e.target.value })} />
                              </>
                            )} />
      )}
      <label className="field">
        <span>Motifs: recurring patterns or symbols (one per line)</span>
        <LinesInput value={spec.motifs} readOnly={ro} onChange={set("motifs")} />
      </label>
      <label className="field">
        <span>Marks: visible traits beyond the inherited ones (one per line)</span>
        <LinesInput value={spec.marks} readOnly={ro} onChange={set("marks")} />
      </label>
      <label className="field">
        <span>Avoid: anachronisms and look-alikes an artist is likely to slip in (one per line)</span>
        <LinesInput value={spec.avoid} readOnly={ro} onChange={set("avoid")} />
      </label>
      {editable && (
        <p className="hint">
          The spec describes the thing, never the picture: no art style, lighting or camera. After you press Resume,
          the entity and this spec become ticked rows on the Ledger tab; Commit makes them visual canon.
        </p>
      )}
    </div>
  );
}

/** Name, aliases, parents, marks and (items) owner. The id and type are fixed once the run exists. */
export function EntityFields({ entity, entities, editable, onChange, fixed = true }: {
  entity: EntityDraft; entities: Entity[]; editable: boolean; onChange: (e: EntityDraft) => void; fixed?: boolean;
}) {
  const ro = !editable;
  const toggle = (k: "parents" | "marks", id: string, on: boolean) =>
    onChange({ ...entity, [k]: on ? [...entity[k], id] : entity[k].filter((x) => x !== id) });
  const parents = entities.filter((e) => PARENT_TYPES.includes(e.type) && e.id !== entity.id);
  const marks = entities.filter((e) => e.type === "mark" && e.id !== entity.id);
  const owners = entities.filter((e) => ["archetype", "character", "creature"].includes(e.type));
  const pick = (k: "parents" | "marks", list: Entity[], none: string) => (
    <div className="chips">
      {list.length === 0 && <span className="muted small-text">{none}</span>}
      {list.map((e) => {
        const on = entity[k].includes(e.id);
        if (ro && !on) return null;
        return (
          <label key={e.id} className={`tag pick${on ? " on" : ""}`} title={e.id}>
            {!ro && <input type="checkbox" checked={on} onChange={(ev) => toggle(k, e.id, ev.target.checked)} />}
            {e.name}
          </label>
        );
      })}
      {ro && entity[k].length === 0 && <span className="muted small-text">none</span>}
    </div>
  );

  return (
    <div className="card entity-fields">
      {fixed && (
        <div className="card-head">
          <span className="tag">{ENTITY_TYPE_LABELS[entity.type] ?? entity.type}</span>
          <code className="small-text">{entity.id}</code>
        </div>
      )}
      <div className="row">
        <label className="field grow">
          <span>Name</span>
          <input readOnly={ro} value={entity.name} onChange={(e) => onChange({ ...entity, name: e.target.value })} />
        </label>
        <label className="field grow">
          <span>Also called (comma-separated)</span>
          <CommaInput value={entity.aliases} readOnly={ro} onChange={(aliases) => onChange({ ...entity, aliases })} />
        </label>
      </div>
      {!["mark", "style"].includes(entity.type) && (
        <div className="field">
          <span>Inherits from: palette, materials, motifs and marks fall through to this entity</span>
          {pick("parents", parents, "No kits or archetypes yet. Design a culture kit first to share its look.")}
        </div>
      )}
      {!["mark", "style"].includes(entity.type) && (
        <div className="field">
          <span>Marks: visible traits it carries, inherited by everything built on it</span>
          {pick("marks", marks, "No marks yet.")}
        </div>
      )}
      {entity.type === "item" && (
        <label className="field">
          <span>Belongs to (its look derives from that figure)</span>
          <select disabled={ro} value={entity.of} onChange={(e) => onChange({ ...entity, of: e.target.value })}>
            <option value="">nobody in particular</option>
            {owners.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </select>
        </label>
      )}
    </div>
  );
}

function Rows<T extends object>({ label, rows, empty, editable, add, onChange, render, stacked }: {
  label: string; rows: T[]; empty: T; editable: boolean; add: string; stacked?: boolean;
  onChange: (rows: T[]) => void; render: (row: T, patch: (p: Partial<T>) => void) => ReactNode;
}) {
  const patch = (i: number) => (p: Partial<T>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...p } : r)));
  return (
    <div className="field">
      <span>{label}</span>
      {rows.length === 0 && !editable && <span className="muted small-text">none</span>}
      {rows.map((r, i) => (
        <div key={i} className={stacked ? "card spec-row stacked" : "row spec-row"}>
          {render(r, patch(i))}
          {editable && (
            <button className="small ghost danger" title="Remove" onClick={() => onChange(rows.filter((_, j) => j !== i))}>✕</button>
          )}
        </div>
      ))}
      {editable && <button className="small spec-add" onClick={() => onChange([...rows, { ...empty }])}>{add}</button>}
    </div>
  );
}

const parseLines = (s: string) => s.split("\n").map((l) => l.trim()).filter(Boolean);
const parseComma = (s: string) => s.split(",").map((l) => l.trim()).filter(Boolean);

/** Keeps the typed text (blank lines, trailing commas) while reporting the parsed list. */
function useListText(value: string[], parse: (s: string) => string[], sep: string) {
  const [text, setText] = useState(value.join(sep));
  useEffect(() => {
    if (parse(text).join("\n") !== value.join("\n")) setText(value.join(sep));
  }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  return [text, setText] as const;
}

export function LinesInput({ value, readOnly, onChange }: { value: string[]; readOnly: boolean; onChange: (v: string[]) => void }) {
  const [text, setText] = useListText(value, parseLines, "\n");
  return <textarea readOnly={readOnly} value={text}
                   onChange={(e) => { setText(e.target.value); onChange(parseLines(e.target.value)); }} />;
}

export function CommaInput({ value, readOnly = false, onChange, placeholder }: {
  value: string[]; readOnly?: boolean; onChange: (v: string[]) => void; placeholder?: string;
}) {
  const [text, setText] = useListText(value, parseComma, ", ");
  return <input readOnly={readOnly} value={text} placeholder={placeholder}
                onChange={(e) => { setText(e.target.value); onChange(parseComma(e.target.value)); }} />;
}
