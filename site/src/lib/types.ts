export type PlanCode = "sense" | "logic" | "anomaly" | "free";

export interface WikiManifest {
  schema: string;
  scenario: string;
  generated_at: string;
  commit_sha: string;
  master_commit: string;
  master_sha256: string;
  seeds: number;
  seed0: number;
  effort_tier: string;
  sim_params: {
    deals: number;
    exam_rollouts: number;
    lesson_rollouts: number;
  };
  files: Record<string, number>;
}

export interface RunSummary {
  n: number;
  mean_eval: number;
  se_eval: number;
  p90_eval: number;
  mean_final_score: number;
  pass_rate: number;
}

export interface PairedRunSummary extends RunSummary {
  paired_n: number;
  delta_eval: number;
  delta_se: number;
  wlt: [number, number, number];
}

export interface SupportLbPoint extends PairedRunSummary {
  level: number;
}

export interface SupportRankingRow extends PairedRunSummary {
  id: string;
  name: string;
  rarity: string;
  type: string;
  plan: string;
  evaluated_plan: string;
  archetype_idol: string;
  level: number;
  limit_break: number;
  lb_curve: Record<string, SupportLbPoint>;
  lb4_vs_lb0_delta_eval?: number;
}

export interface PlanArchetypeInfo {
  plan: string;
  idol_id: string;
  idol_name: string;
  baseline: RunSummary;
}

export interface SupportsDoc {
  schema: string;
  kind: "supports";
  scenario: string;
  seeds: number;
  effort_tier: string;
  archetypes: Partial<Record<PlanCode, PlanArchetypeInfo>>;
  rankings: Partial<Record<PlanCode, SupportRankingRow[]>>;
}

export interface CardCustomOption {
  id: string;
  label: string;
  points: number[];
}

export interface CardPlanSimStats {
  offered: number;
  acquired: number;
  pick_rate: number | null;
  final_deck_runs: number;
  mean_eval_when_held: number | null;
  delta_vs_plan_mean: number | null;
  se_eval: number | null;
}

export interface CardEntry {
  id: string;
  name: string;
  plan: string;
  plan_code: PlanCode | string;
  type: string;
  rarity: string;
  unlock_plv: number;
  customizable: boolean;
  max_customs: number;
  custom_options: CardCustomOption[];
  sim: Partial<Record<PlanCode, CardPlanSimStats>>;
}

export interface CardsDoc {
  schema: string;
  kind: "cards";
  scenario: string;
  count: number;
  cards: CardEntry[];
}

export interface DrinkPlanSimStats {
  runs_observed: number;
  total_runs: number;
  observation_rate: number;
  final_held_count: number;
  mean_eval_when_held: number | null;
  delta_vs_plan_mean: number | null;
  se_eval: number | null;
}

export interface DrinkEntry {
  id: string;
  name: string;
  plan: string;
  plan_code: PlanCode | string;
  rarity: string;
  lines: string[];
  sim: Partial<Record<PlanCode, DrinkPlanSimStats>>;
}

export interface DrinksDoc {
  schema: string;
  kind: "drinks";
  scenario: string;
  count: number;
  drinks: DrinkEntry[];
}

export interface IdolRentalRef {
  id: string;
  name: string;
  delta_eval: number;
  delta_se: number;
  mean_eval: number;
}

export interface IdolEntry {
  id: string;
  full_name: string;
  character_name: string;
  card_name: string;
  rarity: string;
  plan: string;
  plan_code: PlanCode | string;
  specialty: string;
  family: string;
  base_stats: { vo?: number; da?: number; vi?: number };
  growth_rate_permil: { vo?: number; da?: number; vi?: number };
  stat_bias: number[];
  stamina: number;
  signature_card_id: string;
  signature_card_name: string;
  signature_item_name: string;
  plan_archetype_idol?: string | null;
  plan_baseline?: RunSummary | null;
  best_rentals: IdolRentalRef[];
}

export interface IdolsDoc {
  schema: string;
  kind: "idols";
  scenario: string;
  count: number;
  idols: IdolEntry[];
}

export interface WikiDataset {
  source: "live" | "sample";
  manifest: WikiManifest;
  supports: SupportsDoc;
  cards: CardsDoc;
  drinks: DrinksDoc;
  idols: IdolsDoc;
}

// --- box_v1 interchange types (matching crates/gk-produce/src/box_v1.rs & tools/box_v1.py) ---

export type BoxIdolTuple = [string, number] | [string, number, number | null];
export type BoxSupportTuple = [string, number | null] | [string, number | null, number | null];
export type BoxMemoryCardTuple =
  | [string]
  | [string, 0 | 1 | boolean]
  | [string, 0 | 1 | boolean, unknown]
  | [string, 0 | 1 | boolean, unknown, 0 | 1 | boolean];

export interface BoxMemory {
  i?: string;
  p?: string;
  s?: [number, number, number];
  a?: string[];
  c?: BoxMemoryCardTuple[];
  t?: string[];
  ph?: string;
  r?: string;
  idx?: number;
}

export interface BoxV1 {
  schema?: "box_v1";
  v?: 1;
  exported_at?: string;
  master_rev?: string;
  idols?: BoxIdolTuple[];
  supports?: BoxSupportTuple[];
  memories?: BoxMemory[];
  friend_rentals?: BoxSupportTuple[];
}

export interface BoxV1ValidationReport {
  valid: boolean;
  schema: string;
  version: number;
  exported_at?: string;
  master_rev?: string;
  idols: number;
  supports: number;
  memories: number;
  friend_rentals: number;
  warnings?: string[];
  source?: "wasm" | "structural";
}

// --- gk-wasm loadout search types (matching crates/gk-produce/src/loadout_search.rs) ---

export interface OwnedSupport {
  id: string;
  name: string;
  level: number;
  limit_break?: number;
  rarity?: string;
  stat_type?: string;
}

export interface OwnedMemoryCard {
  name: string;
  custom_picks?: number[];
  after_midterm?: boolean;
}

export interface OwnedMemory {
  idx: number;
  idol_name?: string | null;
  plan: string;
  stats: [number, number, number];
  card?: OwnedMemoryCard | null;
  abilities: string[];
}

export interface EvalStats {
  runs: number;
  mean: number;
  se: number;
  p10: number;
  p50: number;
  p90: number;
  midterm_pass: number;
  final_pass: number;
  mean_stats: [number, number, number];
  mean_stat_sum: number;
  mean_midterm_score: number;
  mean_final_score: number;
  mean_deck_size: number;
}

export interface PairedDelta {
  runs: number;
  mean: number;
  se: number;
  wins: number;
  ties: number;
  losses: number;
}

export interface SearchReport {
  idol: string;
  idol_id: string;
  plan: string;
  preset_slot: number;
  supports: OwnedSupport[];
  rental_support: OwnedSupport | null;
  memories: OwnedMemory[];
  expected: EvalStats;
  preset_label: string;
  preset_expected: EvalStats;
  delta_vs_preset: PairedDelta;
  swaps: string[];
  search_runs: number;
  final_runs: number;
  elapsed_secs: number;
}

export interface SearchLoadoutRequest {
  config: {
    idol: string;
    deals?: number;
    exam_rollouts?: number;
    lesson_rollouts?: number;
  };
  options?: {
    first_rung_runs?: number;
    rungs?: number;
    swap_rounds?: number;
    confirm_runs?: number;
    final_runs?: number;
    seed0?: number;
    workers?: number;
    search_deals?: number;
  };
  fast?: boolean;
}
