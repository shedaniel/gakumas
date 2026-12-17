//! Shared portable Rust produce masterdata, safety guardrails, screen classification/parsing,
//! and decision/scoring engine (`gk-produce`).
//!
//! Designed with zero Python dependencies so both the desktop PyO3 bridge (`gk-py`)
//! and future untethered Android companion advisors (JNI / UniFFI) share a single
//! implementation of:
//! - Typed `produce_hajime_legend.json` masterdata queries ([`master`])
//! - Hard produce safety guardrails ([`guard`])
//! - OCR-box → structured-screen classification and parsers ([`screen`])
//! - Coupled-deal deck/card/upgrade/delete/drink ranking, weekly schedule recommendation,
//!   and event-choice scoring ([`pick`])
//! - OCR name → masterdata id resolver with confidence ([`resolve`])
//! - Exact `評価値` & grade calculators ([`rating`])
//! - Skill-card offer reroll decision ([`reroll`])
//! - Fast deterministic 18-week `定期公演『初』 レジェンド` produce emulator ([`sim`])

pub mod event;
pub mod formation;
pub mod guard;
pub mod master;
pub mod ocr_norm;
pub mod pick;
pub mod shop_forecast;
pub mod rating;
pub mod reroll;
pub mod retry;
mod reroll_budget;
pub mod resolve;
pub mod screen;
pub mod loadout;
pub mod pitem;
pub mod loadout_search;
pub mod sim;
pub mod training_receipt;

pub use guard::{
    DangerMatch, DangerReport, ElementInput, GuardAuditEntry, GuardDecision, GuardPolicy,
    ProduceGuard, SceneInput, SceneItem, check_card_reroll_tap, check_tap, classify_danger, norm_guard_text,
};

pub use screen::{
    BattleHud, CardOffers, ConsultShop, CustomOptionRow, DeckPicker, DrinkOffers, EventChoices,
    InspectOptions, OVERFLOW_ROW_FALLBACK_Y, OVERFLOW_ROW_TAP_X, OfferCandidate, OverflowDrinkRow,
    ParsedStats, ParsedWeekOption, ParsedWeekStatus, ResultScreen, SCREEN_TYPES, ScreenCatalog,
    ScreenInfo, ScreenKind, UiTarget, base_card_name, classify_produce_screen, clean_text,
    extract_bottom_bar_drinks, find_consult_exit, find_supply_gift_target,
    inspect_produce_screen, is_trouble_card, like_text,
    match_catalogue_name, name_key, norm_scene_text, parse_battle_hud, parse_card_offers,
    parse_consult_shop, parse_deck_picker, parse_drink_offers, parse_event_choices,
    parse_result_screen, parse_week_status, score_overflow_row_text,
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
    CatalogEntry, CatalogKind, Constraints, LOW_CONFIDENCE, ListEntry, ListRole, MasterResolver,
    MatchedBy, Resolution, ResolveQuery,
};
pub use sim::{
    BatchSummary, ChallengeExamBuff, ChallengeLoadout, ChallengeTriggers, CustomCatalog, ProduceRunResult,
    ProduceSimConfig, ProduceSimEnv, StartChoice, SupportLoadout, WeekTrace, compile_gimmicks,
    run_batch, simulate_produce_run, summarize_batch,
};
pub use ocr_norm::{
    IconGlyphOptions, MatchCanonicalOptions, OcrBox, collapse_double_plus, fold_dakuten,
    fold_jp_ocr, is_aligned_icon_glyph, is_aligned_icon_glyph_f64, match_canonical,
    parse_pct_with_icon, strip_icon_glyphs,
};
pub use training_receipt::{
    TRAINING_SUCCESS_SUFFIX, extract_training_success_lines, group_preview_rows,
    tokubetsu_card_title, tokubetsu_match_card_title, tokubetsu_option_label,
};
