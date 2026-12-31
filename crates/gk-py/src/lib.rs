use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use gk_exam::{
    Action, BattleUtility, BeamConfig, BeamMode, CardMods, CardPool, DRINK_BASE, DelayedEntry,
    DistillModel, EndgameConfig, ExamRng, FRESH_GOOD, FRESH_IMPRESSION, FRESH_PERFECT, FiredRecord,
    ForcedChoice, MetaPhase, Nested2Config, Objective, OptionKey, PctEntry, PctKind, PlanWeights,
    RACE_Z, REST, RepeatEntry, Rng, RolloutPolicy, ScoreCurve, SearchConfig, SearchResult,
    StageSetup, State, SupportUpgrade, TriggerEntry, TurnBuff, add_stage, add_stage_opt, apply,
    apply_effects_direct, beam_evaluate, begin, can_use_endgame, choice_points, close_turn,
    draw_cards, end_turn, endgame_evaluate, evaluate, evaluate_choices, evaluate_spread,
    infer_logic_specialty_for_state, legal_actions, nested2_evaluate, new_state,
    new_state_with_pool, playable, playout_with_policy, projection, rollout_decks,
    should_use_heuristic_for_state, shuffle_pile, sleepy_card, stamina_cost, step, upgrade_inst,
    value, variants, weights_for, weights_for_with_base,
};
use gk_rules::{
    Card, CardFlag, CardRule, CardType, Cost, Drink, DrinkRule, Effect, ItemRule, StanceKind,
    TriggerData, TurnType, load_cards, load_drinks, load_item_db, render_effect, render_effects,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

mod ocr_norm;
mod produce;

use ocr_norm::{
    rust_collapse_double_plus, rust_contains_ui_select_cue, rust_extract_training_success_lines,
    rust_fold_dakuten, rust_fold_jp_ocr, rust_group_preview_rows, rust_is_aligned_icon_glyph,
    rust_match_canonical, rust_parse_pct_with_icon, rust_strip_icon_glyphs,
    rust_strip_picker_icon_prefix, rust_tokubetsu_card_title, rust_tokubetsu_match_card_title,
    rust_tokubetsu_match_option_label, rust_tokubetsu_option_label,
};

use produce::{
    PyMasterResolver, PyProduceGuard, PyProduceMaster, extract_bottom_bar_drinks, find_consult_exit,
    find_supply_gift_target, guard_authorize_tap, guard_check_card_reroll, guard_check_tap, guard_check_training, guard_classify_danger, produce_decide_offer_reroll, inspect_produce_screen,
    parse_battle_hud, parse_card_offers, parse_consult_shop, parse_deck_picker, parse_drink_offers,
    parse_event_choices, parse_result_screen, parse_week_status, produce_add_card_to_deck,
    produce_battle_utility_for_week, produce_challenge_triggers, produce_default_turns, produce_eval_deck, produce_final_retry, produce_final_visit,
    produce_fallback_stat_mults, produce_marginal_hp_eval, produce_rank_cards,
    produce_rank_customs, produce_rank_deletes, produce_weekly_forecast, produce_terminal, produce_shop_forecast, produce_drink_reserve, produce_rank_drinks, produce_rank_event_choices,
    produce_rank_upgrades, produce_recommend_week, produce_score_event_choice,
    score_overflow_row_text, training_find_balance_row, training_fold_blurred_hud_digits,
    training_provable_option, training_success_matches,
};

// ───────────────────────────── helpers ─────────────────────────────

pub(crate) fn dict_get_opt<'py, T: FromPyObject<'py>>(
    dict: &Bound<'py, PyDict>,
    key: &str,
) -> PyResult<Option<T>> {
    match dict.get_item(key)? {
        Some(v) if !v.is_none() => Ok(Some(v.extract::<T>()?)),
        _ => Ok(None),
    }
}

pub(crate) fn dict_get_or<'py, T: FromPyObject<'py>>(
    dict: &Bound<'py, PyDict>,
    key: &str,
    default: T,
) -> PyResult<T> {
    Ok(dict_get_opt(dict, key)?.unwrap_or(default))
}

fn dict_get_str(dict: &Bound<'_, PyDict>, key: &str) -> PyResult<String> {
    Ok(dict
        .get_item(key)?
        .and_then(|v| v.extract::<String>().ok())
        .unwrap_or_default())
}

fn attr_get_str(obj: &Bound<'_, PyAny>, attr: &str) -> String {
    obj.getattr(attr)
        .ok()
        .and_then(|v| v.extract::<String>().ok())
        .unwrap_or_default()
}

pub(crate) fn extract_box_opt_f64(obj: &Bound<'_, PyAny>) -> Option<[f64; 4]> {
    if obj.is_none() {
        return None;
    }
    if let Ok(arr) = obj.extract::<[f64; 4]>() {
        return Some(arr);
    }
    if let Ok(v) = obj.extract::<Vec<f64>>() {
        if v.len() >= 4 {
            return Some([v[0], v[1], v[2], v[3]]);
        }
    }
    None
}

pub(crate) fn box_f64_to_f32(b: [f64; 4]) -> [f32; 4] {
    [b[0] as f32, b[1] as f32, b[2] as f32, b[3] as f32]
}

pub(crate) struct RawPyElem {
    pub(crate) text: String,
    pub(crate) kind: String,
    pub(crate) state: String,
    pub(crate) box_xywh: Option<[f64; 4]>,
    pub(crate) tile_class: String,
}

/// Extract a scene/OCR element from a Python tuple, dict, optional string, or `El`-like object.
pub(crate) fn extract_py_elem(
    obj: &Bound<'_, PyAny>,
    dict_default_box: Option<[f64; 4]>,
    str_default_box: Option<[f64; 4]>,
) -> PyResult<RawPyElem> {
    if let Ok((text, kind, state, box_xywh, tile_class)) =
        obj.extract::<(String, String, String, Option<[f64; 4]>, String)>()
    {
        return Ok(RawPyElem {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    if let Ok((text, kind, state, box_xywh)) =
        obj.extract::<(String, String, String, Option<[f64; 4]>)>()
    {
        return Ok(RawPyElem {
            text,
            kind,
            state,
            box_xywh,
            tile_class: String::new(),
        });
    }
    if let Ok(d) = obj.downcast::<PyDict>() {
        let text = dict_get_str(d, "text")?;
        let kind = match dict_get_str(d, "kind")? {
            s if !s.is_empty() => s,
            _ => "text".to_string(),
        };
        let state = dict_get_str(d, "state")?;
        let box_xywh = d
            .get_item("box")?
            .and_then(|v| extract_box_opt_f64(&v))
            .or_else(|| {
                d.get_item("box_xywh")
                    .ok()
                    .flatten()
                    .and_then(|v| extract_box_opt_f64(&v))
            })
            .or(dict_default_box);
        let mut tile_class = dict_get_str(d, "tile_class")?;
        if tile_class.is_empty() {
            tile_class = dict_get_str(d, "class")?;
        }
        if tile_class.is_empty() {
            if let Some(ref_val) = d.get_item("ref")? {
                if let Ok(ref_dict) = ref_val.downcast::<PyDict>() {
                    tile_class = dict_get_str(ref_dict, "kind")?;
                }
            }
        }
        return Ok(RawPyElem {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    if let Some(default_box) = str_default_box {
        if let Ok(s) = obj.extract::<String>() {
            return Ok(RawPyElem {
                text: s,
                kind: "text".to_string(),
                state: String::new(),
                box_xywh: Some(default_box),
                tile_class: String::new(),
            });
        }
    }
    if obj.hasattr("kind")? && obj.hasattr("text")? {
        let kind = obj
            .getattr("kind")?
            .extract::<String>()
            .unwrap_or_else(|_| "text".to_string());
        let text = obj.getattr("text")?.extract::<String>().unwrap_or_default();
        let state = attr_get_str(obj, "state");
        let box_xywh = obj
            .getattr("box")
            .ok()
            .and_then(|v| extract_box_opt_f64(&v))
            .or_else(|| {
                obj.getattr("box_xywh")
                    .ok()
                    .and_then(|v| extract_box_opt_f64(&v))
            });
        let tile_class = attr_get_str(obj, "tile_class");
        return Ok(RawPyElem {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    Err(PyValueError::new_err(
        "element must be an El object, dict, or (text, kind, state, box[, tile_class]) tuple",
    ))
}

pub(crate) fn parse_turn_type(s: &str) -> Option<TurnType> {
    match s {
        "vo" => Some(TurnType::Vo),
        "da" => Some(TurnType::Da),
        "vi" => Some(TurnType::Vi),
        _ => None,
    }
}

fn parse_stance(s: &str) -> Option<StanceKind> {
    match s {
        "strength" => Some(StanceKind::Strength),
        "preserve" => Some(StanceKind::Preserve),
        "fullpower" => Some(StanceKind::Fullpower),
        "leisure" => Some(StanceKind::Leisure),
        _ => None,
    }
}

fn parse_card_type(s: &str) -> Option<CardType> {
    match s {
        "active" => Some(CardType::Active),
        "mental" => Some(CardType::Mental),
        "trouble" => Some(CardType::Trouble),
        _ => None,
    }
}

fn option_key_to_py<'py>(py: Python<'py>, key: &OptionKey) -> PyResult<Py<PyAny>> {
    match key {
        OptionKey::None => Ok(py.None()),
        OptionKey::Card { name, mods } => {
            let m = (mods.param, mods.times, mods.cost, mods.genki);
            Ok((name.as_str(), m).into_pyobject(py)?.into_any().unbind())
        }
    }
}

fn option_keys_tuple<'py>(py: Python<'py>, keys: &[OptionKey]) -> PyResult<Py<PyTuple>> {
    let mut items = Vec::with_capacity(keys.len());
    for k in keys {
        items.push(option_key_to_py(py, k)?);
    }
    Ok(PyTuple::new(py, items)?.unbind())
}

fn search_result_to_py<'py>(py: Python<'py>, res: &SearchResult) -> PyResult<Py<PyDict>> {
    let out = PyDict::new(py);
    out.set_item("best", res.best_action.to_i32())?;
    out.set_item("objective", res.objective.as_str())?;
    out.set_item("total_rollouts", res.total_rollouts)?;

    let stats_dict = PyDict::new(py);
    let value_dict = PyDict::new(py);
    let choices_dict = PyDict::new(py);
    let samples_dict = PyDict::new(py);
    let traces_dict = PyDict::new(py);
    for a in &res.actions {
        let aid = a.action.to_i32();
        if let Some(p) = a.p_reach {
            stats_dict.set_item(aid, (a.mean, a.rollouts, p))?;
        } else {
            stats_dict.set_item(aid, (a.mean, a.rollouts))?;
        }
        value_dict.set_item(aid, a.objective_value)?;
        if !a.best_choices.is_empty() {
            choices_dict.set_item(aid, option_keys_tuple(py, &a.best_choices)?)?;
        }
        samples_dict.set_item(aid, a.samples.clone())?;
        traces_dict.set_item(aid, a.traces.clone())?;
    }
    out.set_item("stats", stats_dict)?;
    out.set_item("value", value_dict)?;
    out.set_item("choices", choices_dict)?;
    out.set_item("samples", samples_dict)?;
    out.set_item("traces", traces_dict)?;

    let variants_dict = PyDict::new(py);
    let vsamples_dict = PyDict::new(py);
    let cval_dict = PyDict::new(py);
    for v in &res.variants {
        let key = (v.action.to_i32(), option_keys_tuple(py, &v.forced)?);
        variants_dict.set_item(&key, (v.mean, v.rollouts))?;
        vsamples_dict.set_item(&key, v.samples.clone())?;
        cval_dict.set_item(&key, v.objective_value)?;
    }
    out.set_item("variants", variants_dict)?;
    out.set_item("vsamples", vsamples_dict)?;
    out.set_item("choice_values", cval_dict)?;
    Ok(out.unbind())
}

fn py_to_forced_choice(obj: &Bound<'_, PyAny>) -> PyResult<ForcedChoice> {
    if obj.is_none() {
        return Ok(ForcedChoice::None);
    }
    if let Ok(name) = obj.extract::<String>() {
        return Ok(ForcedChoice::Name(name));
    }
    if let Ok((name, (param, times, cost, genki))) =
        obj.extract::<(String, (i32, i32, i32, i32))>()
    {
        return Ok(ForcedChoice::Exact(OptionKey::Card {
            name,
            mods: CardMods {
                param,
                times,
                cost,
                genki,
            },
        }));
    }
    Err(PyValueError::new_err(
        "forced choice must be None, card name str, or (name, (param, times, cost, genki))",
    ))
}

pub(crate) fn parse_rival_bands_py(obj: &Bound<'_, PyAny>) -> PyResult<Vec<(i64, i64)>> {
    let items: Vec<Bound<'_, PyAny>> = if let Ok(list) = obj.downcast::<PyList>() {
        list.iter().collect()
    } else {
        obj.extract::<Vec<Bound<'_, PyAny>>>()?
    };
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        if let Ok(d) = item.downcast::<PyDict>() {
            let lo = d
                .get_item("min")?
                .and_then(|v| v.extract::<f64>().ok())
                .or_else(|| {
                    d.get_item("score")
                        .ok()
                        .flatten()
                        .and_then(|v| v.extract::<f64>().ok())
                })
                .unwrap_or(0.0)
                .round() as i64;
            let hi = d
                .get_item("max")?
                .and_then(|v| v.extract::<f64>().ok())
                .unwrap_or(lo as f64)
                .round() as i64;
            out.push((lo.max(0), hi.max(lo).max(0)));
        } else if let Ok((lo, hi)) = item.extract::<(f64, f64)>() {
            let lo = lo.round() as i64;
            let hi = hi.round() as i64;
            out.push((lo.max(0), hi.max(lo).max(0)));
        } else if let Ok(pair) = item.extract::<Vec<f64>>() {
            if pair.len() != 2 {
                return Err(PyValueError::new_err(
                    "rivals entries must be (min, max) pairs or {min, max} dicts",
                ));
            }
            let lo = pair[0].round() as i64;
            let hi = pair[1].round() as i64;
            out.push((lo.max(0), hi.max(lo).max(0)));
        } else {
            return Err(PyValueError::new_err(
                "rivals entries must be (min, max) pairs or {min, max} dicts",
            ));
        }
    }
    Ok(out)
}

fn parse_battle_utility_py(dict: &Bound<'_, PyDict>) -> PyResult<BattleUtility> {
    let kind: String = dict_get_or(dict, "kind", "linear".to_string())?;
    let fail_score: i64 = dict_get_or::<f64>(dict, "fail_score", 0.0)? as i64;
    let hp_weight: f64 = dict_get_or(dict, "hp_weight", 0.0)?;
    let drink_weight: f64 = dict_get_or(dict, "drink_weight", 0.0)?;
    let clear_bonus: f64 = dict_get_or(dict, "clear_bonus", 0.0)?;
    let rivals = match dict.get_item("rivals")? {
        Some(v) if !v.is_none() => parse_rival_bands_py(&v)?,
        _ => Vec::new(),
    };
    let raw_segments: Option<Vec<(i64, f64, f64)>> = match dict.get_item("segments")? {
        Some(v) if !v.is_none() => {
            let rows: Vec<Bound<'_, PyAny>> = v.extract()?;
            let mut segs = Vec::with_capacity(rows.len());
            for row in rows {
                if let Ok(triple) = row.extract::<(i64, f64, f64)>() {
                    segs.push(triple);
                } else {
                    let items: Vec<Bound<'_, PyAny>> = row.extract()?;
                    if items.len() != 3 {
                        return Err(PyValueError::new_err(
                            "battle_utility segments entries must have 3 elements (cap, slope, intercept)",
                        ));
                    }
                    let cap = items[0]
                        .extract::<i64>()
                        .or_else(|_| items[0].extract::<f64>().map(|f| f.round() as i64))?;
                    let slope = items[1].extract::<f64>()?;
                    let intercept = items[2].extract::<f64>()?;
                    segs.push((cap, slope, intercept));
                }
            }
            Some(segs)
        }
        _ => None,
    };
    let fail_slope: Option<f64> = dict_get_opt(dict, "fail_slope")?;
    let score_curve = if let Some(segments) = raw_segments {
        let default_slope = if matches!(kind.trim().to_lowercase().as_str(), "midterm" | "legend_midterm") {
            0.22
        } else {
            0.0
        };
        ScoreCurve::Piecewise {
            segments,
            fail_score: fail_score.max(0),
            fail_slope: fail_slope.unwrap_or(default_slope),
        }
    } else {
        match kind.trim().to_lowercase().as_str() {
            "midterm" | "legend_midterm" => {
                if !rivals.is_empty() {
                    ScoreCurve::legend_midterm_for_rivals(
                        &rivals,
                        gk_exam::state::LEGEND_MIDTERM_PASS_CONTINUATION,
                    )
                } else {
                    ScoreCurve::legend_midterm(fail_score.max(0))
                }
            }
            "final" | "legend_final" => {
                if !rivals.is_empty() {
                    ScoreCurve::legend_final_for_rivals(&rivals)
                } else if fail_score > 0 {
                    let r3 = fail_score;
                    let r2 = ((r3 as f64) * 1.90).round() as i64;
                    let r1 = ((r3 as f64) * 2.90).round() as i64;
                    ScoreCurve::legend_final_with_thresholds(r3, r2, r1)
                } else {
                    ScoreCurve::legend_final()
                }
            }
            "lesson" | "linear" | "" => ScoreCurve::Linear,
            other => {
                return Err(PyValueError::new_err(format!(
                    "unknown battle_utility kind `{other}`"
                )));
            }
        }
    };
    let drink_values = match dict_get_opt::<Vec<f64>>(dict, "drink_values")? {
        Some(values) => {
            if values.iter().any(|v| !v.is_finite() || *v < 0.0) {
                return Err(PyValueError::new_err(
                    "drink_values must be finite and nonnegative",
                ));
            }
            Some(values)
        }
        None => None,
    };
    let lesson_eval = match dict.get_item("lesson_eval")? {
        Some(v) if !v.is_none() => {
            let ld = v.downcast::<PyDict>()?;
            let le = gk_exam::state::LessonUtility {
                eval_delta_clear: dict_get_or(ld, "eval_delta_clear", 0.0)?,
                eval_delta_perfect: dict_get_or(ld, "eval_delta_perfect", 0.0)?,
                eval_fail_slope: dict_get_or(ld, "eval_fail_slope", 1.05)?,
                hp_free_cap: dict_get_or::<f64>(ld, "hp_free_cap", 0.0)?.round() as i32,
                hp_eval_below_cap: dict_get_or(ld, "hp_eval_below_cap", 0.0)?,
                hp_eval_above_cap: dict_get_or(ld, "hp_eval_above_cap", 0.0)?,
                default_drink_eval: dict_get_or(ld, "default_drink_eval", drink_weight)?,
                drink_exam_values: dict_get_or(ld, "drink_exam_values", Vec::new())?,
                refill_values: dict_get_or(ld, "refill_values", Vec::new())?,
                drink_capacity: dict_get_or(ld, "drink_capacity", 3usize)?,
            };
            if !le.eval_delta_clear.is_finite()
                || !le.eval_delta_perfect.is_finite()
                || !le.eval_fail_slope.is_finite()
                || !le.hp_eval_below_cap.is_finite()
                || !le.hp_eval_above_cap.is_finite()
                || !le.default_drink_eval.is_finite()
            {
                return Err(PyValueError::new_err("lesson_eval fields must be finite"));
            }
            Some(le)
        }
        _ => None,
    };
    Ok(BattleUtility {
        drink_values,
        hp_weight,
        drink_weight,
        score_curve,
        clear_bonus,
        lesson_eval,
    })
}

pub(crate) fn battle_utility_to_py<'py>(
    py: Python<'py>,
    u: &BattleUtility,
    kind_override: Option<&str>,
) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    let (inferred_kind, fail_score) = match &u.score_curve {
        ScoreCurve::Linear => (if u.lesson_eval.is_some() { "lesson" } else { "linear" }, 0i64),
        ScoreCurve::Piecewise {
            fail_score,
            fail_slope,
            segments,
        } => {
            d.set_item("segments", segments)?;
            d.set_item("fail_slope", *fail_slope)?;
            if *fail_slope == 0.0 && segments.last().is_some_and(|s| s.2 > 5000.0) {
                ("final", *fail_score)
            } else {
                ("midterm", *fail_score)
            }
        }
    };
    d.set_item("kind", kind_override.unwrap_or(inferred_kind))?;
    d.set_item("fail_score", fail_score)?;
    d.set_item("hp_weight", u.hp_weight)?;
    d.set_item("drink_weight", u.drink_weight)?;
    if let Some(values) = &u.drink_values {
        d.set_item("drink_values", values)?;
    }
    d.set_item("clear_bonus", u.clear_bonus)?;
    if let Some(le) = &u.lesson_eval {
        let ld = PyDict::new(py);
        ld.set_item("eval_delta_clear", le.eval_delta_clear)?;
        ld.set_item("eval_delta_perfect", le.eval_delta_perfect)?;
        ld.set_item("eval_fail_slope", le.eval_fail_slope)?;
        ld.set_item("hp_free_cap", le.hp_free_cap)?;
        ld.set_item("hp_eval_below_cap", le.hp_eval_below_cap)?;
        ld.set_item("hp_eval_above_cap", le.hp_eval_above_cap)?;
        ld.set_item("default_drink_eval", le.default_drink_eval)?;
        if !le.drink_exam_values.is_empty() {
            ld.set_item("drink_exam_values", &le.drink_exam_values)?;
        }
        if !le.refill_values.is_empty() {
            ld.set_item("refill_values", &le.refill_values)?;
        }
        if le.drink_capacity > 0 {
            ld.set_item("drink_capacity", le.drink_capacity)?;
        }
        d.set_item("lesson_eval", ld)?;
    }
    Ok(d.unbind())
}

#[derive(Debug, Deserialize)]
struct FlexibleStageConfig {
    #[serde(default)]
    stamina: i32,
    #[serde(default)]
    max_stamina: Option<i32>,
    #[serde(default)]
    extra_draw: i32,
    #[serde(default)]
    deck: Vec<String>,
    #[serde(default)]
    mults: HashMap<String, f64>,
    #[serde(default)]
    turns: Vec<serde_json::Value>,
    #[serde(default)]
    type_counts: Option<[usize; 3]>,
    #[serde(default)]
    rules: Option<FlexibleStageRules>,
}

#[derive(Debug, Default, Deserialize)]
struct FlexibleStageRules {
    #[serde(default)]
    events: BTreeMap<String, Vec<Effect>>,
    #[serde(default)]
    items: Vec<Vec<Effect>>,
    #[serde(default)]
    custom: BTreeMap<String, CardRule>,
    #[serde(default)]
    custom_instances: BTreeMap<usize, gk_produce::pick::instances::InstanceRule>,
}

fn parse_stage_json(
    config_json: &str,
    lib: &BTreeMap<String, Card>,
) -> PyResult<(Vec<Card>, BTreeMap<String, Card>, StageSetup)> {
    let cfg: FlexibleStageConfig = serde_json::from_str(config_json)
        .map_err(|e| PyValueError::new_err(format!("invalid stage config JSON: {e}")))?;

    if cfg.turns.is_empty() && cfg.type_counts.is_none() {
        return Err(PyValueError::new_err("stage config has empty `turns`"));
    }

    // Parse turns supporting both `["vo", "da", ...]` + `mults: {vo, da, vi}` and `[{"type": "vo", "mult": 2.0}]`.
    let mut mult_by_type: HashMap<&str, f64> = HashMap::new();
    for ty in ["vo", "da", "vi"] {
        if let Some(&m) = cfg.mults.get(ty) {
            if m > 0.0 {
                mult_by_type.insert(ty, m);
            }
        }
    }

    let mut raw_types: Vec<Option<TurnType>> = Vec::with_capacity(cfg.turns.len());
    let mut explicit_mults: Vec<Option<f64>> = Vec::with_capacity(cfg.turns.len());
    for item in &cfg.turns {
        if let Some(s) = item.as_str() {
            raw_types.push(parse_turn_type(s));
            explicit_mults.push(None);
        } else if let Some(obj) = item.as_object() {
            let ty = obj.get("type").and_then(|v| v.as_str()).unwrap_or("");
            let m = obj.get("mult").and_then(|v| v.as_f64()).filter(|&x| x > 0.0);
            if let (Some(tt), Some(mv)) = (parse_turn_type(ty), m) {
                mult_by_type.entry(tt.as_str()).or_insert(mv);
            }
            raw_types.push(parse_turn_type(ty));
            explicit_mults.push(m);
        } else {
            return Err(PyValueError::new_err("invalid turn entry in stage config"));
        }
    }

    let mean_known = if mult_by_type.is_empty() {
        1.0
    } else {
        mult_by_type.values().sum::<f64>() / mult_by_type.len() as f64
    };
    let mut mults = Vec::with_capacity(cfg.turns.len());
    let mut turn_types = Vec::with_capacity(cfg.turns.len());
    let mut all_typed = !cfg.turns.is_empty();
    for (tt_opt, em) in raw_types.into_iter().zip(explicit_mults) {
        let mv = match (em, tt_opt) {
            (Some(v), _) => v,
            (None, Some(tt)) => *mult_by_type.get(tt.as_str()).unwrap_or(&mean_known),
            (None, None) => mean_known,
        };
        mults.push(mv);
        if let Some(tt) = tt_opt {
            turn_types.push(tt);
        } else {
            all_typed = false;
        }
    }
    if !all_typed {
        turn_types.clear();
    }
    let mult_arr = [
        *mult_by_type.get("vo").unwrap_or(&mean_known),
        *mult_by_type.get("da").unwrap_or(&mean_known),
        *mult_by_type.get("vi").unwrap_or(&mean_known),
    ];
    let active_type_counts = if all_typed { None } else { cfg.type_counts };

    let mut events = BTreeMap::new();
    let mut items = Vec::new();
    let mut custom_cards: BTreeMap<String, Card> = BTreeMap::new();
    let mut instances = BTreeMap::new();
    if let Some(r) = cfg.rules {
        instances = r.custom_instances;
        for (k, effs) in r.events {
            let turn: usize = k
                .parse()
                .map_err(|_| PyValueError::new_err(format!("invalid event turn key `{k}`")))?;
            events.insert(turn, effs);
        }
        items = r.items;
        for (name, rule) in r.custom {
            custom_cards.insert(name.clone(), rule.to_card(name));
        }
    }

    let mut deck = Vec::with_capacity(cfg.deck.len());
    for name in &cfg.deck {
        let card = custom_cards
            .get(name)
            .or_else(|| lib.get(name))
            .ok_or_else(|| PyValueError::new_err(format!("unknown card in deck: `{name}`")))?;
        deck.push(card.clone());
    }

    let edits = gk_produce::pick::instances::compile_instances(&cfg.deck, &custom_cards, &instances)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    for (index, card) in edits {
        deck[index] = card;
    }
    let setup = StageSetup {
        mults,
        turn_types,
        stamina: if cfg.stamina > 0 { cfg.stamina } else { 30 },
        max_stamina: cfg.max_stamina.filter(|&x| x > 0),
        extra_draw: cfg.extra_draw,
        events,
        items,
        type_counts: active_type_counts,
        mult_by_type: mult_arr,
    };
    Ok((deck, custom_cards, setup))
}

#[derive(Debug, Serialize, Deserialize)]
struct StateSnapshot {
    #[serde(default)]
    card_names: Vec<String>,
    /// Optional per-instance card rule overrides (index in `card_names` -> `CardRule`).
    #[serde(default)]
    card_overrides: HashMap<usize, CardRule>,
    #[serde(default)]
    mods: Vec<[i32; 4]>,
    #[serde(default)]
    deck: Vec<usize>,
    #[serde(default)]
    hand: Vec<usize>,
    #[serde(default)]
    discard: Vec<usize>,
    #[serde(default)]
    removed: Vec<usize>,
    #[serde(default)]
    held: Vec<usize>,

    turn: usize,
    max_turns: usize,
    mults: Vec<f64>,
    #[serde(default)]
    turn_types: Vec<String>,

    score: i64,
    stamina: i32,
    max_stamina: i32,
    genki: i32,
    impression: i32,
    focus: i32,
    motivation: i32,
    good: i32,
    perfect: i32,
    fullpower: i32,
    #[serde(default)]
    fullpower_total: i32,
    enthusiasm: i32,
    #[serde(default)]
    consumed_genki: i32,
    #[serde(default)]
    consumed_impression: i32,
    #[serde(default)]
    consumed_stamina: i32,

    #[serde(default)]
    stance: String,
    #[serde(default)]
    stance_level: u8,
    #[serde(default)]
    stance_counts: HashMap<String, u16>,
    #[serde(default)]
    stance_changes: u16,

    #[serde(default)]
    tbuff: HashMap<String, i32>,
    #[serde(default)]
    cost_cut: i32,
    #[serde(default)]
    debuff_immune: i32,
    #[serde(default)]
    debuff_order: Vec<String>,
    #[serde(default)]
    pct: HashMap<String, Vec<(f64, Option<i32>)>>,
    #[serde(default)]
    fresh: Vec<String>,
    #[serde(default)]
    unfresh: bool,
    #[serde(default)]
    whim: Vec<(usize, i32)>,

    plays_left: i32,
    #[serde(default)]
    cards_used: i32,
    #[serde(default)]
    turn_uses: i32,
    #[serde(default)]
    turn_active_uses: i32,
    #[serde(default)]
    turn_mental_uses: i32,

    #[serde(default)]
    delayed: Vec<(usize, bool, Vec<Effect>)>,
    #[serde(default)]
    triggers: Option<Vec<TriggerSnapshot>>,
    #[serde(default)]
    repeat: Vec<(i32, bool, i32, Option<i32>, String)>,
    #[serde(default)]
    next_cost: Option<(i32, i32)>,
    #[serde(default)]
    next_cost_filter: String,

    #[serde(default)]
    turn_over: bool,
    #[serde(default)]
    done: bool,
    #[serde(default)]
    trouble: i32,
    #[serde(default)]
    last_type: String,
    #[serde(default)]
    extra_draw: i32,
    #[serde(default)]
    meta: serde_json::Value,
    #[serde(default)]
    meta_half: usize,
    #[serde(default)]
    known: usize,
    #[serde(default)]
    reshuffle_u: Vec<(f64, f64)>,
    #[serde(default)]
    reshuffle_pos: usize,
    #[serde(default)]
    drinks: Vec<Option<String>>,
    #[serde(default)]
    is_lesson: bool,
    #[serde(default)]
    clear_score: Option<i64>,
    #[serde(default)]
    perfect_score: Option<i64>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    skipped: BTreeMap<String, u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    utility: Option<BattleUtility>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    support_upgrades: Vec<SupportUpgrade>,
    #[serde(default)]
    support_spent: (usize, u32),
}

#[derive(Debug, Serialize, Deserialize)]
struct TriggerSnapshot {
    trigger: TriggerData,
    left: Option<i32>,
    expiry: Option<usize>,
    #[serde(default)]
    count: i32,
    owner: Option<usize>,
    #[serde(default)]
    per_turn: Option<i32>,
    #[serde(default)]
    fired_this_turn: i32,
    #[serde(default)]
    replay_self: bool,
}

#[derive(Debug, Deserialize)]
struct DrinkSlotSpec {
    name: String,
    #[serde(default)]
    rule: Option<DrinkRule>,
}

fn parse_drink_slots(
    drink_lib: &BTreeMap<String, Drink>,
    drinks_json: &str,
) -> PyResult<Vec<Option<Arc<Drink>>>> {
    let raw: Vec<Option<DrinkSlotSpec>> = serde_json::from_str(drinks_json)
        .map_err(|e| PyValueError::new_err(format!("invalid drinks_json: {e}")))?;
    let mut slots = Vec::with_capacity(raw.len());
    for slot in raw {
        match slot {
            None => slots.push(None),
            Some(spec) => {
                let d = if let Some(rule) = spec.rule {
                    rule.to_drink(spec.name)
                } else {
                    drink_lib
                        .get(&spec.name)
                        .ok_or_else(|| {
                            PyValueError::new_err(format!("unknown drink: `{}`", spec.name))
                        })?
                        .clone()
                };
                slots.push(Some(Arc::new(d)));
            }
        }
    }
    Ok(slots)
}

fn py_to_option_key(obj: &Bound<'_, PyAny>) -> PyResult<OptionKey> {
    if obj.is_none() {
        return Ok(OptionKey::None);
    }
    if let Ok((name, (param, times, cost, genki))) =
        obj.extract::<(String, (i32, i32, i32, i32))>()
    {
        return Ok(OptionKey::Card {
            name,
            mods: CardMods {
                param,
                times,
                cost,
                genki,
            },
        });
    }
    Err(PyValueError::new_err(
        "option key must be None or (name, (param, times, cost, genki))",
    ))
}

fn forced_choice_to_py<'py>(py: Python<'py>, fc: &ForcedChoice) -> PyResult<Py<PyAny>> {
    match fc {
        ForcedChoice::None => Ok(py.None()),
        ForcedChoice::Name(name) => Ok(name.as_str().into_pyobject(py)?.into_any().unbind()),
        ForcedChoice::Exact(ok) => option_key_to_py(py, ok),
    }
}

fn resolve_card_id(
    state: &mut State,
    lib: &PyLibrary,
    name: &str,
    rule_json: Option<&str>,
) -> PyResult<gk_exam::CardId> {
    if let Some(rj) = rule_json {
        let rule: CardRule = serde_json::from_str(rj)
            .map_err(|e| PyValueError::new_err(format!("invalid card rule JSON: {e}")))?;
        let card = rule.to_card(name.to_string());
        if let Some(existing) = state.pool.id_by_name(name) {
            if state.pool.get(existing) == &card {
                return Ok(existing);
            }
        }
        return Ok(Arc::make_mut(&mut state.pool).add_card(card));
    }
    if name == "眠気" {
        return Ok(state.pool.sleepy_id());
    }
    if let Some(existing) = state.pool.id_by_name(name) {
        return Ok(existing);
    }
    if let Some(card) = lib.cards.get(name) {
        return Ok(Arc::make_mut(&mut state.pool).add_card(card.clone()));
    }
    Err(PyValueError::new_err(format!("unknown card: `{name}`")))
}

fn parse_meta_phase(v: &serde_json::Value) -> MetaPhase {
    if let Some(s) = v.as_str() {
        return match s {
            "prep" | "1" => MetaPhase::Prep,
            "show" | "2" => MetaPhase::Show,
            _ => MetaPhase::None,
        };
    }
    if let Some(n) = v.as_i64() {
        return match n {
            1 => MetaPhase::Prep,
            2 => MetaPhase::Show,
            _ => MetaPhase::None,
        };
    }
    MetaPhase::None
}

fn build_state_from_snapshot(
    lib: &BTreeMap<String, Card>,
    drink_lib: &BTreeMap<String, Drink>,
    custom: &BTreeMap<String, Card>,
    snap: StateSnapshot,
) -> PyResult<State> {
    let mut deck_cards = Vec::with_capacity(snap.card_names.len());
    for (idx, name) in snap.card_names.iter().enumerate() {
        let c = if let Some(rule) = snap.card_overrides.get(&idx) {
            rule.clone().to_card(name.clone())
        } else if let Some(c) = custom.get(name) {
            c.clone()
        } else if name == "眠気" {
            gk_exam::sleepy_card()
        } else {
            lib.get(name)
                .ok_or_else(|| PyValueError::new_err(format!("unknown card in snapshot: `{name}`")))?
                .clone()
        };
        deck_cards.push(c);
    }
    let effective_lib;
    let pool_lib = if custom.is_empty() {
        lib
    } else {
        effective_lib = {
            let mut m = lib.clone();
            for (k, v) in custom {
                m.insert(k.clone(), v.clone());
            }
            m
        };
        &effective_lib
    };
    let (pool, card_ids) = CardPool::build(&deck_cards, pool_lib);
    let mut rng = Rng::seed_from_u64(0);
    let mut s = new_state_with_pool(
        Arc::new(pool),
        &card_ids,
        &snap.mults,
        snap.stamina,
        &mut rng,
        Some(snap.max_stamina),
        false,
    );

    if snap.mods.len() == s.mods.len() {
        for (dst, src) in s.mods.iter_mut().zip(&snap.mods) {
            *dst = CardMods {
                param: src[0],
                times: src[1],
                cost: src[2],
                genki: src[3],
            };
        }
    }
    s.deck = SmallVec::from_vec(snap.deck);
    s.hand = SmallVec::from_vec(snap.hand);
    s.discard = SmallVec::from_vec(snap.discard);
    s.removed = SmallVec::from_vec(snap.removed);
    s.held = SmallVec::from_vec(snap.held);
    s.turn = snap.turn;
    s.max_turns = snap.max_turns;
    s.turn_types = snap
        .turn_types
        .iter()
        .map(|t| parse_turn_type(t))
        .collect();
    s.score = snap.score;
    s.stamina = snap.stamina;
    s.max_stamina = snap.max_stamina;
    s.genki = snap.genki;
    s.impression = snap.impression;
    s.focus = snap.focus;
    s.motivation = snap.motivation;
    s.good = snap.good;
    s.perfect = snap.perfect;
    s.fullpower = snap.fullpower;
    s.fullpower_total = snap.fullpower_total;
    s.enthusiasm = snap.enthusiasm;
    s.consumed_genki = snap.consumed_genki;
    s.consumed_impression = snap.consumed_impression;
    s.consumed_stamina = snap.consumed_stamina;

    s.stance = parse_stance(&snap.stance);
    s.stance_level = snap.stance_level;
    for (k, v) in snap.stance_counts {
        if let Some(sk) = parse_stance(&k) {
            let idx = match sk {
                StanceKind::Strength => 0,
                StanceKind::Preserve => 1,
                StanceKind::Fullpower => 2,
                StanceKind::Leisure => 3,
            };
            s.stance_counts[idx] = v;
        }
    }
    s.stance_changes = snap.stance_changes;

    s.tbuff = [0; 15];
    s.no_tag_buffs.clear();
    for (k, v) in snap.tbuff {
        if let Some(tb) = TurnBuff::from_name(&k) {
            s.set_tbuff(tb, v);
        } else if let Some(tag) = k.strip_prefix("no_tag:") {
            s.no_tag_buffs.push((tag.to_string(), v));
        }
    }
    s.cost_cut = snap.cost_cut;
    s.debuff_immune = snap.debuff_immune;
    s.debuff_order = SmallVec::from_vec(snap.debuff_order);

    // Parse Python `s.fresh` entries: "good" / "perfect" / "impression", tbuff names, "no_tag:<t>", "pct:<key>:<idx>", "repeat:<idx>".
    s.fresh_res = 0;
    s.fresh_tbuff = 0;
    s.fresh_no_tag.clear();
    let mut fresh_pct: HashSet<(String, usize)> = HashSet::new();
    let mut fresh_repeat: HashSet<usize> = HashSet::new();
    for f in &snap.fresh {
        match f.as_str() {
            "good" => s.fresh_res |= FRESH_GOOD,
            "perfect" => s.fresh_res |= FRESH_PERFECT,
            "impression" => s.fresh_res |= FRESH_IMPRESSION,
            other => {
                if let Some(rest) = other.strip_prefix("pct:") {
                    if let Some((key, idx_str)) = rest.rsplit_once(':') {
                        if let Ok(idx) = idx_str.parse::<usize>() {
                            fresh_pct.insert((key.to_string(), idx));
                        }
                    }
                } else if let Some(idx_str) = other.strip_prefix("repeat:") {
                    if let Ok(idx) = idx_str.parse::<usize>() {
                        fresh_repeat.insert(idx);
                    }
                } else if let Some(tb) = TurnBuff::from_name(other) {
                    s.fresh_tbuff |= 1u16 << (tb as usize);
                } else if let Some(tag) = other.strip_prefix("no_tag:") {
                    s.fresh_no_tag.push(tag.to_string());
                }
            }
        }
    }

    s.pct.clear();
    for (k, entries) in snap.pct {
        if let Some(kind) = PctKind::from_name(&k) {
            for (idx, (val, turns)) in entries.into_iter().enumerate() {
                s.pct.push(PctEntry {
                    kind: kind.clone(),
                    value: val,
                    turns,
                    fresh: fresh_pct.contains(&(k.clone(), idx)),
                });
            }
        }
    }
    s.unfresh = snap.unfresh;
    s.whim = SmallVec::from_vec(snap.whim);

    s.plays_left = snap.plays_left;
    s.cards_used = snap.cards_used;
    s.turn_uses = snap.turn_uses;
    s.turn_active_uses = snap.turn_active_uses;
    s.turn_mental_uses = snap.turn_mental_uses;

    s.delayed = snap
        .delayed
        .into_iter()
        .map(|(at_turn, at_end, effs)| DelayedEntry {
            at_turn,
            at_end,
            effects: Arc::from(effs),
        })
        .collect();

    if let Some(triggers) = snap.triggers {
        s.triggers.clear();
        let mut next_id = 1u64;
        for ts in triggers {
            s.triggers.push(TriggerEntry {
                id: next_id,
                trigger: Arc::new(ts.trigger),
                left: ts.left,
                expiry: ts.expiry,
                count: ts.count,
                owner: ts.owner,
                per_turn: ts.per_turn,
                fired_this_turn: ts.fired_this_turn,
                replay_self: ts.replay_self,
            });
            next_id += 1;
        }
        s.next_trigger_id = next_id;
    }

    s.repeat = snap
        .repeat
        .into_iter()
        .enumerate()
        .map(|(idx, (n, active_only, uses, turns, filter))| RepeatEntry {
            n,
            active_only,
            uses,
            turns,
            fresh: fresh_repeat.contains(&idx),
            filter,
        })
        .collect();
    s.next_cost = snap.next_cost;
    s.next_cost_filter = snap.next_cost_filter;
    s.turn_over = snap.turn_over;
    s.done = snap.done;
    s.trouble = snap.trouble;
    s.last_type = parse_card_type(&snap.last_type);
    s.extra_draw = snap.extra_draw;
    s.meta = parse_meta_phase(&snap.meta);
    s.meta_half = snap.meta_half;
    s.known = snap.known;
    s.reshuffle_u = if snap.reshuffle_u.is_empty() {
        None
    } else {
        Some(Arc::from(snap.reshuffle_u.into_boxed_slice()))
    };
    s.reshuffle_pos = snap.reshuffle_pos;
    if !snap.drinks.is_empty() {
        let mut slots = Vec::with_capacity(snap.drinks.len());
        for slot in snap.drinks {
            match slot {
                Some(name) => {
                    let d = drink_lib.get(&name).ok_or_else(|| {
                        PyValueError::new_err(format!("unknown drink in snapshot: `{name}`"))
                    })?;
                    slots.push(Some(Arc::new(d.clone())));
                }
                None => slots.push(None),
            }
        }
        s.set_drink_slots(slots);
    }
    s.clear_score = snap.clear_score;
    s.perfect_score = snap.perfect_score;
    s.is_lesson = snap.is_lesson || snap.clear_score.is_some() || snap.perfect_score.is_some();
    s.skipped = snap.skipped;
    s.set_utility(snap.utility);
    if !snap.support_upgrades.is_empty() {
        s.set_support_upgrades(&snap.support_upgrades);
        s.support_spent = snap.support_spent;
    }
    Ok(s)
}

fn card_to_rule_snapshot(c: &Card) -> CardRule {
    let mut flags = Vec::new();
    if c.once {
        flags.push(CardFlag::Once);
    }
    if c.unique {
        flags.push(CardFlag::Unique);
    }
    if c.start_in_hand {
        flags.push(CardFlag::StartInHand);
    }
    let search_tag = if c.tags.contains("idol-unique") {
        "idol-unique".to_string()
    } else {
        String::new()
    };
    CardRule {
        search_tag,
        plan: c.plan.clone(),
        card_type: c.card_type,
        rarity: c.rarity.clone(),
        upgraded: c.upgraded,
        cost: Cost {
            stamina: c.cost,
            direct: c.direct,
            resources: c.res_costs.iter().copied().collect(),
        },
        flags,
        use_if: c.conds.clone(),
        rules: c.effects.clone(),
        rule_text: None,
        source_text: c.lines.clone(),
        status: None,
        icon: None,
        alias_of: None,
    }
}

fn state_to_snapshot(lib: &BTreeMap<String, Card>, s: &State) -> StateSnapshot {
    const ALL_TBUFFS: [TurnBuff; 15] = [
        TurnBuff::HalfCost,
        TurnBuff::DoubleCost,
        TurnBuff::NoGenki,
        TurnBuff::NoHeal,
        TurnBuff::StanceLock,
        TurnBuff::Pride,
        TurnBuff::EnthusiasmExtend,
        TurnBuff::NoActive,
        TurnBuff::NoMental,
        TurnBuff::NoCard,
        TurnBuff::Bad,
        TurnBuff::Anxiety,
        TurnBuff::Whim,
        TurnBuff::Slump,
        TurnBuff::ResCostUp,
    ];
    let mut card_names = Vec::with_capacity(s.cards.len());
    let mut card_overrides = HashMap::new();
    let sleepy = sleepy_card();
    for (idx, &cid) in s.cards.iter().enumerate() {
        let c = s.pool.get(cid);
        card_names.push(c.name.clone());
        let matches_base = if c.name == "眠気" && *c == sleepy {
            true
        } else {
            lib.get(&c.name).is_some_and(|base| base == c)
        };
        if !matches_base {
            card_overrides.insert(idx, card_to_rule_snapshot(c));
        }
    }

    let mut stance_counts = HashMap::new();
    for (name, count) in [
        ("strength", s.stance_counts[0]),
        ("preserve", s.stance_counts[1]),
        ("fullpower", s.stance_counts[2]),
        ("leisure", s.stance_counts[3]),
    ] {
        if count > 0 {
            stance_counts.insert(name.to_string(), count);
        }
    }

    let mut tbuff = HashMap::new();
    for tb in ALL_TBUFFS {
        let v = s.tbuff(tb);
        if v != 0 {
            tbuff.insert(tb.as_str().to_string(), v);
        }
    }
    for (tag, v) in &s.no_tag_buffs {
        if *v != 0 {
            tbuff.insert(format!("no_tag:{tag}"), *v);
        }
    }

    let mut fresh = Vec::new();
    if s.fresh_res & FRESH_GOOD != 0 {
        fresh.push("good".to_string());
    }
    if s.fresh_res & FRESH_PERFECT != 0 {
        fresh.push("perfect".to_string());
    }
    if s.fresh_res & FRESH_IMPRESSION != 0 {
        fresh.push("impression".to_string());
    }
    for tb in ALL_TBUFFS {
        if s.fresh_tbuff & (1u16 << (tb as usize)) != 0 {
            fresh.push(tb.as_str().to_string());
        }
    }
    for tag in &s.fresh_no_tag {
        fresh.push(format!("no_tag:{tag}"));
    }

    let mut pct: HashMap<String, Vec<(f64, Option<i32>)>> = HashMap::new();
    for e in &s.pct {
        let name = e.kind.to_name();
        let vec = pct.entry(name.clone()).or_default();
        let idx = vec.len();
        vec.push((e.value, e.turns));
        if e.fresh {
            fresh.push(format!("pct:{name}:{idx}"));
        }
    }
    for (idx, r) in s.repeat.iter().enumerate() {
        if r.fresh {
            fresh.push(format!("repeat:{idx}"));
        }
    }

    let triggers = s
        .triggers
        .iter()
        .map(|t| TriggerSnapshot {
            trigger: (*t.trigger).clone(),
            left: t.left,
            expiry: t.expiry,
            count: t.count,
            owner: t.owner,
            per_turn: t.per_turn,
            fired_this_turn: t.fired_this_turn,
            replay_self: t.replay_self,
        })
        .collect();

    StateSnapshot {
        card_names,
        card_overrides,
        mods: s.mods.iter().map(|m| [m.param, m.times, m.cost, m.genki]).collect(),
        deck: s.deck.to_vec(),
        hand: s.hand.to_vec(),
        discard: s.discard.to_vec(),
        removed: s.removed.to_vec(),
        held: s.held.to_vec(),
        turn: s.turn,
        max_turns: s.max_turns,
        mults: s.mults.to_vec(),
        turn_types: s
            .turn_types
            .iter()
            .map(|t| t.map(|x| x.as_str().to_string()).unwrap_or_default())
            .collect(),
        score: s.score,
        stamina: s.stamina,
        max_stamina: s.max_stamina,
        genki: s.genki,
        impression: s.impression,
        focus: s.focus,
        motivation: s.motivation,
        good: s.good,
        perfect: s.perfect,
        fullpower: s.fullpower,
        fullpower_total: s.fullpower_total,
        enthusiasm: s.enthusiasm,
        consumed_genki: s.consumed_genki,
        consumed_impression: s.consumed_impression,
        consumed_stamina: s.consumed_stamina,
        stance: s.stance.map(|x| x.as_str().to_string()).unwrap_or_default(),
        stance_level: s.stance_level,
        stance_counts,
        stance_changes: s.stance_changes,
        tbuff,
        cost_cut: s.cost_cut,
        debuff_immune: s.debuff_immune,
        debuff_order: s.debuff_order.to_vec(),
        pct,
        fresh,
        unfresh: s.unfresh,
        whim: s.whim.to_vec(),
        plays_left: s.plays_left,
        cards_used: s.cards_used,
        turn_uses: s.turn_uses,
        turn_active_uses: s.turn_active_uses,
        turn_mental_uses: s.turn_mental_uses,
        delayed: s
            .delayed
            .iter()
            .map(|d| (d.at_turn, d.at_end, d.effects.to_vec()))
            .collect(),
        triggers: Some(triggers),
        repeat: s
            .repeat
            .iter()
            .map(|r| (r.n, r.active_only, r.uses, r.turns, r.filter.clone()))
            .collect(),
        next_cost: s.next_cost,
        next_cost_filter: s.next_cost_filter.clone(),
        turn_over: s.turn_over,
        done: s.done,
        trouble: s.trouble,
        last_type: s.last_type.map(|x| x.as_str().to_string()).unwrap_or_default(),
        extra_draw: s.extra_draw,
        meta: serde_json::json!(s.meta as u8),
        meta_half: s.meta_half,
        known: s.known,
        reshuffle_u: s
            .reshuffle_u
            .as_deref()
            .map(|u| u.to_vec())
            .unwrap_or_default(),
        reshuffle_pos: s.reshuffle_pos,
        drinks: s
            .drinks
            .iter()
            .map(|slot| slot.as_ref().map(|d| d.name.clone()))
            .collect(),
        is_lesson: s.is_lesson,
        clear_score: s.clear_score,
        perfect_score: s.perfect_score,
        skipped: s.skipped.clone(),
        utility: s.utility.as_deref().cloned(),
        support_upgrades: s
            .support_upgrades
            .as_deref()
            .map(|u| u.to_vec())
            .unwrap_or_default(),
        support_spent: s.support_spent,
    }
}

// ───────────────────────────── Python API ─────────────────────────────

/// Return the Rust core version string.
#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// Load `cards.json` (+ `overrides.json`) and `items.json` from `rules_dir`,
/// returning `(card_count, item_count)`.
#[pyfunction]
fn load_rules_summary(rules_dir: &str) -> PyResult<(usize, usize)> {
    let dir = Path::new(rules_dir);
    let cards = load_cards(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let items = load_item_db(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok((cards.len(), items.len()))
}

/// Loaded card & P-item rule library (`name -> Card` / `ItemRule`).
#[pyclass]
pub(crate) struct PyLibrary {
    pub(crate) cards: Arc<BTreeMap<String, Card>>,
    pub(crate) items: BTreeMap<String, ItemRule>,
    pub(crate) drinks: Arc<BTreeMap<String, Drink>>,
    pub(crate) catalog: Arc<gk_produce_ui::ScreenCatalog>,
    base_pool: Arc<CardPool>,
}

#[pymethods]
impl PyLibrary {
    #[staticmethod]
    fn from_dir(rules_dir: &str) -> PyResult<Self> {
        let dir = Path::new(rules_dir);
        let cards = load_cards(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let items = load_item_db(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let drinks = load_drinks(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let aliases = gk_rules::RuleAliases::load(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let catalog = Arc::new(
            gk_produce_ui::ScreenCatalog::from_rules(&cards, &drinks, &items).with_aliases(&aliases),
        );
        let base_pool = Arc::new(CardPool::from_lib(&cards));
        Ok(Self {
            cards: Arc::new(cards),
            items,
            drinks: Arc::new(drinks),
            catalog,
            base_pool,
        })
    }

    fn __len__(&self) -> usize {
        self.cards.len()
    }

    fn item_count(&self) -> usize {
        self.items.len()
    }

    fn drink_count(&self) -> usize {
        self.drinks.len()
    }

    fn has_card(&self, name: &str) -> bool {
        self.cards.contains_key(name)
    }

    fn has_drink(&self, name: &str) -> bool {
        self.drinks.contains_key(name)
    }

    fn card_names(&self) -> Vec<String> {
        self.cards.keys().cloned().collect()
    }
}

static NEXT_DISTILL_MODEL_ID: std::sync::atomic::AtomicU64 =
    std::sync::atomic::AtomicU64::new(1);

/// Loaded distilled paired-Q or learned state-value neural model (`.npz` or `.json`).
#[pyclass]
pub(crate) struct PyDistillModel {
    pub(crate) id: u64,
    pub(crate) inner: Arc<DistillModel>,
}

#[pymethods]
impl PyDistillModel {
    #[staticmethod]
    fn load(path: &str) -> PyResult<Self> {
        let m = DistillModel::load(path).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let id = NEXT_DISTILL_MODEL_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        Ok(Self { id, inner: Arc::new(m) })
    }

    #[getter]
    fn is_qmode(&self) -> bool {
        self.inner.is_qmode()
    }

    #[getter]
    fn vocab_size(&self) -> usize {
        self.inner.vocab_size()
    }

    #[getter]
    fn n_dense(&self) -> usize {
        self.inner.n_dense()
    }

    #[getter]
    fn hidden_dims(&self) -> (usize, usize) {
        self.inner.hidden_dims()
    }

    #[getter]
    fn emb_dim(&self) -> usize {
        self.inner.emb_dim()
    }
}

/// Extract optional `plan_weights` from Python (`None`, `str` plan name, or `dict` of `PlanWeights`).
/// Fails closed with `PyValueError` on unknown fields, non-finite floats, or invalid types.
fn extract_plan_weights(
    py: Python<'_>,
    obj: Option<Bound<'_, PyAny>>,
) -> PyResult<Option<PlanWeights>> {
    let Some(val) = obj else {
        return Ok(None);
    };
    if val.is_none() {
        return Ok(None);
    }
    if let Ok(s) = val.extract::<String>() {
        return match s.as_str() {
            "" | "センス" | "sense" | "センス-timed" | "sense-timed" | "ロジック" | "logic"
            | "アノマリー" | "anomaly" => Ok(Some(PlanWeights::for_plan(&s))),
            _ => Err(PyValueError::new_err(format!("unknown plan weights: {s:?}"))),
        };
    }
    if val.is_instance_of::<PyDict>() {
        let json_mod = py.import("json")?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("allow_nan", false)?;
        let dumped: String = json_mod
            .call_method("dumps", (val,), Some(&kwargs))
            .map_err(|e| PyValueError::new_err(format!("invalid plan_weights dict: {e}")))?
            .extract()?;
        let weights: PlanWeights = serde_json::from_str(&dumped)
            .map_err(|e| PyValueError::new_err(format!("invalid plan_weights: {e}")))?;
        return Ok(Some(weights));
    }
    Err(PyValueError::new_err(
        "plan_weights must be str, dict, or None",
    ))
}

/// Stateful Rust exam battle simulator & CRN search handle exposed to Python.
#[pyclass]
struct PyExam {
    state: State,
    rng: Rng,
}

impl PyExam {
    fn resolve_objective(
        &self,
        objective: Option<&str>,
        target: Option<f64>,
    ) -> PyResult<Objective> {
        let eff_obj = objective.or(if self.state.is_lesson && target.is_none() {
            Some("lesson")
        } else {
            None
        });
        Objective::from_name(eff_obj, target).map_err(PyValueError::new_err)
    }

    fn state_with_utility(&self, battle_utility: Option<&Bound<'_, PyDict>>) -> PyResult<State> {
        let mut state_clone = self.state.clone();
        if let Some(bu_dict) = battle_utility {
            state_clone.set_utility(Some(parse_battle_utility_py(bu_dict)?));
        }
        Ok(state_clone)
    }
}

#[pymethods]
impl PyExam {
    #[new]
    #[pyo3(signature = (lib, deck_names, turns, stamina, seed=0, max_stamina=None, start=true, custom_cards_json=None))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        lib: &PyLibrary,
        deck_names: Vec<String>,
        turns: Vec<f64>,
        stamina: i32,
        seed: u64,
        max_stamina: Option<i32>,
        start: bool,
        custom_cards_json: Option<&str>,
    ) -> PyResult<Self> {
        let custom: BTreeMap<String, Card> = match custom_cards_json {
            Some(js) => {
                let raw: BTreeMap<String, CardRule> = serde_json::from_str(js)
                    .map_err(|e| PyValueError::new_err(format!("invalid custom_cards_json: {e}")))?;
                raw.into_iter()
                    .map(|(n, r)| (n.clone(), r.to_card(n)))
                    .collect()
            }
            None => BTreeMap::new(),
        };
        let mut deck = Vec::with_capacity(deck_names.len());
        for name in &deck_names {
            let card = custom
                .get(name)
                .or_else(|| lib.cards.get(name))
                .ok_or_else(|| PyValueError::new_err(format!("unknown card: {name}")))?;
            deck.push(card.clone());
        }
        let mut rng = Rng::seed_from_u64(seed);
        let state = new_state(
            &deck,
            &turns,
            stamina,
            &mut rng,
            max_stamina,
            Some(&lib.cards),
            start,
        );
        Ok(Self { state, rng })
    }

    /// Rule-derived Logic specialty (`"impression"`, `"motivation"`, or `"mixed"`).
    fn logic_specialty(&self) -> &'static str {
        infer_logic_specialty_for_state(&self.state).as_str()
    }

    /// True when this battle defaults to pure-heuristic rollouts (`weights_for`)
    /// rather than an optional distilled model.
    fn should_use_heuristic(&self) -> bool {
        should_use_heuristic_for_state(&self.state)
    }

    /// Construct a turn-1 battle state directly from a compiled stage config JSON string
    /// (supports both `gbench.convert` configs and `data/road/stages/*.json`).
    #[staticmethod]
    #[pyo3(signature = (lib, config_json, seed=0))]
    fn from_stage_json(lib: &PyLibrary, config_json: &str, seed: u64) -> PyResult<Self> {
        let (deck, _custom, setup) = parse_stage_json(config_json, &lib.cards)?;
        let mut rng = Rng::seed_from_u64(seed);
        let mut state = new_state(
            &deck,
            &setup.mults,
            setup.stamina,
            &mut rng,
            setup.max_stamina,
            Some(&lib.cards),
            false,
        );
        add_stage(
            &mut state,
            &setup.events,
            &setup.items,
            if setup.turn_types.is_empty() {
                None
            } else {
                Some(&setup.turn_types)
            },
            setup.extra_draw,
            0,
        );
        begin(&mut state, &mut rng);
        Ok(Self { state, rng })
    }

    /// Construct a `PyExam` from a JSON state snapshot mirroring Python `sim.State`.
    #[staticmethod]
    #[pyo3(signature = (lib, snapshot_json, custom_cards_json=None, seed=0))]
    fn from_snapshot(
        lib: &PyLibrary,
        snapshot_json: &str,
        custom_cards_json: Option<&str>,
        seed: u64,
    ) -> PyResult<Self> {
        let custom: BTreeMap<String, Card> = match custom_cards_json {
            Some(js) => {
                let raw: BTreeMap<String, CardRule> = serde_json::from_str(js)
                    .map_err(|e| PyValueError::new_err(format!("invalid custom_cards_json: {e}")))?;
                raw.into_iter()
                    .map(|(n, r)| (n.clone(), r.to_card(n)))
                    .collect()
            }
            None => BTreeMap::new(),
        };
        let snap: StateSnapshot = serde_json::from_str(snapshot_json)
            .map_err(|e| PyValueError::new_err(format!("invalid snapshot_json: {e}")))?;
        let state = build_state_from_snapshot(&lib.cards, &lib.drinks, &custom, snap)?;
        Ok(Self {
            state,
            rng: Rng::seed_from_u64(seed),
        })
    }

    /// Serialize the full `State` to a JSON snapshot suitable for `PyExam.from_snapshot`.
    fn to_snapshot_json(&self, lib: &PyLibrary) -> PyResult<String> {
        let snap = state_to_snapshot(&lib.cards, &self.state);
        serde_json::to_string(&snap)
            .map_err(|e| PyValueError::new_err(format!("failed to serialize snapshot: {e}")))
    }

    /// Construct an empty `PyExam` (0 cards, 0 turns, 0 stamina) for bare `State.__new__`.
    #[staticmethod]
    fn blank() -> Self {
        let mut rng = Rng::seed_from_u64(0);
        let pool = Arc::new(CardPool::from_lib(&BTreeMap::new()));
        let state = new_state_with_pool(pool, &[], &[], 0, &mut rng, Some(0), false);
        Self { state, rng }
    }

    /// Construct a `PyExam` directly from Python `sim.new_state` arguments without a JSON state snapshot.
    #[staticmethod]
    #[pyo3(signature = (
        lib,
        deck_names,
        turns,
        stamina,
        seed=0,
        max_stamina=None,
        start=true,
        use_base_lib=false,
        deck_overrides_json=None,
        custom_lib_json=None,
        drinks_json=None,
        is_lesson=false,
        clear_score=None,
        perfect_score=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn create(
        lib: &PyLibrary,
        deck_names: Vec<String>,
        turns: Vec<f64>,
        stamina: i32,
        seed: u64,
        max_stamina: Option<i32>,
        start: bool,
        use_base_lib: bool,
        deck_overrides_json: Option<&str>,
        custom_lib_json: Option<&str>,
        drinks_json: Option<&str>,
        is_lesson: bool,
        clear_score: Option<i64>,
        perfect_score: Option<i64>,
    ) -> PyResult<Self> {
        let mut rng = Rng::seed_from_u64(seed);
        let mut state = if use_base_lib && deck_overrides_json.is_none() && custom_lib_json.is_none()
        {
            let mut deck_ids = Vec::with_capacity(deck_names.len());
            let mut all_found = true;
            for name in &deck_names {
                if let Some(cid) = lib.base_pool.id_by_name(name) {
                    deck_ids.push(cid);
                } else {
                    all_found = false;
                    break;
                }
            }
            if all_found {
                new_state_with_pool(
                    Arc::clone(&lib.base_pool),
                    &deck_ids,
                    &turns,
                    stamina,
                    &mut rng,
                    max_stamina,
                    false,
                )
            } else {
                return Err(PyValueError::new_err(
                    "unknown card in deck_names without override",
                ));
            }
        } else {
            let overrides: HashMap<usize, CardRule> = match deck_overrides_json {
                Some(js) => serde_json::from_str(js).map_err(|e| {
                    PyValueError::new_err(format!("invalid deck_overrides_json: {e}"))
                })?,
                None => HashMap::new(),
            };
            let custom_lib: BTreeMap<String, Card> = match custom_lib_json {
                Some(js) => {
                    let raw: BTreeMap<String, CardRule> = serde_json::from_str(js).map_err(|e| {
                        PyValueError::new_err(format!("invalid custom_lib_json: {e}"))
                    })?;
                    raw.into_iter()
                        .map(|(n, r)| (n.clone(), r.to_card(n)))
                        .collect()
                }
                None => BTreeMap::new(),
            };
            let mut deck_cards = Vec::with_capacity(deck_names.len());
            for (idx, name) in deck_names.iter().enumerate() {
                let c = if let Some(rule) = overrides.get(&idx) {
                    rule.to_card(name.clone())
                } else if let Some(c) = custom_lib.get(name) {
                    c.clone()
                } else if name == "眠気" {
                    sleepy_card()
                } else if let Some(c) = lib.cards.get(name) {
                    c.clone()
                } else {
                    return Err(PyValueError::new_err(format!("unknown card in deck: `{name}`")));
                };
                deck_cards.push(c);
            }
            let (pool, deck_ids) = if use_base_lib {
                if custom_lib.is_empty() {
                    let mut p = (*lib.base_pool).clone();
                    let ids: Vec<_> = deck_cards.into_iter().map(|c| p.add_card(c)).collect();
                    (p, ids)
                } else {
                    let mut merged = (*lib.cards).clone();
                    for (k, v) in custom_lib {
                        merged.insert(k, v);
                    }
                    CardPool::build(&deck_cards, &merged)
                }
            } else {
                CardPool::build(&deck_cards, &custom_lib)
            };
            new_state_with_pool(
                Arc::new(pool),
                &deck_ids,
                &turns,
                stamina,
                &mut rng,
                max_stamina,
                false,
            )
        };

        if let Some(dj) = drinks_json {
            let slots = parse_drink_slots(&lib.drinks, dj)?;
            state.set_drink_slots(slots);
        }
        state.clear_score = clear_score;
        state.perfect_score = perfect_score;
        state.is_lesson = is_lesson;
        if start {
            begin(&mut state, &mut rng);
        }
        Ok(Self { state, rng })
    }

    /// Install stage events, P items, turn types, and extra draw onto this state (`sim.add_stage`).
    #[pyo3(signature = (events_json, items_json, turn_types=None, extra_draw=0, now=0))]
    fn add_stage(
        &mut self,
        events_json: &str,
        items_json: &str,
        turn_types: Option<Vec<String>>,
        extra_draw: i32,
        now: usize,
    ) -> PyResult<()> {
        let raw_events: BTreeMap<String, Vec<Effect>> = serde_json::from_str(events_json)
            .map_err(|e| PyValueError::new_err(format!("invalid events_json: {e}")))?;
        let mut events = BTreeMap::new();
        for (k, v) in raw_events {
            let t: usize = k
                .parse()
                .map_err(|_| PyValueError::new_err(format!("invalid turn key `{k}`")))?;
            events.insert(t, v);
        }
        let items: Vec<Vec<Effect>> = serde_json::from_str(items_json)
            .map_err(|e| PyValueError::new_err(format!("invalid items_json: {e}")))?;
        let parsed_types: Option<Vec<Option<TurnType>>> =
            turn_types.map(|ts| ts.iter().map(|t| parse_turn_type(t)).collect());
        add_stage_opt(
            &mut self.state,
            &events,
            &items,
            parsed_types.as_deref(),
            extra_draw,
            now,
        );
        Ok(())
    }

    /// Start turn 1 on a state created with `start=False` after calling `add_stage`.
    fn begin(&mut self) {
        begin(&mut self.state, &mut self.rng);
    }

    fn begin_seeded(&mut self, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        begin(&mut self.state, &mut r);
    }

    // ── Getters & Setters ──

    #[getter]
    fn score(&self) -> i64 {
        self.state.score
    }

    #[setter]
    fn set_score(&mut self, v: i64) {
        self.state.score = v;
    }

    #[getter]
    fn stamina(&self) -> i32 {
        self.state.stamina
    }

    #[setter]
    fn set_stamina(&mut self, v: i32) {
        self.state.stamina = v;
    }

    #[getter]
    fn max_stamina(&self) -> i32 {
        self.state.max_stamina
    }

    #[setter]
    fn set_max_stamina(&mut self, v: i32) {
        self.state.max_stamina = v;
    }

    #[getter]
    fn genki(&self) -> i32 {
        self.state.genki
    }

    #[setter]
    fn set_genki(&mut self, v: i32) {
        self.state.genki = v;
    }

    #[getter]
    fn impression(&self) -> i32 {
        self.state.impression
    }

    #[setter]
    fn set_impression(&mut self, v: i32) {
        self.state.impression = v;
    }

    #[getter]
    fn focus(&self) -> i32 {
        self.state.focus
    }

    #[setter]
    fn set_focus(&mut self, v: i32) {
        self.state.focus = v;
    }

    #[getter]
    fn motivation(&self) -> i32 {
        self.state.motivation
    }

    #[setter]
    fn set_motivation(&mut self, v: i32) {
        self.state.motivation = v;
    }

    #[getter]
    fn good(&self) -> i32 {
        self.state.good
    }

    #[setter]
    fn set_good(&mut self, v: i32) {
        self.state.good = v;
    }

    #[getter]
    fn perfect(&self) -> i32 {
        self.state.perfect
    }

    #[setter]
    fn set_perfect(&mut self, v: i32) {
        self.state.perfect = v;
    }

    #[getter]
    fn fullpower(&self) -> i32 {
        self.state.fullpower
    }

    #[setter]
    fn set_fullpower(&mut self, v: i32) {
        self.state.fullpower = v;
    }

    #[getter]
    fn fullpower_total(&self) -> i32 {
        self.state.fullpower_total
    }

    #[setter]
    fn set_fullpower_total(&mut self, v: i32) {
        self.state.fullpower_total = v;
    }

    #[getter]
    fn enthusiasm(&self) -> i32 {
        self.state.enthusiasm
    }

    #[setter]
    fn set_enthusiasm(&mut self, v: i32) {
        self.state.enthusiasm = v;
    }

    #[getter]
    fn consumed_genki(&self) -> i32 {
        self.state.consumed_genki
    }

    #[setter]
    fn set_consumed_genki(&mut self, v: i32) {
        self.state.consumed_genki = v;
    }

    #[getter]
    fn consumed_impression(&self) -> i32 {
        self.state.consumed_impression
    }

    #[setter]
    fn set_consumed_impression(&mut self, v: i32) {
        self.state.consumed_impression = v;
    }

    #[getter]
    fn consumed_stamina(&self) -> i32 {
        self.state.consumed_stamina
    }

    #[setter]
    fn set_consumed_stamina(&mut self, v: i32) {
        self.state.consumed_stamina = v;
    }

    #[getter]
    fn turn(&self) -> usize {
        self.state.turn
    }

    #[setter]
    fn set_turn(&mut self, v: usize) {
        self.state.turn = v;
    }

    #[getter]
    fn max_turns(&self) -> usize {
        self.state.max_turns
    }

    #[setter]
    fn set_max_turns(&mut self, v: usize) {
        self.state.max_turns = v;
    }

    #[getter]
    fn plays_left(&self) -> i32 {
        self.state.plays_left
    }

    #[setter]
    fn set_plays_left(&mut self, v: i32) {
        self.state.plays_left = v;
    }

    #[getter]
    fn cards_used(&self) -> i32 {
        self.state.cards_used
    }

    #[setter]
    fn set_cards_used(&mut self, v: i32) {
        self.state.cards_used = v;
    }

    #[getter]
    fn turn_uses(&self) -> i32 {
        self.state.turn_uses
    }

    #[setter]
    fn set_turn_uses(&mut self, v: i32) {
        self.state.turn_uses = v;
    }

    #[getter]
    fn turn_active_uses(&self) -> i32 {
        self.state.turn_active_uses
    }

    #[setter]
    fn set_turn_active_uses(&mut self, v: i32) {
        self.state.turn_active_uses = v;
    }

    #[getter]
    fn turn_mental_uses(&self) -> i32 {
        self.state.turn_mental_uses
    }

    #[setter]
    fn set_turn_mental_uses(&mut self, v: i32) {
        self.state.turn_mental_uses = v;
    }

    #[getter]
    fn turn_over(&self) -> bool {
        self.state.turn_over
    }

    #[setter]
    fn set_turn_over(&mut self, v: bool) {
        self.state.turn_over = v;
    }

    #[getter]
    fn done(&self) -> bool {
        self.state.done
    }

    #[setter]
    fn set_done(&mut self, v: bool) {
        self.state.done = v;
    }

    #[getter]
    fn trouble(&self) -> i32 {
        self.state.trouble
    }

    #[setter]
    fn set_trouble(&mut self, v: i32) {
        self.state.trouble = v;
    }

    #[getter]
    fn last_type(&self) -> &str {
        self.state.last_type.map(|t| t.as_str()).unwrap_or("")
    }

    #[setter]
    fn set_last_type(&mut self, v: &str) {
        self.state.last_type = parse_card_type(v);
    }

    #[getter]
    fn extra_draw(&self) -> i32 {
        self.state.extra_draw
    }

    #[setter]
    fn set_extra_draw(&mut self, v: i32) {
        self.state.extra_draw = v;
    }

    #[getter]
    fn cost_cut(&self) -> i32 {
        self.state.cost_cut
    }

    #[setter]
    fn set_cost_cut(&mut self, v: i32) {
        self.state.cost_cut = v;
    }

    #[getter]
    fn debuff_immune(&self) -> i32 {
        self.state.debuff_immune
    }

    #[setter]
    fn set_debuff_immune(&mut self, v: i32) {
        self.state.debuff_immune = v;
    }

    #[getter]
    fn known(&self) -> usize {
        self.state.known
    }

    #[setter(known)]
    fn set_known_prop(&mut self, known: usize) {
        self.state.known = known;
    }

    fn set_known(&mut self, known: usize) {
        self.state.known = known;
    }

    #[getter]
    fn reshuffle_pos(&self) -> usize {
        self.state.reshuffle_pos
    }

    #[setter]
    fn set_reshuffle_pos(&mut self, pos: usize) {
        self.state.reshuffle_pos = pos;
    }

    #[getter]
    fn reshuffle_u(&self) -> Vec<(f64, f64)> {
        self.state
            .reshuffle_u
            .as_ref()
            .map(|u| u.to_vec())
            .unwrap_or_default()
    }

    #[setter(reshuffle_u)]
    fn set_reshuffle_u_prop(&mut self, intervals: Vec<(f64, f64)>) {
        self.state.reshuffle_u = if intervals.is_empty() {
            None
        } else {
            Some(Arc::from(intervals.into_boxed_slice()))
        };
    }

    #[pyo3(signature = (intervals, pos=0))]
    fn set_reshuffle_u(&mut self, intervals: Vec<(f64, f64)>, pos: usize) {
        self.state.reshuffle_u = if intervals.is_empty() {
            None
        } else {
            Some(Arc::from(intervals.into_boxed_slice()))
        };
        self.state.reshuffle_pos = pos;
    }

    #[getter]
    fn stance(&self) -> &str {
        self.state.stance.map(|s| s.as_str()).unwrap_or("")
    }

    #[setter]
    fn set_stance(&mut self, v: &str) {
        self.state.stance = parse_stance(v);
    }

    #[getter]
    fn stance_level(&self) -> u8 {
        self.state.stance_level
    }

    #[setter]
    fn set_stance_level(&mut self, v: u8) {
        self.state.stance_level = v;
    }

    #[getter]
    fn stance_changes(&self) -> u16 {
        self.state.stance_changes
    }

    #[setter]
    fn set_stance_changes(&mut self, v: u16) {
        self.state.stance_changes = v;
    }

    #[getter]
    fn stance_counts(&self) -> HashMap<String, u16> {
        let mut out = HashMap::new();
        for (name, idx) in [
            ("strength", 0),
            ("preserve", 1),
            ("fullpower", 2),
            ("leisure", 3),
        ] {
            let c = self.state.stance_counts[idx];
            if c > 0 {
                out.insert(name.to_string(), c);
            }
        }
        out
    }

    #[setter]
    fn set_stance_counts(&mut self, counts: HashMap<String, u16>) {
        self.state.stance_counts = [0; 4];
        for (k, v) in counts {
            if let Some(sk) = parse_stance(&k) {
                let idx = match sk {
                    StanceKind::Strength => 0,
                    StanceKind::Preserve => 1,
                    StanceKind::Fullpower => 2,
                    StanceKind::Leisure => 3,
                };
                self.state.stance_counts[idx] = v;
            }
        }
    }

    #[getter]
    fn hand(&self) -> Vec<usize> {
        self.state.hand.to_vec()
    }

    #[setter]
    fn set_hand(&mut self, v: Vec<usize>) {
        self.state.hand = SmallVec::from_vec(v);
    }

    #[getter]
    fn deck(&self) -> Vec<usize> {
        self.state.deck.to_vec()
    }

    #[setter]
    fn set_deck(&mut self, v: Vec<usize>) {
        self.state.deck = SmallVec::from_vec(v);
    }

    #[getter]
    fn discard(&self) -> Vec<usize> {
        self.state.discard.to_vec()
    }

    #[setter]
    fn set_discard(&mut self, v: Vec<usize>) {
        self.state.discard = SmallVec::from_vec(v);
    }

    #[getter]
    fn removed(&self) -> Vec<usize> {
        self.state.removed.to_vec()
    }

    #[setter]
    fn set_removed(&mut self, v: Vec<usize>) {
        self.state.removed = SmallVec::from_vec(v);
    }

    #[getter]
    fn held(&self) -> Vec<usize> {
        self.state.held.to_vec()
    }

    #[setter]
    fn set_held(&mut self, v: Vec<usize>) {
        self.state.held = SmallVec::from_vec(v);
    }

    #[getter]
    fn mults(&self) -> Vec<f64> {
        self.state.mults.to_vec()
    }

    #[setter]
    fn set_mults(&mut self, v: Vec<f64>) {
        self.state.mults = SmallVec::from_vec(v);
    }

    #[getter]
    fn mods(&self) -> Vec<(i32, i32, i32, i32)> {
        self.state
            .mods
            .iter()
            .map(|m| (m.param, m.times, m.cost, m.genki))
            .collect()
    }

    #[setter]
    fn set_mods(&mut self, v: Vec<(i32, i32, i32, i32)>) {
        self.state.mods = v
            .into_iter()
            .map(|(param, times, cost, genki)| CardMods {
                param,
                times,
                cost,
                genki,
            })
            .collect();
    }

    #[getter]
    fn drinks(&self) -> Vec<Option<String>> {
        self.state
            .drinks
            .iter()
            .map(|slot| slot.as_ref().map(|d| d.name.clone()))
            .collect()
    }

    fn set_drinks_json(&mut self, lib: &PyLibrary, drinks_json: &str) -> PyResult<()> {
        let slots = parse_drink_slots(&lib.drinks, drinks_json)?;
        self.state.set_drink_slots(slots);
        Ok(())
    }

    fn set_drinks_by_name(&mut self, lib: &PyLibrary, names: Vec<Option<String>>) -> PyResult<()> {
        let mut slots = Vec::with_capacity(names.len());
        for slot in names {
            match slot {
                None => slots.push(None),
                Some(name) => {
                    let d = lib.drinks.get(&name).ok_or_else(|| {
                        PyValueError::new_err(format!("unknown drink: `{name}`"))
                    })?;
                    slots.push(Some(Arc::new(d.clone())));
                }
            }
        }
        self.state.set_drink_slots(slots);
        Ok(())
    }

    #[getter]
    fn is_lesson(&self) -> bool {
        self.state.is_lesson
    }

    #[setter]
    fn set_is_lesson(&mut self, v: bool) {
        self.state.is_lesson = v;
    }

    #[getter]
    fn clear_score(&self) -> Option<i64> {
        self.state.clear_score
    }

    #[setter]
    fn set_clear_score(&mut self, v: Option<i64>) {
        self.state.clear_score = v;
    }

    #[getter]
    fn perfect_score(&self) -> Option<i64> {
        self.state.perfect_score
    }

    #[setter]
    fn set_perfect_score(&mut self, v: Option<i64>) {
        self.state.perfect_score = v;
    }

    #[getter]
    fn battle_utility<'py>(&self, py: Python<'py>) -> PyResult<Option<Py<PyDict>>> {
        match self.state.utility() {
            Some(u) => Ok(Some(battle_utility_to_py(py, u, None)?)),
            None => Ok(None),
        }
    }

    #[pyo3(signature = (battle_utility=None))]
    fn set_battle_utility(&mut self, battle_utility: Option<Bound<'_, PyDict>>) -> PyResult<()> {
        match battle_utility {
            Some(ref d) => self.state.set_utility(Some(parse_battle_utility_py(d)?)),
            None => self.state.set_utility(None),
        }
        Ok(())
    }

    #[getter]
    fn card_names(&self) -> Vec<String> {
        self.state
            .cards
            .iter()
            .map(|&cid| self.state.pool.get(cid).name.clone())
            .collect()
    }

    #[getter]
    fn turn_types(&self) -> Vec<String> {
        self.state
            .turn_types
            .iter()
            .map(|t| t.map(|x| x.as_str()).unwrap_or("").to_string())
            .collect()
    }

    #[setter]
    fn set_turn_types(&mut self, v: Vec<String>) {
        self.state.turn_types = v.iter().map(|t| parse_turn_type(t)).collect();
    }

    #[getter]
    fn meta(&self) -> u8 {
        self.state.meta as u8
    }

    #[setter]
    fn set_meta(&mut self, v: u8) {
        self.state.meta = match v {
            1 => MetaPhase::Prep,
            2 => MetaPhase::Show,
            _ => MetaPhase::None,
        };
    }

    #[getter]
    fn meta_half(&self) -> usize {
        self.state.meta_half
    }

    #[setter]
    fn set_meta_half(&mut self, v: usize) {
        self.state.meta_half = v;
    }

    #[getter]
    fn unfresh(&self) -> bool {
        self.state.unfresh
    }

    #[setter]
    fn set_unfresh(&mut self, v: bool) {
        self.state.unfresh = v;
    }

    #[getter]
    fn tbuff(&self) -> HashMap<String, i32> {
        const ALL: [TurnBuff; 15] = [
            TurnBuff::HalfCost,
            TurnBuff::DoubleCost,
            TurnBuff::NoGenki,
            TurnBuff::NoHeal,
            TurnBuff::StanceLock,
            TurnBuff::Pride,
            TurnBuff::EnthusiasmExtend,
            TurnBuff::NoActive,
            TurnBuff::NoMental,
            TurnBuff::NoCard,
            TurnBuff::Bad,
            TurnBuff::Anxiety,
            TurnBuff::Whim,
            TurnBuff::Slump,
            TurnBuff::ResCostUp,
        ];
        let mut out = HashMap::new();
        for tb in ALL {
            let v = self.state.tbuff(tb);
            if v > 0 {
                out.insert(tb.as_str().to_string(), v);
            }
        }
        for (tag, v) in &self.state.no_tag_buffs {
            if *v > 0 {
                out.insert(format!("no_tag:{tag}"), *v);
            }
        }
        out
    }

    #[setter]
    fn set_tbuff(&mut self, map: HashMap<String, i32>) {
        self.state.tbuff = [0; 15];
        self.state.no_tag_buffs.clear();
        for (k, v) in map {
            if v <= 0 {
                continue;
            }
            if let Some(tb) = TurnBuff::from_name(&k) {
                self.state.set_tbuff(tb, v);
            } else if let Some(tag) = k.strip_prefix("no_tag:") {
                self.state.no_tag_buffs.push((tag.to_string(), v));
            }
        }
    }

    #[getter]
    fn debuff_order(&self) -> Vec<String> {
        self.state.debuff_order.to_vec()
    }

    #[setter]
    fn set_debuff_order(&mut self, v: Vec<String>) {
        self.state.debuff_order = SmallVec::from_vec(v);
    }

    #[getter]
    fn pct(&self) -> HashMap<String, Vec<(f64, Option<i32>)>> {
        let mut out: HashMap<String, Vec<(f64, Option<i32>)>> = HashMap::new();
        for e in &self.state.pct {
            out.entry(e.kind.to_name())
                .or_default()
                .push((e.value, e.turns));
        }
        out
    }

    #[setter]
    fn set_pct(&mut self, map: HashMap<String, Vec<(f64, Option<i32>)>>) {
        // Preserve per-key fresh indices for entries that remain unchanged; newly assigned entries start non-fresh.
        let mut old_by_key: HashMap<String, Vec<(f64, Option<i32>, bool)>> = HashMap::new();
        for e in &self.state.pct {
            old_by_key
                .entry(e.kind.to_name())
                .or_default()
                .push((e.value, e.turns, e.fresh));
        }
        self.state.pct.clear();
        for (k, entries) in map {
            if let Some(kind) = PctKind::from_name(&k) {
                let old = old_by_key.get(&k);
                let same = old.is_some_and(|o| {
                    o.len() == entries.len()
                        && o.iter()
                            .zip(&entries)
                            .all(|(&(ov, ot, _), &(nv, nt))| (ov - nv).abs() < 1e-12 && ot == nt)
                });
                for (idx, (val, turns)) in entries.into_iter().enumerate() {
                    let fresh = if same {
                        old.map(|o| o[idx].2).unwrap_or(false)
                    } else {
                        false
                    };
                    self.state.pct.push(PctEntry {
                        kind: kind.clone(),
                        value: val,
                        turns,
                        fresh,
                    });
                }
            }
        }
    }

    #[getter]
    fn fresh(&self) -> Vec<String> {
        const ALL: [TurnBuff; 15] = [
            TurnBuff::HalfCost,
            TurnBuff::DoubleCost,
            TurnBuff::NoGenki,
            TurnBuff::NoHeal,
            TurnBuff::StanceLock,
            TurnBuff::Pride,
            TurnBuff::EnthusiasmExtend,
            TurnBuff::NoActive,
            TurnBuff::NoMental,
            TurnBuff::NoCard,
            TurnBuff::Bad,
            TurnBuff::Anxiety,
            TurnBuff::Whim,
            TurnBuff::Slump,
            TurnBuff::ResCostUp,
        ];
        let mut out = Vec::new();
        if (self.state.fresh_res & FRESH_GOOD) != 0 {
            out.push("good".to_string());
        }
        if (self.state.fresh_res & FRESH_PERFECT) != 0 {
            out.push("perfect".to_string());
        }
        if (self.state.fresh_res & FRESH_IMPRESSION) != 0 {
            out.push("impression".to_string());
        }
        for tb in ALL {
            if (self.state.fresh_tbuff & (1u16 << (tb as usize))) != 0 {
                out.push(tb.as_str().to_string());
            }
        }
        for tag in &self.state.fresh_no_tag {
            out.push(format!("no_tag:{tag}"));
        }
        let mut counts: HashMap<String, usize> = HashMap::new();
        let mut first_fresh: HashMap<String, usize> = HashMap::new();
        for e in &self.state.pct {
            let name = e.kind.to_name();
            let idx = *counts.get(&name).unwrap_or(&0);
            counts.insert(name.clone(), idx + 1);
            if e.fresh {
                first_fresh.entry(name).or_insert(idx);
            }
        }
        for (name, idx) in first_fresh {
            out.push(format!("pct:{name}:{idx}"));
        }
        for (idx, r) in self.state.repeat.iter().enumerate() {
            if r.fresh {
                out.push(format!("repeat:{idx}"));
            }
        }
        out
    }

    #[setter]
    fn set_fresh(&mut self, items: Vec<String>) {
        self.state.fresh_res = 0;
        self.state.fresh_tbuff = 0;
        self.state.fresh_no_tag.clear();
        let mut fresh_pct_from: HashMap<String, usize> = HashMap::new();
        let mut fresh_repeat: HashSet<usize> = HashSet::new();
        for f in &items {
            match f.as_str() {
                "good" => self.state.fresh_res |= FRESH_GOOD,
                "perfect" => self.state.fresh_res |= FRESH_PERFECT,
                "impression" => self.state.fresh_res |= FRESH_IMPRESSION,
                other => {
                    if let Some(rest) = other.strip_prefix("pct:") {
                        if let Some((key, idx_str)) = rest.rsplit_once(':') {
                            if let Ok(idx) = idx_str.parse::<usize>() {
                                fresh_pct_from
                                    .entry(key.to_string())
                                    .and_modify(|cur| *cur = (*cur).min(idx))
                                    .or_insert(idx);
                            }
                        }
                    } else if let Some(idx_str) = other.strip_prefix("repeat:") {
                        if let Ok(idx) = idx_str.parse::<usize>() {
                            fresh_repeat.insert(idx);
                        }
                    } else if let Some(tb) = TurnBuff::from_name(other) {
                        self.state.fresh_tbuff |= 1u16 << (tb as usize);
                    } else if let Some(tag) = other.strip_prefix("no_tag:") {
                        self.state.fresh_no_tag.push(tag.to_string());
                    }
                }
            }
        }
        let mut counts: HashMap<String, usize> = HashMap::new();
        for e in &mut self.state.pct {
            let name = e.kind.to_name();
            let idx = *counts.get(&name).unwrap_or(&0);
            counts.insert(name.clone(), idx + 1);
            e.fresh = fresh_pct_from.get(&name).is_some_and(|&from| idx >= from);
        }
        for (idx, r) in self.state.repeat.iter_mut().enumerate() {
            r.fresh = fresh_repeat.contains(&idx);
        }
    }

    #[getter]
    fn whim(&self) -> HashMap<usize, i32> {
        self.state.whim.iter().copied().collect()
    }

    #[setter]
    fn set_whim(&mut self, map: HashMap<usize, i32>) {
        self.state.whim = map.into_iter().collect();
    }

    #[getter]
    fn next_cost(&self) -> Option<(i32, i32)> {
        self.state.next_cost
    }

    #[setter]
    fn set_next_cost(&mut self, v: Option<(i32, i32)>) {
        self.state.next_cost = v;
        if v.is_none() {
            self.state.next_cost_filter.clear();
        }
    }

    #[getter]
    fn repeat(&self) -> Vec<(i32, bool, i32, Option<i32>, String)> {
        self.state
            .repeat
            .iter()
            .map(|r| (r.n, r.active_only, r.uses, r.turns, r.filter.clone()))
            .collect()
    }

    #[setter]
    fn set_repeat(&mut self, items: Vec<(i32, bool, i32, Option<i32>, String)>) {
        self.state.repeat = items
            .into_iter()
            .map(|(n, active_only, uses, turns, filter)| RepeatEntry {
                n,
                active_only,
                uses,
                turns,
                fresh: false,
                filter,
            })
            .collect();
    }

    #[getter]
    fn skipped(&self) -> HashMap<String, u32> {
        self.state
            .skipped
            .iter()
            .map(|(k, &v)| (k.clone(), v))
            .collect()
    }

    #[setter]
    fn set_skipped(&mut self, map: HashMap<String, u32>) {
        self.state.skipped = map.into_iter().collect();
    }

    #[getter]
    fn delayed_json(&self) -> PyResult<String> {
        let rows: Vec<(usize, bool, &[Effect])> = self
            .state
            .delayed
            .iter()
            .map(|d| (d.at_turn, d.at_end, d.effects.as_ref()))
            .collect();
        serde_json::to_string(&rows)
            .map_err(|e| PyValueError::new_err(format!("failed serializing delayed: {e}")))
    }

    #[setter]
    fn set_delayed_json(&mut self, js: &str) -> PyResult<()> {
        let rows: Vec<(usize, bool, Vec<Effect>)> = serde_json::from_str(js)
            .map_err(|e| PyValueError::new_err(format!("invalid delayed_json: {e}")))?;
        self.state.delayed = rows
            .into_iter()
            .map(|(at_turn, at_end, effs)| DelayedEntry {
                at_turn,
                at_end,
                effects: Arc::from(effs),
            })
            .collect();
        Ok(())
    }

    #[getter]
    fn triggers_json(&self) -> PyResult<String> {
        let rows: Vec<TriggerSnapshot> = self
            .state
            .triggers
            .iter()
            .map(|t| TriggerSnapshot {
                trigger: (*t.trigger).clone(),
                left: t.left,
                expiry: t.expiry,
                count: t.count,
                owner: t.owner,
                per_turn: t.per_turn,
                fired_this_turn: t.fired_this_turn,
                replay_self: t.replay_self,
            })
            .collect();
        serde_json::to_string(&rows)
            .map_err(|e| PyValueError::new_err(format!("failed serializing triggers: {e}")))
    }

    #[setter]
    fn set_triggers_json(&mut self, js: &str) -> PyResult<()> {
        let rows: Vec<TriggerSnapshot> = serde_json::from_str(js)
            .map_err(|e| PyValueError::new_err(format!("invalid triggers_json: {e}")))?;
        self.state.triggers.clear();
        let mut next_id = self.state.next_trigger_id.max(1);
        for ts in rows {
            self.state.triggers.push(TriggerEntry {
                id: next_id,
                trigger: Arc::new(ts.trigger),
                left: ts.left,
                expiry: ts.expiry,
                count: ts.count,
                owner: ts.owner,
                per_turn: ts.per_turn,
                fired_this_turn: ts.fired_this_turn,
                replay_self: ts.replay_self,
            });
            next_id += 1;
        }
        self.state.next_trigger_id = next_id;
        Ok(())
    }

    #[getter]
    fn forced<'py>(&self, py: Python<'py>) -> PyResult<Vec<Py<PyAny>>> {
        let mut out = Vec::with_capacity(self.state.forced.len());
        for fc in &self.state.forced {
            out.push(forced_choice_to_py(py, fc)?);
        }
        Ok(out)
    }

    #[setter(forced)]
    fn set_forced_prop(&mut self, choices: Vec<Bound<'_, PyAny>>) -> PyResult<()> {
        self.set_forced(choices)
    }

    #[getter]
    fn chosen<'py>(&self, py: Python<'py>) -> PyResult<Vec<(String, Py<PyTuple>, Py<PyAny>)>> {
        let mut out = Vec::with_capacity(self.state.chosen.len());
        for rec in &self.state.chosen {
            let opts = option_keys_tuple(py, &rec.options)?;
            let ch = option_key_to_py(py, &rec.chosen)?;
            out.push((rec.kind.clone(), opts, ch));
        }
        Ok(out)
    }

    #[setter]
    fn set_chosen(
        &mut self,
        records: Vec<(String, Vec<Bound<'_, PyAny>>, Bound<'_, PyAny>)>,
    ) -> PyResult<()> {
        let mut out = Vec::with_capacity(records.len());
        for (kind, opts, ch) in records {
            let mut okeys = Vec::with_capacity(opts.len());
            for o in &opts {
                okeys.push(py_to_option_key(o)?);
            }
            let chosen = py_to_option_key(&ch)?;
            out.push(gk_exam::ChoiceRecord {
                kind,
                options: okeys,
                chosen,
            });
        }
        self.state.chosen = out;
        Ok(())
    }

    #[getter]
    fn trigger_count(&self) -> usize {
        self.state.triggers.len()
    }

    // ── Dynamic card & fired-event helpers ──

    #[pyo3(signature = (lib, name, rule_json=None))]
    fn push_card(
        &mut self,
        lib: &PyLibrary,
        name: &str,
        rule_json: Option<&str>,
    ) -> PyResult<usize> {
        let cid = resolve_card_id(&mut self.state, lib, name, rule_json)?;
        let idx = self.state.cards.len();
        self.state.cards.push(cid);
        self.state.mods.push(CardMods::default());
        Ok(idx)
    }

    fn sync_cards(
        &mut self,
        lib: &PyLibrary,
        specs: Vec<(String, Option<String>)>,
    ) -> PyResult<()> {
        let mut new_ids = SmallVec::with_capacity(specs.len());
        for (idx, (name, rule_json)) in specs.into_iter().enumerate() {
            if rule_json.is_none()
                && idx < self.state.cards.len()
                && self.state.pool.get(self.state.cards[idx]).name == name
            {
                new_ids.push(self.state.cards[idx]);
            } else {
                let cid = resolve_card_id(&mut self.state, lib, &name, rule_json.as_deref())?;
                new_ids.push(cid);
            }
        }
        self.state.cards = new_ids;
        while self.state.mods.len() < self.state.cards.len() {
            self.state.mods.push(CardMods::default());
        }
        self.state.mods.truncate(self.state.cards.len());
        Ok(())
    }

    fn set_trace_fired(&mut self, enabled: bool) {
        if enabled {
            if self.state.fired_log.is_none() {
                self.state.fired_log = Some(Vec::new());
            }
        } else {
            self.state.fired_log = None;
        }
    }

    fn take_fired<'py>(&mut self, py: Python<'py>) -> PyResult<Vec<Py<PyAny>>> {
        let Some(log) = self.state.fired_log.as_mut() else {
            return Ok(Vec::new());
        };
        let records = std::mem::take(log);
        let mut out = Vec::with_capacity(records.len());
        for rec in records {
            let item: Py<PyAny> = match rec {
                FiredRecord::Trigger { owner, trigger } => {
                    let rendered = render_effect(&Effect::Trigger((*trigger).clone()));
                    let trig_json = serde_json::to_string(&*trigger).map_err(|e| {
                        PyValueError::new_err(format!("failed serializing trigger: {e}"))
                    })?;
                    ("trigger", owner, trig_json, rendered)
                        .into_pyobject(py)?
                        .into_any()
                        .unbind()
                }
                FiredRecord::Delayed {
                    at_turn,
                    at_end,
                    effects,
                } => {
                    let rendered = render_effects(&effects);
                    let eff_json = serde_json::to_string(effects.as_ref()).map_err(|e| {
                        PyValueError::new_err(format!("failed serializing effects: {e}"))
                    })?;
                    ("delayed", at_turn, at_end, eff_json, rendered)
                        .into_pyobject(py)?
                        .into_any()
                        .unbind()
                }
                FiredRecord::ImpressionHit => ("impression_hit",)
                    .into_pyobject(py)?
                    .into_any()
                    .unbind(),
            };
            out.push(item);
        }
        Ok(out)
    }

    // ── Core engine operations ──

    fn stamina_cost(&self, inst: usize) -> i32 {
        stamina_cost(&self.state, inst)
    }

    fn legal_actions(&self) -> Vec<i32> {
        legal_actions(&self.state)
            .into_iter()
            .map(Action::to_i32)
            .collect()
    }

    fn playable(&self, inst: usize) -> bool {
        playable(&self.state, inst)
    }

    fn set_forced(&mut self, choices: Vec<Bound<'_, PyAny>>) -> PyResult<()> {
        let mut out = Vec::with_capacity(choices.len());
        for obj in &choices {
            out.push(py_to_forced_choice(obj)?);
        }
        self.state.forced = out;
        Ok(())
    }

    #[pyo3(signature = (seed=0))]
    fn shuffle_pile(&mut self, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        shuffle_pile(&mut self.state, &mut r);
    }

    fn apply(&mut self, action: i32) {
        apply(&mut self.state, Action::from_i32(action), &mut self.rng);
    }

    fn apply_seeded(&mut self, action: i32, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        apply(&mut self.state, Action::from_i32(action), &mut r);
    }

    fn close_turn(&mut self) -> bool {
        close_turn(&mut self.state, &mut self.rng)
    }

    fn close_turn_seeded(&mut self, seed: u64) -> bool {
        let mut r = Rng::seed_from_u64(seed);
        close_turn(&mut self.state, &mut r)
    }

    fn end_turn(&mut self) {
        end_turn(&mut self.state, &mut self.rng);
    }

    fn end_turn_seeded(&mut self, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        end_turn(&mut self.state, &mut r);
    }

    fn step(&mut self, action: i32) {
        step(&mut self.state, Action::from_i32(action), &mut self.rng);
    }

    fn step_seeded(&mut self, action: i32, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        step(&mut self.state, Action::from_i32(action), &mut r);
    }

    fn draw_seeded(&mut self, n: usize, seed: u64) {
        let mut r = Rng::seed_from_u64(seed);
        draw_cards(&mut self.state, &mut r, n);
    }

    fn upgrade_inst(&mut self, inst: usize) {
        upgrade_inst(&mut self.state, inst);
    }

    #[pyo3(signature = (effects_json, seed=0, inst=None, depth=0, direct=false))]
    fn run_effects_json(
        &mut self,
        effects_json: &str,
        seed: u64,
        inst: Option<usize>,
        depth: u8,
        direct: bool,
    ) -> PyResult<()> {
        let effs: Vec<Effect> = serde_json::from_str(effects_json)
            .map_err(|e| PyValueError::new_err(format!("invalid effects_json: {e}")))?;
        let mut r = Rng::seed_from_u64(seed);
        apply_effects_direct(&mut self.state, &effs, &mut r, inst, depth, direct);
        Ok(())
    }

    #[pyo3(signature = (action, forced=None))]
    fn choice_points<'py>(
        &self,
        py: Python<'py>,
        action: i32,
        forced: Option<Vec<Bound<'py, PyAny>>>,
    ) -> PyResult<Vec<(String, Vec<Py<PyAny>>, Py<PyAny>)>> {
        let mut fc = Vec::new();
        if let Some(list) = forced {
            for obj in &list {
                fc.push(py_to_forced_choice(obj)?);
            }
        }
        let pts = choice_points(&self.state, Action::from_i32(action), &fc);
        let mut out = Vec::with_capacity(pts.len());
        for pt in pts {
            let mut opts = Vec::with_capacity(pt.options.len());
            for o in &pt.options {
                opts.push(option_key_to_py(py, o)?);
            }
            let chosen = option_key_to_py(py, &pt.chosen)?;
            out.push((pt.kind, opts, chosen));
        }
        Ok(out)
    }

    fn variants<'py>(&self, py: Python<'py>, action: i32) -> PyResult<Vec<Py<PyTuple>>> {
        let vs = variants(&self.state, Action::from_i32(action));
        vs.iter().map(|v| option_keys_tuple(py, v)).collect()
    }

    #[pyo3(signature = (seed=None))]
    fn clone_exam(&self, seed: Option<u64>) -> Self {
        let mut state = self.state.clone();
        state.fired_log = None;
        Self {
            state,
            rng: seed.map(Rng::seed_from_u64).unwrap_or(self.rng),
        }
    }

    fn summary(&self) -> String {
        self.state.summary()
    }

    // ── Evaluation & Search ──

    #[pyo3(signature = (plan=None))]
    fn heuristic_value(&self, plan: Option<&str>) -> f64 {
        let w = match plan {
            Some(p) => PlanWeights::for_plan(p),
            None => weights_for(&self.state),
        };
        value(&self.state, &w)
    }

    #[pyo3(signature = (plan=None))]
    fn value(&self, plan: Option<&str>) -> f64 {
        self.heuristic_value(plan)
    }

    #[pyo3(signature = (seed=0, eps=0.0, plan=None))]
    fn greedy_action(&self, seed: u64, eps: f64, plan: Option<&str>) -> i32 {
        let acts = legal_actions(&self.state);
        if acts.is_empty() {
            return REST;
        }
        if acts.len() == 1 {
            return acts[0].to_i32();
        }
        let mut r = Rng::seed_from_u64(seed);
        if eps > 0.0 && r.next_f64() < eps {
            return acts[r.gen_range(acts.len())].to_i32();
        }
        let w = match plan {
            Some(p) => PlanWeights::for_plan(p),
            None => weights_for(&self.state),
        };
        let mut best_a = acts[0];
        let mut best_v = f64::NEG_INFINITY;
        for a in acts {
            let mut c = self.state.clone();
            apply(&mut c, a, &mut r);
            let v = value(&c, &w);
            if v > best_v {
                best_v = v;
                best_a = a;
            }
        }
        best_a.to_i32()
    }

    fn distill_raw(&self, model: &PyDistillModel) -> f64 {
        model.inner.raw(&self.state)
    }

    fn distill_value(&self, model: &PyDistillModel) -> f64 {
        model.inner.value(&self.state)
    }

    #[pyo3(signature = (seed=0, model=None, eps=0.0, depth=1, collect_trace=false, plan_weights=None))]
    fn playout(
        &self,
        py: Python<'_>,
        seed: u64,
        model: Option<&PyDistillModel>,
        eps: f64,
        depth: usize,
        collect_trace: bool,
        plan_weights: Option<Bound<'_, PyAny>>,
    ) -> PyResult<(f64, Vec<i64>)> {
        let state_clone = self.state.clone();
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let weights = extract_plan_weights(py, plan_weights)?
            .map(|b| weights_for_with_base(&state_clone, b))
            .unwrap_or_else(|| weights_for(&state_clone));
        Ok(py.allow_threads(move || {
            let mut s = state_clone;
            let mut r = Rng::seed_from_u64(seed);
            let mut tr = Vec::new();
            let pool_map = model_arc.as_ref().map(|m| m.map_pool(&s.pool));
            let policy = match (model_arc.as_deref(), pool_map.as_ref()) {
                (Some(m), Some(map)) => RolloutPolicy::Distilled {
                    model: m,
                    map,
                    eps,
                    horizon: 0,
                },
                _ => RolloutPolicy::Heuristic {
                    weights,
                    eps,
                    depth: depth.max(1),
                },
            };
            let v = playout_with_policy(
                &mut s,
                &mut r,
                policy,
                None,
                if collect_trace { Some(&mut tr) } else { None },
            );
            (v, tr)
        }))
    }

    #[pyo3(signature = (
        budget=1.0,
        max_rollouts=None,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        model=None,
        eps=0.0,
        depth=1,
        z=RACE_Z,
        zf=0.0,
        min_rounds=2,
        // POLICY[BATTLE-08] Direct Python callers inherit the race pruning defaults.
        elim0=8,
        expand=true,
        only=None,
        collect_traces=true,
        horizon=0,
        plan_weights=None,
        battle_utility=None,
        intra_turn_expand=false
    ))]
    #[allow(clippy::too_many_arguments)]
    fn evaluate<'py>(
        &self,
        py: Python<'py>,
        budget: f64,
        max_rollouts: Option<usize>,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        model: Option<&PyDistillModel>,
        eps: f64,
        depth: usize,
        z: f64,
        zf: f64,
        min_rounds: usize,
        elim0: usize,
        expand: bool,
        only: Option<i32>,
        collect_traces: bool,
        horizon: usize,
        plan_weights: Option<Bound<'_, PyAny>>,
        battle_utility: Option<Bound<'_, PyDict>>,
        intra_turn_expand: bool,
    ) -> PyResult<Py<PyDict>> {
        let obj = self.resolve_objective(objective, target)?;
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = SearchConfig {
            budget_s: budget,
            max_rollouts,
            objective: obj,
            target,
            z,
            zf,
            min_rounds,
            elim0,
            eps,
            depth,
            expand,
            only: only.map(Action::from_i32),
            workers: workers.max(1),
            seed,
            weights,
            collect_traces,
            horizon,
            intra_turn_expand,
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let res = py.allow_threads(move || evaluate(&state_clone, &cfg, model_arc.as_deref()));
        search_result_to_py(py, &res)
    }

    #[pyo3(signature = (
        budget=1.0,
        max_rollouts=None,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        model=None,
        // POLICY[BATTLE-11] Direct Python beam defaults also restrict the search.
        width=48,
        depth=10,
        worlds=8,
        expand=true,
        only=None,
        collect_traces=true,
        rollout_depth=1,
        mode="auto",
        plan_weights=None,
        battle_utility=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn beam_evaluate<'py>(
        &self,
        py: Python<'py>,
        budget: f64,
        max_rollouts: Option<usize>,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        model: Option<&PyDistillModel>,
        width: usize,
        depth: usize,
        worlds: usize,
        expand: bool,
        only: Option<i32>,
        collect_traces: bool,
        rollout_depth: usize,
        mode: &str,
        plan_weights: Option<Bound<'_, PyAny>>,
        battle_utility: Option<Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyDict>> {
        let obj = self.resolve_objective(objective, target)?;
        let beam_mode = BeamMode::from_name(mode).map_err(PyValueError::new_err)?;
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = BeamConfig {
            budget_s: budget,
            max_rollouts,
            objective: obj,
            target,
            width: width.max(1),
            depth,
            worlds,
            expand,
            only: only.map(Action::from_i32),
            workers: workers.max(1),
            seed,
            weights,
            collect_traces,
            rollout_depth: rollout_depth.max(1),
            mode: beam_mode,
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let res = py.allow_threads(move || beam_evaluate(&state_clone, &cfg, model_arc.as_deref()));
        search_result_to_py(py, &res)
    }

    #[pyo3(signature = (
        worlds=16,
        leaf_rollouts=4,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        expand=true,
        only=None,
        collect_traces=true,
        rollout_depth=1,
        plan_weights=None,
        battle_utility=None,
        model=None,
        stage1_rollouts=0,
        top_k=0,
        stage1_z=RACE_Z
    ))]
    #[allow(clippy::too_many_arguments)]
    fn nested2_evaluate<'py>(
        &self,
        py: Python<'py>,
        worlds: usize,
        leaf_rollouts: usize,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        expand: bool,
        only: Option<i32>,
        collect_traces: bool,
        rollout_depth: usize,
        plan_weights: Option<Bound<'_, PyAny>>,
        battle_utility: Option<Bound<'_, PyDict>>,
        model: Option<&PyDistillModel>,
        stage1_rollouts: usize,
        top_k: usize,
        stage1_z: f64,
    ) -> PyResult<Py<PyDict>> {
        let obj = self.resolve_objective(objective, target)?;
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = Nested2Config {
            worlds: worlds.max(1),
            leaf_rollouts: leaf_rollouts.max(1),
            stage1_rollouts,
            top_k,
            stage1_z: if stage1_z.is_finite() {
                stage1_z.max(0.0)
            } else {
                f64::INFINITY
            },
            objective: obj,
            target,
            expand,
            only: only.map(Action::from_i32),
            workers: workers.max(1),
            seed,
            weights,
            collect_traces,
            rollout_depth: rollout_depth.max(1),
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let res =
            py.allow_threads(move || nested2_evaluate(&state_clone, &cfg, model_arc.as_deref()));
        search_result_to_py(py, &res)
    }

    #[pyo3(signature = (max_turns=2))]
    fn can_use_endgame(&self, max_turns: usize) -> bool {
        can_use_endgame(&self.state, max_turns)
    }

    #[pyo3(signature = (
        max_turns=2,
        worlds_t2=32,
        worlds_t3=8,
        worlds_t2_nested=6,
        intra_draw_worlds=8,
        top_k_t3=0,
        node_limit=50_000,
        node_limit_t3=0,
        max_ms=0,
        max_depth=24,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        expand=true,
        only=None,
        collect_traces=false,
        plan_weights=None,
        battle_utility=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn endgame_evaluate<'py>(
        &self,
        py: Python<'py>,
        max_turns: usize,
        worlds_t2: usize,
        worlds_t3: usize,
        worlds_t2_nested: usize,
        intra_draw_worlds: usize,
        top_k_t3: usize,
        node_limit: usize,
        node_limit_t3: usize,
        max_ms: u64,
        max_depth: usize,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        expand: bool,
        only: Option<i32>,
        collect_traces: bool,
        plan_weights: Option<Bound<'_, PyAny>>,
        battle_utility: Option<Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyDict>> {
        let obj = self.resolve_objective(objective, target)?;
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = EndgameConfig {
            max_rem_turns: max_turns,
            worlds_t2: worlds_t2.max(1),
            worlds_t3: worlds_t3.max(1),
            worlds_t2_nested: worlds_t2_nested.max(1),
            intra_draw_worlds: intra_draw_worlds.max(1),
            top_k_t3,
            node_limit: node_limit.max(1),
            node_limit_t3,
            max_ms,
            max_depth: max_depth.max(1),
            objective: obj,
            target,
            expand,
            only: only.map(Action::from_i32),
            workers: workers.max(1),
            seed,
            weights,
            collect_traces,
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let res = py.allow_threads(move || endgame_evaluate(&state_clone, &cfg));
        search_result_to_py(py, &res)
    }

    #[pyo3(signature = (
        budget=1.0,
        max_rollouts=None,
        workers=1,
        seed=0,
        model=None,
        eps=0.0,
        depth=1,
        collect_traces=true,
        plan_weights=None,
        battle_utility=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn evaluate_spread<'py>(
        &self,
        py: Python<'py>,
        budget: f64,
        max_rollouts: Option<usize>,
        workers: usize,
        seed: u64,
        model: Option<&PyDistillModel>,
        eps: f64,
        depth: usize,
        collect_traces: bool,
        plan_weights: Option<Bound<'_, PyAny>>,
        battle_utility: Option<Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyDict>> {
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = SearchConfig {
            budget_s: budget,
            max_rollouts,
            workers: workers.max(1),
            seed,
            eps,
            depth,
            collect_traces,
            weights,
            ..Default::default()
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let start_turn = state_clone.turn;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let res =
            py.allow_threads(move || evaluate_spread(&state_clone, &cfg, model_arc.as_deref()));

        let out = PyDict::new(py);
        out.set_item("best", res.best_action.to_i32())?;
        out.set_item("total_rollouts", res.total_rollouts)?;

        let rows_dict = PyDict::new(py);
        for row in &res.rows {
            let d = PyDict::new(py);
            d.set_item("mean", row.mean)?;
            d.set_item("calibrated", row.calibrated)?;
            d.set_item("rollouts", row.rollouts)?;
            if let Some(v) = row.p10 {
                d.set_item("p10", v)?;
            }
            if let Some(v) = row.p50 {
                d.set_item("p50", v)?;
            }
            if let Some(v) = row.p90 {
                d.set_item("p90", v)?;
            }
            if let Some(v) = row.sd {
                d.set_item("sd", v)?;
            }
            if let Some(v) = row.se {
                d.set_item("se", v)?;
            }
            rows_dict.set_item(row.action, d)?;
        }
        out.set_item("rows", rows_dict)?;

        let traces_dict = PyDict::new(py);
        let proj_dict = PyDict::new(py);
        for (act, trs) in &res.traces {
            traces_dict.set_item(act.to_i32(), trs.clone())?;
            if let Some(p) = projection(trs, start_turn) {
                let pd = PyDict::new(py);
                pd.set_item("rollouts", p.rollouts)?;
                let turns_list = PyList::empty(py);
                for tp in p.turns {
                    let td = PyDict::new(py);
                    td.set_item("turn", tp.turn)?;
                    td.set_item("p10", tp.p10)?;
                    td.set_item("p25", tp.p25)?;
                    td.set_item("p50", tp.p50)?;
                    td.set_item("p75", tp.p75)?;
                    td.set_item("p90", tp.p90)?;
                    turns_list.append(td)?;
                }
                pd.set_item("turns", turns_list)?;
                proj_dict.set_item(act.to_i32(), pd)?;
            }
        }
        out.set_item("traces", traces_dict)?;
        out.set_item("projection", proj_dict)?;
        Ok(out.unbind())
    }

    #[pyo3(signature = (
        action,
        budget=1.0,
        max_rollouts=None,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        model=None,
        battle_utility=None,
        plan_weights=None
    ))]
    #[allow(clippy::too_many_arguments)]
    fn evaluate_choices<'py>(
        &self,
        py: Python<'py>,
        action: i32,
        budget: f64,
        max_rollouts: Option<usize>,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        model: Option<&PyDistillModel>,
        battle_utility: Option<Bound<'_, PyDict>>,
        plan_weights: Option<Bound<'_, PyAny>>,
    ) -> PyResult<Vec<(Py<PyTuple>, f64, usize, f64)>> {
        let obj = self.resolve_objective(objective, target)?;
        let weights = extract_plan_weights(py, plan_weights)?;
        let cfg = SearchConfig {
            budget_s: budget,
            max_rollouts,
            objective: obj,
            target,
            workers: workers.max(1),
            seed,
            weights,
            ..Default::default()
        };
        let state_clone = self.state_with_utility(battle_utility.as_ref())?;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let rows = py.allow_threads(move || {
            evaluate_choices(&state_clone, Action::from_i32(action), &cfg, model_arc.as_deref())
        });
        let mut out = Vec::with_capacity(rows.len());
        for row in rows {
            out.push((
                option_keys_tuple(py, &row.forced)?,
                row.mean,
                row.rollouts,
                row.objective_value,
            ));
        }
        Ok(out)
    }

    /// Play a full game to completion in pure Rust (reshuffling the solver's view of the draw pile
    /// at every multi-action decision, matching `tools/exam/bench.py:play`).
    #[pyo3(signature = (
        budget=1.0,
        max_rollouts=None,
        target=None,
        objective=None,
        workers=1,
        seed=0,
        model=None,
        eps=0.0,
        depth=1,
        z=RACE_Z,
        expand=true,
        plan_weights=None,
        solver="race",
        beam_width=48,
        beam_depth=10,
        beam_worlds=8,
        beam_mode="auto",
        beam_rollout_depth=1,
        known_deal=false,
        intra_turn_expand=false
    ))]
    #[allow(clippy::too_many_arguments)]
    fn play_game<'py>(
        &mut self,
        py: Python<'py>,
        budget: f64,
        max_rollouts: Option<usize>,
        target: Option<f64>,
        objective: Option<&str>,
        workers: usize,
        seed: u64,
        model: Option<&PyDistillModel>,
        eps: f64,
        depth: usize,
        z: f64,
        expand: bool,
        plan_weights: Option<Bound<'_, PyAny>>,
        solver: &str,
        beam_width: usize,
        beam_depth: usize,
        beam_worlds: usize,
        beam_mode: &str,
        beam_rollout_depth: usize,
        known_deal: bool,
        intra_turn_expand: bool,
    ) -> PyResult<Py<PyDict>> {
        let obj = self.resolve_objective(objective, target)?;
        let use_beam = match solver {
            "race" => false,
            "beam" => true,
            other => {
                return Err(PyValueError::new_err(format!(
                    "unknown solver `{other}` (expected race or beam)"
                )));
            }
        };
        let bmode = BeamMode::from_name(beam_mode).map_err(PyValueError::new_err)?;
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let weights = extract_plan_weights(py, plan_weights)?;

        let mut s = self.state.clone();
        let mut game_rng = self.rng;

        let (final_state, final_rng, decisions, total_rollouts, think_s, think_max_s) = py
            .allow_threads(move || {
                let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
                let mut search_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
                let mut decisions = 0usize;
                let mut total_rollouts = 0usize;
                let mut think_s = 0.0f64;
                let mut think_max_s = 0.0f64;

                while !s.done {
                    let acts = legal_actions(&s);
                    if acts.is_empty() {
                        break;
                    }
                    let (chosen_action, forced_choices) = if acts.len() == 1 {
                        (acts[0], Vec::new())
                    } else {
                        let mut view = s.clone();
                        if known_deal {
                            view.known = view.deck.len();
                        } else {
                            shuffle_pile(&mut view, &mut hide_rng);
                        }
                        let t0 = Instant::now();
                        let res = if use_beam {
                            let bcfg = BeamConfig {
                                budget_s: budget,
                                max_rollouts,
                                objective: obj,
                                target,
                                width: beam_width.max(1),
                                depth: beam_depth,
                                worlds: beam_worlds,
                                expand,
                                only: None,
                                workers: workers.max(1),
                                seed: search_rng.next_u64(),
                                weights,
                                collect_traces: false,
                                rollout_depth: beam_rollout_depth.max(1),
                                mode: bmode,
                            };
                            beam_evaluate(&view, &bcfg, model_arc.as_deref())
                        } else {
                            let cfg = SearchConfig {
                                budget_s: budget,
                                max_rollouts,
                                objective: obj,
                                target,
                                z,
                                expand,
                                eps,
                                depth,
                                workers: workers.max(1),
                                seed: search_rng.next_u64(),
                                weights,
                                collect_traces: false,
                                intra_turn_expand,
                                ..Default::default()
                            };
                            evaluate(&view, &cfg, model_arc.as_deref())
                        };
                        let dt = t0.elapsed().as_secs_f64();
                        think_s += dt;
                        if dt > think_max_s {
                            think_max_s = dt;
                        }
                        decisions += 1;
                        total_rollouts += res.total_rollouts;
                        let best = res.best_action;
                        let forced: Vec<ForcedChoice> = res
                            .best_choices(best)
                            .iter()
                            .map(|k| match k {
                                OptionKey::None => ForcedChoice::None,
                                OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
                            })
                            .collect();
                        (best, forced)
                    };
                    s.forced = forced_choices;
                    step(&mut s, chosen_action, &mut game_rng);
                    s.forced.clear();
                }
                (s, game_rng, decisions, total_rollouts, think_s, think_max_s)
            });

        self.state = final_state;
        self.rng = final_rng;

        let out = PyDict::new(py);
        out.set_item("score", self.state.score)?;
        out.set_item("decisions", decisions)?;
        out.set_item("total_rollouts", total_rollouts)?;
        out.set_item("think_s", think_s)?;
        out.set_item("think_max_s", think_max_s)?;
        Ok(out.unbind())
    }
}

/// Fast coupled-deal deck/memory-set evaluation in pure Rust (`tools/exam/deckeval.py:build_keyed`).
#[pyfunction]
#[pyo3(signature = (lib, stage_json, decks, n_deals=16, seed0=5000, coupled=true, workers=1, model=None))]
#[allow(clippy::too_many_arguments)]
fn rollout_deck<'py>(
    py: Python<'py>,
    lib: &PyLibrary,
    stage_json: &str,
    decks: Vec<Vec<String>>,
    n_deals: usize,
    seed0: u64,
    coupled: bool,
    workers: usize,
    model: Option<&PyDistillModel>,
) -> PyResult<Py<PyList>> {
    let (base_deck, custom, setup) = parse_stage_json(stage_json, &lib.cards)?;
    let edited = base_deck.iter().any(|c| custom.get(&c.name).or_else(|| lib.cards.get(&c.name)) != Some(c));
    let mut resolved_decks = Vec::with_capacity(decks.len());
    for deck_names in &decks {
        if edited {
            if !base_deck.iter().map(|c| &c.name).eq(deck_names.iter()) {
                return Err(PyValueError::new_err("instance edits require the original stage deck"));
            }
            resolved_decks.push(base_deck.clone());
            continue;
        }
        let mut cards = Vec::with_capacity(deck_names.len());
        for name in deck_names {
            let c = custom
                .get(name)
                .or_else(|| lib.cards.get(name))
                .ok_or_else(|| PyValueError::new_err(format!("unknown card in deck: `{name}`")))?;
            cards.push(c.clone());
        }
        resolved_decks.push(cards);
    }
    let lib_cards = Arc::clone(&lib.cards);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let rows = py.allow_threads(move || {
        rollout_decks(
            &lib_cards,
            &resolved_decks,
            &setup,
            n_deals,
            seed0,
            coupled,
            workers.max(1),
            model_arc.as_deref(),
        )
    });

    let list = PyList::empty(py);
    for row in rows {
        let d = PyDict::new(py);
        d.set_item("mean", row.mean)?;
        d.set_item("p10", row.p10)?;
        d.set_item("p50", row.p50)?;
        d.set_item("p90", row.p90)?;
        d.set_item("sd", row.sd)?;
        d.set_item("scores", row.scores)?;
        list.append(d)?;
    }
    Ok(list.unbind())
}

#[pyfunction]
fn p_item_challenge_path(name: &str, text: &str) -> Option<&'static str> {
    gk_produce::pitem::challenge_path(name, &gk_produce::pitem::parse(text)?)
}

/// Structured nonstandard P-item rules plus the exact simulator projection, if any.
#[pyfunction]
fn parse_p_item(text: &str) -> PyResult<Option<String>> {
    let Some(desc) = gk_produce::pitem::parse(text) else { return Ok(None) };
    let map = gk_produce::loadout::project_map_item("", text, &desc);
    Ok(Some(serde_json::json!({"description": desc, "map": map}).to_string()))
}

#[pyfunction]
fn offer_key_compare(a_json: &str, b_json: &str) -> PyResult<String> {
    use gk_produce_ui::offer_key::{OfferKey, compare};
    let parse = |s: &str| {
        serde_json::from_str::<OfferKey>(s).map_err(|e| PyValueError::new_err(e.to_string()))
    };
    let matched = compare(&parse(a_json)?, &parse(b_json)?);
    Ok(serde_json::json!(matched).as_str().unwrap().to_owned())
}

#[pymodule]
fn gk_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(offer_key_compare, m)?)?;
    m.add_function(wrap_pyfunction!(parse_p_item, m)?)?;
    m.add_function(wrap_pyfunction!(p_item_challenge_path, m)?)?;
    m.add("CUSTOM_INSTANCES", true)?;
    m.add("TRAINING_ZERO_TILE", true)?;
    m.add("REST", REST)?;
    m.add("DRINK_BASE", DRINK_BASE)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(load_rules_summary, m)?)?;
    m.add_function(wrap_pyfunction!(rollout_deck, m)?)?;
    m.add_function(wrap_pyfunction!(produce_default_turns, m)?)?;
    m.add_function(wrap_pyfunction!(produce_fallback_stat_mults, m)?)?;
    m.add_function(wrap_pyfunction!(produce_add_card_to_deck, m)?)?;
    m.add_function(wrap_pyfunction!(produce_eval_deck, m)?)?;
    m.add_function(wrap_pyfunction!(produce_final_retry, m)?)?;
    m.add_function(wrap_pyfunction!(produce_final_visit, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_cards, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_upgrades, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_customs, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_deletes, m)?)?;
    m.add_function(wrap_pyfunction!(produce_terminal, m)?)?;
    m.add_function(wrap_pyfunction!(produce::farm_validate_policy, m)?)?;
    m.add_function(wrap_pyfunction!(produce::farm_decide, m)?)?;
    m.add_function(wrap_pyfunction!(produce_shop_forecast, m)?)?;
    m.add_function(wrap_pyfunction!(produce_weekly_forecast, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_drinks, m)?)?;
    m.add_function(wrap_pyfunction!(produce_drink_reserve, m)?)?;
    m.add_function(wrap_pyfunction!(produce_recommend_week, m)?)?;
    m.add_function(wrap_pyfunction!(produce_marginal_hp_eval, m)?)?;
    m.add_function(wrap_pyfunction!(produce_battle_utility_for_week, m)?)?;
    m.add_function(wrap_pyfunction!(produce_challenge_triggers, m)?)?;
    m.add_function(wrap_pyfunction!(produce::produce_event_decision, m)?)?;
    m.add_function(wrap_pyfunction!(produce_score_event_choice, m)?)?;
    m.add_function(wrap_pyfunction!(produce_rank_event_choices, m)?)?;
    m.add_function(wrap_pyfunction!(guard_authorize_tap, m)?)?;
    m.add_function(wrap_pyfunction!(guard_classify_danger, m)?)?;
    m.add_function(wrap_pyfunction!(guard_check_tap, m)?)?;
    m.add_function(wrap_pyfunction!(guard_check_training, m)?)?;
    m.add_function(wrap_pyfunction!(guard_check_card_reroll, m)?)?;
    m.add_function(wrap_pyfunction!(produce_decide_offer_reroll, m)?)?;
    m.add_function(wrap_pyfunction!(inspect_produce_screen, m)?)?;
    m.add_function(wrap_pyfunction!(parse_week_status, m)?)?;
    m.add_function(wrap_pyfunction!(parse_card_offers, m)?)?;
    m.add_function(wrap_pyfunction!(parse_drink_offers, m)?)?;
    m.add_function(wrap_pyfunction!(parse_deck_picker, m)?)?;
    m.add_function(wrap_pyfunction!(parse_consult_shop, m)?)?;
    m.add_function(wrap_pyfunction!(parse_event_choices, m)?)?;
    m.add_function(wrap_pyfunction!(parse_result_screen, m)?)?;
    m.add_function(wrap_pyfunction!(extract_bottom_bar_drinks, m)?)?;
    m.add_function(wrap_pyfunction!(parse_battle_hud, m)?)?;
    m.add_function(wrap_pyfunction!(find_consult_exit, m)?)?;
    m.add_function(wrap_pyfunction!(find_supply_gift_target, m)?)?;
    m.add_function(wrap_pyfunction!(score_overflow_row_text, m)?)?;
    m.add_function(wrap_pyfunction!(training_fold_blurred_hud_digits, m)?)?;
    m.add_function(wrap_pyfunction!(training_provable_option, m)?)?;
    m.add_function(wrap_pyfunction!(training_find_balance_row, m)?)?;
    m.add_function(wrap_pyfunction!(training_success_matches, m)?)?;
    m.add_function(wrap_pyfunction!(rust_strip_icon_glyphs, m)?)?;
    m.add_function(wrap_pyfunction!(rust_strip_picker_icon_prefix, m)?)?;
    m.add_function(wrap_pyfunction!(rust_contains_ui_select_cue, m)?)?;
    m.add_function(wrap_pyfunction!(rust_fold_dakuten, m)?)?;
    m.add_function(wrap_pyfunction!(rust_collapse_double_plus, m)?)?;
    m.add_function(wrap_pyfunction!(rust_fold_jp_ocr, m)?)?;
    m.add_function(wrap_pyfunction!(rust_match_canonical, m)?)?;
    m.add_function(wrap_pyfunction!(rust_is_aligned_icon_glyph, m)?)?;
    m.add_function(wrap_pyfunction!(rust_parse_pct_with_icon, m)?)?;
    m.add_function(wrap_pyfunction!(rust_tokubetsu_option_label, m)?)?;
    m.add_function(wrap_pyfunction!(rust_tokubetsu_card_title, m)?)?;
    m.add_function(wrap_pyfunction!(rust_tokubetsu_match_card_title, m)?)?;
    m.add_function(wrap_pyfunction!(rust_tokubetsu_match_option_label, m)?)?;
    m.add_function(wrap_pyfunction!(rust_group_preview_rows, m)?)?;
    m.add_function(wrap_pyfunction!(rust_extract_training_success_lines, m)?)?;
    m.add_class::<PyLibrary>()?;
    m.add_class::<PyDistillModel>()?;
    m.add_class::<PyExam>()?;
    m.add_class::<PyProduceMaster>()?;
    m.add_class::<PyProduceGuard>()?;
    m.add_class::<PyMasterResolver>()?;
    Ok(())
}
