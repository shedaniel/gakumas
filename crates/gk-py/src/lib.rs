use std::collections::{BTreeMap, HashMap};
use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use gk_exam::{
    Action, BeamConfig, BeamMode, CardMods, CardPool, DRINK_BASE, DelayedEntry, DistillModel,
    ExamRng, FRESH_GOOD, FRESH_IMPRESSION, FRESH_PERFECT, ForcedChoice, MetaPhase, Objective,
    OptionKey, PctEntry, PctKind, PlanWeights, RACE_Z, REST, RepeatEntry, Rng, RolloutPolicy,
    SearchConfig, SearchResult, StageSetup, State, TriggerEntry, TurnBuff, add_stage, apply,
    beam_evaluate, begin, choice_points, end_turn, evaluate, evaluate_choices, evaluate_spread,
    legal_actions, new_state, new_state_with_pool, playable, playout_with_policy, projection,
    rollout_decks, shuffle_pile, step, value, variants, weights_for,
};
use gk_rules::{
    Card, CardRule, CardType, Drink, Effect, ItemRule, StanceKind, TriggerData, TurnType,
    load_cards, load_drinks, load_item_db,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple};
use serde::Deserialize;
use smallvec::SmallVec;

// ───────────────────────────── helpers ─────────────────────────────

fn parse_turn_type(s: &str) -> Option<TurnType> {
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
    if let Some(r) = cfg.rules {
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

#[derive(Debug, Deserialize)]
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
    repeat: Vec<(i32, bool, i32, Option<i32>)>,
    #[serde(default)]
    next_cost: Option<(i32, i32)>,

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
}

#[derive(Debug, Deserialize)]
struct TriggerSnapshot {
    trigger: TriggerData,
    left: Option<i32>,
    expiry: Option<usize>,
    #[serde(default)]
    count: i32,
    owner: Option<usize>,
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

    s.tbuff = [0; 14];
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

    // Parse Python `s.fresh` entries: "good" / "perfect" / "impression", tbuff names, "no_tag:<t>", "pct:<key>:<idx>".
    s.fresh_res = 0;
    s.fresh_tbuff = 0;
    s.fresh_no_tag.clear();
    let mut fresh_pct_from: HashMap<String, usize> = HashMap::new();
    for f in &snap.fresh {
        match f.as_str() {
            "good" => s.fresh_res |= FRESH_GOOD,
            "perfect" => s.fresh_res |= FRESH_PERFECT,
            "impression" => s.fresh_res |= FRESH_IMPRESSION,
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
            let fresh_from = fresh_pct_from.get(&k).copied();
            for (idx, (val, turns)) in entries.into_iter().enumerate() {
                s.pct.push(PctEntry {
                    kind: kind.clone(),
                    value: val,
                    turns,
                    fresh: fresh_from.is_some_and(|from| idx >= from),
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
            });
            next_id += 1;
        }
        s.next_trigger_id = next_id;
    }

    s.repeat = snap
        .repeat
        .into_iter()
        .map(|(n, active_only, uses, turns)| RepeatEntry {
            n,
            active_only,
            uses,
            turns,
        })
        .collect();
    s.next_cost = snap.next_cost;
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
    Ok(s)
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
struct PyLibrary {
    cards: BTreeMap<String, Card>,
    items: BTreeMap<String, ItemRule>,
    drinks: BTreeMap<String, Drink>,
}

#[pymethods]
impl PyLibrary {
    #[staticmethod]
    fn from_dir(rules_dir: &str) -> PyResult<Self> {
        let dir = Path::new(rules_dir);
        let cards = load_cards(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let items = load_item_db(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let drinks = load_drinks(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { cards, items, drinks })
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

/// Loaded distilled paired-Q or learned state-value neural model (`.npz` or `.json`).
#[pyclass]
struct PyDistillModel {
    inner: Arc<DistillModel>,
}

#[pymethods]
impl PyDistillModel {
    #[staticmethod]
    fn load(path: &str) -> PyResult<Self> {
        let m = DistillModel::load(path).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { inner: Arc::new(m) })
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

/// Stateful Rust exam battle simulator & CRN search handle exposed to Python.
#[pyclass]
struct PyExam {
    state: State,
    rng: Rng,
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
        let parsed_types: Option<Vec<TurnType>> = turn_types.map(|ts| {
            ts.iter()
                .filter_map(|t| parse_turn_type(t))
                .collect::<Vec<_>>()
        });
        add_stage(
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

    // ── Getters ──

    #[getter]
    fn score(&self) -> i64 {
        self.state.score
    }

    #[getter]
    fn stamina(&self) -> i32 {
        self.state.stamina
    }

    #[getter]
    fn max_stamina(&self) -> i32 {
        self.state.max_stamina
    }

    #[getter]
    fn genki(&self) -> i32 {
        self.state.genki
    }

    #[getter]
    fn impression(&self) -> i32 {
        self.state.impression
    }

    #[getter]
    fn focus(&self) -> i32 {
        self.state.focus
    }

    #[getter]
    fn motivation(&self) -> i32 {
        self.state.motivation
    }

    #[getter]
    fn good(&self) -> i32 {
        self.state.good
    }

    #[getter]
    fn perfect(&self) -> i32 {
        self.state.perfect
    }

    #[getter]
    fn fullpower(&self) -> i32 {
        self.state.fullpower
    }

    #[getter]
    fn enthusiasm(&self) -> i32 {
        self.state.enthusiasm
    }

    #[getter]
    fn turn(&self) -> usize {
        self.state.turn
    }

    #[getter]
    fn max_turns(&self) -> usize {
        self.state.max_turns
    }

    #[getter]
    fn plays_left(&self) -> i32 {
        self.state.plays_left
    }

    #[getter]
    fn turn_over(&self) -> bool {
        self.state.turn_over
    }

    #[getter]
    fn done(&self) -> bool {
        self.state.done
    }

    #[getter]
    fn known(&self) -> usize {
        self.state.known
    }

    fn set_known(&mut self, known: usize) {
        self.state.known = known;
    }

    #[getter]
    fn reshuffle_pos(&self) -> usize {
        self.state.reshuffle_pos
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

    #[getter]
    fn stance_level(&self) -> u8 {
        self.state.stance_level
    }

    #[getter]
    fn hand(&self) -> Vec<usize> {
        self.state.hand.to_vec()
    }

    #[getter]
    fn deck(&self) -> Vec<usize> {
        self.state.deck.to_vec()
    }

    #[getter]
    fn discard(&self) -> Vec<usize> {
        self.state.discard.to_vec()
    }

    #[getter]
    fn drinks(&self) -> Vec<Option<String>> {
        self.state
            .drinks
            .iter()
            .map(|slot| slot.as_ref().map(|d| d.name.clone()))
            .collect()
    }

    #[getter]
    fn is_lesson(&self) -> bool {
        self.state.is_lesson
    }

    #[getter]
    fn clear_score(&self) -> Option<i64> {
        self.state.clear_score
    }

    #[getter]
    fn perfect_score(&self) -> Option<i64> {
        self.state.perfect_score
    }

    #[getter]
    fn removed(&self) -> Vec<usize> {
        self.state.removed.to_vec()
    }

    #[getter]
    fn held(&self) -> Vec<usize> {
        self.state.held.to_vec()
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

    #[getter]
    fn meta(&self) -> u8 {
        self.state.meta as u8
    }

    #[getter]
    fn trigger_count(&self) -> usize {
        self.state.triggers.len()
    }

    // ── Core engine operations ──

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

    fn end_turn(&mut self) {
        end_turn(&mut self.state, &mut self.rng);
    }

    fn step(&mut self, action: i32) {
        step(&mut self.state, Action::from_i32(action), &mut self.rng);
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
        Self {
            state: self.state.clone(),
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
        plan_weights: Option<&str>,
    ) -> (f64, Vec<i64>) {
        let state_clone = self.state.clone();
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let weights = plan_weights
            .map(PlanWeights::for_plan)
            .unwrap_or_else(|| weights_for(&state_clone));
        py.allow_threads(move || {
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
        })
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
        elim0=8,
        expand=true,
        only=None,
        collect_traces=true,
        horizon=0,
        plan_weights=None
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
        plan_weights: Option<&str>,
    ) -> PyResult<Py<PyDict>> {
        let eff_obj = objective.or(if self.state.is_lesson && target.is_none() {
            Some("lesson")
        } else {
            None
        });
        let obj = Objective::from_name(eff_obj, target).map_err(PyValueError::new_err)?;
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
            weights: plan_weights.map(PlanWeights::for_plan),
            collect_traces,
            horizon,
        };
        let state_clone = self.state.clone();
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
        width=48,
        depth=10,
        worlds=8,
        expand=true,
        only=None,
        collect_traces=true,
        rollout_depth=1,
        mode="auto",
        plan_weights=None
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
        plan_weights: Option<&str>,
    ) -> PyResult<Py<PyDict>> {
        let eff_obj = objective.or(if self.state.is_lesson && target.is_none() {
            Some("lesson")
        } else {
            None
        });
        let obj = Objective::from_name(eff_obj, target).map_err(PyValueError::new_err)?;
        let beam_mode = BeamMode::from_name(mode).map_err(PyValueError::new_err)?;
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
            weights: plan_weights.map(PlanWeights::for_plan),
            collect_traces,
            rollout_depth: rollout_depth.max(1),
            mode: beam_mode,
        };
        let state_clone = self.state.clone();
        let model_arc = model.map(|m| Arc::clone(&m.inner));
        let res = py.allow_threads(move || beam_evaluate(&state_clone, &cfg, model_arc.as_deref()));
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
        plan_weights=None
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
        plan_weights: Option<&str>,
    ) -> PyResult<Py<PyDict>> {
        let cfg = SearchConfig {
            budget_s: budget,
            max_rollouts,
            workers: workers.max(1),
            seed,
            eps,
            depth,
            collect_traces,
            weights: plan_weights.map(PlanWeights::for_plan),
            ..Default::default()
        };
        let state_clone = self.state.clone();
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
        model=None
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
    ) -> PyResult<Vec<(Py<PyTuple>, f64, usize, f64)>> {
        let eff_obj = objective.or(if self.state.is_lesson && target.is_none() {
            Some("lesson")
        } else {
            None
        });
        let obj = Objective::from_name(eff_obj, target).map_err(PyValueError::new_err)?;
        let cfg = SearchConfig {
            budget_s: budget,
            max_rollouts,
            objective: obj,
            target,
            workers: workers.max(1),
            seed,
            ..Default::default()
        };
        let state_clone = self.state.clone();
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
        known_deal=false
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
        plan_weights: Option<&str>,
        solver: &str,
        beam_width: usize,
        beam_depth: usize,
        beam_worlds: usize,
        beam_mode: &str,
        beam_rollout_depth: usize,
        known_deal: bool,
    ) -> PyResult<Py<PyDict>> {
        let eff_obj = objective.or(if self.state.is_lesson && target.is_none() {
            Some("lesson")
        } else {
            None
        });
        let obj = Objective::from_name(eff_obj, target).map_err(PyValueError::new_err)?;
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
        let weights = plan_weights.map(PlanWeights::for_plan);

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
    let (_base_deck, custom, setup) = parse_stage_json(stage_json, &lib.cards)?;
    let mut resolved_decks = Vec::with_capacity(decks.len());
    for deck_names in &decks {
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
    let lib_cards = lib.cards.clone();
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

#[pymodule]
fn gk_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("REST", REST)?;
    m.add("DRINK_BASE", DRINK_BASE)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(load_rules_summary, m)?)?;
    m.add_function(wrap_pyfunction!(rollout_deck, m)?)?;
    m.add_class::<PyLibrary>()?;
    m.add_class::<PyDistillModel>()?;
    m.add_class::<PyExam>()?;
    Ok(())
}
