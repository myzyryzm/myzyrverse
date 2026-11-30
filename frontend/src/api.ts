import type {
  AppConfig, AssetRecord, Command, Entity, EntityDraft, Hook, LedgerEntry, MetricsView, OpenQuestion, RunMeta, RunState,
  StoryEvent, TimelineItem, TimelinesView,
} from "./types";

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not json */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const enc = encodeURIComponent;

/** An image for <img src>: a cached thumbnail (384px), a preview (1568px) or the original file. */
export const assetUrl = (assetId: string, size: "thumb" | "preview" | "full" = "thumb") =>
  `/api/assets/${enc(assetId)}?size=${size}`;

export type ImageActionOp = "edit" | "mix" | "more" | "discard" | "restore";

export const api = {
  config: () => req<AppConfig>("GET", "/config"),

  runs: () => req<RunMeta[]>("GET", "/runs"),
  createRun: (body: {
    id: string; type: string; title: string; brief: string; pov: string;
    researchers: string[]; target_event_id: string; models: Record<string, string>;
    /** design runs: an existing entity's id, or a new entity */
    entity_id?: string; entity?: Partial<EntityDraft>;
    /** design runs: the image stages to run after the spec (sketch, concept); empty = text only */
    image_stages?: string[];
  }) => req<RunMeta>("POST", "/runs", body),
  deleteRun: (id: string) => req("DELETE", `/runs/${enc(id)}`),
  runState: (id: string) => req<RunState>("GET", `/runs/${enc(id)}/state`),
  start: (id: string, models: Record<string, string> = {}) => req("POST", `/runs/${enc(id)}/start`, { models }),
  resume: (id: string, edits: Record<string, unknown>, models: Record<string, string> = {}) =>
    req("POST", `/runs/${enc(id)}/resume`, { edits, models }),
  retry: (id: string) => req("POST", `/runs/${enc(id)}/retry`),
  cancel: (id: string) => req("POST", `/runs/${enc(id)}/cancel`),
  /** `back` (image gate only): return to the spec or style guide instead of writing a new prompt. */
  regenerate: (id: string, notes: string, back = false) => req("POST", `/runs/${enc(id)}/regenerate`, { notes, back }),
  revert: (id: string) => req<{ warnings: string[] }>("POST", `/runs/${enc(id)}/revert`),
  restore: (id: string) => req("POST", `/runs/${enc(id)}/restore`),
  adoptLore: (id: string, file: string) => req<RunMeta>("POST", `/runs/${enc(id)}/adopt`, { file }),
  /** At the image gate: edit, mix or more (paid calls; the run relaunches), or discard/restore. */
  imageAction: (id: string, body: {
    op: ImageActionOp; assets?: string[]; instruction?: string; n?: number; tier?: "mid" | "premium";
    selection?: string[];
  }) => req<{ ok: boolean; job_id?: string; estimate_usd?: number }>("POST", `/runs/${enc(id)}/image-action`, body),
  assetRecord: (assetId: string) => req<AssetRecord>("GET", `/assets/${enc(assetId)}/record`),

  prehistory: () => req<Record<string, string>>("GET", "/lore/prehistory"),
  savePrehistory: (name: string, text: string) => req("PUT", `/lore/prehistory/${enc(name)}`, { text }),
  deletePrehistory: (name: string) => req("DELETE", `/lore/prehistory/${enc(name)}`),

  present: () => req<{ entries: LedgerEntry[]; markdown: string }>("GET", "/lore/present"),
  addPresent: (body: { run_id: string | null; entity: string; change: string; detail: string }) =>
    req("POST", "/lore/present/entries", body),
  updatePresent: (id: string, patch: { entity?: string; change?: string; detail?: string }) =>
    req("PATCH", `/lore/present/entries/${enc(id)}`, patch),
  deletePresent: (id: string) => req("DELETE", `/lore/present/entries/${enc(id)}`),

  questions: () => req<OpenQuestion[]>("GET", "/lore/open-questions"),
  addQuestion: (question: string, about: string) => req("POST", "/lore/open-questions", { question, about }),
  updateQuestion: (id: string, patch: Partial<OpenQuestion>) => req("PATCH", `/lore/open-questions/${enc(id)}`, patch),
  deleteQuestion: (id: string) => req("DELETE", `/lore/open-questions/${enc(id)}`),

  entities: () => req<Entity[]>("GET", "/lore/entities"),
  styles: () => req<Entity[]>("GET", "/lore/styles"),

  hooks: () => req<Hook[]>("GET", "/lore/hooks"),
  addHook: (text: string, about: string) => req<Hook>("POST", "/lore/hooks", { text, about }),
  deleteHook: (id: string) => req("DELETE", `/lore/hooks/${enc(id)}`),

  events: () => req<StoryEvent[]>("GET", "/lore/events"),
  addEvent: (body: Partial<StoryEvent>) => req<StoryEvent>("POST", "/lore/events", body),
  updateEvent: (id: string, patch: Partial<StoryEvent>) => req("PATCH", `/lore/events/${enc(id)}`, patch),
  deleteEvent: (id: string) => req("DELETE", `/lore/events/${enc(id)}`),

  timelines: () => req<TimelinesView>("GET", "/lore/timelines"),
  setLane: (lane: string, ids: string[]) => req<TimelinesView>("PUT", `/lore/timelines/${enc(lane)}`, { ids }),

  timeline: () => req<TimelineItem[]>("GET", "/timeline"),
  manuscript: () => req<{ text: string }>("GET", "/manuscript"),
  metrics: () => req<MetricsView>("GET", "/metrics"),

  commands: () => req<{ running: string | null; commands: Command[] }>("GET", "/commands"),
  command: (id: string) => req<Command>("GET", `/commands/${enc(id)}`),
  runCommand: (text: string, model: string) => req<Command>("POST", "/commands", { text, model }),
  cancelCommand: (id: string) => req("POST", `/commands/${enc(id)}/cancel`),
  undoCommand: (id: string) => req<Command>("POST", `/commands/${enc(id)}/undo`),
};
