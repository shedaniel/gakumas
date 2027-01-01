//! PyO3 bindings exposing `gk-produce` (masterdata + produce decision/scoring engine) to Python.

use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

use gk_produce::pick::rank_customs;
use gk_produce::{
    ChallengeLoadout, ChallengeTriggers, EventChoiceInput, EventEvalState, ProduceMaster,
    ProduceStageSpec, RerollParams, RolloutOptions, StatMap, WeekHeuristicParams, WeekOptionInput,
    WeekStatus, add_card_to_deck, battle_utility_for_week, decide_offer_reroll, default_turns,
    eval_deck, fallback_stat_mults, idol_stat_weights, marginal_hp_eval, rank_cards, rank_deletes,
    rank_drinks, rank_event_choices, rank_upgrades, recommend_week_action, score_event_choice,
};
use gk_produce_ui::{
    DangerReport, GuardAuditEntry, GuardDecision, GuardPolicy, InspectOptions, ProduceGuard,
    SceneItem, ScreenCatalog, check_card_reroll_tap, check_tap, classify_danger,
    extract_bottom_bar_drinks as rs_extract_bottom_bar_drinks,
    extract_training_success_matches as rs_extract_training_success_matches,
    find_balance_row as rs_find_balance_row,
    find_consult_exit as rs_find_consult_exit,
    find_supply_gift_target as rs_find_supply_gift_target,
    fold_blurred_hud_digits as rs_fold_blurred_hud_digits,
    inspect_produce_screen as rs_inspect_produce_screen,
    is_provable_transition as rs_is_provable_transition,
    parse_battle_hud as rs_parse_battle_hud, parse_card_offers as rs_parse_card_offers,
    parse_consult_shop as rs_parse_consult_shop, parse_deck_picker as rs_parse_deck_picker,
    parse_drink_offers as rs_parse_drink_offers, parse_event_choices as rs_parse_event_choices,
    parse_result_screen as rs_parse_result_screen, parse_week_status as rs_parse_week_status,
    score_overflow_row_text as rs_score_overflow_row_text,
};
use gk_rules::{Card, CardRule, Effect, TurnType};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};
use serde::Deserialize;

use crate::{PyDistillModel, PyLibrary, box_f64_to_f32, extract_py_elem, parse_turn_type};

// ───────────────────────────── JSON <-> Python helpers ─────────────────────────────

fn json_value_to_py<'py>(py: Python<'py>, v: &serde_json::Value) -> PyResult<Py<PyAny>> {
    match v {
        serde_json::Value::Null => Ok(py.None()),
        serde_json::Value::Bool(b) => Ok((*b).into_pyobject(py)?.to_owned().into_any().unbind()),
        serde_json::Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Ok(i.into_pyobject(py)?.into_any().unbind())
            } else if let Some(u) = n.as_u64() {
                Ok(u.into_pyobject(py)?.into_any().unbind())
            } else {
                Ok(n.as_f64()
                    .unwrap_or(0.0)
                    .into_pyobject(py)?
                    .into_any()
                    .unbind())
            }
        }
        serde_json::Value::String(s) => Ok(s.as_str().into_pyobject(py)?.into_any().unbind()),
        serde_json::Value::Array(arr) => {
            let list = PyList::empty(py);
            for item in arr {
                list.append(json_value_to_py(py, item)?)?;
            }
            Ok(list.into_any().unbind())
        }
        serde_json::Value::Object(map) => {
            let dict = PyDict::new(py);
            for (k, val) in map {
                dict.set_item(k, json_value_to_py(py, val)?)?;
            }
            Ok(dict.into_any().unbind())
        }
    }
}

fn stat_map_to_py<'py>(py: Python<'py>, s: StatMap) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("vo", s.vo)?;
    d.set_item("da", s.da)?;
    d.set_item("vi", s.vi)?;
    Ok(d.unbind())
}

// ───────────────────────────── flexible JSON stage parser ─────────────────────────────

#[derive(Debug, Default, Deserialize)]
struct FlexibleProduceRules {
    #[serde(default)]
    events: BTreeMap<String, Vec<Effect>>,
    #[serde(default)]
    items: Vec<Vec<Effect>>,
    #[serde(default)]
    custom: BTreeMap<String, CardRule>,
    #[serde(default)]
    custom_instances: BTreeMap<usize, gk_produce::pick::instances::InstanceRule>,
}

#[derive(Debug, Deserialize)]
struct FlexibleProduceStageJson {
    #[serde(default)]
    deck: Vec<String>,
    #[serde(default)]
    stamina: i32,
    #[serde(default)]
    max_stamina: Option<i32>,
    #[serde(default)]
    extra_draw: i32,
    #[serde(default)]
    mults: Option<HashMap<String, f64>>,
    #[serde(default)]
    stats: Option<HashMap<String, f64>>,
    #[serde(default)]
    vo: Option<f64>,
    #[serde(default)]
    da: Option<f64>,
    #[serde(default)]
    vi: Option<f64>,
    #[serde(default)]
    turns: Option<serde_json::Value>,
    #[serde(default)]
    turn_count: Option<usize>,
    #[serde(default)]
    type_counts: Option<[usize; 3]>,
    #[serde(default)]
    rules: Option<FlexibleProduceRules>,
    #[serde(default)]
    challenge_items: Vec<String>,
    #[serde(default)]
    challenge_triggers: ChallengeTriggers,
    #[serde(default)]
    drinks: Vec<String>,
    #[serde(default)]
    is_lesson: Option<bool>,
    #[serde(default)]
    clear_score: Option<i64>,
    #[serde(default)]
    perfect_score: Option<i64>,
    #[serde(default)]
    idol: Option<String>,
    #[serde(default)]
    plan: Option<String>,
    #[serde(default)]
    week: Option<u32>,
    #[serde(default)]
    midterm_week: Option<u32>,
    #[serde(default)]
    exam_kind: Option<String>,
    #[serde(default)]
    forecast: Option<serde_json::Value>,
    #[serde(default)]
    plan_weights: Option<gk_exam::PlanWeights>,
    #[serde(default)]
    battle_policy: Option<gk_exam::BattlePolicyMode>,
}

fn map_to_stat_map(m: &HashMap<String, f64>, default: f64) -> StatMap {
    let get = |lo: &str, hi: &str| {
        m.get(lo)
            .or_else(|| m.get(hi))
            .copied()
            .unwrap_or(default)
    };
    StatMap::new(get("vo", "VO"), get("da", "DA"), get("vi", "VI"))
}

fn parse_produce_stage_json(spec_json: &str) -> PyResult<ProduceStageSpec> {
    let raw: FlexibleProduceStageJson = serde_json::from_str(spec_json)
        .map_err(|e| PyValueError::new_err(format!("invalid produce stage JSON: {e}")))?;

    let mut mults = raw
        .mults
        .as_ref()
        .filter(|m| !m.is_empty())
        .map(|m| map_to_stat_map(m, 1.0));
    let stats = if let Some(ref st) = raw.stats {
        Some(map_to_stat_map(st, 0.0))
    } else if raw.vo.is_some() || raw.da.is_some() || raw.vi.is_some() {
        Some(StatMap::new(
            raw.vo.unwrap_or(0.0),
            raw.da.unwrap_or(0.0),
            raw.vi.unwrap_or(0.0),
        ))
    } else {
        None
    };

    let mut turns: Vec<TurnType> = Vec::new();
    let mut turn_mults: Vec<f64> = Vec::new();
    let mut turn_count = raw.turn_count;
    let mut mult_by_type_seen: HashMap<&str, f64> = HashMap::new();

    if let Some(ref tv) = raw.turns {
        if let Some(n) = tv.as_u64() {
            turn_count = Some(n as usize);
        } else if let Some(arr) = tv.as_array() {
            let mut explicit_any = false;
            let mut raw_mults_vec: Vec<Option<f64>> = Vec::with_capacity(arr.len());
            for item in arr {
                if let Some(s) = item.as_str() {
                    if let Some(tt) = parse_turn_type(s) {
                        turns.push(tt);
                        raw_mults_vec.push(None);
                    }
                } else if let Some(obj) = item.as_object() {
                    let ty = obj.get("type").and_then(|v| v.as_str()).unwrap_or("");
                    let mv = obj.get("mult").and_then(|v| v.as_f64()).filter(|&x| x > 0.0);
                    if let Some(tt) = parse_turn_type(ty) {
                        turns.push(tt);
                        if let Some(m) = mv {
                            explicit_any = true;
                            mult_by_type_seen.entry(tt.as_str()).or_insert(m);
                        }
                        raw_mults_vec.push(mv);
                    }
                }
            }
            if mults.is_none() && !mult_by_type_seen.is_empty() {
                let mean = mult_by_type_seen.values().sum::<f64>() / mult_by_type_seen.len() as f64;
                mults = Some(StatMap::new(
                    *mult_by_type_seen.get("vo").unwrap_or(&mean),
                    *mult_by_type_seen.get("da").unwrap_or(&mean),
                    *mult_by_type_seen.get("vi").unwrap_or(&mean),
                ));
            }
            if explicit_any {
                let base_m = mults.unwrap_or(StatMap::uniform(1.0));
                for (tt, mv) in turns.iter().zip(raw_mults_vec) {
                    turn_mults.push(mv.unwrap_or_else(|| base_m.get(tt.as_str())));
                }
            }
        }
    }

    let mut events = BTreeMap::new();
    let mut items = Vec::new();
    let mut custom = BTreeMap::new();
    let mut custom_instances = BTreeMap::new();
    if let Some(r) = raw.rules {
        for (k, effs) in r.events {
            let turn: usize = k
                .parse()
                .map_err(|_| PyValueError::new_err(format!("invalid event turn key `{k}`")))?;
            events.insert(turn, effs);
        }
        items = r.items;
        custom = r.custom;
        custom_instances = r.custom_instances;
    }

    Ok(ProduceStageSpec {
        deck: raw.deck,
        stamina: raw.stamina,
        max_stamina: raw.max_stamina,
        extra_draw: raw.extra_draw,
        mults,
        stats,
        turns,
        turn_mults,
        type_counts: raw.type_counts,
        turn_count,
        events,
        items,
        challenge: (!raw.challenge_items.is_empty())
            .then(|| ChallengeLoadout::from_items(raw.challenge_items, &Default::default())),
        challenge_triggers: raw.challenge_triggers,
        custom,
        custom_instances,
        drinks: raw.drinks,
        is_lesson: raw.is_lesson.unwrap_or(false),
        clear_score: raw.clear_score,
        perfect_score: raw.perfect_score,
        idol: raw.idol,
        plan: raw.plan,
        week: raw.week,
        midterm_week: raw.midterm_week,
        exam_kind: raw.exam_kind,
        // Malformed display metadata is optional. An explicit unit change must
        // succeed or fail as a whole, never silently return exam points.
        forecast: match raw.forecast {
            Some(v) if v.get("rank_by_evaluation").is_some_and(|flag| flag != false) => {
                Some(serde_json::from_value(v).map_err(|e| {
                    PyValueError::new_err(format!("invalid evaluation ranking forecast: {e}"))
                })?)
            }
            other => other.and_then(|v| serde_json::from_value(v).ok()),
        },
        plan_weights: raw.plan_weights,
        battle_policy: raw.battle_policy,
    })
}

// ───────────────────────────── PyProduceMaster ─────────────────────────────

/// Typed Rust handle to `$GK_DATA/master/produce_hajime_legend.json`.
#[pyclass]
pub struct PyProduceMaster {
    pub(crate) inner: Arc<ProduceMaster>,
}

#[pymethods]
impl PyProduceMaster {
    #[staticmethod]
    fn from_file(path: &str) -> PyResult<Self> {
        let m = ProduceMaster::from_file(path)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { inner: Arc::new(m) })
    }

    #[staticmethod]
    fn from_json(json_str: &str) -> PyResult<Self> {
        let m = ProduceMaster::from_json(json_str)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { inner: Arc::new(m) })
    }

    #[getter]
    fn stat_cap(&self) -> i32 {
        self.inner.stat_cap()
    }

    #[getter]
    fn total_weeks(&self) -> u32 {
        self.inner.total_weeks()
    }

    #[getter]
    fn midterm_week(&self) -> u32 {
        self.inner.midterm_week()
    }

    #[getter]
    fn final_week(&self) -> u32 {
        self.inner.final_week()
    }

    fn scenario_meta<'py>(&self, py: Python<'py>) -> PyResult<Py<PyAny>> {
        let v = serde_json::to_value(self.inner.scenario_meta())
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        json_value_to_py(py, &v)
    }

    fn week_schedule<'py>(&self, py: Python<'py>, week: u32) -> PyResult<Option<Py<PyDict>>> {
        let Some(row) = self.inner.week_schedule(week) else {
            return Ok(None);
        };
        let d = PyDict::new(py);
        d.set_item("week", row.week)?;
        d.set_item("phase", &row.phase)?;
        d.set_item("steps", row.steps.clone())?;
        d.set_item("labels", row.labels.clone())?;
        d.set_item("lesson_tier", row.lesson_tier)?;
        d.set_item("exam_kind", row.exam_kind.as_deref())?;
        d.set_item("event_phase", row.event_phase.as_deref())?;
        Ok(Some(d.unbind()))
    }

    #[pyo3(signature = (week, stamina, max_stamina, has_rest_trigger=false))]
    fn is_noop_pre_exam_rest(
        &self,
        week: u32,
        stamina: i32,
        max_stamina: i32,
        has_rest_trigger: bool,
    ) -> bool {
        gk_produce::sim::activity::is_noop_pre_exam_rest(
            week,
            stamina,
            max_stamina,
            &self.inner,
            has_rest_trigger,
        )
    }

    #[pyo3(signature = (week=None, sp=false, family=None, tier=None))]
    fn lesson_spec<'py>(
        &self,
        py: Python<'py>,
        week: Option<u32>,
        sp: bool,
        family: Option<&str>,
        tier: Option<u32>,
    ) -> PyResult<Option<Py<PyDict>>> {
        let Some(ls) = self.inner.lesson_spec(week, sp, family, tier) else {
            return Ok(None);
        };
        let d = PyDict::new(py);
        d.set_item("week", ls.week)?;
        d.set_item("tier", ls.tier)?;
        d.set_item("name", &ls.name)?;
        d.set_item("kind", &ls.kind)?;
        d.set_item("turns", ls.turns)?;
        d.set_item("clear_score", ls.clear_score)?;
        d.set_item("perfect_score", ls.perfect_score)?;
        d.set_item("stamina_cost", ls.stamina_cost)?;
        d.set_item("stat_gain_clear", ls.stat_gain_clear)?;
        d.set_item("stat_gain_perfect", ls.stat_gain_perfect)?;
        d.set_item("overflow_split", &ls.overflow_split)?;
        d.set_item("p_point_gain", ls.p_point_gain)?;
        let gimmicks = PyList::empty(py);
        for g in &ls.gimmicks {
            gimmicks.append(json_value_to_py(py, g)?)?;
        }
        d.set_item("gimmicks", gimmicks)?;
        Ok(Some(d.unbind()))
    }

    #[pyo3(signature = (idol, heading, current, remaining, events))]
    fn schedule_exam_kind(
        &self,
        idol: &str,
        heading: &str,
        current: Option<u32>,
        remaining: Option<u32>,
        events: BTreeMap<u32, String>,
    ) -> Option<&'static str> {
        self.inner.schedule_exam_kind(idol, heading, current, remaining, &events)
    }

    #[pyo3(signature = (kind="final", idol=None, audition_id=None, battle_config_id=None))]
    fn exam_spec<'py>(
        &self,
        py: Python<'py>,
        kind: &str,
        idol: Option<&str>,
        audition_id: Option<&str>,
        battle_config_id: Option<&str>,
    ) -> PyResult<Option<Py<PyDict>>> {
        let Some(ex) = self
            .inner
            .exam_spec(kind, idol, audition_id, battle_config_id)
        else {
            return Ok(None);
        };
        let d = PyDict::new(py);
        d.set_item("kind", &ex.kind)?;
        d.set_item("week", ex.week)?;
        d.set_item("turns", ex.turns)?;
        d.set_item("rank_threshold", ex.rank_threshold)?;
        d.set_item("parameter_baseline", ex.parameter_baseline)?;
        d.set_item("base_score", ex.base_score)?;

        let crit = PyDict::new(py);
        crit.set_item("vo", ex.criteria.vo)?;
        crit.set_item("da", ex.criteria.da)?;
        crit.set_item("vi", ex.criteria.vi)?;
        d.set_item("criteria", crit)?;
        d.set_item("weights", stat_map_to_py(py, ex.weights)?)?;

        let curve = PyList::empty(py);
        for pt in &ex.curve {
            curve.append((pt[0], pt[1], pt[2], pt[3]))?;
        }
        d.set_item("curve", curve)?;

        let rivals = PyList::empty(py);
        for r in &ex.rivals {
            let rd = PyDict::new(py);
            rd.set_item("place", r.place)?;
            rd.set_item("min", r.min)?;
            rd.set_item("max", r.max)?;
            rivals.append(rd)?;
        }
        d.set_item("rivals", rivals)?;

        let gimmicks = PyList::empty(py);
        for g in &ex.gimmicks {
            gimmicks.append(json_value_to_py(py, g)?)?;
        }
        d.set_item("gimmicks", gimmicks)?;
        d.set_item("battle_config_id", &ex.battle_config_id)?;
        d.set_item("audition_difficulty_id", ex.audition_difficulty_id.as_deref())?;
        Ok(Some(d.unbind()))
    }

    #[pyo3(signature = (action, count=0, rarity=None))]
    fn consult_cost(&self, action: &str, count: i32, rarity: Option<&str>) -> Option<i32> {
        self.inner.consult_cost(action, count, rarity)
    }

    #[pyo3(signature = (text, kind=None, phase=None, plan=None, min_score=0.55, limit=1))]
    fn event_choice_effects<'py>(
        &self,
        py: Python<'py>,
        text: &str,
        kind: Option<&str>,
        phase: Option<&str>,
        plan: Option<&str>,
        min_score: f64,
        limit: usize,
    ) -> PyResult<Vec<Py<PyDict>>> {
        let hits = self
            .inner
            .event_choice_effects(text, kind, phase, plan, min_score, limit);
        let mut out = Vec::with_capacity(hits.len());
        for h in hits {
            let d = PyDict::new(py);
            d.set_item("id", &h.id)?;
            d.set_item("kind", &h.kind)?;
            d.set_item("phase", h.phase.as_deref())?;
            d.set_item("plan", &h.plan)?;
            d.set_item("stat", h.stat.as_deref())?;
            d.set_item("action", h.action.as_deref())?;
            d.set_item("p_point_cost", h.p_point_cost)?;
            d.set_item("stamina_cost", h.stamina_cost)?;
            d.set_item("always_successful", h.always_successful)?;
            d.set_item("success_rate", h.success_rate)?;
            d.set_item("text", &h.text)?;
            d.set_item("lines", h.lines)?;
            let effs = PyList::empty(py);
            for e in &h.effects {
                effs.append(json_value_to_py(py, e)?)?;
            }
            d.set_item("effects", effs)?;
            d.set_item("score", h.score)?;
            out.push(d.unbind());
        }
        Ok(out)
    }

    fn idol_plan<'py>(&self, py: Python<'py>, name: &str) -> PyResult<Option<Py<PyDict>>> {
        let Some(info) = self.inner.idol_plan(name) else {
            return Ok(None);
        };
        let d = PyDict::new(py);
        d.set_item("id", &info.id)?;
        d.set_item("character_id", &info.character_id)?;
        d.set_item("character_name", &info.character_name)?;
        d.set_item("card_name", &info.card_name)?;
        d.set_item("full_name", &info.full_name)?;
        d.set_item("rarity", &info.rarity)?;
        d.set_item("plan", &info.plan)?;
        d.set_item("specialty", &info.specialty)?;
        d.set_item("family", &info.family)?;

        let bs = PyDict::new(py);
        bs.set_item("vo", info.base_stats.vo)?;
        bs.set_item("da", info.base_stats.da)?;
        bs.set_item("vi", info.base_stats.vi)?;
        d.set_item("base_stats", bs)?;

        let gr = PyDict::new(py);
        gr.set_item("vo", info.growth_rate_permil.vo)?;
        gr.set_item("da", info.growth_rate_permil.da)?;
        gr.set_item("vi", info.growth_rate_permil.vi)?;
        d.set_item("growth_rate_permil", gr)?;

        d.set_item("stat_bias", info.stat_bias.clone())?;
        d.set_item("stamina", info.stamina)?;
        d.set_item("signature_card_id", &info.signature_card_id)?;
        d.set_item("signature_card_name", &info.signature_card_name)?;
        d.set_item("signature_item_id", &info.signature_item_id)?;
        d.set_item("signature_item_name", &info.signature_item_name)?;
        d.set_item("signature_item_upgraded_id", &info.signature_item_upgraded_id)?;
        d.set_item(
            "signature_item_upgraded_name",
            &info.signature_item_upgraded_name,
        )?;
        d.set_item("audition_difficulty_id", &info.audition_difficulty_id)?;
        Ok(Some(d.unbind()))
    }

    fn rank_for_score(&self, score: i64) -> Option<String> {
        self.inner.rank_for_score(score)
    }

    fn idol_stat_weights<'py>(&self, py: Python<'py>, idol: &str) -> PyResult<Option<Py<PyDict>>> {
        match idol_stat_weights(idol, &self.inner) {
            Some(w) => Ok(Some(stat_map_to_py(py, w)?)),
            None => Ok(None),
        }
    }

    fn recommend_challenge_p_items(&self, idol: &str) -> Option<Vec<String>> {
        self.inner.recommend_challenge_p_items(idol)
    }

    #[staticmethod]
    #[pyo3(signature = (plan="", specialty="", family="", primary_stat=""))]
    fn recommend_challenge_p_items_for(
        plan: &str,
        specialty: &str,
        family: &str,
        primary_stat: &str,
    ) -> Vec<String> {
        let mut info = gk_produce::IdolPlanInfo {
            plan: plan.to_string(),
            specialty: specialty.to_string(),
            family: family.to_string(),
            ..Default::default()
        };
        if !primary_stat.trim().is_empty() {
            info.stat_bias.push(primary_stat.trim().to_string());
        }
        gk_produce::recommend_challenge_p_items(&info)
    }

    #[staticmethod]
    #[pyo3(signature = (curve, vo, da, vi, criteria=None))]
    fn interp_score_mults<'py>(
        py: Python<'py>,
        curve: Vec<[i32; 4]>,
        vo: f64,
        da: f64,
        vi: f64,
        criteria: Option<[i32; 3]>,
    ) -> PyResult<Py<PyDict>> {
        let crit = criteria
            .map(|c| gk_produce::StatInts { vo: c[0], da: c[1], vi: c[2] })
            .unwrap_or_default();
        let s = gk_produce::exam_score_mults(&curve, crit, vo, da, vi);
        stat_map_to_py(py, s)
    }

    /// Evaluate two candidate memories in true `評価値` (`E[Eval]`) via paired CRN exam
    /// rollouts + `StatPlanner` stat-trajectory delta + resource valuation.
    #[staticmethod]
    #[pyo3(signature = (lib, cand_a_json, cand_b_json, plan="", idol="", deals=24, seed0=5000, workers=1, model=None, master=None, target_bonuses=None))]
    #[allow(clippy::too_many_arguments)]
    fn eval_memories<'py>(
        py: Python<'py>,
        lib: &PyLibrary,
        cand_a_json: &str,
        cand_b_json: &str,
        plan: &str,
        idol: &str,
        deals: usize,
        seed0: u64,
        workers: usize,
        model: Option<&PyDistillModel>,
        master: Option<&PyProduceMaster>,
        target_bonuses: Option<BTreeMap<String, u32>>,
    ) -> PyResult<Py<PyAny>> {
        let cand_a: gk_produce::MemoryEvalCandidate = serde_json::from_str(cand_a_json)
            .map_err(|e| PyValueError::new_err(format!("invalid cand_a_json: {e}")))?;
        let cand_b: gk_produce::MemoryEvalCandidate = serde_json::from_str(cand_b_json)
            .map_err(|e| PyValueError::new_err(format!("invalid cand_b_json: {e}")))?;
        let opts = RolloutOptions {
            deals: deals.max(1),
            seed0,
            workers: workers.max(1),
        };
        let plan_s = plan.to_string();
        let idol_s = idol.to_string();
        let cards = Arc::clone(&lib.cards);
        let drinks = Arc::clone(&lib.drinks);
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let master_arc = master.map(|m| Arc::clone(&m.inner));
        let res = py
            .allow_threads(move || {
                gk_produce::eval_memory_pair(
                    &cand_a,
                    &cand_b,
                    &plan_s,
                    &idol_s,
                    &cards,
                    &drinks,
                    master_arc.as_deref(),
                    opts,
                    model_arc.as_deref(),
                    target_bonuses.as_ref(),
                )
            })
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        to_py_json(py, &res)
    }
}

// ───────────────────────────── Produce pick functions ─────────────────────────────

#[pyfunction]
pub fn produce_default_turns(vo: f64, da: f64, vi: f64, turn_count: usize) -> Vec<&'static str> {
    default_turns(StatMap::new(vo, da, vi), turn_count)
        .into_iter()
        .map(TurnType::as_str)
        .collect()
}

#[pyfunction]
pub fn produce_fallback_stat_mults<'py>(
    py: Python<'py>,
    vo: f64,
    da: f64,
    vi: f64,
) -> PyResult<Py<PyDict>> {
    stat_map_to_py(py, fallback_stat_mults(StatMap::new(vo, da, vi)))
}

#[pyfunction]
#[pyo3(signature = (lib, deck, card_name, custom_cards_json=None))]
pub fn produce_add_card_to_deck(
    lib: &PyLibrary,
    deck: Vec<String>,
    card_name: &str,
    custom_cards_json: Option<&str>,
) -> PyResult<Vec<String>> {
    let custom: BTreeMap<String, Card> = match custom_cards_json {
        Some(js) if !js.trim().is_empty() => {
            let raw: BTreeMap<String, CardRule> = serde_json::from_str(js)
                .map_err(|e| PyValueError::new_err(format!("invalid custom_cards_json: {e}")))?;
            raw.into_iter()
                .map(|(n, r)| (n.clone(), r.to_card(n)))
                .collect()
        }
        _ => BTreeMap::new(),
    };
    Ok(add_card_to_deck(&deck, card_name, &lib.cards, &custom))
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_eval_deck<'py>(
    py: Python<'py>,
    lib: &PyLibrary,
    spec_json: &str,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyDict>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let row = py
        .allow_threads(move || {
            eval_deck(
                &spec,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    let d = PyDict::new(py);
    d.set_item("mean", row.mean)?;
    d.set_item("p10", row.p10)?;
    d.set_item("p50", row.p50)?;
    d.set_item("p90", row.p90)?;
    d.set_item("sd", row.sd)?;
    d.set_item("scores", row.scores)?;
    Ok(d.unbind())
}

/// Price only the public services at the two visible W17 venues.
#[pyfunction]
#[pyo3(signature = (master_dir, rules_dir, observation_json, deals=16, seed=12180000, model=None))]
pub fn produce_final_visit<'py>(
    py: Python<'py>,
    master_dir: &str,
    rules_dir: &str,
    observation_json: &str,
    deals: usize,
    seed: u64,
    model: Option<&PyDistillModel>,
) -> PyResult<Py<PyAny>> {
    use gk_produce::sim::{final_visit, ProduceSimEnv};
    let obs = serde_json::from_str(observation_json)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let model = model.map(|m| Arc::clone(&m.inner));
    let result = py.allow_threads(move || {
        let env = ProduceSimEnv::load(master_dir, rules_dir)?;
        final_visit::forecast(&env, obs, model.as_deref(), deals, seed)
    }).map_err(|e| PyValueError::new_err(e.to_string()))?;
    to_py_json(py, &result)
}

/// One final retry's expected evaluation, including both improvements and losses.
#[pyfunction]
#[pyo3(signature = (lib, spec_json, observed_json, deals=24, seed0=12300000, workers=4, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_final_retry<'py>(
    py: Python<'py>,
    lib: &PyLibrary,
    spec_json: &str,
    observed_json: &str,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let observed = serde_json::from_str(observed_json)
        .map_err(|e| PyValueError::new_err(format!("invalid final observation: {e}")))?;
    let opts = RolloutOptions { deals, seed0, workers };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model = model.map(|m| Arc::clone(&m.inner));
    let master = master.map(|m| Arc::clone(&m.inner));
    let decision = py.allow_threads(move || {
        gk_produce::retry::evaluate_final_retry(
            &spec, &observed, &cards, &drinks, master.as_deref(), opts, model.as_deref(),
        )
    }).map_err(|e| PyValueError::new_err(e.to_string()))?;
    to_py_json(py, &decision)
}

// Keep the existing tuple ABI for callers without a forecast. Structured
// rows use the same representation as the reroll decision.
fn pick_rows(py: Python<'_>, ranked: Vec<gk_produce::PickEval>) -> PyResult<Py<PyAny>> {
    if ranked.iter().any(|r| r.produce_forecast.is_some()) {
        return to_py_json(py, &ranked);
    }
    let rows = ranked.into_iter().map(|r| {
        (r.candidate, r.mean_score, r.delta_vs_base, r.win_rate_vs_base, r.se)
    }).collect::<Vec<_>>();
    Ok(rows.into_pyobject(py)?.into_any().unbind())
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, candidates, allow_skip=true, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_rank_cards(
    py: Python<'_>,
    lib: &PyLibrary,
    spec_json: &str,
    candidates: Vec<String>,
    allow_skip: bool,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let ranked = py
        .allow_threads(move || {
            rank_cards(
                &spec,
                &candidates,
                allow_skip,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    pick_rows(py, ranked)
}

/// Decide take / skip / reroll for a skill-card offer page (`gk_produce::decide_offer_reroll`).
/// Returns a dict (`action`, `pick`, `best_delta`, `ev_reroll`, `reserve_cost`, `threshold`, ...).
#[pyfunction]
#[pyo3(signature = (lib, spec_json, offers, allow_skip=true, rerolls_left=1, rerolled_this_page=0, deals=32, seed0=5000, workers=1, model=None, master=None, params_json=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_decide_offer_reroll<'py>(
    py: Python<'py>,
    lib: &PyLibrary,
    spec_json: &str,
    offers: Vec<String>,
    allow_skip: bool,
    rerolls_left: u32,
    rerolled_this_page: u32,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
    params_json: Option<&str>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let params: RerollParams = match params_json {
        Some(j) => serde_json::from_str(j).map_err(|e| PyValueError::new_err(e.to_string()))?,
        None => RerollParams::default(),
    };
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let dec = py
        .allow_threads(move || {
            decide_offer_reroll(
                &spec,
                &offers,
                allow_skip,
                rerolls_left,
                rerolled_this_page,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
                params,
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    to_py_json(py, &dec)
}

/// Strict gate for the free skill-card `再抽選` tap (`gk_produce::check_card_reroll_tap`).
#[pyfunction]
#[pyo3(signature = (items, reason="", prior_count=None))]
pub fn guard_check_card_reroll<'py>(
    py: Python<'py>,
    items: Vec<PySceneItem>,
    reason: &str,
    prior_count: Option<u32>,
) -> PyResult<Py<PyDict>> {
    let scene = py_items_to_scene(items);
    let dec = match prior_count {
        Some(count) => gk_produce_ui::guard::check_card_reroll_confirm(&scene, reason, count),
        None => check_card_reroll_tap(&scene, reason),
    };
    guard_decision_to_py(py, &dec)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, upgradable=None, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_rank_upgrades(
    py: Python<'_>,
    lib: &PyLibrary,
    spec_json: &str,
    upgradable: Option<Vec<String>>,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let ranked = py
        .allow_threads(move || {
            rank_upgrades(
                &spec,
                upgradable.as_deref(),
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    pick_rows(py, ranked)
}

fn parse_custom_variants_json(variants_json: &str) -> PyResult<Vec<(String, CardRule)>> {
    let val: serde_json::Value = serde_json::from_str(variants_json)
        .map_err(|e| PyValueError::new_err(format!("invalid variants_json: {e}")))?;
    let mut out = Vec::new();
    match val {
        serde_json::Value::Array(arr) => {
            for item in arr {
                match item {
                    serde_json::Value::Array(mut pair) if pair.len() == 2 => {
                        let rule_val = pair.pop().unwrap();
                        let label_val = pair.pop().unwrap();
                        let label = label_val
                            .as_str()
                            .ok_or_else(|| {
                                PyValueError::new_err("variant pair label must be a string")
                            })?
                            .to_string();
                        let rule: CardRule = serde_json::from_value(rule_val).map_err(|e| {
                            PyValueError::new_err(format!(
                                "invalid CardRule for variant `{label}`: {e}"
                            ))
                        })?;
                        out.push((label, rule));
                    }
                    serde_json::Value::Object(mut obj) => {
                        let label = obj
                            .remove("label")
                            .and_then(|v| v.as_str().map(str::to_string))
                            .ok_or_else(|| {
                                PyValueError::new_err("variant object must contain string `label`")
                            })?;
                        let rule_val = obj.remove("rule").unwrap_or(serde_json::Value::Object(obj));
                        let rule: CardRule = serde_json::from_value(rule_val).map_err(|e| {
                            PyValueError::new_err(format!(
                                "invalid CardRule for variant `{label}`: {e}"
                            ))
                        })?;
                        out.push((label, rule));
                    }
                    _ => {
                        return Err(PyValueError::new_err(
                            "each variant entry must be [label, CardRule] or {label, rule}",
                        ));
                    }
                }
            }
        }
        serde_json::Value::Object(map) => {
            for (label, rule_val) in map {
                let rule: CardRule = serde_json::from_value(rule_val).map_err(|e| {
                    PyValueError::new_err(format!("invalid CardRule for variant `{label}`: {e}"))
                })?;
                out.push((label, rule));
            }
        }
        _ => {
            return Err(PyValueError::new_err(
                "variants_json must be a JSON array of [label, CardRule] or object {label: CardRule}",
            ));
        }
    }
    Ok(out)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, card_name, variants_json, allow_skip=true, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_rank_customs(
    py: Python<'_>,
    lib: &PyLibrary,
    spec_json: &str,
    card_name: &str,
    variants_json: &str,
    allow_skip: bool,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let variants = parse_custom_variants_json(variants_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let card_name = card_name.to_string();
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let ranked = py
        .allow_threads(move || {
            rank_customs(
                &spec,
                &card_name,
                &variants,
                allow_skip,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    pick_rows(py, ranked)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, removable=None, allow_skip=true, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_rank_deletes(
    py: Python<'_>,
    lib: &PyLibrary,
    spec_json: &str,
    removable: Option<Vec<String>>,
    allow_skip: bool,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let ranked = py
        .allow_threads(move || {
            rank_deletes(
                &spec,
                removable.as_deref(),
                allow_skip,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    pick_rows(py, ranked)
}

struct WeeklyRules {
    cards: BTreeMap<String, Card>,
    drinks: BTreeMap<String, gk_rules::Drink>,
    items: BTreeMap<String, gk_rules::ItemRule>,
}

fn load_weekly_rules(rules_dir: &str) -> Result<Arc<WeeklyRules>, String> {
    static CACHE: OnceLock<Mutex<HashMap<PathBuf, Arc<WeeklyRules>>>> = OnceLock::new();
    let path = PathBuf::from(rules_dir);
    let cache = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    if let Ok(guard) = cache.lock() {
        if let Some(hit) = guard.get(&path) {
            return Ok(Arc::clone(hit));
        }
    }
    let card_rules = gk_rules::load_card_db(&path).map_err(|e| e.to_string())?;
    let cards: BTreeMap<String, Card> = card_rules
        .iter()
        .map(|(n, r)| (n.clone(), r.to_card(n.clone())))
        .collect();
    let drinks = gk_rules::load_drinks(&path).map_err(|e| e.to_string())?;
    let items = gk_rules::load_item_db(&path).map_err(|e| e.to_string())?;
    let loaded = Arc::new(WeeklyRules {
        cards,
        drinks,
        items,
    });
    if let Ok(mut guard) = cache.lock() {
        guard.insert(path, Arc::clone(&loaded));
    }
    Ok(loaded)
}

#[pyfunction]
#[pyo3(signature = (master, observation, rules_dir=None, model=None))]
pub fn produce_weekly_forecast<'py>(
    py: Python<'py>,
    master: &PyProduceMaster,
    observation: &str,
    rules_dir: Option<&str>,
    model: Option<&PyDistillModel>,
) -> PyResult<Py<PyAny>> {
    let input: gk_produce::pick::weekly::Observation = serde_json::from_str(observation)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let master = Arc::clone(&master.inner);
    let rules = if let Some(dir) = rules_dir.filter(|d| !d.is_empty() && !input.deck.is_empty()) {
        Some(load_weekly_rules(dir).map_err(PyValueError::new_err)?)
    } else {
        None
    };
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let result = py.allow_threads(move || {
        if let Some(rules) = rules.as_ref() {
            let ctx = gk_produce::pick::weekly::DeckContext {
                cards: &rules.cards,
                drinks: &rules.drinks,
                items: &rules.items,
                model: model_arc.as_deref(),
            };
            gk_produce::pick::weekly::project_with_context(&master, &input, Some(&ctx))
        } else {
            gk_produce::pick::weekly::project(&master, &input)
        }
    });
    to_py_json(py, &result)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, budget, actions_json, master, deals=32, seed0=5000, workers=1, model=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_shop_forecast<'py>(
    py: Python<'py>, lib: &PyLibrary, spec_json: &str, budget: i32, actions_json: &str,
    master: &PyProduceMaster, deals: usize, seed0: u64, workers: usize, model: Option<&PyDistillModel>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let offers: Vec<gk_produce::shop_forecast::ShopAction> = serde_json::from_str(actions_json)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let opts = RolloutOptions { deals: deals.max(1), seed0, workers: workers.max(1) };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model = model.map(|m| Arc::clone(&m.inner));
    let master = Arc::clone(&master.inner);
    let result = py.allow_threads(move || {
        gk_produce::shop_forecast::forecast(&spec, budget, &offers, &cards, &drinks, &master, opts, model.as_deref())
    }).map_err(|e| PyValueError::new_err(e.to_string()))?;
    to_py_json(py, &result)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, deals=8, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_drink_reserve<'py>(
    py: Python<'py>,
    lib: &PyLibrary,
    spec_json: &str,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions { deals: deals.max(1), seed0, workers: workers.max(1) };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model = model.map(|m| Arc::clone(&m.inner));
    let master = master.map(|m| Arc::clone(&m.inner));
    let reserve = py.allow_threads(move || {
        gk_produce::pick::drink_reserve(&spec, &cards, &drinks, master.as_deref(), opts, model.as_deref())
    }).map_err(|e| PyValueError::new_err(e.to_string()))?;
    to_py_json(py, &reserve)
}

#[pyfunction]
#[pyo3(signature = (lib, spec_json, candidates, max_slots=3, allow_skip=true, deals=32, seed0=5000, workers=1, model=None, master=None))]
#[allow(clippy::too_many_arguments)]
pub fn produce_rank_drinks(
    py: Python<'_>,
    lib: &PyLibrary,
    spec_json: &str,
    candidates: Vec<String>,
    max_slots: usize,
    allow_skip: bool,
    deals: usize,
    seed0: u64,
    workers: usize,
    model: Option<&PyDistillModel>,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let spec = parse_produce_stage_json(spec_json)?;
    let opts = RolloutOptions {
        deals: deals.max(1),
        seed0,
        workers: workers.max(1),
    };
    let cards = Arc::clone(&lib.cards);
    let drinks = Arc::clone(&lib.drinks);
    let model_arc = model.map(|m| Arc::clone(&m.inner));
    let master_arc = master.map(|m| Arc::clone(&m.inner));
    let ranked = py
        .allow_threads(move || {
            rank_drinks(
                &spec,
                &candidates,
                max_slots,
                allow_skip,
                &cards,
                &drinks,
                master_arc.as_deref(),
                opts,
                model_arc.as_deref(),
            )
        })
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    if ranked.iter().any(|r| r.produce_forecast.is_some()) {
        return to_py_json(py, &ranked);
    }
    let rows = ranked.into_iter().map(|r| {
        (r.candidate, r.mean_score, r.delta_vs_base, r.win_rate_vs_base, r.se,
         r.replace_slot, r.replaced, r.resulting_drinks)
    }).collect::<Vec<_>>();
    Ok(rows.into_pyobject(py)?.into_any().unbind())
}

// POLICY[OFFER-06] Direct Python defaults for the weekly heuristic.
#[pyfunction]
#[pyo3(signature = (status_json, options_json, master=None, consult_threshold=150, stamina_floor_ratio=0.30, oikomi_floor_ratio=0.55))]
pub fn produce_recommend_week<'py>(
    py: Python<'py>,
    status_json: &str,
    options_json: &str,
    master: Option<&PyProduceMaster>,
    consult_threshold: i32,
    stamina_floor_ratio: f64,
    oikomi_floor_ratio: f64,
) -> PyResult<Py<PyDict>> {
    let status: WeekStatus = serde_json::from_str(status_json)
        .map_err(|e| PyValueError::new_err(format!("invalid status_json: {e}")))?;
    let options: Vec<WeekOptionInput> = serde_json::from_str(options_json)
        .map_err(|e| PyValueError::new_err(format!("invalid options_json: {e}")))?;
    let params = WeekHeuristicParams {
        consult_threshold,
        stamina_floor_ratio,
        oikomi_floor_ratio,
        ..WeekHeuristicParams::default()
    };
    let rec = recommend_week_action(&status, &options, master.map(|m| m.inner.as_ref()), params)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;

    let out = PyDict::new(py);
    out.set_item("best_index", rec.best_index)?;
    out.set_item("kind", &rec.kind)?;
    out.set_item("stat", rec.stat.as_deref())?;
    out.set_item("score", rec.score)?;
    out.set_item("reason", &rec.reason)?;

    let ranked = PyList::empty(py);
    for item in &rec.ranked {
        let rd = PyDict::new(py);
        rd.set_item("option_index", item.option_index)?;
        rd.set_item("kind", &item.kind)?;
        rd.set_item("stat", item.stat.as_deref())?;
        rd.set_item("sp", item.sp)?;
        rd.set_item("score", item.score)?;
        rd.set_item("reason", &item.reason)?;
        ranked.append(rd)?;
    }
    out.set_item("ranked", ranked)?;
    Ok(out.unbind())
}

#[pyfunction]
#[pyo3(signature = (week, total_weeks=18, midterm_week=10, stamina=30, max_stamina=36, rests_left=2))]
pub fn produce_marginal_hp_eval(
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    stamina: i32,
    max_stamina: i32,
    rests_left: i32,
) -> f64 {
    marginal_hp_eval(week, total_weeks, midterm_week, stamina, max_stamina, rests_left)
}

/// Advance the Challenge P-item trigger counts by one event and return the counts with the rival multiplier.
///
/// `counts` holds `cards_acquired` / `slot1` / `school_end` / `every3` (missing keys are 0). `event` is
/// `"card"` (a card was acquired; `deck_len` is the deck size after it), `"school"` (a 授業 week ended) or
/// `"none"` (only compute the multiplier). Runs the emulator's own `ChallengeTriggers`, so the live
/// pass line and the emulator raise the rivals identically (`rival_mult` is 1.0 with no items).
#[pyfunction]
#[pyo3(signature = (items, counts=None, event="none", deck_len=0))]
pub fn produce_challenge_triggers<'py>(
    py: Python<'py>,
    items: Vec<String>,
    counts: Option<BTreeMap<String, u32>>,
    event: &str,
    deck_len: usize,
) -> PyResult<Py<PyDict>> {
    let loadout = ChallengeLoadout::from_items(items, &Default::default());
    let c = counts.unwrap_or_default();
    let get = |k: &str| c.get(k).copied().unwrap_or(0);
    let mut t = ChallengeTriggers {
        cards_acquired: get("cards_acquired"),
        slot1: get("slot1"),
        school_end: get("school_end"),
        every3: get("every3"),
    };
    match event {
        "card" => {
            t.on_card_acquired(&loadout, deck_len);
        }
        "school" => {
            t.on_school_end(&loadout);
        }
        "none" => {}
        other => return Err(PyValueError::new_err(format!("unknown challenge event `{other}`"))),
    }
    let d = PyDict::new(py);
    d.set_item("cards_acquired", t.cards_acquired)?;
    d.set_item("slot1", t.slot1)?;
    d.set_item("school_end", t.school_end)?;
    d.set_item("every3", t.every3)?;
    d.set_item("rival_mult", t.rival_mult(&loadout))?;
    // A supported passive with zero hits is distinct from an unmodelled item.
    d.set_item(
        "has_exam_buff",
        loadout.school_end_exam_buff.is_some() || loadout.every_3_cards_exam_buff.is_some(),
    )?;
    d.set_item("exam_effects", to_py_json(py, &t.exam_effects(&loadout))?)?;
    Ok(d.unbind())
}

#[pyfunction]
#[pyo3(signature = (
    week,
    total_weeks=18,
    midterm_week=10,
    is_lesson=false,
    stamina=30,
    max_stamina=36,
    rests_left=2,
    fail_score=0,
    clear_bonus=None,
    clear_score=None,
    perfect_score=None,
    stats=None,
    growth_mult=None,
    stat_cap=None,
    lesson_stat=None,
    overflow_split=true,
    rivals=None,
))]
#[allow(clippy::too_many_arguments)]
pub fn produce_battle_utility_for_week<'py>(
    py: Python<'py>,
    week: i32,
    total_weeks: i32,
    midterm_week: i32,
    is_lesson: bool,
    stamina: i32,
    max_stamina: i32,
    rests_left: i32,
    fail_score: i64,
    clear_bonus: Option<f64>,
    clear_score: Option<i64>,
    perfect_score: Option<i64>,
    stats: Option<[f64; 3]>,
    growth_mult: Option<[f64; 3]>,
    stat_cap: Option<i32>,
    lesson_stat: Option<usize>,
    overflow_split: bool,
    rivals: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyDict>> {
    let util = if is_lesson {
        gk_produce::pick::battle_utility_for_lesson(
            week,
            total_weeks,
            midterm_week,
            max_stamina,
            rests_left,
            clear_score,
            perfect_score,
            stats,
            growth_mult,
            stat_cap,
            lesson_stat,
            overflow_split,
        )
    } else if let Some(ref rv_obj) = rivals {
        let rival_bands = crate::parse_rival_bands_py(rv_obj)?;
        gk_produce::pick::battle_utility_for_exam(
            week,
            total_weeks,
            &rival_bands,
            fail_score,
            clear_bonus,
        )
    } else {
        battle_utility_for_week(
            week,
            total_weeks,
            midterm_week,
            false,
            stamina,
            max_stamina,
            rests_left,
            fail_score,
            clear_bonus,
        )
    };
    let kind = if is_lesson {
        "lesson"
    } else if week >= total_weeks.max(2) {
        "final"
    } else {
        "midterm"
    };
    crate::battle_utility_to_py(py, &util, Some(kind))
}

#[pyfunction]
#[pyo3(signature = (text, tooltip=None, state_json="{}", master=None))]
pub fn produce_score_event_choice<'py>(
    py: Python<'py>,
    text: &str,
    tooltip: Option<&str>,
    state_json: &str,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let state: EventEvalState = serde_json::from_str(state_json)
        .map_err(|e| PyValueError::new_err(format!("invalid state_json: {e}")))?;
    let sc = score_event_choice(text, tooltip, &state, master.map(|m| m.inner.as_ref()));
    to_py_json(py, &sc)
}

#[pyfunction]
#[pyo3(signature = (items, state_json, supported_scenario, prior_json=None, master=None, safe_default=false))]
pub fn produce_event_decision<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    state_json: &str,
    supported_scenario: bool,
    prior_json: Option<&str>,
    master: Option<&PyProduceMaster>,
    safe_default: bool,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let state = serde_json::from_str(state_json)
        .map_err(|e| PyValueError::new_err(format!("invalid state_json: {e}")))?;
    let prior = prior_json.map(serde_json::from_str).transpose()
        .map_err(|e| PyValueError::new_err(format!("invalid prior_json: {e}")))?;
    let decision = gk_produce_ui::event::decide_with_recovery(
        &scene, &state, master.map(|m| m.inner.as_ref()), prior, supported_scenario, safe_default,
    );
    to_py_json(py, &decision)
}

#[pyfunction]
#[pyo3(signature = (choices_json, state_json="{}", master=None))]
pub fn produce_rank_event_choices<'py>(
    py: Python<'py>,
    choices_json: &str,
    state_json: &str,
    master: Option<&PyProduceMaster>,
) -> PyResult<Py<PyAny>> {
    let choices: Vec<EventChoiceInput> = serde_json::from_str(choices_json)
        .map_err(|e| PyValueError::new_err(format!("invalid choices_json: {e}")))?;
    let state: EventEvalState = serde_json::from_str(state_json)
        .map_err(|e| PyValueError::new_err(format!("invalid state_json: {e}")))?;
    let ranked = rank_event_choices(&choices, &state, master.map(|m| m.inner.as_ref()));
    to_py_json(py, &ranked)
}

// ───────────────────────────── Produce safety guardrails ─────────────────────────────

type PySceneItem = (String, String, String, Option<[f32; 4]>);

fn py_items_to_scene(items: Vec<PySceneItem>) -> Vec<SceneItem> {
    items
        .into_iter()
        .map(|(text, kind, state, box_xywh)| SceneItem {
            text,
            kind,
            state,
            box_xywh,
            tile_class: String::new(),
        })
        .collect()
}

fn danger_report_to_py<'py>(py: Python<'py>, rep: &DangerReport) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("dangerous", rep.dangerous)?;
    d.set_item("in_consult_shop", rep.in_consult_shop)?;
    d.set_item("categories", rep.categories.clone())?;
    d.set_item("screen_summary", &rep.screen_summary)?;
    let matches = PyList::empty(py);
    for m in &rep.matches {
        let md = PyDict::new(py);
        md.set_item("category", &m.category)?;
        md.set_item("pattern", &m.pattern)?;
        md.set_item("matched_text", &m.matched_text)?;
        md.set_item("detail", &m.detail)?;
        matches.append(md)?;
    }
    d.set_item("matches", matches)?;
    Ok(d.unbind())
}

fn guard_decision_to_py<'py>(py: Python<'py>, dec: &GuardDecision) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("allowed", dec.allowed)?;
    d.set_item("decision", &dec.decision)?;
    d.set_item("label", &dec.label)?;
    d.set_item("reason", &dec.reason)?;
    d.set_item("category", dec.category.as_deref())?;
    d.set_item("matched_text", dec.matched_text.as_deref())?;
    d.set_item("block_reason", dec.block_reason.as_deref())?;
    d.set_item("in_consult_shop", dec.in_consult_shop)?;
    d.set_item("screen_summary", &dec.screen_summary)?;
    d.set_item("categories", dec.categories.clone())?;
    d.set_item("report", danger_report_to_py(py, &dec.report)?)?;
    Ok(d.unbind())
}

fn guard_audit_to_py<'py>(py: Python<'py>, entry: &GuardAuditEntry) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("ts", entry.ts)?;
    d.set_item("decision", &entry.decision)?;
    d.set_item("label", &entry.label)?;
    d.set_item("reason", &entry.reason)?;
    d.set_item("category", entry.category.as_deref())?;
    d.set_item("matched_text", entry.matched_text.as_deref())?;
    d.set_item("block_reason", entry.block_reason.as_deref())?;
    d.set_item("in_consult_shop", entry.in_consult_shop)?;
    d.set_item("screen_summary", &entry.screen_summary)?;
    d.set_item("categories", entry.categories.clone())?;
    Ok(d.unbind())
}

#[pyfunction]
#[pyo3(signature = (items, request_json, lib=None, layout_json=None))]
pub fn guard_authorize_tap(
    py: Python<'_>,
    items: Vec<PySceneItem>,
    request_json: &str,
    lib: Option<&PyLibrary>,
    layout_json: Option<&str>,
) -> PyResult<Py<PyAny>> {
    let request = serde_json::from_str(request_json)
        .map_err(|e| PyValueError::new_err(format!("invalid tap request: {e}")))?;
    let layout = layout_json.map(serde_json::from_str).transpose()
        .map_err(|e| PyValueError::new_err(format!("invalid layout target: {e}")))?;
    let decision = gk_produce_ui::account_guard::authorize_with_evidence(
        &py_items_to_scene(items), &request, lib.map(|lib| lib.catalog.as_ref()), layout.as_ref(),
    );
    to_py_json(py, &decision)
}

#[pyfunction]
pub fn guard_classify_danger<'py>(
    py: Python<'py>,
    items: Vec<PySceneItem>,
) -> PyResult<Py<PyDict>> {
    let scene = py_items_to_scene(items);
    let rep = classify_danger(&scene);
    danger_report_to_py(py, &rep)
}

#[pyfunction]
#[pyo3(signature = (items, label, reason="", allow_cancel=false, allow_unknown_dialog=false))]
pub fn guard_check_tap<'py>(
    py: Python<'py>,
    items: Vec<PySceneItem>,
    label: &str,
    reason: &str,
    allow_cancel: bool,
    allow_unknown_dialog: bool,
) -> PyResult<Py<PyDict>> {
    let scene = py_items_to_scene(items);
    let policy = GuardPolicy {
        allow_cancel,
        allow_unknown_dialog,
    };
    let dec = check_tap(&scene, label, reason, policy);
    guard_decision_to_py(py, &dec)
}

/// The quote supplies the controller's prior observation. Read prices and
/// effects independently from the configured local master catalog.
#[pyfunction]
pub fn guard_check_training<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    label: &str,
    reason: &str,
    catalog_path: &str,
    quote_json: &str,
) -> PyResult<Py<PyDict>> {
    let quote: gk_produce_ui::training_receipt::TrainingDebit = serde_json::from_str(quote_json)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let catalog = gk_produce::CustomCatalog::from_file(catalog_path)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let scene = py_any_to_scene(items)?;
    let dec = gk_produce_ui::guard::check_training_tap(&scene, label, reason, &catalog, &quote);
    guard_decision_to_py(py, &dec)
}

/// Stateful Rust produce safety guard with audit trail (`gk_produce::ProduceGuard`).
#[pyclass]
pub struct PyProduceGuard {
    inner: ProduceGuard,
}

#[pymethods]
impl PyProduceGuard {
    #[new]
    #[pyo3(signature = (allow_cancel=false, allow_unknown_dialog=false))]
    fn new(allow_cancel: bool, allow_unknown_dialog: bool) -> Self {
        Self {
            inner: ProduceGuard::new(GuardPolicy {
                allow_cancel,
                allow_unknown_dialog,
            }),
        }
    }

    #[getter]
    fn allow_cancel(&self) -> bool {
        self.inner.policy.allow_cancel
    }

    #[setter]
    fn set_allow_cancel(&mut self, value: bool) {
        self.inner.policy.allow_cancel = value;
    }

    #[getter]
    fn allow_unknown_dialog(&self) -> bool {
        self.inner.policy.allow_unknown_dialog
    }

    #[setter]
    fn set_allow_unknown_dialog(&mut self, value: bool) {
        self.inner.policy.allow_unknown_dialog = value;
    }

    fn classify<'py>(&self, py: Python<'py>, items: Vec<PySceneItem>) -> PyResult<Py<PyDict>> {
        let scene = py_items_to_scene(items);
        let rep = self.inner.classify(&scene);
        danger_report_to_py(py, &rep)
    }

    #[pyo3(signature = (items, label, reason="", allow_cancel=None, allow_unknown_dialog=None, ts=0.0))]
    fn check_tap<'py>(
        &mut self,
        py: Python<'py>,
        items: Vec<PySceneItem>,
        label: &str,
        reason: &str,
        allow_cancel: Option<bool>,
        allow_unknown_dialog: Option<bool>,
        ts: f64,
    ) -> PyResult<Py<PyDict>> {
        let scene = py_items_to_scene(items);
        let policy = GuardPolicy {
            allow_cancel: allow_cancel.unwrap_or(self.inner.policy.allow_cancel),
            allow_unknown_dialog: allow_unknown_dialog
                .unwrap_or(self.inner.policy.allow_unknown_dialog),
        };
        let dec = self
            .inner
            .check_tap(&scene, label, reason, Some(policy), ts);
        guard_decision_to_py(py, &dec)
    }

    fn audit_log<'py>(&self, py: Python<'py>) -> PyResult<Py<PyList>> {
        let list = PyList::empty(py);
        for entry in self.inner.audit_log() {
            list.append(guard_audit_to_py(py, entry)?)?;
        }
        Ok(list.unbind())
    }

    #[getter]
    fn blocked_count(&self) -> usize {
        self.inner.blocked_count()
    }

    fn block_events<'py>(&self, py: Python<'py>) -> PyResult<Py<PyList>> {
        let list = PyList::empty(py);
        for entry in self.inner.block_events() {
            list.append(guard_audit_to_py(py, entry)?)?;
        }
        Ok(list.unbind())
    }

    fn clear_audit_log(&mut self) {
        self.inner.clear_audit_log();
    }
}

// ───────────────────────────── Produce screen classifier & parsers ─────────────────────────────

fn py_elem_to_scene_item(obj: &Bound<'_, PyAny>, idx: usize) -> PyResult<SceneItem> {
    let dict_box = [0.1, (0.1 + 0.04 * idx as f32).min(0.92) as f64, 0.3, 0.04];
    let str_box = [0.1, (0.08 + 0.05 * idx as f32).min(0.92) as f64, 0.5, 0.04];
    let raw = extract_py_elem(obj, Some(dict_box), Some(str_box))?;
    Ok(SceneItem {
        text: raw.text,
        kind: raw.kind,
        state: raw.state,
        box_xywh: raw.box_xywh.map(box_f64_to_f32),
        tile_class: raw.tile_class,
    })
}

fn py_any_to_scene(scene: &Bound<'_, PyAny>) -> PyResult<Vec<SceneItem>> {
    if scene.is_none() {
        return Ok(Vec::new());
    }
    // `View`-like object with `.elements`
    if scene.hasattr("elements")? {
        let els = scene.getattr("elements")?;
        let mut out = Vec::new();
        for (idx, item) in els.try_iter()?.enumerate() {
            out.push(py_elem_to_scene_item(&item?, idx)?);
        }
        return Ok(out);
    }
    // Scene dict (`{"elements": [...]}` or `{"title", "dialog", "texts"}`)
    if let Ok(d) = scene.downcast::<PyDict>() {
        if let Some(els) = d.get_item("elements")? {
            if els.is_none() {
                return Ok(Vec::new());
            }
            let mut out = Vec::new();
            for (idx, item) in els.try_iter()?.enumerate() {
                out.push(py_elem_to_scene_item(&item?, idx)?);
            }
            return Ok(out);
        }
        let mut out = Vec::new();
        let mut y: f32 = 0.05;
        if let Some(t) = d.get_item("title")? {
            if let Ok(s) = t.extract::<String>() {
                if !s.trim().is_empty() {
                    out.push(SceneItem::with_box("text", s.trim(), [0.05, 0.02, 0.35, 0.04]));
                }
            }
        }
        if let Some(dl) = d.get_item("dialog")? {
            if let Ok(s) = dl.extract::<String>() {
                if !s.trim().is_empty() {
                    out.push(SceneItem::with_box("dialog", s.trim(), [0.1, 0.25, 0.8, 0.06]));
                }
            }
        }
        if let Some(texts) = d.get_item("texts")? {
            if !texts.is_none() {
                for item in texts.try_iter()? {
                    let s = item?.str()?.to_string();
                    out.push(SceneItem::with_box("text", s, [0.1, y, 0.6, 0.04]));
                    y = (y + 0.05).min(0.92);
                }
            }
        }
        return Ok(out);
    }
    // Multiline string
    if let Ok(s) = scene.extract::<String>() {
        return Ok(s
            .lines()
            .map(str::trim)
            .filter(|ln| !ln.is_empty())
            .enumerate()
            .map(|(i, ln)| {
                SceneItem::with_box(
                    "text",
                    ln,
                    [0.1, (0.08 + 0.05 * i as f32).min(0.92), 0.7, 0.04],
                )
            })
            .collect());
    }
    // Any iterable of scene items
    let mut out = Vec::new();
    for (idx, item) in scene.try_iter()?.enumerate() {
        out.push(py_elem_to_scene_item(&item?, idx)?);
    }
    Ok(out)
}

fn resolve_catalog<'a>(
    lib: Option<&'a PyLibrary>,
    card_names: Option<Vec<String>>,
    drink_names: Option<Vec<String>>,
    item_names: Option<Vec<String>>,
) -> Cow<'a, ScreenCatalog> {
    if let Some(lib) = lib {
        if card_names.is_none() && drink_names.is_none() && item_names.is_none() {
            return Cow::Borrowed(&lib.catalog);
        }
        let mut cat = (*lib.catalog).clone();
        if let Some(c) = card_names {
            cat = cat.with_card_names(&c);
        }
        if let Some(d) = drink_names {
            cat = cat.with_drink_names(&d);
        }
        if let Some(it) = item_names {
            cat = cat.with_item_names(&it);
        }
        return Cow::Owned(cat);
    }
    Cow::Owned(ScreenCatalog::from_names(
        card_names.as_deref().unwrap_or(&[]),
        drink_names.as_deref().unwrap_or(&[]),
        item_names.as_deref().unwrap_or(&[]),
    ))
}

fn to_py_json<'py, T: serde::Serialize>(py: Python<'py>, value: &T) -> PyResult<Py<PyAny>> {
    let v = serde_json::to_value(value).map_err(|e| PyValueError::new_err(e.to_string()))?;
    json_value_to_py(py, &v)
}

#[pyfunction]
#[pyo3(signature = (items, lib=None, card_names=None, drink_names=None, item_names=None, post_produce=false, in_consult=false))]
#[allow(clippy::too_many_arguments)]
pub fn inspect_produce_screen<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    lib: Option<&PyLibrary>,
    card_names: Option<Vec<String>>,
    drink_names: Option<Vec<String>>,
    item_names: Option<Vec<String>>,
    post_produce: bool,
    in_consult: bool,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, card_names, drink_names, item_names);
    let info = rs_inspect_produce_screen(
        &scene,
        cat.as_ref(),
        InspectOptions {
            post_produce,
            in_consult,
        },
    );
    to_py_json(py, &info)
}

#[pyfunction]
#[pyo3(signature = (items, total_weeks=18, midterm_week=10))]
pub fn parse_week_status<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    total_weeks: u32,
    midterm_week: u32,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let ws = rs_parse_week_status(&scene, total_weeks, midterm_week);
    to_py_json(py, &ws)
}

#[pyfunction]
#[pyo3(signature = (items, lib=None, card_names=None))]
pub fn parse_card_offers<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    lib: Option<&PyLibrary>,
    card_names: Option<Vec<String>>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, card_names, None, None);
    let res = rs_parse_card_offers(&scene, cat.as_ref());
    to_py_json(py, &res)
}

#[pyfunction]
#[pyo3(signature = (items, lib=None, drink_names=None))]
pub fn parse_drink_offers<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    lib: Option<&PyLibrary>,
    drink_names: Option<Vec<String>>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, None, drink_names, None);
    let res = rs_parse_drink_offers(&scene, cat.as_ref());
    to_py_json(py, &res)
}

#[pyfunction]
#[pyo3(signature = (items, kind="delete_pick", lib=None, card_names=None))]
pub fn parse_deck_picker<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    kind: &str,
    lib: Option<&PyLibrary>,
    card_names: Option<Vec<String>>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, card_names, None, None);
    let res = rs_parse_deck_picker(&scene, cat.as_ref(), kind);
    to_py_json(py, &res)
}

#[pyfunction]
#[pyo3(signature = (items, lib=None, master=None, card_names=None, drink_names=None, upgrade_count=0, delete_count=0))]
#[allow(clippy::too_many_arguments)]
pub fn parse_consult_shop<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    lib: Option<&PyLibrary>,
    master: Option<&PyProduceMaster>,
    card_names: Option<Vec<String>>,
    drink_names: Option<Vec<String>>,
    upgrade_count: i32,
    delete_count: i32,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, card_names, drink_names, None);
    let res = rs_parse_consult_shop(
        &scene,
        cat.as_ref(),
        master.map(|m| m.inner.as_ref()),
        upgrade_count,
        delete_count,
    );
    to_py_json(py, &res)
}

#[pyfunction]
pub fn parse_event_choices<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let res = rs_parse_event_choices(&scene);
    to_py_json(py, &res)
}

#[pyfunction]
pub fn parse_result_screen<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let res = rs_parse_result_screen(&scene);
    to_py_json(py, &res)
}

#[pyfunction]
#[pyo3(signature = (items, lib=None, drink_names=None))]
pub fn extract_bottom_bar_drinks(
    items: &Bound<'_, PyAny>,
    lib: Option<&PyLibrary>,
    drink_names: Option<Vec<String>>,
) -> PyResult<Vec<String>> {
    let scene = py_any_to_scene(items)?;
    let cat = resolve_catalog(lib, None, drink_names, None);
    Ok(rs_extract_bottom_bar_drinks(&scene, cat.as_ref()))
}

#[pyfunction]
pub fn parse_battle_hud<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let res = rs_parse_battle_hud(&scene);
    to_py_json(py, &res)
}

#[pyfunction]
#[pyo3(signature = (items, words=None))]
pub fn find_consult_exit<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
    words: Option<Vec<String>>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let target = match words {
        Some(ws) => {
            let refs: Vec<&str> = ws.iter().map(String::as_str).collect();
            rs_find_consult_exit(&scene, &refs)
        }
        None => rs_find_consult_exit(&scene, &["相談を終了", "相談終了", "終了", "戻る"]),
    };
    to_py_json(py, &target)
}

#[pyfunction]
pub fn find_supply_gift_target<'py>(
    py: Python<'py>,
    items: &Bound<'py, PyAny>,
) -> PyResult<Py<PyAny>> {
    let scene = py_any_to_scene(items)?;
    let target = rs_find_supply_gift_target(&scene);
    to_py_json(py, &target)
}

#[pyfunction]
pub fn score_overflow_row_text(text: &str) -> f64 {
    rs_score_overflow_row_text(text)
}

#[pyfunction]
pub fn training_fold_blurred_hud_digits(text: &str) -> Option<i32> {
    rs_fold_blurred_hud_digits(text)
}

#[pyfunction]
#[pyo3(signature = (entry_json, prev_counts, next_picks, allow_zero_tile=true))]
pub fn training_provable_option(
    entry_json: &str,
    prev_counts: Vec<usize>,
    next_picks: Vec<usize>,
    allow_zero_tile: bool,
) -> bool {
    let Ok(entry) = serde_json::from_str::<gk_produce::sim::CustomCardEntry>(entry_json) else {
        return false;
    };
    rs_is_provable_transition(&entry, &prev_counts, &next_picks, allow_zero_tile)
}

#[pyfunction]
pub fn training_find_balance_row(
    items: &Bound<'_, PyAny>,
    title_cy: f64,
    execute_cy: f64,
) -> PyResult<Option<(usize, usize, f64, f64)>> {
    let scene = py_any_to_scene(items)?;
    Ok(rs_find_balance_row(&scene, title_cy, execute_cy))
}

#[pyfunction]
pub fn training_success_matches(
    items: &Bound<'_, PyAny>,
) -> PyResult<Vec<(usize, Option<String>)>> {
    let scene = py_any_to_scene(items)?;
    Ok(rs_extract_training_success_matches(&scene))
}

// ───────────────────────────── PyMasterResolver ─────────────────────────────

fn parse_kind(kind: &str) -> PyResult<gk_produce::CatalogKind> {
    gk_produce::CatalogKind::parse(kind)
        .ok_or_else(|| PyValueError::new_err(format!("unknown catalog kind {kind:?}")))
}

#[allow(clippy::too_many_arguments)]
fn make_constraints(
    plans: Option<Vec<String>>,
    rarities: Option<Vec<String>>,
    upgraded: Option<bool>,
    ids: Option<Vec<String>>,
    prefer_ids: Option<Vec<String>>,
) -> gk_produce::Constraints {
    gk_produce::Constraints {
        plans: plans.unwrap_or_default(),
        rarities: rarities.unwrap_or_default(),
        upgraded,
        ids: ids.unwrap_or_default(),
        prefer_ids: prefer_ids.unwrap_or_default(),
    }
}

fn serde_to_py<T: serde::Serialize>(py: Python<'_>, v: &T) -> PyResult<Py<PyAny>> {
    let val = serde_json::to_value(v).map_err(|e| PyValueError::new_err(e.to_string()))?;
    json_value_to_py(py, &val)
}

/// Snap OCR'd names to masterdata entries (`gk-produce::resolve`). Load once with
/// `from_dir($GK_DATA/master)`; register memory / support / event catalogs with `set_catalog`.
#[pyclass]
pub struct PyMasterResolver {
    pub(crate) inner: gk_produce::MasterResolver,
}

#[pymethods]
impl PyMasterResolver {
    #[new]
    fn new() -> Self {
        Self {
            inner: gk_produce::MasterResolver::new(),
        }
    }

    #[staticmethod]
    fn from_dir(path: &str) -> PyResult<Self> {
        let inner = gk_produce::MasterResolver::from_dir(path)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { inner })
    }

    /// Replace one catalog from JSON `[{id, name, plan?, rarity?, desc?, aliases?}]`.
    fn set_catalog(&mut self, kind: &str, entries_json: &str) -> PyResult<usize> {
        let k = parse_kind(kind)?;
        let entries: Vec<gk_produce::CatalogEntry> = serde_json::from_str(entries_json)
            .map_err(|e| PyValueError::new_err(format!("invalid catalog JSON: {e}")))?;
        let n = entries.len();
        self.inner.set_catalog(k, entries);
        Ok(n)
    }

    /// Register extra spellings `{alias: canonical name}` for entries of `kind`; returns how many applied.
    fn add_aliases(&mut self, kind: &str, aliases: BTreeMap<String, String>) -> PyResult<usize> {
        let k = parse_kind(kind)?;
        Ok(self
            .inner
            .add_aliases(k, aliases.iter().map(|(a, c)| (a.as_str(), c.as_str()))))
    }

    /// Register the OCR-alias keys (`alias_of`) of the rule DBs under `rules_dir` (cards, items, drinks).
    fn add_rule_aliases(&mut self, rules_dir: &str) -> PyResult<usize> {
        let a = gk_rules::RuleAliases::load(rules_dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(self.inner.add_rule_aliases(&a))
    }

    fn count(&self, kind: &str) -> PyResult<usize> {
        Ok(self.inner.len(parse_kind(kind)?))
    }

    /// The catalog entry with this id as a dict, or None.
    fn entry(&self, py: Python<'_>, kind: &str, id: &str) -> PyResult<Option<Py<PyAny>>> {
        match self.inner.entry(parse_kind(kind)?, id) {
            Some(e) => Ok(Some(serde_to_py(py, e)?)),
            None => Ok(None),
        }
    }

    /// Resolve one read; returns the resolution dict (id, name, confidence, …) or None when the
    /// catalog is empty / the text folds to nothing.
    #[pyo3(signature = (kind, text, desc=None, plans=None, rarities=None, upgraded=None, ids=None, prefer_ids=None))]
    #[allow(clippy::too_many_arguments)]
    fn resolve(
        &self,
        py: Python<'_>,
        kind: &str,
        text: &str,
        desc: Option<String>,
        plans: Option<Vec<String>>,
        rarities: Option<Vec<String>>,
        upgraded: Option<bool>,
        ids: Option<Vec<String>>,
        prefer_ids: Option<Vec<String>>,
    ) -> PyResult<Option<Py<PyAny>>> {
        let k = parse_kind(kind)?;
        let c = make_constraints(plans, rarities, upgraded, ids, prefer_ids);
        let q = gk_produce::ResolveQuery {
            text: text.to_string(),
            desc,
        };
        let res = py.allow_threads(|| self.inner.resolve(k, &q, &c));
        match res {
            Some(r) => Ok(Some(serde_to_py(py, &r)?)),
            None => Ok(None),
        }
    }

    /// Resolve an on-screen list of `(text, desc_or_None)` rows (or plain strings). Returns
    /// `[{index, role: entry|description|duplicate, of_index, resolution}]`; `unique=None` uses the
    /// kind's default (P-items unique, cards/drinks not).
    #[pyo3(signature = (kind, rows, plans=None, rarities=None, upgraded=None, ids=None, prefer_ids=None, unique=None))]
    #[allow(clippy::too_many_arguments)]
    fn resolve_list(
        &self,
        py: Python<'_>,
        kind: &str,
        rows: Vec<Bound<'_, PyAny>>,
        plans: Option<Vec<String>>,
        rarities: Option<Vec<String>>,
        upgraded: Option<bool>,
        ids: Option<Vec<String>>,
        prefer_ids: Option<Vec<String>>,
        unique: Option<bool>,
    ) -> PyResult<Py<PyAny>> {
        let k = parse_kind(kind)?;
        let c = make_constraints(plans, rarities, upgraded, ids, prefer_ids);
        let mut qs = Vec::with_capacity(rows.len());
        for row in rows {
            if let Ok(s) = row.extract::<String>() {
                qs.push(gk_produce::ResolveQuery { text: s, desc: None });
            } else {
                let (text, desc): (String, Option<String>) = row.extract()?;
                qs.push(gk_produce::ResolveQuery { text, desc });
            }
        }
        let out = py.allow_threads(|| self.inner.resolve_list(k, &qs, &c, unique));
        serde_to_py(py, &out)
    }
}

const TERMINAL_SHARED_CACHE_CAP: usize = 8;

#[derive(Clone, Debug, PartialEq, Eq)]
struct TerminalSharedCacheKey {
    master_dir: String,
    rules_dir: String,
    idol: String,
    model_id: u64,
    config_hash: u64,
}

fn terminal_shared_cache_key(
    master_dir: &str,
    rules_dir: &str,
    config: &gk_produce::sim::ProduceSimConfig,
    model_id: u64,
) -> Result<TerminalSharedCacheKey, String> {
    use std::collections::hash_map::DefaultHasher;
    use std::hash::{Hash, Hasher};

    let config_bytes = serde_json::to_vec(config).map_err(|e| e.to_string())?;
    let mut hasher = DefaultHasher::new();
    config_bytes.hash(&mut hasher);
    std::env::var("GK_DISTILL_PLANS").ok().hash(&mut hasher);
    Ok(TerminalSharedCacheKey {
        master_dir: master_dir.to_string(),
        rules_dir: rules_dir.to_string(),
        idol: config.idol.clone(),
        model_id,
        config_hash: hasher.finish(),
    })
}

fn get_or_insert_terminal_shared_cache_in(
    lru: &mut std::collections::VecDeque<(
        TerminalSharedCacheKey,
        Arc<gk_produce::sim::terminal::SharedCaches>,
    )>,
    key: TerminalSharedCacheKey,
    cap: usize,
) -> Arc<gk_produce::sim::terminal::SharedCaches> {
    if let Some(pos) = lru.iter().position(|(k, _)| *k == key) {
        let entry = lru.remove(pos).unwrap();
        let shared = Arc::clone(&entry.1);
        lru.push_back(entry);
        return shared;
    }
    if cap > 0 && lru.len() >= cap {
        lru.pop_front();
    }
    let shared = Arc::new(gk_produce::sim::terminal::SharedCaches::default());
    if cap > 0 {
        lru.push_back((key, Arc::clone(&shared)));
    }
    shared
}

fn get_or_insert_terminal_shared_cache(
    key: TerminalSharedCacheKey,
) -> Arc<gk_produce::sim::terminal::SharedCaches> {
    use std::collections::VecDeque;
    use std::sync::{Mutex, OnceLock};

    static CACHE: OnceLock<
        Mutex<VecDeque<(TerminalSharedCacheKey, Arc<gk_produce::sim::terminal::SharedCaches>)>>,
    > = OnceLock::new();
    let mutex = CACHE.get_or_init(|| Mutex::new(VecDeque::with_capacity(TERMINAL_SHARED_CACHE_CAP)));
    let mut lru = mutex.lock().unwrap_or_else(|e| e.into_inner());
    get_or_insert_terminal_shared_cache_in(&mut lru, key, TERMINAL_SHARED_CACHE_CAP)
}

#[pyfunction]
#[pyo3(signature = (master_dir, rules_dir, request_json, setup_json, model = None))]
pub fn produce_terminal(
    py: Python<'_>,
    master_dir: String,
    rules_dir: String,
    request_json: String,
    setup_json: String,
    model: Option<&PyDistillModel>,
) -> PyResult<Py<PyAny>> {
    use gk_produce::sim::{terminal, ProduceSimEnv};
    let model_id = model.map_or(0, |m| m.id);
    let model = model.map(|m| Arc::clone(&m.inner));
    let mut request: terminal::Request =
        serde_json::from_str(&request_json).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let result = py.allow_threads(move || {
        let env = ProduceSimEnv::load(&master_dir, &rules_dir)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let root = std::path::Path::new(&master_dir)
            .parent()
            .ok_or_else(|| PyValueError::new_err("missing data directory"))?;
        gk_produce::formation::restore_setup(
            &env,
            &root.join("inventory"),
            &mut request.config,
            &setup_json,
        )
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let cache_key =
            terminal_shared_cache_key(&master_dir, &rules_dir, &request.config, model_id)
                .map_err(PyValueError::new_err)?;
        let shared = get_or_insert_terminal_shared_cache(cache_key);
        terminal::evaluate_with_model_and_shared(&env, request, model.as_deref(), Some(shared))
            .map_err(|e| PyValueError::new_err(e.to_string()))
    })?;
    to_py_json(py, &result)
}

#[cfg(test)]
mod terminal_shared_cache_tests {
    use super::*;
    use std::collections::VecDeque;

    #[test]
    fn shared_cache_key_changes_with_every_relevant_dimension() {
        let cfg = gk_produce::sim::ProduceSimConfig::default();
        let k0 = terminal_shared_cache_key("/m", "/r", &cfg, 0).unwrap();
        assert_eq!(k0, terminal_shared_cache_key("/m", "/r", &cfg, 0).unwrap());

        let mut cfg_deals = cfg.clone();
        cfg_deals.deals += 1;
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_deals, 0).unwrap());

        let mut cfg_idol = cfg.clone();
        cfg_idol.idol = "葛城リーリヤ【白線】".into();
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_idol, 0).unwrap());

        let mut cfg_level = cfg.clone();
        cfg_level.producer_level += 1;
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_level, 0).unwrap());

        let mut cfg_weights = cfg.clone();
        cfg_weights.plan_weights = Some(gk_exam::PlanWeights::sense());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_weights, 0).unwrap());

        let mut cfg_policy = cfg.clone();
        cfg_policy.battle_policy = Some(gk_exam::BattlePolicyMode::Heuristic);
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg_policy, 0).unwrap());

        assert_ne!(k0, terminal_shared_cache_key("/m2", "/r", &cfg, 0).unwrap());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r2", &cfg, 0).unwrap());
        assert_ne!(k0, terminal_shared_cache_key("/m", "/r", &cfg, 1).unwrap());
    }

    #[test]
    fn shared_cache_lru_reuses_promotes_and_evicts_oldest() {
        let mut lru = VecDeque::new();
        let mk = |n: u64| TerminalSharedCacheKey {
            master_dir: "/m".into(),
            rules_dir: "/r".into(),
            idol: format!("idol-{n}"),
            model_id: 0,
            config_hash: n,
        };
        let a = get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2);
        let b = get_or_insert_terminal_shared_cache_in(&mut lru, mk(2), 2);
        assert!(!Arc::ptr_eq(&a, &b));
        // Hit on mk(1) returns exact same Arc and promotes it ahead of mk(2).
        let a2 = get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2);
        assert!(Arc::ptr_eq(&a, &a2));
        // Inserting mk(3) evicts mk(2), keeping mk(1).
        let _c = get_or_insert_terminal_shared_cache_in(&mut lru, mk(3), 2);
        assert_eq!(lru.len(), 2);
        assert!(Arc::ptr_eq(
            &a,
            &get_or_insert_terminal_shared_cache_in(&mut lru, mk(1), 2)
        ));
        let b2 = get_or_insert_terminal_shared_cache_in(&mut lru, mk(2), 2);
        assert!(!Arc::ptr_eq(&b, &b2));
    }
}

fn farm_input<T: serde::de::DeserializeOwned>(raw: &str) -> PyResult<T> {
    serde_json::from_str(raw).map_err(|e| PyValueError::new_err(e.to_string()))
}

#[pyfunction]
pub fn farm_validate_policy(py: Python<'_>, policy_json: &str) -> PyResult<Py<PyAny>> {
    let policy: gk_produce::farm::FarmPolicy = farm_input(policy_json)?;
    let master: PathBuf = py.import("gk.exam.master")?.call_method0("master_dir")?.extract()?;
    let rules: PathBuf = py.import("gk.exam.rulelang")?.call_method0("rules_dir")?.extract()?;
    py.allow_threads(|| {
        gk_produce::ProduceSimEnv::load(master, rules)
            .and_then(|env| policy.validate(&env))
            .map_err(|e| PyValueError::new_err(e.to_string()))
    })?;
    to_py_json(py, &policy)
}

#[pyfunction]
pub fn farm_decide(
    py: Python<'_>,
    kind: &str,
    policy_json: &str,
    state_json: &str,
    offers_json: &str,
) -> PyResult<Py<PyAny>> {
    use gk_produce::farm::*;
    let p = farm_input(policy_json)?;
    let s = farm_input(state_json)?;
    let decision = match kind {
        "reward" => decide_reward(&p, &s, &farm_input::<Vec<_>>(offers_json)?),
        "schedule" => decide_schedule(&p, &s, &farm_input::<Vec<_>>(offers_json)?),
        "shop" => decide_shop(&p, &s, &farm_input::<Vec<_>>(offers_json)?),
        _ => return Err(PyValueError::new_err("unknown farm decision kind")),
    };
    to_py_json(py, &decision)
}
