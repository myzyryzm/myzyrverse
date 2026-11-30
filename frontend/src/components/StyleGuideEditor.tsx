import { assetUrl } from "../api";
import { DIRECTION_FIELDS, type EntityDraft, type StyleGuide } from "../types";
import { EntityFields, LinesInput } from "./SpecEditor";

/** Every field present, whatever the run's state held. */
export function asStyle(raw: unknown): StyleGuide {
  const s = (raw && typeof raw === "object" ? raw : {}) as Partial<StyleGuide>;
  const d = (s.direction ?? {}) as Partial<StyleGuide["direction"]>;
  return {
    summary: s.summary ?? "", treatment: s.treatment ?? "",
    direction: { lighting: d.lighting ?? "", composition: d.composition ?? "", palette: d.palette ?? "", mood: d.mood ?? "" },
    avoid: s.avoid ?? [],
  };
}

const DIRECTION_HINTS: Record<(typeof DIRECTION_FIELDS)[number], string> = {
  lighting: "Lighting: sources, contrast, how dark the darks go, colour temperature",
  composition: "Composition: framing, depth, where figures sit, how crowded or empty",
  palette: "Palette: the overall colour key and saturation (the colours of things come from their specs)",
  mood: "Mood: what a scene should feel like",
};

/** Read-only guide, compact: ledger cards and the canon browser. With `samples`, their thumbnails too. */
export function StyleView({ guide, samples = [] }: { guide: unknown; samples?: string[] }) {
  const g = asStyle(guide);
  const line = (label: string, text: string) => text && <div className="spec-line"><span>{label}</span>{text}</div>;
  return (
    <div className="spec-view">
      {g.summary && <p className="spec-summary">{g.summary}</p>}
      {line("Treatment", g.treatment)}
      {DIRECTION_FIELDS.map((k) => <div key={k}>{line(k, g.direction[k])}</div>)}
      {line("Avoid", g.avoid.join("; "))}
      {samples.length > 0 && (
        <div className="thumb-row">
          {samples.map((id) => (
            <a key={id} href={assetUrl(id, "full")} target="_blank" rel="noreferrer" title={id}>
              <img src={assetUrl(id)} alt={id} loading="lazy" />
            </a>
          ))}
        </div>
      )}
    </div>
  );
}

interface Props {
  guide: StyleGuide;
  entity: EntityDraft;
  editable: boolean;
  onChange: (guide: StyleGuide) => void;
  onEntityChange: (entity: EntityDraft) => void;
}

/** A style run's guide at the outline gate. Every image in the style is rendered by it; samples come next. */
export default function StyleGuideEditor({ guide, entity, editable, onChange, onEntityChange }: Props) {
  const ro = !editable;
  const setDir = (k: (typeof DIRECTION_FIELDS)[number], val: string) =>
    onChange({ ...guide, direction: { ...guide.direction, [k]: val } });
  return (
    <div className="stack spec-editor">
      <EntityFields entity={entity} entities={[]} editable={editable} onChange={onEntityChange} />
      <label className="field">
        <span>Summary: the style in two or three plain sentences</span>
        <textarea className={`editor notes${ro ? " readonly" : ""}`} readOnly={ro} value={guide.summary}
                  onChange={(e) => onChange({ ...guide, summary: e.target.value })} />
      </label>
      <label className="field">
        <span>Treatment: how surfaces and forms are rendered in every image (medium, realism, brushwork or line,
          edges, texture, how materials read). Turnarounds use only this, under flat light.</span>
        <textarea className={`editor style-treatment${ro ? " readonly" : ""}`} readOnly={ro} value={guide.treatment}
                  onChange={(e) => onChange({ ...guide, treatment: e.target.value })} />
      </label>
      <div className="field">
        <span>Direction: finished scenes only (samples and illustrations)</span>
        <div className="style-direction">
          {DIRECTION_FIELDS.map((k) => (
            <label key={k} className="field">
              <span>{DIRECTION_HINTS[k]}</span>
              <textarea readOnly={ro} value={guide.direction[k]} onChange={(e) => setDir(k, e.target.value)} />
            </label>
          ))}
        </div>
      </div>
      <label className="field">
        <span>Avoid: rendering traps to keep out of every image (one per line), e.g. painted frame, signature</span>
        <LinesInput value={guide.avoid} readOnly={ro} onChange={(avoid) => onChange({ ...guide, avoid })} />
      </label>
      {editable && (
        <p className="hint">
          A style says how things are rendered, never what is depicted. Describe qualities rather than artists.
          After you press Resume, the art director writes the sample prompt and the first samples are generated
          (a paid call unless images are faked).
        </p>
      )}
    </div>
  );
}
