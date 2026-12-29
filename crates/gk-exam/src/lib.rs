pub mod distill;
pub mod endgame;
pub mod engine;
pub mod pool;
pub mod rng;
pub mod search;
pub mod state;

/// Clamp a requested worker count to a safe runtime value for the current target.
///
/// Returns `1` on `wasm32` (where `std::thread::scope` panics at runtime) and
/// `workers.max(1)` on native targets.
#[inline]
pub fn clamp_workers(workers: usize) -> usize {
    #[cfg(target_arch = "wasm32")]
    {
        let _ = workers;
        1
    }
    #[cfg(not(target_arch = "wasm32"))]
    {
        workers.max(1)
    }
}

pub use distill::{
    AHEAD, DistillError, DistillModel, DistillScratch, DistillWeightsJson, N_DENSE, PoolVocabMap,
    encode_dense, m_left,
};
pub use endgame::{EndgameConfig, can_use_endgame, endgame_evaluate};
pub use engine::{
    add_stage, add_stage_opt, apply, apply_effects, apply_effects_direct, begin, choice_points,
    choose, close_turn, distinct, draw_cards, end_turn, eval_cond, legal_actions, new_state,
    new_state_with_pool, option_key, playable, resource_value, score_hit, shuffle_pile,
    source_value, stamina_cost, step, upgrade_inst,
};
pub use pool::{CardId, CardPool, sleepy_card};
pub use rng::{ExamRng, Rng};
pub use search::{
    ActionStats, AdaptiveRaceConfig, BattlePolicyMode, BeamConfig, BeamMode, CALIBRATION_RACE,
    ChoiceRow, DeckEvalRow, KeyedRng, LESSON_DRINK_WEIGHT, LESSON_HP_WEIGHT, LogicSpecialty,
    MAX_VARIANTS, Nested2Config, Objective, PlanWeights, Projection, RACE_Z, RolloutPolicy,
    SearchConfig, SearchResult, SearchWorkspace, SpreadResult, SpreadRow, StageSetup,
    TurnProjection, VariantStats, beam_evaluate, build_keyed_state, build_keyed_state_with,
    calibrated, choose_action, compute_spread_row, evaluate, evaluate_choices, evaluate_spread,
    evaluate_with_options, evaluate_with_pool_map, infer_logic_specialty_for_state,
    infer_logic_specialty_from_cards, infer_logic_specialty_from_cards_and_items,
    lesson_effective_end_hp, lesson_outcome, lesson_perfect_safety_margin, nested2_evaluate,
    plan_of, playout, playout_with_policy, projection, quantile_sorted, resolve_use_heuristic,
    rollout_decks, rollout_decks_with_utility, rollout_decks_with_weights,
    set_logic_weights_override, set_sense_weights_override, should_use_heuristic_for_state,
    terminal_utility, value, value_timed, variants, weights_for, weights_for_with_base,
};
pub use state::{
    ANXIETY_MULT, Action, BAD_MULT, BattleUtility, CardMods, ChoiceRecord, DOUBLE_COST_MULT,
    DRAW_PER_TURN, DRINK_BASE, DelayedEntry, FRESH_GOOD, FRESH_IMPRESSION, FRESH_PERFECT,
    FULLPOWER_AT, FiredRecord, ForcedChoice, GOOD_MULT, HALF_COST_MULT, HAND_MAX,
    LEGEND_FINAL_BASE_SEGMENTS, LEGEND_FINAL_RANK1_EVAL, LEGEND_FINAL_RANK2_EVAL,
    LEGEND_FINAL_RANK3_EVAL, LEGEND_FINAL_RANK_BONUSES, LEGEND_FINAL_RANK_STAT_BONUSES,
    LEGEND_MIDTERM_BASE_SEGMENTS, LEGEND_MIDTERM_FAIL_SLOPE, LEGEND_MIDTERM_PASS_CONTINUATION,
    LEGEND_MIDTERM_RANK1_STAT_EVAL, LEGEND_MIDTERM_RANK2_STAT_EVAL,
    LEGEND_MIDTERM_RANK3_STAT_EVAL, LEGEND_MIDTERM_RANK_STAT_BONUSES, MetaPhase, OptionKey,
    PERFECT_PER_TURN, PctEntry, PctKind, REST, REST_HEAL, RepeatEntry, ScoreCurve, State,
    SupportUpgrade, TriggerEntry, TurnBuff, WHIM_COSTS, eval_segments_i64,
    eval_segments_slope_i64,
};
