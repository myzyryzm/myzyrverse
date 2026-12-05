export type RunType = "chapter" | "research" | "plan_arc" | "lore" | "design" | "style";
export type RunStatus = "draft" | "committed" | "reverted";

export type EntityType = "kit" | "archetype" | "item" | "creature" | "mark" | "character" | "style";

/** Who an entity is. The id is an immutable typed slug (arch-sherden-mercenary) that images and later runs point at. */
export interface EntityDraft {
  id: string;
  type: EntityType;
  name: string;
  aliases: string[];
  /** Fall-through chain: kit -> archetype -> character. */
  parents: string[];
  /** Mark entities (visible traits) every descendant inherits. */
  marks: string[];
  /** Items only: the archetype or character it belongs to. */
  of: string;
}

export interface PaletteRow { name: string; hex: string; where: string }
export interface MaterialRow { name: string; where: string }
export interface ComponentRow { name: string; description: string; item_id: string }

/** What an entity looks like, independent of any rendering style. */
export interface VisualSpec {
  summary: string;
  silhouette: string;
  height_cm: number;
  build: string;
  palette: PaletteRow[];
  materials: MaterialRow[];
  motifs: string[];
  components: ComponentRow[];
  marks: string[];
  avoid: string[];
}

export const DIRECTION_FIELDS = ["lighting", "composition", "palette", "mood"] as const;

/** How every image in a style is rendered. The treatment applies everywhere (turnarounds use only it);
 *  the direction is for finished scenes (samples, illustrations). A style says nothing about content. */
export interface StyleGuide {
  summary: string;
  treatment: string;
  direction: Record<(typeof DIRECTION_FIELDS)[number], string>;
  avoid: string[];
}

/** A committed style guide: the guide plus the sample images still in canon. */
export interface CommittedStyle extends StyleGuide {
  style_id: string;
  samples: string[];
  style_hash: string;
  treatment_hash: string;
  source_run: string;
}

/** An entity in the visual canon, with its own spec and the spec it resolves to through its parents and marks. */
export interface Entity extends EntityDraft {
  created_by: "ai" | "user";
  source_run: string | null;
  updated_by_run: string | null;
  spec: VisualSpec | null;
  spec_run: string | null;
  resolved: VisualSpec;
  spec_hash: string;
  /** Its committed pictures (the locked concept), newest run first. Stale: made from a spec that has since changed. */
  images: { asset_id: string; role: string; run_id: string; superseded: boolean; stale: boolean }[];
  /** Style entities only, once a guide is committed. */
  style: CommittedStyle | null;
}

export type ImageOp = "generate" | "more" | "edit" | "mix";

/** One generated image as the run state lists it; the full record (prompt, usage) is at /api/assets/{id}/record. */
export interface ImageCandidate {
  id: string;
  job_id: string;
  index: number;
  stage: string;
  role: string;
  op: ImageOp;
  parents: string[];
  instruction: string;
  by: string;
  subject: string;
  status: "ok" | "blocked" | "error";
  reason: string;
  cost_usd: number;
  tier: "mid" | "premium";
  model: string;
  width: number | null;
  height: number | null;
  discarded: boolean;
}

/** An image's sidecar: how it was made. */
export interface AssetRecord {
  id: string;
  run_id: string;
  created_at: string;
  stage: string;
  role: string;
  op: ImageOp;
  job_id: string;
  model: string;
  tier: string;
  params: { size: string; aspect: string };
  prompt: string;
  instruction: string;
  references: { asset_id: string; sha256: string; as: string }[];
  parents: string[];
  cost_usd: number;
  cost_basis: string;
  duration_ms: number;
  width: number | null;
  height: number | null;
  blocked_reason: string | null;
  error: string | null;
  text: string;
  file: string | null;
  file_missing: boolean;
}

/** Image settings in a design or style run's state: caps, today's spend, stage formats, estimates. */
export interface RunImages {
  max_images: number;
  max_run_usd: number;
  max_day_usd: number;
  spent_today_usd: number;
  fake: boolean;
  stages: Record<string, { label: string; tier: string; n: number; size: string; aspect: string }>;
  estimate_usd: Record<string, number>;
}

export interface RunMeta {
  id: string;
  type: RunType;
  title: string;
  pov: string;
  researchers: string[];
  target_event_id: string;
  /** Design and style runs only. */
  entity_id?: string;
  entity_draft?: EntityDraft;
  /** node -> the versioned prompts (backend/prompts/versions.json) its latest call used */
  prompt_versions?: Record<string, Record<string, string>>;
  image_stages?: string[];
  style_id?: string;
  models?: Record<string, string>;
  characters_present: string[];
  order: number | null;
  status: RunStatus;
  created_at: string;
  committed_at: string | null;
  adopted_to?: string | null;
  adopted_at?: string | null;
  running?: boolean;
}

export interface LedgerEntry {
  id?: string;
  kind: "lore" | "answer" | "new_question" | "event_update" | "sub_event" | "hook" | "entity" | "visual_spec"
    | "style_guide" | "asset" | "revise" | "retire" | "prehistory_edit";
  entity: string;
  change: string;
  detail: string;
  ref_id: string;
  /** entity, visual_spec, style_guide and asset rows: the structured record they commit, built in code. */
  data?: Record<string, unknown>;
  /** new_question only: the author's answer, given at the ledger gate. The question is then committed as answered. */
  answer?: string;
  characters?: string[];
  confidence?: "low" | "medium" | "high";
  source?: "ai" | "user";
  accepted?: boolean;
  run_id?: string | null;
  run_title?: string;
  /** Present tab only: the author edited this fact after it was committed. */
  edited?: boolean;
  /** Present tab only: the id of the fact this revised version took the place of. */
  replaces?: string;
}

/** A story idea to think about later. Not canon: agents never see hooks. */
export interface Hook {
  id: string;
  text: string;
  about: string;
  created_by: "ai" | "user";
  source_run: string | null;
}

export interface UsageRecord {
  node: string;
  model: string;
  cost_usd: number | null;
  duration_ms: number | null;
  num_turns: number | null;
}

/** One step toward an arc's target event. Becomes a sub-event under it at the ledger gate. */
export interface ArcMilestone {
  title: string;
  description: string;
  /** Named characters who take part; the milestone lands on their timelines. */
  characters: string[];
  follows_from: string;
}

/** The Arcmaster's plan; milestones are in story order. */
export interface ArcPlan {
  overview: string;
  milestones: ArcMilestone[];
  risks: string[];
}

export interface RunValues {
  run_type?: RunType;
  /** The author's brief the run was started with. */
  brief?: string;
  models?: Record<string, string>;
  review_status?: string;
  research_notes?: string;
  chapter_outline?: string;
  arc_plan?: ArcPlan;
  lore_doc?: string;
  entity_draft?: EntityDraft;
  visual_spec?: VisualSpec;
  style_guide?: StyleGuide;
  image_stages?: string[];
  image_stage?: string;
  image_prompt?: string;
  image_candidates?: ImageCandidate[];
  /** Made by the last image_gen pass. */
  image_fresh?: string[];
  image_selection?: string[];
  /** stage -> approved asset ids */
  image_picks?: Record<string, string[]>;
  image_count?: number;
  image_spend_usd?: number;
  /** Why image_gen stopped early (a cap), if it did. */
  image_notice?: string;
  draft_prose?: string;
  draft_history?: string[];
  critique_notes?: string;
  critique_verdict?: string;
  revision_count?: number;
  proposed_ledger?: LedgerEntry[];
  summary?: string;
  characters_present?: string[];
  author_research_notes?: string;
  research_background?: BackgroundSection[];
  research_proposals?: Proposal[];
  research_proposals_cut?: Proposal[];
  research_sources?: ResearchSource[];
  [key: string]: unknown;
}

export interface BackgroundSection {
  researcher: string;
  heading: string;
  body: string;
  refs: number[];
}

/** Accepted with a note is "accepted with changes". Old runs may still hold "modified"; normalizeDecision reads it as accepted. */
export type Decision = "pending" | "accepted" | "maybe" | "rejected";

export interface ProposalPart {
  label: "characterization" | "plot" | "world" | "integration" | string;
  text: string;
  refs: number[];
  note: string;
}

/** An existing canon entry a proposal would change. `was` is what it says now ("" for prehistory or an unknown id). */
export interface CanonChange {
  ref: string;
  was: string;
  /** "" means removed. */
  becomes: string;
}

/** What a revise, retire or prehistory_edit ledger row carries in `data`. */
export interface ChangeData {
  /** revise / retire: the fact or open question as it stood when the archivist proposed the change. */
  was?: { id?: string; entity?: string; change?: string; detail?: string; run_id?: string | null;
          question?: string; answer?: string };
  /** prehistory_edit: the passage as it stands in the file, and what replaces it ("" removes it). */
  old?: string;
  new?: string;
  /** prehistory_edit: why the passage can't be applied as it stands. */
  problem?: string;
}

/** One story or lore proposal from a researcher, reviewed in the proposal popup at the research gate. */
export interface Proposal {
  id: string;
  researcher: string;
  /** New proposals are one idea of one kind; older ones have no kind and several parts. */
  kind?: "characterization" | "plot" | "world";
  title: string;
  pitch: string;
  affects: string[];
  parts: ProposalPart[];
  /** Rival ways the idea would play out; the author picks at most one. Absent on older runs. */
  options?: string[];
  /** Index into `options` of the one the author picked, or null for none. */
  chosen?: number | null;
  /** What the idea draws on (analogue, source story, finding), with [n] markers. Shown to the author only. */
  basis?: string;
  /** Empty for new proposals; older runs carry up to two. */
  questions: { q: string; answer: string }[];
  decision: Decision;
  note: string;
  /** Other researchers whose near-identical proposal the research editor folded into this one. */
  also_from?: string[];
  /** Existing canon this idea would change: only when the brief or the author's notes order a change. */
  changes?: CanonChange[];
}

export interface ResearchSource {
  n: number;
  title: string;
  url: string;
  researchers: string[];
}

export interface LogLine {
  t: number;
  kind: string;
  msg: string;
}

export interface RunState {
  meta: RunMeta;
  started: boolean;
  values: RunValues;
  next: string[];
  /** Identifies the run's current state; it changes whenever the state does. Null before the run starts. */
  checkpoint: string | null;
  /** LLM nodes that run after Start/Resume, until the next pause; empty while running. */
  next_nodes: string[];
  running: boolean;
  error: string | null;
  log: LogLine[];
  usage: UsageRecord[];
  cost_usd: number;
  /** Design and style runs only. */
  images: RunImages | null;
}

export interface OpenQuestion {
  id: string;
  question: string;
  about: string;
  status: "open" | "answered";
  answer: string;
  answered_by_run: string | null;
  created_by: "user" | "ai";
  source_run: string | null;
}

export type EventCategory = "world" | "personal";

export interface StoryEvent {
  id: string;
  title: string;
  description: string;
  scope: "arc" | "chapter";
  category: EventCategory;
  parent_id: string | null;
  characters: string[];
  target_run: string;
  order: number;
  status: "planned" | "in_progress" | "resolved";
  created_by: "user" | "ai";
  source_run: string | null;
  progress?: { run_id: string; detail: string }[];
}

export interface TimelineItem {
  run_id: string;
  order: number;
  title: string;
  pov: string;
  characters_present: string[];
  status: RunStatus;
}

export interface AppConfig {
  fake_llm: boolean;
  researchers: string[];
  models: Record<string, string>;
  available_models: ModelOption[];
  max_revisions: number;
  images: { fake: boolean; tiers: Record<string, string>; max_images: number; max_run_usd: number; max_day_usd: number };
}

export interface ModelOption {
  id: string;
  label: string;
}

// ---------------- command bar ----------------

export type CommandStatus = "running" | "done" | "error" | "cancelled" | "undone";

/** One diff line; segs are [text, highlighted] pieces, highlighted = the words that changed. */
export interface DiffLine {
  op: " " | "-" | "+";
  segs: [string, 0 | 1][];
}

export interface DiffHunk {
  header: string;
  lines: DiffLine[];
}

export interface CommandChange {
  path: string;
  kind: "modified" | "added" | "deleted";
  /** A field of a run's working state (what the Sandbox shows), not a file. */
  in_progress: boolean;
  added: number;
  removed: number;
  truncated: boolean;
  /** Left out in the command list; present on a single command. */
  hunks?: DiffHunk[];
}

export interface Command {
  id: string;
  text: string;
  model: string;
  status: CommandStatus;
  started_at: string;
  ended_at: string | null;
  undone_at?: string;
  summary: string;
  error: string | null;
  cost_usd: number | null;
  num_turns: number | null;
  warnings: string[];
  denied: { path: string; reason: string }[];
  changes: CommandChange[];
  can_undo: boolean;
  cancelling: boolean;
  log?: LogLine[];
}

export interface NewRunPrefill {
  type: RunType;
  target_event_id?: string;
  title?: string;
  brief?: string;
}

export interface StoryOrder {
  levels: string[][];
  cycle: string[] | null;
}

export interface TimelinesView {
  characters: string[];
  /** The order the author placed events in, per lane. Only these create story order. */
  lanes: Record<string, string[]>;
  /** Events that belong on the lane (the character takes part, or a world event) but are not placed yet. */
  unplaced: Record<string, string[]>;
  story_order: StoryOrder;
}

// ---------------- metrics ----------------

export interface CallRollup {
  calls: number;
  cost_usd: number | null;
  duration_ms: number | null;
  num_turns: number | null;
  web_searches: number | null;
  input: number | null;
  output: number | null;
  cache_read: number | null;
  cache_write: number | null;
}

export type DecisionCounts = { accepted?: number; maybe?: number; rejected?: number };
export type KeepCounts = { kept: number; dropped: number };

export interface ResearchReview extends Required<DecisionCounts> {
  accepted_with_notes: number;
  total: number;
  cut_by_editor: number | null;
  by_researcher: Record<string, DecisionCounts>;
  by_kind: Record<string, DecisionCounts>;
}

export interface LedgerReview extends KeepCounts {
  added_by_user: number;
  answered: number;
  by_kind: Record<string, KeepCounts>;
}

export interface EditStats {
  edited: boolean | null;
  similarity: number | null;
  chars_before: number | null;
  chars_after: number | null;
}

export interface CriticRound { verdict: "PASSED" | "FAILED"; score: number | null; tone_drift: string | null; draft: number | null }

export interface RunMetrics {
  id: string;
  title: string;
  type: RunType;
  status: string;
  created_at: string | null;
  committed_at: string | null;
  backfilled: boolean;
  running: boolean;
  usage: CallRollup;
  nodes: (CallRollup & { node: string; model: string })[];
  time: { active_ms: number | null; waiting_ms: number | null; elapsed_ms: number | null };
  research: ResearchReview | null;
  research_regenerations: number;
  doc: (EditStats & { doc: string; regenerations: number; approved: boolean }) | null;
  prose: (EditStats & { critic: CriticRound[]; passed: number; failed: number; avg_score: number | null;
                        force_rewrites: number; approved: boolean }) | null;
  ledger: LedgerReview | null;
  ledger_regenerations: number;
  images: ImageStats | null;
}

/** Image generation is a real bill, unlike Claude usage (subscription-equivalent), so it is counted apart. */
export interface ImageStats {
  calls: number;
  cost_usd: number;
  blocked: number;
  errors: number;
  actions: number;
  picked: number;
  by_stage: Record<string, { calls: number; cost_usd: number; blocked: number }>;
}

export interface MetricsTotals {
  runs: number;
  partial_runs: number;
  usage: CallRollup;
  time: { active_ms: number | null; waiting_ms: number | null };
  nodes: (CallRollup & { node: string })[];
  models: (CallRollup & { model: string })[];
  research: Omit<ResearchReview, "cut_by_editor"> & { runs: number; cut_by_editor: number; regenerations: number };
  docs: { doc: string; runs: number; approved: number; edited: number; regenerations: number }[];
  prose: { runs: number; critic_rounds: number; passed: number; failed: number; avg_score: number | null;
           force_rewrites: number; approved: number; edited: number };
  ledger: LedgerReview & { runs: number; regenerations: number };
  images: Omit<ImageStats, "by_stage"> & { runs: number; today_usd: number };
}

export type ReviewTotals = Pick<MetricsTotals, "research" | "docs" | "prose" | "ledger">;

export interface MetricsView {
  totals: MetricsTotals;
  /** The review sections again, counting only work each model produced. */
  by_model: Record<string, ReviewTotals>;
  runs: RunMetrics[];
}
