/** Stable hue per character name so the same person has the same color everywhere. */
export function charHue(name: string): number {
  let h = 0;
  for (const c of name.toLowerCase()) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

export const GATE_LABELS: Record<string, string> = {
  human_gate_research: "Research review",
  human_gate_outline: "Outline review",
  human_gate_final: "Final prose review",
  human_gate_ledger: "Lore ledger review",
  human_gate_image: "Image review",
};

export const RUN_TYPE_LABELS: Record<string, string> = {
  chapter: "Chapter",
  research: "Research",
  plan_arc: "Arc plan",
  lore: "Lore",
  design: "Design",
  style: "Style",
};

export const ENTITY_TYPE_LABELS: Record<string, string> = {
  kit: "Culture kit",
  archetype: "Archetype",
  item: "Item",
  creature: "Creature",
  mark: "Mark",
  character: "Character",
  style: "Style",
};

/** Id prefix per entity type; must match backend/visual.py ID_PREFIX. */
export const ENTITY_ID_PREFIX: Record<string, string> = {
  kit: "kit", archetype: "arch", item: "item", creature: "creature", mark: "mark", character: "char", style: "style",
};

export const entityId = (type: string, name: string) =>
  `${ENTITY_ID_PREFIX[type] ?? "arch"}-${name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 56).replace(/-+$/, "") || "untitled"}`;

export const RESEARCHER_LABELS: Record<string, string> = {
  antiquarian: "Antiquarian (Bronze Age grounding)",
  historian: "Historian (historical analogues)",
  mythographer: "Mythographer (fiction analogues)",
  psychologist: "Psychologist (character friction)",
};

export const NODE_LABELS: Record<string, string> = {
  research_editor: "Research editor",
  weaver: "Weaver",
  arcmaster: "Arcmaster",
  loremaster: "Loremaster",
  writer: "Writer",
  grand_critic: "Grand Critic",
  archivist: "Archivist",
  designer: "Designer",
  art_director: "Art director",
  image_gen: "Image generation",
  commander: "Command bar",
};

/** Image spend is a real bill, so small amounts keep three decimals. */
export const usd = (n: number | null | undefined) => "$" + (n ?? 0).toFixed(n && n < 1 ? 3 : 2);

/** "claude-opus-5-5" -> "opus-5-5" for compact labels. */
export const shortModel = (id: string) => id.replace(/^claude-/, "");

export function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
