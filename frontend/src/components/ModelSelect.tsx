import type { AppConfig } from "../types";
import { NODE_LABELS, shortModel } from "../util";

/** Model picker for one agent. Always lists the current value, so a model set by a MODEL_<NODE>
 *  override (not in the list) still shows. */
export default function ModelSelect({ config, node, value, onChange, disabled }: {
  config: AppConfig; node: string; value: string; onChange: (m: string) => void; disabled?: boolean;
}) {
  const options = config.available_models;
  return (
    <select className="small" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}
            aria-label={`Model for ${NODE_LABELS[node] ?? node}`} title={`Model for ${NODE_LABELS[node] ?? node}`}>
      {value && !options.some((m) => m.id === value) && <option value={value}>{shortModel(value)}</option>}
      {options.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
    </select>
  );
}
