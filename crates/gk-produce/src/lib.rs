//! Shared portable Rust produce masterdata and decision/scoring engine (`gk-produce`).
//!
//! Designed with zero Python dependencies so both the desktop PyO3 bridge (`gk-py`)
//! and future untethered Android companion advisors (JNI / UniFFI) share a single
//! implementation of:
//! - Typed `produce_hajime_legend.json` masterdata queries ([`master`])
//! - Coupled-deal deck/card/upgrade/delete/drink ranking, weekly schedule recommendation,
//!   and event-choice scoring ([`pick`])
//! - OCR name → masterdata id resolver with confidence ([`resolve`])
//! - Exact `評価値` & grade calculators ([`rating`])
//! - Skill-card offer reroll decision ([`reroll`])
//! - Fast deterministic 18-week `定期公演『初』 レジェンド` produce emulator ([`sim`])
//!
//! Cold OCR/UI/guard/screen/training-receipt modules live in the companion `gk-produce-ui`
//! crate so `[profile.dev-release]` keeps `gk-produce` at `-O3` while compiling UI glue at `-O0`.

pub mod box_v1;
pub mod cache;
pub mod farm;
pub mod formation;
pub mod master;
pub mod memory_eval;
pub mod pick;
pub mod shop_forecast;
pub mod rating;
pub mod reroll;
pub mod retry;
mod reroll_budget;
pub mod resolve;
pub mod loadout;
pub mod pitem;
pub mod loadout_search;
pub mod sim;
pub mod weight_tune;

pub use box_v1::{
    BOX_V1_SCHEMA, BOX_V1_VERSION, BoxIdol, BoxMemory, BoxMemoryCard, BoxSupport, BoxV1,
    BoxV1Error, BoxV1ValidationReport,
};
pub use master::{
    AuditionExamRecord, BattleConfigRecord, ConsultActionCost, ConsultCustomizeConfig,
    ConsultTable, EventChoiceEffect, EventSuggestionRecord, EventsTable, ExamSpec, ExamsTable,
    IdolPlanInfo, LEGEND_FINAL_WEEK, LEGEND_MIDTERM_WEEK, LEGEND_STAT_CAP, LEGEND_TOTAL_WEEKS,
    LegendCardRef, LessonFamilyRecord, LessonKindRecord, LessonSpec, LessonTierRecord,
    LessonsTable, MasterError, ProduceMaster, RankThreshold, RivalEntry, ScenarioMeta,
    ScenarioSettings, StatInts, StatMap, WeekScheduleEntry, challenge_p_item_r_fallback,
    PRODUCE_EXAM_MULT_SCALE, exam_score_mults, interp_curve, recommend_challenge_p_items,
    specialty_to_family,
};
pub use memory_eval::{
    MEMORY_EVAL_TIE_FLOOR, MEMORY_EVAL_TIE_Z, MemoryCandidateBreakdown, MemoryEvalCandidate,
    MemoryPairEval, eval_memory_pair,
};
pub use pick::{
    DEFAULT_CONSULT_THRESHOLD, DEFAULT_DEALS, DEFAULT_MAX_DRINK_SLOTS, DEFAULT_MIDTERM_WEEK,
    DEFAULT_OIKOMI_FLOOR_RATIO, DEFAULT_SEED0, DEFAULT_STAMINA_FLOOR_RATIO, DEFAULT_STAT_CAP,
    DEFAULT_TOTAL_WEEKS, DrinkPickEval, EventChoiceInput, EventChoiceScore, EventEvalState,
    NormalizedStage, PickEval, ProduceError, ProduceStageSpec, RolloutOptions, STAT_PLAN_DEFAULT_SP_RATE,
    STAT_PLAN_FINAL_K, STAT_PLAN_MIDTERM_K, STAT_PLAN_RIVAL_MULT_FINAL, STAT_PLAN_RIVAL_MULT_MIDTERM,
    STAT_PLAN_FINAL_RESIDUALS, STAT_PLAN_MIDTERM_RESIDUALS, StatPlanInputs, StatPlanner, WeekActionScore,
    WeekHeuristicParams, WeekOptionInput, WeekRecommendation, WeekStatus, add_card_to_deck,
    battle_utility_for_week, default_turns, eval_deck, exam_turns, fallback_stat_mults, idol_stat_weights,
    idol_stat_weights_from_info, marginal_hp_eval, normalize_stage_spec, paired_stats, rank_cards,
    rank_deletes, rank_drinks, rank_event_choices, rank_upgrades, recommend_week_action,
    score_event_choice,
};
pub use rating::{
    EvalBreakdown, PRODUCE_GRADE_THRESHOLDS, apply_exam_rank_stat_bonus, eval_legend,
    eval_legend_pre_bonus, eval_regular_pro_master, final_eval_legend, final_rank_bonus,
    final_rank_stat_bonus, grade_for_eval, marginal_final_eval, marginal_midterm_eval,
    midterm_eval_legend, midterm_rank_stat_bonus,
};
pub use reroll::{RerollDecision, RerollParams, decide_offer_reroll, decide_from_values};
pub use resolve::{
    CatalogEntry, CatalogKind, Constraints, LOW_CONFIDENCE, ListEntry, ListRole, MasterJsonBundle,
    MasterResolver, MatchedBy, Resolution, ResolveQuery,
};
pub use sim::{
    BatchSummary, ChallengeExamBuff, ChallengeLoadout, ChallengeTriggers, CustomCatalog,
    ProduceRunResult, ProduceSimConfig, ProduceSimEnv, SimEnvJsonBundle, StartChoice,
    SupportLoadout, WeekTrace, compile_gimmicks, run_batch, simulate_produce_run, summarize_batch,
};
