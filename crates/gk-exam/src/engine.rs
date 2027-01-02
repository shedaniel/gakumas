use std::collections::{BTreeMap, HashSet};
use std::sync::Arc;

use gk_rules::{
    Card, CardType, Cond, Effect, Resource, StanceKind, TriggerData, TriggerEvent, TurnType,
    ValueSource,
};
use smallvec::SmallVec;

use crate::pool::CardPool;
use crate::rng::{ExamRng, Rng};
use crate::state::{
    ANXIETY_MULT, Action, BAD_MULT, CardMods, ChoiceRecord, DIRTY_CARDS, DIRTY_COLD, DIRTY_DECK,
    DIRTY_DELAYED, DIRTY_DISCARD, DIRTY_DRINKS, DIRTY_HAND, DIRTY_HELD, DIRTY_MODS, DIRTY_MULTS,
    DIRTY_PCT, DIRTY_REMOVED, DIRTY_TRIGGERS, DOUBLE_COST_MULT, DRAW_PER_TURN, DelayedEntry,
    FRESH_GOOD, FRESH_IMPRESSION, FRESH_PERFECT, FULLPOWER_AT, FiredRecord, ForcedChoice,
    GOOD_MULT, HALF_COST_MULT, HAND_MAX, MetaPhase, OptionKey, PERFECT_PER_TURN, PctEntry,
    PctKind, REST_HEAL, RepeatEntry, State, TURN_BUFF_COUNT, TriggerEntry, TurnBuff, WHIM_COSTS,
    is_debuff_kind, stance_cost_mult, stance_index, stance_score_mult,
};

#[inline(always)]
fn ceil_eps_i64(x: f64) -> i64 {
    let y = x - 1e-9;
    // Exact inline SSE2 ceil for |y| < 2^52 (avoids libm PLT call and register spills).
    if y.abs() < 4_503_599_627_370_496.0 {
        let t = y as i64;
        t + i64::from(y > t as f64)
    } else {
        y.ceil() as i64
    }
}

#[inline(always)]
fn ceil_eps_i32(x: f64) -> i32 {
    let y = x - 1e-9;
    if y > (i32::MIN as f64) && y < (i32::MAX as f64) {
        let t = y as i32;
        t + i32::from(y > t as f64)
    } else {
        y.ceil() as i32
    }
}

#[inline(always)]
fn ceil_i32(y: f64) -> i32 {
    if y > (i32::MIN as f64) && y < (i32::MAX as f64) {
        let t = y as i32;
        t + i32::from(y > t as f64)
    } else {
        y.ceil() as i32
    }
}

/// Create a fresh exam state matching `sim.new_state`.
pub fn new_state<R: ExamRng>(
    deck: &[Card],
    turns: &[f64],
    stamina: i32,
    rng: &mut R,
    max_stamina: Option<i32>,
    lib: Option<&BTreeMap<String, Card>>,
    start: bool,
) -> State {
    let empty_lib = BTreeMap::new();
    let (pool, deck_ids) = CardPool::build(deck, lib.unwrap_or(&empty_lib));
    new_state_with_pool(Arc::new(pool), &deck_ids, turns, stamina, rng, max_stamina, start)
}

/// Create a fresh exam state reusing a prebuilt `Arc<CardPool>` (zero per-playout catalogue clone).
pub fn new_state_with_pool<R: ExamRng>(
    pool: Arc<CardPool>,
    deck_ids: &[crate::pool::CardId],
    turns: &[f64],
    stamina: i32,
    rng: &mut R,
    max_stamina: Option<i32>,
    start: bool,
) -> State {
    let mut order: SmallVec<[usize; 32]> = (0..deck_ids.len()).collect();
    rng.shuffle(&mut order);
    let mut deck_pile = SmallVec::with_capacity(deck_ids.len());
    let mut innate = SmallVec::<[usize; 8]>::new();
    for i in order {
        if pool.get(deck_ids[i]).start_in_hand {
            innate.push(i);
        } else {
            deck_pile.push(i);
        }
    }
    // Top of the deck is the end of the list
    deck_pile.extend(innate);

    let mut s = build_state_with_deck(pool, deck_ids, deck_pile, turns, stamina, max_stamina);
    if start {
        let pool_ref = Arc::clone(&s.pool);
        let mut dirty = 0u16;
        start_turn_with_pool(&mut s, &pool_ref, rng, true, &mut dirty);
    }
    s
}

/// Create a fresh exam state without shuffling `deck` (for callers like `build_keyed_state_with`
/// that immediately populate `s.deck` in a deterministic coupled order).
pub(crate) fn new_state_with_pool_unshuffled(
    pool: Arc<CardPool>,
    deck_ids: &[crate::pool::CardId],
    turns: &[f64],
    stamina: i32,
    max_stamina: Option<i32>,
) -> State {
    build_state_with_deck(
        pool,
        deck_ids,
        SmallVec::with_capacity(deck_ids.len()),
        turns,
        stamina,
        max_stamina,
    )
}

fn build_state_with_deck(
    pool: Arc<CardPool>,
    deck_ids: &[crate::pool::CardId],
    deck_pile: SmallVec<[usize; 32]>,
    turns: &[f64],
    stamina: i32,
    max_stamina: Option<i32>,
) -> State {
    let mut cards = SmallVec::with_capacity(deck_ids.len());
    let mut mods = SmallVec::with_capacity(deck_ids.len());
    for &id in deck_ids {
        cards.push(id);
        mods.push(CardMods::default());
    }

    let mut mults = SmallVec::with_capacity(turns.len());
    mults.extend_from_slice(turns);

    let mut triggers = crate::state::TriggerList::default();
    let mut next_trigger_id = 1u64;
    for (i, &cid) in cards.iter().enumerate() {
        for e in &pool.get(cid).effects {
            if let Effect::Growth { event, mods: gmods } = e {
                let ev = event.data();
                let then: Vec<Effect> = gmods
                    .iter()
                    .map(|m| Effect::CardMod(m.data().clone()))
                    .collect();
                let trig = TriggerData {
                    event: ev.event,
                    then,
                    filter: ev.filter.clone(),
                    n: ev.n,
                    limit: ev.limit,
                    turns: None,
                    cond: ev.cond.clone(),
                    until: None,
                    direct: ev.direct,
                };
                triggers.push(TriggerEntry {
                    id: next_trigger_id,
                    trigger: Arc::new(trig),
                    left: None,
                    expiry: None,
                    count: 0,
                    owner: Some(i),
                    per_turn: None,
                    fired_this_turn: 0,
                    replay_self: false,
                });
                next_trigger_id += 1;
            }
        }
    }

    State {
        pool,
        cards,
        mods,
        deck: deck_pile,
        hand: SmallVec::new(),
        discard: SmallVec::new(),
        removed: SmallVec::new(),
        held: SmallVec::new(),
        turn: 1,
        max_turns: turns.len(),
        mults,
        turn_types: SmallVec::new(),
        score: 0,
        stamina,
        max_stamina: max_stamina.unwrap_or(stamina),
        genki: 0,
        impression: 0,
        focus: 0,
        motivation: 0,
        good: 0,
        perfect: 0,
        fullpower: 0,
        fullpower_total: 0,
        enthusiasm: 0,
        consumed_genki: 0,
        consumed_impression: 0,
        consumed_stamina: 0,
        stance: None,
        stance_level: 0,
        stance_counts: [0; 4],
        stance_changes: 0,
        tbuff: [0; TURN_BUFF_COUNT],
        no_tag_buffs: SmallVec::new(),
        cost_cut: 0,
        debuff_immune: 0,
        debuff_order: SmallVec::new(),
        pct: SmallVec::new(),
        fresh_res: 0,
        fresh_tbuff: 0,
        fresh_no_tag: SmallVec::new(),
        plays_left: 1,
        cards_used: 0,
        turn_uses: 0,
        turn_active_uses: 0,
        turn_mental_uses: 0,
        delayed: Vec::new(),
        triggers,
        next_trigger_id,
        repeat: SmallVec::new(),
        next_cost: None,
        next_cost_filter: String::new(),
        turn_over: false,
        done: false,
        trouble: 0,
        last_type: None,
        extra_draw: 0,
        meta: MetaPhase::None,
        meta_half: 0,
        unfresh: false,
        whim: SmallVec::new(),
        known: 0,
        reshuffle_u: None,
        reshuffle_pos: 0,
        forced: Vec::new(),
        chosen: Vec::new(),
        skipped: BTreeMap::new(),
        drinks: SmallVec::new(),
        is_lesson: false,
        clear_score: None,
        perfect_score: None,
        fired_log: None,
        utility: None,
        support_upgrades: None,
        support_spent: (0, 0),
    }
}

/// Start turn 1 on a state built with `start = false` (after `add_stage`).
pub fn begin<R: ExamRng>(s: &mut State, rng: &mut R) {
    let pool = Arc::clone(&s.pool);
    let mut dirty = 0u16;
    start_turn_with_pool(s, &pool, rng, true, &mut dirty);
}

pub(crate) fn begin_with_pool<R: ExamRng>(s: &mut State, pool: &CardPool, rng: &mut R) {
    let mut dirty = 0u16;
    start_turn_with_pool(s, pool, rng, true, &mut dirty);
}

// ───────────────────────────── scoring & conditions ─────────────────────────────

#[inline]
pub fn resource_value(s: &State, res: Resource) -> i32 {
    match res {
        Resource::Genki => s.genki,
        Resource::Impression => s.impression,
        Resource::Focus => s.focus,
        Resource::Motivation => s.motivation,
        Resource::Good => s.good,
        Resource::Perfect => s.perfect,
        Resource::Fullpower => s.fullpower,
        Resource::Stamina => s.stamina,
        Resource::Enthusiasm => s.enthusiasm,
    }
}

#[inline]
fn set_resource(s: &mut State, res: Resource, val: i32) {
    match res {
        Resource::Genki => s.genki = val,
        Resource::Impression => s.impression = val,
        Resource::Focus => s.focus = val,
        Resource::Motivation => s.motivation = val,
        Resource::Good => s.good = val,
        Resource::Perfect => s.perfect = val,
        Resource::Fullpower => s.fullpower = val,
        Resource::Stamina => s.stamina = val,
        Resource::Enthusiasm => s.enthusiasm = val,
    }
}

#[inline]
pub fn source_value(s: &State, src: ValueSource) -> f64 {
    match src {
        ValueSource::Genki => s.genki as f64,
        ValueSource::Impression => s.impression as f64,
        ValueSource::Focus => s.focus as f64,
        ValueSource::Motivation => s.motivation as f64,
        ValueSource::Good => s.good as f64,
        ValueSource::Perfect => s.perfect as f64,
        ValueSource::Fullpower => s.fullpower as f64,
        ValueSource::Stamina => s.stamina as f64,
        ValueSource::Enthusiasm => s.enthusiasm as f64,
        ValueSource::Score => s.score as f64,
        ValueSource::FullpowerTotal => s.fullpower_total as f64,
        ValueSource::ConsumedGenki => s.consumed_genki as f64,
        ValueSource::ConsumedImpression => s.consumed_impression as f64,
        ValueSource::ConsumedStamina => s.consumed_stamina as f64,
    }
}

/// One parameter hit, matching `sim._hit`.
pub fn score_hit(
    s: &mut State,
    base: f64,
    focus_mult: f64,
    good_mult: f64,
    enth_mult: f64,
) -> i64 {
    if base <= 0.0 || s.tbuff(TurnBuff::Slump) > 0 {
        return 0;
    }
    let mut boost_focus = 0.0;
    let mut nervous = 0.0;
    let mut boost_good = 0.0;
    let mut score_boost = 0.0;
    let mut score_down = 0.0;
    if !s.pct.is_empty() {
        for e in &s.pct {
            match e.kind {
                PctKind::BoostFocus => boost_focus += e.value,
                PctKind::Nervous => nervous += e.value,
                PctKind::BoostGood => boost_good += e.value,
                PctKind::ScoreBoost => score_boost += e.value,
                PctKind::ScoreDown => score_down += e.value,
                _ => {}
            }
        }
    }
    let focus = if boost_focus == 0.0 {
        s.focus as i64
    } else {
        ceil_eps_i64(s.focus as f64 * (1.0 + boost_focus / 100.0))
    };
    let v = ceil_eps_i64(
        (base + focus as f64 * focus_mult + s.enthusiasm as f64 * enth_mult - nervous).max(0.0),
    );
    let mut m = 1.0;
    if s.good > 0 {
        let bonus = (GOOD_MULT - 1.0)
            + if s.perfect > 0 {
                PERFECT_PER_TURN * s.good as f64
            } else {
                0.0
            };
        m *= 1.0 + bonus * good_mult * (1.0 + boost_good / 100.0);
    }
    m *= stance_score_mult(s.stance, s.stance_level);
    if score_boost != 0.0 {
        m *= 1.0 + score_boost / 100.0;
    }
    if score_down != 0.0 {
        m *= (1.0 - score_down / 100.0).max(0.0);
    }
    if s.meta != MetaPhase::None {
        m *= s.meta.score_mult();
    }
    if s.tbuff(TurnBuff::Bad) > 0 {
        m *= BAD_MULT;
    }
    let pts = ceil_eps_i64(ceil_eps_i64(v as f64 * m) as f64 * s.turn_mult());
    s.score += pts;
    pts
}

fn debuff_count(s: &State) -> i32 {
    let mut n = 0i32;
    for idx in 0..TURN_BUFF_COUNT {
        if s.tbuff[idx] > 0 {
            let is_deb = matches!(
                idx,
                1 | 2 | 3 | 7 | 8 | 9 | 10 | 11 | 12 | 13
            );
            if is_deb {
                n += 1;
            }
        }
    }
    n += s.no_tag_buffs.iter().filter(|(_, rem)| *rem > 0).count() as i32;
    for dk in [PctKind::ScoreDown, PctKind::Timid, PctKind::Nervous, PctKind::HandDown] {
        if s.pct.iter().any(|p| p.kind == dk) {
            n += 1;
        }
    }
    if s.cost_cut < 0 {
        n += 1;
    }
    n
}

/// Evaluate a condition predicate against state (`sim.check`).
#[inline]
pub fn eval_cond(s: &State, c: &Cond) -> bool {
    match c {
        Cond::Res { res, op, value } => op.eval_f64(source_value(s, *res), *value),
        Cond::Active { res } => resource_value(s, *res) > 0,
        Cond::Inactive { res } => resource_value(s, *res) <= 0,
        Cond::StaminaPct { op, value } => {
            let v = 100.0 * s.stamina as f64 / s.max_stamina.max(1) as f64;
            op.eval_f64(v, *value)
        }
        Cond::Stance {
            name,
            value,
            negate,
        } => {
            let r = s.stance == Some(*name) && (*value == 0 || s.stance_level as i32 == *value);
            r != *negate
        }
        Cond::AnyStance { negate } => s.stance.is_some() != *negate,
        Cond::TurnGe { value, negate } => (s.turn as i32 >= *value) != *negate,
        Cond::TurnsLeftLe { value, negate } => (s.turns_left() as i32 <= *value) != *negate,
        Cond::TurnEq { value, negate } => (s.turn as i32 == *value) != *negate,
        Cond::LastTurn { negate } => (s.turn == s.max_turns) != *negate,
        Cond::TroubleGe { value, negate } => (s.trouble >= *value) != *negate,
        Cond::RemovedGe { op, value, negate } => {
            op.eval_f64(s.removed.len() as f64, *value as f64) != *negate
        }
        Cond::PileGe { value, negate } => {
            ((s.deck.len() + s.discard.len()) as i32 >= *value) != *negate
        }
        Cond::StanceCount {
            name,
            op,
            value,
            negate,
        } => {
            let cnt = s.stance_counts[stance_index(*name)] as f64;
            op.eval_f64(cnt, *value as f64) != *negate
        }
        Cond::StanceChanges { op, value, negate } => {
            op.eval_f64(s.stance_changes as f64, *value as f64) != *negate
        }
        Cond::ClearPctLe { value, negate } => {
            let ok = match s.clear_score {
                Some(clear) if clear > 0 => (100.0 * s.score as f64 / clear as f64) <= *value + 1e-9,
                _ => true,
            };
            ok != *negate
        }
        Cond::FullpowerTotalGe { op, value, negate } => {
            op.eval_f64(s.fullpower_total as f64, *value as f64) != *negate
        }
        Cond::HandTroubleGe { op, value, negate } => {
            let count = s
                .hand
                .iter()
                .filter(|&&i| s.card(i).card_type == CardType::Trouble)
                .count() as f64;
            op.eval_f64(count, *value as f64) != *negate
        }
        Cond::LastType { name, negate } => (s.last_type == Some(*name)) != *negate,
        Cond::TurnType { name, negate } => (s.turn_type(None) == Some(*name)) != *negate,
        Cond::Never {} => false,
        _ => eval_cond_slow(s, c),
    }
}

#[cold]
#[inline(never)]
fn eval_cond_slow(s: &State, c: &Cond) -> bool {
    match c {
        Cond::PileTroubleGe { value, negate } => {
            let count = s
                .deck
                .iter()
                .chain(s.discard.iter())
                .filter(|&&i| s.card(i).card_type == CardType::Trouble)
                .count() as i32;
            (count >= *value) != *negate
        }
        Cond::RemovedRarity {
            name,
            op,
            value,
            negate,
        } => {
            let rars: SmallVec<[&str; 4]> = name.split(',').collect();
            let count = s
                .removed
                .iter()
                .filter(|&&i| {
                    let r = s.card(i).rarity.as_str();
                    rars.iter().any(|&w| w.eq_ignore_ascii_case(r))
                })
                .count() as f64;
            op.eval_f64(count, *value as f64) != *negate
        }
        Cond::DeckRarityGe {
            name,
            op,
            value,
            negate,
        } => {
            let min_rank = rarity_rank(name);
            let count = s
                .deck
                .iter()
                .chain(s.hand.iter())
                .chain(s.discard.iter())
                .chain(s.held.iter())
                .chain(s.removed.iter())
                .filter(|&&i| rarity_rank(&s.card(i).rarity) >= min_rank)
                .count() as f64;
            op.eval_f64(count, *value as f64) != *negate
        }
        Cond::DebuffCount { op, value, negate } => {
            op.eval_f64(debuff_count(s) as f64, *value as f64) != *negate
        }
        Cond::HandNamedGe {
            name,
            op,
            value,
            negate,
        } => {
            let count = s
                .hand
                .iter()
                .filter(|&&i| s.card(i).name.starts_with(name.as_str()))
                .count() as f64;
            op.eval_f64(count, *value as f64) != *negate
        }
        Cond::Buff { name, negate } => {
            let active = if let Some(tb) = TurnBuff::from_name(name) {
                s.tbuff(tb) > 0
            } else if let Some(tag) = name.strip_prefix("no_tag:") {
                s.no_tag_buffs.iter().any(|(t, rem)| t == tag && *rem > 0)
            } else {
                false
            };
            active != *negate
        }
        _ => unreachable!(),
    }
}

fn rarity_rank(r: &str) -> u8 {
    if r.eq_ignore_ascii_case("N") {
        1
    } else if r.eq_ignore_ascii_case("R") {
        2
    } else if r.eq_ignore_ascii_case("SR") {
        3
    } else if r.eq_ignore_ascii_case("SSR") {
        4
    } else if r.eq_ignore_ascii_case("LEGEND") {
        5
    } else {
        0
    }
}

#[inline]
fn next_card_filter_matches(c: &Card, filter: &str) -> bool {
    if filter.is_empty() {
        return true;
    }
    if filter == "active" {
        return c.card_type == CardType::Active;
    }
    if filter == "mental" {
        return c.card_type == CardType::Mental;
    }
    if let Some(target) = filter.strip_prefix("name:") {
        let base = c.name.trim_end_matches('+');
        return base == target || c.name.starts_with(target);
    }
    true
}

#[inline]
fn repeat_matches(c: &Card, r: &RepeatEntry) -> bool {
    // Legend skill cards (`rarity == "legend"`) are immune to `スキルカード追加発動` (`RepeatNext`)
    // and leave pending repeat entries unconsumed for the next matching non-Legend card.
    !c.rarity.eq_ignore_ascii_case("legend")
        && (!r.active_only || c.card_type == CardType::Active)
        && next_card_filter_matches(c, &r.filter)
}

#[inline]
fn consume_repeat(s: &mut State, card: &Card, dirty: &mut u16) -> i32 {
    if let Some(idx) = s.repeat.iter().position(|r| repeat_matches(card, r)) {
        let n = s.repeat[idx].n;
        if s.repeat[idx].uses <= 1 {
            s.repeat.remove(idx);
        } else {
            s.repeat[idx].uses -= 1;
        }
        *dirty |= DIRTY_COLD;
        1 + n
    } else {
        1
    }
}

#[inline]
fn res_cost_amount(s: &State, amt: i32) -> i32 {
    if amt > 0 && s.tbuff(TurnBuff::ResCostUp) > 0 {
        ceil_eps_i32(amt as f64 * DOUBLE_COST_MULT)
    } else {
        amt
    }
}

#[inline]
fn stamina_cost_for(s: &State, inst: usize, c: &Card) -> i32 {
    let mut cost = (c.cost + s.mods[inst].cost).max(0);
    if let Some(w) = s.whim_cost(inst) {
        cost = w;
    }
    if let Some((nc, _)) = s.next_cost {
        if next_card_filter_matches(c, &s.next_cost_filter) {
            cost = nc;
        }
    }
    let mut m = stance_cost_mult(s.stance, s.stance_level);
    if s.tbuff(TurnBuff::HalfCost) > 0 {
        m *= HALF_COST_MULT;
    }
    if s.tbuff(TurnBuff::DoubleCost) > 0 {
        m *= DOUBLE_COST_MULT;
    }
    let scaled = if m == 1.0 {
        cost
    } else {
        ceil_eps_i32(cost as f64 * m)
    };
    (scaled - s.cost_cut).max(0)
}

/// Stamina cost of card instance `inst`, matching `sim.stamina_cost`.
#[inline]
pub fn stamina_cost(s: &State, inst: usize) -> i32 {
    stamina_cost_for(s, inst, s.card(inst))
}

#[inline]
fn playable_for(s: &State, inst: usize, c: &Card) -> bool {
    if s.tbuff(TurnBuff::NoCard) > 0 {
        return false;
    }
    if (c.card_type == CardType::Active && s.tbuff(TurnBuff::NoActive) > 0)
        || (c.card_type == CardType::Mental && s.tbuff(TurnBuff::NoMental) > 0)
    {
        return false;
    }
    if !s.no_tag_buffs.is_empty()
        && s.no_tag_buffs
            .iter()
            .any(|(tag, rem)| *rem > 0 && c.tags.contains(tag.as_str()))
    {
        return false;
    }
    for cond in &c.conds {
        if !eval_cond(s, cond) {
            return false;
        }
    }
    for &(res, amt) in &c.res_costs {
        if resource_value(s, res) < res_cost_amount(s, amt) {
            return false;
        }
    }
    let cost = stamina_cost_for(s, inst, c);
    if c.direct {
        cost <= s.stamina
    } else {
        cost <= s.stamina + s.genki
    }
}

/// Whether card instance `inst` can currently be played (`sim.playable`).
pub fn playable(s: &State, inst: usize) -> bool {
    playable_for(s, inst, s.card(inst))
}

/// Playable deduplicated hand card instances, usable deduplicated P-drink slots, then `Action::Rest` (`sim.legal_actions`).
pub fn legal_actions(s: &State) -> Vec<Action> {
    action_list(s, true).into_vec()
}

pub(crate) fn action_list(s: &State, include_drinks: bool) -> SmallVec<[Action; 10]> {
    let mut acts = SmallVec::new();
    if s.done || s.turn_over {
        return acts;
    }
    // POLICY[BATTLE-01] Collapse equal hand cards and same-name drinks before search.
    if s.tbuff(TurnBuff::NoCard) == 0 && !s.hand.is_empty() {
        let no_whim = s.whim.is_empty();
        let mut seen: SmallVec<[(crate::pool::CardId, CardMods); 8]> = SmallVec::new();
        for &inst in &s.hand {
            let cid = s.cards[inst];
            let imods = s.mods[inst];
            if no_whim
                && seen
                    .iter()
                    .any(|&(scid, smods)| smods == imods && scid == cid)
            {
                continue;
            }
            let c = s.pool.get(cid);
            if playable_for(s, inst, c) {
                // Same title and mods may hide different permanent training effects.
                if !seen.iter().any(|&(scid, smods)| {
                    if smods != imods {
                        return false;
                    }
                    if scid == cid {
                        return true;
                    }
                    let sc = s.pool.get(scid);
                    sc.card_type == c.card_type
                        && sc.cost == c.cost
                        && sc.name.len() == c.name.len()
                        && sc == c
                }) {
                    seen.push((cid, imods));
                    acts.push(Action::Play(inst));
                }
            }
        }
    }
    if include_drinks && !s.drinks.is_empty() {
        let mut seen_drinks: SmallVec<[&str; 4]> = SmallVec::new();
        for (slot, d) in s.drinks.iter().enumerate() {
            if let Some(drink) = d {
                let name = drink.name.as_str();
                if !seen_drinks.contains(&name) {
                    seen_drinks.push(name);
                    acts.push(Action::Drink(slot));
                }
            }
        }
    }
    acts.push(Action::Rest);
    acts
}

// ───────────────────────────── zones & choices ─────────────────────────────

/// Shuffle all cards in `deck` except the top `s.known` cards (`sim.shuffle_pile`).
pub fn shuffle_pile<R: ExamRng>(s: &mut State, rng: &mut R) {
    let k = s.known.min(s.deck.len());
    let n = s.deck.len() - k;
    rng.shuffle(&mut s.deck[..n]);
}

/// Reshuffle `s.discard` into `s.deck` (top = `deck.last()`).
///
/// When `s.reshuffle_u` carries inferred backward Fisher-Yates `[lo, hi)` intervals for the
/// deal's continuous RNG stream starting at `s.reshuffle_pos`, run backward FY
/// (`for i = n-1 down to 1: swap(arr[i], arr[floor(u_k * (i+1))])`, front-draw -> reversed onto
/// `s.deck`) sampling each `u_k` uniformly from `[lo_k, hi_k)` and advancing `s.reshuffle_pos += n - 1`.
/// Otherwise fall back to `rng.shuffle_instances(&mut s.deck)`.
fn reshuffle_discard<R: ExamRng>(s: &mut State, rng: &mut R) {
    let n = s.discard.len();
    if let Some(ref stream) = s.reshuffle_u {
        if s.reshuffle_pos < stream.len() && n >= 2 {
            let mut arr = std::mem::take(&mut s.discard);
            let pos = s.reshuffle_pos;
            for step in 0..(n - 1) {
                let i = n - 1 - step;
                let m = i + 1;
                let idx = pos + step;
                let j = if idx < stream.len() {
                    let (lo, hi) = stream[idx];
                    if lo >= 0.0 && lo < hi && hi <= 1.0 {
                        let eps = 1e-12_f64.min((hi - lo) * 1e-6);
                        let u = (lo + eps) + (hi - lo - 2.0 * eps) * rng.next_f64();
                        ((u * (m as f64)) as usize).min(m - 1)
                    } else {
                        rng.gen_range(m)
                    }
                } else {
                    rng.gen_range(m)
                };
                arr.swap(i, j);
            }
            s.reshuffle_pos = pos + (n - 1);
            arr.reverse();
            s.deck = arr;
            return;
        }
        if n >= 2 {
            s.reshuffle_pos += n - 1;
        }
    }
    std::mem::swap(&mut s.deck, &mut s.discard);
    rng.shuffle_instances(&mut s.deck);
}

/// スキルカードサポート: equipped supports may upgrade a card as it enters the hand
/// (`State::support_upgrades`; at most one success per support per turn).
fn support_upgrade_roll<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    inst: usize,
    dirty: &mut u16,
) {
    let Some(ups) = s.support_upgrades.as_deref() else {
        return;
    };
    let Some(upgraded) = pool.upgrade_of(s.cards[inst]) else {
        return;
    };
    if s.support_spent.0 != s.turn {
        s.support_spent = (s.turn, 0);
    }
    let tt = s.turn_type(None);
    let turn = s.turn;
    let mut spent = s.support_spent.1;
    let mut did_upgrade = false;
    for (k, u) in ups.iter().enumerate().take(32) {
        if spent & (1 << k) != 0 || u.turn_type.is_some_and(|t| Some(t) != tt) {
            continue;
        }
        if rng.support_roll(turn, inst, u.key) < u.permil {
            spent |= 1 << k;
            did_upgrade = true;
            break;
        }
    }
    if did_upgrade {
        s.cards[inst] = upgraded;
        s.support_spent.1 = spent;
        *dirty |= DIRTY_CARDS;
    }
}

pub fn draw_cards<R: ExamRng>(s: &mut State, rng: &mut R, n: usize) {
    let pool = Arc::clone(&s.pool);
    let mut dirty = 0u16;
    draw_cards_with_pool(s, &pool, rng, n, &mut dirty);
}

fn draw_cards_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    n: usize,
    dirty: &mut u16,
) {
    for _ in 0..n {
        if s.deck.is_empty() {
            if s.discard.is_empty() {
                return;
            }
            reshuffle_discard(s, rng);
            *dirty |= DIRTY_DECK | DIRTY_DISCARD;
        }
        let Some(inst) = s.deck.pop() else {
            return;
        };
        *dirty |= DIRTY_DECK;
        if s.hand.len() < HAND_MAX {
            s.hand.push(inst);
            *dirty |= DIRTY_HAND;
            support_upgrade_roll(s, pool, rng, inst, dirty);
            fire_triggers(
                s,
                pool,
                rng,
                TriggerEvent::Move,
                "hand",
                0,
                None,
                Some(inst),
                0,
                None,
                false,
                dirty,
            );
        } else {
            s.discard.push(inst);
            *dirty |= DIRTY_DISCARD;
        }
    }
}

fn new_card_inst(s: &mut State, cid: crate::pool::CardId) -> usize {
    let idx = s.cards.len();
    s.cards.push(cid);
    s.mods.push(CardMods::default());
    idx
}

pub fn upgrade_inst(s: &mut State, inst: usize) {
    let cid = s.cards[inst];
    if let Some(u) = s.pool.upgrade_of(cid) {
        s.cards[inst] = u;
    }
}

const CARD_IMPRESSION_MOD_ALL: &str = "add_card_impression";
const CARD_IMPRESSION_MOD_INST_PREFIX: &str = "add_card_impression:";

fn add_card_impression_mod(s: &mut State, target: Option<usize>, delta: i32, dirty: &mut u16) {
    if delta == 0 {
        return;
    }
    *dirty |= DIRTY_PCT;
    if let Some(inst) = target {
        let key = format!("{CARD_IMPRESSION_MOD_INST_PREFIX}{inst}");
        for e in &mut s.pct {
            if let PctKind::Other(ref k) = e.kind {
                if k == &key {
                    e.value += delta as f64;
                    return;
                }
            }
        }
        s.pct.push(PctEntry {
            kind: PctKind::Other(key),
            value: delta as f64,
            turns: None,
            fresh: false,
        });
    } else {
        for e in &mut s.pct {
            if let PctKind::Other(ref k) = e.kind {
                if k == CARD_IMPRESSION_MOD_ALL {
                    e.value += delta as f64;
                    return;
                }
            }
        }
        s.pct.push(PctEntry {
            kind: PctKind::Other(CARD_IMPRESSION_MOD_ALL.to_string()),
            value: delta as f64,
            turns: None,
            fresh: false,
        });
    }
}

fn apply_card_mod(s: &mut State, inst: usize, field: &str, delta: i32, dirty: &mut u16) {
    match field {
        "param" => {
            s.mods[inst].param += delta;
            *dirty |= DIRTY_MODS;
        }
        "times" => {
            s.mods[inst].times += delta;
            *dirty |= DIRTY_MODS;
        }
        "cost" | "stamina_cost" => {
            s.mods[inst].cost += delta;
            *dirty |= DIRTY_MODS;
        }
        "genki" => {
            s.mods[inst].genki += delta;
            *dirty |= DIRTY_MODS;
        }
        "impression" => {
            add_card_impression_mod(s, Some(inst), delta, dirty);
        }
        other => {
            s.record_skip(&format!("CardMod:{other}"));
            *dirty |= DIRTY_COLD;
        }
    }
}

fn scope_instances(s: &State, scope: &str, owner: Option<usize>) -> Vec<usize> {
    match scope {
        "self" => owner.into_iter().collect(),
        "hand" => s.hand.to_vec(),
        "held" => s.held.to_vec(),
        "all" => all_active_piles(s),
        "active" => all_active_piles(s)
            .into_iter()
            .filter(|&i| s.card(i).card_type == CardType::Active)
            .collect(),
        "mental" => all_active_piles(s)
            .into_iter()
            .filter(|&i| s.card(i).card_type == CardType::Mental)
            .collect(),
        _ => {
            if let Some(rest) = scope.strip_prefix("tag:") {
                let (tag, only) = match rest.split_once('+') {
                    Some((t, o)) => (t, Some(o)),
                    None => (rest, None),
                };
                all_active_piles(s)
                    .into_iter()
                    .filter(|&i| {
                        let c = s.card(i);
                        c.tags.contains(tag)
                            && match only {
                                None => true,
                                Some("active") => c.card_type == CardType::Active,
                                Some("mental") => c.card_type == CardType::Mental,
                                Some("trouble") => c.card_type == CardType::Trouble,
                                Some(_) => false,
                            }
                    })
                    .collect()
            } else if let Some(prefix) = scope.strip_prefix("name:") {
                all_active_piles(s)
                    .into_iter()
                    .filter(|&i| s.card(i).name.starts_with(prefix))
                    .collect()
            } else {
                Vec::new()
            }
        }
    }
}

fn all_active_piles(s: &State) -> Vec<usize> {
    let mut out =
        Vec::with_capacity(s.deck.len() + s.hand.len() + s.discard.len() + s.held.len());
    out.extend_from_slice(&s.deck);
    out.extend_from_slice(&s.hand);
    out.extend_from_slice(&s.discard);
    out.extend_from_slice(&s.held);
    out
}

pub fn option_key(s: &State, inst: Option<usize>) -> OptionKey {
    match inst {
        None => OptionKey::None,
        Some(i) => OptionKey::Card {
            name: s.card(i).name.clone(),
            mods: s.mods[i],
        },
    }
}

pub fn distinct(s: &State, pool: &[usize]) -> Vec<usize> {
    // POLICY[BATTLE-01] Popup choices use the coarser name and modifiers key.
    let mut seen: HashSet<(&str, CardMods)> = HashSet::with_capacity(pool.len());
    let mut out = Vec::with_capacity(pool.len());
    for &i in pool {
        let k = (s.card(i).name.as_str(), s.mods[i]);
        if seen.insert(k) {
            out.push(i);
        }
    }
    out
}

pub fn choose<R: ExamRng>(
    s: &mut State,
    rng: &mut R,
    kind: &str,
    opts: &[Option<usize>],
) -> Option<usize> {
    let keys: Vec<OptionKey> = opts.iter().map(|&o| option_key(s, o)).collect();
    let mut picked: Option<usize> = None;
    if !s.forced.is_empty() {
        let want = s.forced.remove(0);
        picked = match want {
            ForcedChoice::None => keys.iter().position(|k| matches!(k, OptionKey::None)),
            ForcedChoice::Exact(target) => keys.iter().position(|k| k == &target),
            ForcedChoice::Name(target_name) => keys.iter().position(|k| match k {
                OptionKey::Card { name, .. } => name == &target_name,
                OptionKey::None => false,
            }),
        };
    }
    // POLICY[BATTLE-02] Sample an unresolved simulation answer uniformly.
    let idx = picked.unwrap_or_else(|| {
        if opts.len() > 1 {
            rng.gen_range(opts.len())
        } else {
            0
        }
    });
    let chosen_key = keys[idx].clone();
    s.chosen.push(ChoiceRecord {
        kind: kind.to_string(),
        options: keys,
        chosen: chosen_key,
    });
    opts[idx]
}

/// Choice points encountered by playing `action` from `s` with given `forced` choices (`sim.choice_points`).
pub fn choice_points(s: &State, action: Action, forced: &[ForcedChoice]) -> Vec<ChoiceRecord> {
    let mut c = s.clone();
    c.forced = forced.to_vec();
    c.chosen.clear();
    let mut rng = Rng::seed_from_u64(0);
    apply(&mut c, action, &mut rng);
    c.chosen
}

#[inline]
fn remove_one(pile: &mut SmallVec<[usize; 32]>, target: usize) -> bool {
    if let Some(pos) = pile.iter().position(|&x| x == target) {
        pile.remove(pos);
        true
    } else {
        false
    }
}

#[inline]
fn remove_one_hand(pile: &mut SmallVec<[usize; 8]>, target: usize) -> bool {
    if let Some(pos) = pile.iter().position(|&x| x == target) {
        pile.remove(pos);
        true
    } else {
        false
    }
}

#[allow(clippy::too_many_arguments)]
fn apply_zone<R: ExamRng>(
    s: &mut State,
    card_pool: &CardPool,
    op: &str,
    n: i32,
    src: &str,
    where_: &str,
    name: &str,
    rng: &mut R,
    owner: Option<usize>,
    dirty: &mut u16,
) {
    *dirty |= DIRTY_CARDS
        | DIRTY_MODS
        | DIRTY_DECK
        | DIRTY_HAND
        | DIRTY_DISCARD
        | DIRTY_REMOVED
        | DIRTY_HELD
        | DIRTY_COLD;
    let count = n.max(0) as usize;
    match op {
        "upgrade_hand" => {
            let hand_copy: SmallVec<[usize; 8]> = s.hand.clone();
            for i in hand_copy {
                upgrade_inst(s, i);
            }
        }
        "replace_hand" => {
            let hand_len = s.hand.len();
            s.discard.extend_from_slice(&s.hand);
            s.hand.clear();
            draw_cards_with_pool(s, card_pool, rng, hand_len, dirty);
        }
        "gen_sleepy" => {
            let sleepy_id = s.pool.sleepy_id();
            for _ in 0..count {
                if s.debuff_immune > 0 {
                    s.debuff_immune -= 1;
                    continue;
                }
                let inst = new_card_inst(s, sleepy_id);
                s.trouble += 1;
                if where_ == "top" {
                    s.deck.push(inst);
                } else if where_ == "discard" {
                    s.discard.push(inst);
                } else {
                    let pos = rng.gen_range(s.deck.len() + 1);
                    s.deck.insert(pos, inst);
                }
            }
        }
        "gen_named" => {
            let cid = s.pool.id_by_name(name).or_else(|| {
                s.pool
                    .cards()
                    .iter()
                    .enumerate()
                    .find(|(_, c)| c.name.starts_with(name))
                    .map(|(idx, _)| crate::CardId(idx as u16))
            });
            if let Some(cid) = cid {
                let limit = count.max(1);
                let is_trouble = s.pool.get(cid).card_type == CardType::Trouble;
                for _ in 0..limit {
                    let inst = new_card_inst(s, cid);
                    if is_trouble {
                        s.trouble += 1;
                    }
                    if where_ == "top" {
                        s.deck.push(inst);
                    } else if where_ == "discard" {
                        s.discard.push(inst);
                    } else {
                        let pos = rng.gen_range(s.deck.len() + 1);
                        s.deck.insert(pos, inst);
                    }
                }
            }
        }
        "unremove" => {
            let mut moved = Vec::new();
            let mut stay = SmallVec::<[usize; 16]>::new();
            let rarities: Vec<&str> = if src == "rarity" {
                name.split(',').collect()
            } else {
                Vec::new()
            };
            for &i in &s.removed {
                let take = match src {
                    "cost" => s.card(i).cost >= n,
                    "rarity" => {
                        let r = s.card(i).rarity.to_uppercase();
                        rarities.iter().any(|&want| want == r)
                    }
                    _ => true,
                };
                if take {
                    moved.push(i);
                } else {
                    stay.push(i);
                }
            }
            s.removed = stay;
            let added_trouble = moved
                .iter()
                .filter(|&&i| s.card(i).card_type == CardType::Trouble)
                .count() as i32;
            s.trouble += added_trouble;
            if where_ == "random" {
                for i in moved {
                    let pos = rng.gen_range(s.deck.len() + 1);
                    s.deck.insert(pos, i);
                }
            } else {
                // Insert moved at bottom of deck (front of Vec), preserving order
                let mut new_deck = SmallVec::with_capacity(moved.len() + s.deck.len());
                new_deck.extend(moved);
                new_deck.extend_from_slice(&s.deck);
                s.deck = new_deck;
            }
        }
        "copy_hand_bottom" => {
            let mut taken = HashSet::new();
            for _ in 0..count {
                let pool: Vec<usize> = s
                    .hand
                    .iter()
                    .copied()
                    .filter(|&i| s.card(i).card_type != CardType::Trouble && !taken.contains(&i))
                    .collect();
                let mut opts: Vec<Option<usize>> = Vec::with_capacity(pool.len() + 1);
                opts.push(None);
                opts.extend(distinct(s, &pool).into_iter().map(Some));
                let picked = choose(s, rng, op, &opts);
                let Some(inst) = picked else {
                    break;
                };
                taken.insert(inst);
                let cid = s.cards[inst];
                let copy_inst = new_card_inst(s, cid);
                s.deck.insert(0, copy_inst);
            }
        }
        "remove_trouble" => {
            let mut left = if n > 0 { n } else { i32::MAX };
            let mut removed_count = 0i32;
            let mut new_deck = SmallVec::with_capacity(s.deck.len());
            for &i in &s.deck {
                if left > 0 && s.card(i).card_type == CardType::Trouble {
                    s.removed.push(i);
                    removed_count += 1;
                    left -= 1;
                } else {
                    new_deck.push(i);
                }
            }
            s.deck = new_deck;
            if src != "deck" && left > 0 {
                let mut new_discard = SmallVec::with_capacity(s.discard.len());
                for &i in &s.discard {
                    if left > 0 && s.card(i).card_type == CardType::Trouble {
                        s.removed.push(i);
                        removed_count += 1;
                        left -= 1;
                    } else {
                        new_discard.push(i);
                    }
                }
                s.discard = new_discard;
            }
            s.trouble = (s.trouble - removed_count).max(0);
        }
        "remove_sleepy" => {
            let sleepy_id = s.pool.sleepy_id();
            if let Some(pos) = s.deck.iter().position(|&i| s.cards[i] == sleepy_id) {
                let inst = s.deck.remove(pos);
                s.removed.push(inst);
                s.trouble -= 1;
                return;
            }
            if let Some(pos) = s.discard.iter().position(|&i| s.cards[i] == sleepy_id) {
                let inst = s.discard.remove(pos);
                s.removed.push(inst);
                s.trouble -= 1;
            }
        }
        "hold_pick" | "hold_hand" => {
            let sleepy_id = s.pool.sleepy_id();
            for _ in 0..count {
                let raw_pool: Vec<usize> = if op == "hold_hand" {
                    s.hand.to_vec()
                } else if src == "deck" {
                    s.deck.to_vec()
                } else {
                    let mut p = Vec::with_capacity(s.deck.len() + s.discard.len());
                    p.extend_from_slice(&s.deck);
                    p.extend_from_slice(&s.discard);
                    p
                };
                let pool: Vec<usize> = raw_pool
                    .into_iter()
                    .filter(|&i| s.cards[i] != sleepy_id && Some(i) != owner)
                    .collect();
                if pool.is_empty() {
                    break;
                }
                let opts: Vec<Option<usize>> = distinct(s, &pool).into_iter().map(Some).collect();
                let Some(best) = choose(s, rng, op, &opts) else {
                    break;
                };
                if !remove_one_hand(&mut s.hand, best) && !remove_one(&mut s.deck, best) {
                    remove_one(&mut s.discard, best);
                }
                s.held.push(best);
                fire_triggers(s, card_pool, rng, TriggerEvent::Move, "held", 0, None, Some(best), 0, None, false, dirty);
            }
        }
        "hand_pick" => {
            let sleepy_id = s.pool.sleepy_id();
            for _ in 0..count {
                if s.hand.len() >= HAND_MAX {
                    break;
                }
                let raw_pool: Vec<usize> = if src == "deck" {
                    s.deck.to_vec()
                } else {
                    let mut p = Vec::with_capacity(s.deck.len() + s.discard.len());
                    p.extend_from_slice(&s.deck);
                    p.extend_from_slice(&s.discard);
                    p
                };
                let pool_cands: Vec<usize> = raw_pool
                    .into_iter()
                    .filter(|&i| s.cards[i] != sleepy_id && Some(i) != owner)
                    .collect();
                if pool_cands.is_empty() {
                    break;
                }
                let opts: Vec<Option<usize>> = distinct(s, &pool_cands).into_iter().map(Some).collect();
                let Some(best) = choose(s, rng, op, &opts) else {
                    break;
                };
                if !remove_one(&mut s.deck, best) {
                    remove_one(&mut s.discard, best);
                }
                s.hand.push(best);
                fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(best), 0, None, false, dirty);
            }
        }
        "top_pick" => {
            let sleepy_id = s.pool.sleepy_id();
            let mut picked_set = HashSet::new();
            for _ in 0..count {
                let raw_pool: Vec<usize> = if src == "deck" {
                    s.deck.to_vec()
                } else {
                    let mut p = Vec::with_capacity(s.deck.len() + s.discard.len());
                    p.extend_from_slice(&s.deck);
                    p.extend_from_slice(&s.discard);
                    p
                };
                let pool: Vec<usize> = raw_pool
                    .into_iter()
                    .filter(|&i| s.cards[i] != sleepy_id && Some(i) != owner && !picked_set.contains(&i))
                    .collect();
                if pool.is_empty() {
                    break;
                }
                let opts: Vec<Option<usize>> = distinct(s, &pool).into_iter().map(Some).collect();
                let Some(best) = choose(s, rng, op, &opts) else {
                    break;
                };
                picked_set.insert(best);
                if !remove_one(&mut s.deck, best) {
                    remove_one(&mut s.discard, best);
                }
                s.deck.push(best);
            }
        }
        "hold_self" => {
            if let Some(own) = owner {
                if remove_one(&mut s.discard, own) {
                    s.held.push(own);
                } else if let Some(pos) = s.removed.iter().position(|&x| x == own) {
                    s.removed.remove(pos);
                    s.held.push(own);
                }
            }
        }
        "unhold_to_hand" => {
            while !s.held.is_empty() && s.hand.len() < HAND_MAX {
                let inst = s.held.remove(0);
                s.hand.push(inst);
            }
        }
        "gen_upgraded_to_hand" => {
            if s.hand.len() < HAND_MAX {
                let ups: SmallVec<[crate::pool::CardId; 64]> = s
                    .pool
                    .free_upgraded()
                    .iter()
                    .copied()
                    .filter(|&cid| name.is_empty() || s.pool.get(cid).rarity.eq_ignore_ascii_case(name))
                    .collect();
                if !ups.is_empty() {
                    let pick = rng.gen_range(ups.len());
                    let cid = ups[pick];
                    let inst = new_card_inst(s, cid);
                    s.hand.push(inst);
                }
            }
        }
        "play_gen_upgraded" => {
            let only_unique = src == "unique";
            let ups: Vec<crate::pool::CardId> = s
                .pool
                .all_upgraded()
                .iter()
                .copied()
                .filter(|&cid| {
                    let c = s.pool.get(cid);
                    (name.is_empty() || c.rarity.eq_ignore_ascii_case(name))
                        && (!only_unique || c.unique)
                })
                .collect();
            if !ups.is_empty() {
                let cid = ups[rng.gen_range(ups.len())];
                let once = s.pool.get(cid).once;
                let inst = new_card_inst(s, cid);
                if once {
                    s.removed.push(inst);
                } else {
                    s.discard.push(inst);
                }
                play_card_free(s, card_pool, rng, inst, 0, false, dirty);
            }
        }
        "pad_deck_basic" => {
            let basics = s.pool.basic_cards();
            if !basics.is_empty() {
                let basic_len = basics.len();
                while s.deck.len() < count {
                    let cid = s.pool.basic_cards()[rng.gen_range(basic_len)];
                    let inst = new_card_inst(s, cid);
                    let pos = rng.gen_range(s.deck.len() + 1);
                    s.deck.insert(pos, inst);
                }
            }
        }
        "remove_basic" => {
            let mut moved = SmallVec::<[usize; 16]>::new();
            let deck_copy = s.deck.clone();
            s.deck.clear();
            for i in deck_copy {
                if s.card(i).name.contains("基本") {
                    moved.push(i);
                } else {
                    s.deck.push(i);
                }
            }
            let discard_copy = s.discard.clone();
            s.discard.clear();
            for i in discard_copy {
                if s.card(i).name.contains("基本") {
                    moved.push(i);
                } else {
                    s.discard.push(i);
                }
            }
            let hand_copy = s.hand.clone();
            s.hand.clear();
            for i in hand_copy {
                if s.card(i).name.contains("基本") {
                    moved.push(i);
                } else {
                    s.hand.push(i);
                }
            }
            for i in moved {
                s.removed.push(i);
            }
        }
        "move_random" => {
            for _ in 0..count {
                if where_ == "hand" && s.hand.len() >= HAND_MAX {
                    break;
                }
                let mut pool = Vec::new();
                for &i in s.deck.iter().chain(s.discard.iter()) {
                    let c = s.card(i);
                    let matched = if name.is_empty() {
                        true
                    } else if let Some(tag) = name.strip_prefix("tag:") {
                        c.tags.contains(tag)
                    } else {
                        c.card_type.as_str() == name || c.rarity == name
                    };
                    if matched {
                        pool.push(i);
                    }
                }
                if pool.is_empty() {
                    break;
                }
                let pick = pool[rng.gen_range(pool.len())];
                if !remove_one(&mut s.deck, pick) {
                    remove_one(&mut s.discard, pick);
                }
                if where_ == "hand" {
                    s.hand.push(pick);
                    fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(pick), 0, None, false, dirty);
                } else {
                    s.deck.push(pick);
                }
            }
        }
        "move_named" if src == "removed" && (where_ == "hand" || where_ == "held") => {
            let limit = count.max(1);
            let mut moved = 0usize;
            let is_idol_unique = name == "アイドル固有スキルカード";
            let removed_copy = s.removed.clone();
            for i in removed_copy {
                if moved >= limit || (where_ == "hand" && s.hand.len() >= HAND_MAX) {
                    break;
                }
                let matched = if is_idol_unique {
                    s.card(i).tags.contains("idol-unique")
                } else {
                    s.card(i).name.starts_with(name)
                };
                if matched {
                    if let Some(pos) = s.removed.iter().position(|&x| x == i) {
                        s.removed.remove(pos);
                    }
                    if where_ == "hand" {
                        s.hand.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(i), 0, None, false, dirty);
                    } else {
                        s.held.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "held", 0, None, Some(i), 0, None, false, dirty);
                    }
                    moved += 1;
                }
            }
        }
        "move_named" if where_ == "hand" || where_ == "held" => {
            let limit = count.max(1);
            let mut moved = 0usize;
            let is_idol_unique = name == "アイドル固有スキルカード";
            let deck_copy = s.deck.clone();
            for i in deck_copy {
                if moved >= limit || (where_ == "hand" && s.hand.len() >= HAND_MAX) {
                    break;
                }
                let matched = if is_idol_unique {
                    s.card(i).tags.contains("idol-unique")
                } else {
                    s.card(i).name.starts_with(name)
                };
                if matched {
                    remove_one(&mut s.deck, i);
                    if where_ == "hand" {
                        s.hand.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(i), 0, None, false, dirty);
                    } else {
                        s.held.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "held", 0, None, Some(i), 0, None, false, dirty);
                    }
                    moved += 1;
                }
            }
            let discard_copy = s.discard.clone();
            for i in discard_copy {
                if moved >= limit || (where_ == "hand" && s.hand.len() >= HAND_MAX) {
                    break;
                }
                let matched = if is_idol_unique {
                    s.card(i).tags.contains("idol-unique")
                } else {
                    s.card(i).name.starts_with(name)
                };
                if matched {
                    remove_one(&mut s.discard, i);
                    if where_ == "hand" {
                        s.hand.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(i), 0, None, false, dirty);
                    } else {
                        s.held.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "held", 0, None, Some(i), 0, None, false, dirty);
                    }
                    moved += 1;
                }
            }
            if where_ == "hand" && (src.is_empty() || src == "non_removed") && moved < limit {
                let held_copy = s.held.clone();
                for i in held_copy {
                    if moved >= limit || s.hand.len() >= HAND_MAX {
                        break;
                    }
                    let matched = if is_idol_unique {
                        s.card(i).tags.contains("idol-unique")
                    } else {
                        s.card(i).name.starts_with(name)
                    };
                    if matched {
                        if let Some(pos) = s.held.iter().position(|&x| x == i) {
                            s.held.remove(pos);
                        }
                        s.hand.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "hand", 0, None, Some(i), 0, None, false, dirty);
                        moved += 1;
                    }
                }
            }
            if where_ == "held" && moved < limit {
                let hand_copy = s.hand.clone();
                for i in hand_copy {
                    if moved >= limit {
                        break;
                    }
                    let matched = if is_idol_unique {
                        s.card(i).tags.contains("idol-unique")
                    } else {
                        s.card(i).name.starts_with(name)
                    };
                    if matched {
                        remove_one_hand(&mut s.hand, i);
                        s.held.push(i);
                        fire_triggers(s, card_pool, rng, TriggerEvent::Move, "held", 0, None, Some(i), 0, None, false, dirty);
                        moved += 1;
                    }
                }
            }
        }
        other => s.record_skip(&format!("Zone:{other}")),
    }
}

// ───────────────────────────── effects ─────────────────────────────

#[allow(clippy::too_many_arguments)]
fn apply_gain<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    res: Resource,
    amount: f64,
    mot_mult: f64,
    fixed: bool,
    per_used: Option<(i32, i32)>,
    inst: Option<usize>,
    is_first_genki: bool,
    depth: u8,
    direct: bool,
    dirty: &mut u16,
) {
    let mut amt = amount;
    if let Some((n, inc)) = per_used {
        if n > 0 {
            amt += (inc * (s.cards_used / n)) as f64;
        } else if n < 0 {
            let pile_len = (s.deck.len() + s.discard.len()) as i32;
            amt = (inc * (pile_len / (-n))) as f64;
        }
    }
    match res {
        Resource::Genki => {
            if s.tbuff(TurnBuff::NoGenki) > 0 && !fixed {
                return;
            }
            if is_first_genki {
                if let Some(i) = inst {
                    amt += s.mods[i].genki as f64;
                }
            }
            let mut timid = 0.0;
            let mut gain_pct = 0.0;
            let mut add_val = 0.0;
            if !s.pct.is_empty() {
                for e in &s.pct {
                    match e.kind {
                        PctKind::Timid => timid += e.value,
                        PctKind::Gain(Resource::Genki) => gain_pct += e.value,
                        PctKind::Add(Resource::Genki) => add_val += e.value,
                        _ => {}
                    }
                }
            }
            if !fixed {
                amt += s.motivation as f64 * mot_mult;
                if s.tbuff(TurnBuff::Anxiety) > 0 {
                    amt *= ANXIETY_MULT;
                }
                amt = (amt - timid).max(0.0);
            }
            if gain_pct != 0.0 || add_val != 0.0 {
                amt = amt * (1.0 + gain_pct / 100.0) + add_val;
            }
        }
        Resource::Impression
        | Resource::Focus
        | Resource::Motivation
        | Resource::Good
        | Resource::Perfect
        | Resource::Fullpower
        | Resource::Enthusiasm => {
            if s.meta != MetaPhase::None
                && amt > 0.0
                && matches!(res, Resource::Focus | Resource::Good | Resource::Perfect)
            {
                amt += s.meta.gain_delta();
            }
            if !s.pct.is_empty() {
                let mut gain_pct = 0.0;
                let mut add_val = 0.0;
                let mut card_imp_mod = 0.0;
                let check_card_imp =
                    res == Resource::Impression && !fixed && direct && inst.is_some();
                for e in &s.pct {
                    match e.kind {
                        PctKind::Gain(r) if r == res => gain_pct += e.value,
                        PctKind::Add(r) if r == res => add_val += e.value,
                        PctKind::Other(ref name) if check_card_imp => {
                            if name == CARD_IMPRESSION_MOD_ALL {
                                card_imp_mod += e.value;
                            } else if let Some(rest) =
                                name.strip_prefix(CARD_IMPRESSION_MOD_INST_PREFIX)
                            {
                                if rest.parse::<usize>().ok() == inst {
                                    card_imp_mod += e.value;
                                }
                            }
                        }
                        _ => {}
                    }
                }
                if card_imp_mod != 0.0 {
                    amt = (amt + card_imp_mod).max(0.0);
                }
                if gain_pct != 0.0 || add_val != 0.0 {
                    amt = amt * (1.0 + gain_pct / 100.0) + add_val;
                }
            }
        }
        Resource::Stamina => {}
    }

    let delta = ceil_eps_i32(amt);
    if res == Resource::Stamina {
        if s.tbuff(TurnBuff::NoHeal) == 0 {
            s.stamina = (s.stamina + delta).min(s.max_stamina);
        }
        return;
    }
    if res == Resource::Fullpower {
        s.fullpower_total += delta;
    }
    let had = resource_value(s, res);
    set_resource(s, res, had + delta);

    if had <= 0 && delta > 0 && !s.unfresh {
        match res {
            Resource::Good => s.fresh_res |= FRESH_GOOD,
            Resource::Perfect => s.fresh_res |= FRESH_PERFECT,
            Resource::Impression => s.fresh_res |= FRESH_IMPRESSION,
            _ => {}
        }
    }
    if depth < 3 && delta > 0 {
        fire_triggers(
            s,
            pool,
            rng,
            TriggerEvent::Gain,
            res.as_str(),
            delta,
            None,
            None,
            depth + 1,
            None,
            direct,
            dirty,
        );
        fire_triggers(
            s,
            pool,
            rng,
            TriggerEvent::GainCount,
            res.as_str(),
            1,
            None,
            None,
            depth + 1,
            None,
            direct,
            dirty,
        );
    }
}

#[allow(clippy::too_many_arguments)]
fn apply_stance<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    kind: Option<StanceKind>,
    mut level: u8,
    depth: u8,
    direct: bool,
    dirty: &mut u16,
) {
    if s.tbuff(TurnBuff::StanceLock) > 0
        || (s.stance == Some(StanceKind::Fullpower) && kind.is_some())
        || (s.stance == Some(StanceKind::Leisure) && kind == Some(StanceKind::Preserve))
    {
        return;
    }
    let old = s.stance;
    let old_level = s.stance_level;
    if kind == old && matches!(kind, Some(StanceKind::Strength | StanceKind::Preserve)) {
        level = level.max(old_level + 1).min(2);
    }
    if old == Some(StanceKind::Preserve)
        && !matches!(kind, Some(StanceKind::Preserve | StanceKind::Leisure))
    {
        let (enth, genki, plays) = match old_level {
            1 => (5, 0, 1),
            2 => (8, 5, 1),
            _ => (0, 0, 0),
        };
        s.enthusiasm += enth;
        s.genki += genki;
        s.plays_left += plays;
    }
    if old == Some(StanceKind::Leisure) && kind != Some(StanceKind::Leisure) {
        // LEISURE_RELEASE = (10, 5, 1); enthusiasm skipped when entering fullpower
        s.genki += 5;
        s.plays_left += 1;
        if kind != Some(StanceKind::Fullpower) {
            s.enthusiasm += 10;
        }
    }
    let Some(new_kind) = kind else {
        s.stance = None;
        s.stance_level = 0;
        return;
    };
    let new_level = if matches!(new_kind, StanceKind::Fullpower | StanceKind::Leisure) {
        1
    } else {
        level
    };
    s.stance = Some(new_kind);
    s.stance_level = new_level;
    s.stance_changes += 1;
    s.stance_counts[stance_index(new_kind)] += 1;
    if depth < 3 {
        fire_triggers(
            s,
            pool,
            rng,
            TriggerEvent::StanceEnter,
            new_kind.as_str(),
            new_level as i32,
            None,
            None,
            depth + 1,
            None,
            direct,
            dirty,
        );
        fire_triggers(
            s,
            pool,
            rng,
            TriggerEvent::StanceChange,
            "",
            0,
            None,
            None,
            depth + 1,
            None,
            direct,
            dirty,
        );
    }
}

const DEBUFF_CURE_ORDER: [&str; 14] = [
    "no_active",
    "no_mental",
    "no_card",
    "hand_down",
    "cost_add",
    "whim",
    "no_genki",
    "timid",
    "anxiety",
    "no_heal",
    "nervous",
    "bad",
    "score_down",
    "slump",
];

fn remove_debuff_key(s: &mut State, dk: &str) -> bool {
    if let Some(tb) = TurnBuff::from_name(dk) {
        let idx = tb as usize;
        if s.tbuff[idx] > 0 {
            s.tbuff[idx] = 0;
            return true;
        }
        return false;
    }
    if let Some(tag) = dk.strip_prefix("no_tag:") {
        if let Some(pos) = s.no_tag_buffs.iter().position(|(t, _)| t == tag) {
            s.no_tag_buffs.remove(pos);
            return true;
        }
        return false;
    }
    if dk == "cost_add" {
        if s.cost_cut < 0 {
            s.cost_cut = 0;
            return true;
        }
        return false;
    }
    if let Some(pk) = PctKind::from_name(dk) {
        let before = s.pct.len();
        s.pct.retain(|p| p.kind != pk);
        return s.pct.len() < before;
    }
    false
}

fn apply_buff(s: &mut State, kind: &str, value: f64, turns: Option<i32>, per: &str, dirty: &mut u16) {
    let mut val = value;
    if let Some(rstr) = per.strip_prefix("removed:") {
        let rars: SmallVec<[&str; 4]> = rstr.split(',').collect();
        let cnt = s
            .removed
            .iter()
            .filter(|&&i| {
                let r = s.card(i).rarity.as_str();
                rars.iter().any(|&w| w.eq_ignore_ascii_case(r))
            })
            .count();
        if cnt == 0 {
            return;
        }
        val *= cnt as f64;
    }
    if is_debuff_kind(kind) && s.debuff_immune > 0 {
        s.debuff_immune -= 1;
        return;
    }
    if kind == "debuff_cure" {
        *dirty |= DIRTY_PCT | DIRTY_COLD;
        let mut left = if val != 0.0 { val as i32 } else { 99 };
        while left > 0 {
            let Some(dk) = s.debuff_order.pop() else {
                break;
            };
            if remove_debuff_key(s, &dk) {
                left -= 1;
            }
        }
        if left > 0 {
            let tags: SmallVec<[String; 4]> = s
                .no_tag_buffs
                .iter()
                .map(|(t, _)| format!("no_tag:{t}"))
                .collect();
            for dk in tags {
                if left <= 0 {
                    break;
                }
                if remove_debuff_key(s, &dk) {
                    left -= 1;
                }
            }
            for dk in DEBUFF_CURE_ORDER {
                if left <= 0 {
                    break;
                }
                if remove_debuff_key(s, dk) {
                    left -= 1;
                }
            }
        }
        return;
    }
    if is_debuff_kind(kind) {
        *dirty |= DIRTY_COLD;
        if let Some(pos) = s.debuff_order.iter().position(|x| x == kind) {
            s.debuff_order.remove(pos);
        }
        s.debuff_order.push(kind.to_string());
    }
    if let Some(tb) = TurnBuff::from_name(kind) {
        let idx = tb as usize;
        if s.tbuff[idx] == 0 && !s.unfresh {
            s.fresh_tbuff |= 1u16 << idx;
        }
        s.tbuff[idx] += turns.unwrap_or(1);
    } else if let Some(tag) = kind.strip_prefix("no_tag:") {
        *dirty |= DIRTY_COLD;
        let add = turns.unwrap_or(1);
        if let Some((_, rem)) = s.no_tag_buffs.iter_mut().find(|(t, _)| t == tag) {
            *rem += add;
        } else {
            if !s.unfresh {
                s.fresh_no_tag.push(tag.to_string());
            }
            s.no_tag_buffs.push((tag.to_string(), add));
        }
    } else if kind == "cost_cut" {
        s.cost_cut += val as i32;
    } else if kind == "cost_add" {
        s.cost_cut -= val as i32;
    } else if kind == "debuff_immune" {
        s.debuff_immune += val as i32;
    } else if let Some(pct_kind) = PctKind::from_name(kind) {
        *dirty |= DIRTY_PCT;
        s.add_pct(pct_kind, val, turns);
    } else if kind == "metamorphosis" {
        s.meta = if val as i32 == 2 {
            MetaPhase::Show
        } else {
            MetaPhase::Prep
        };
        s.meta_half = s.mults.len() / 2;
    } else {
        *dirty |= DIRTY_COLD;
        s.record_skip(&format!("Buff:{kind}"));
    }
}

fn consume_res(s: &mut State, res: Resource, amount: i32) {
    if res == Resource::Stamina {
        s.stamina = (s.stamina - amount).max(0);
        return;
    }
    let have = resource_value(s, res);
    set_resource(s, res, (have - amount).max(0));
    match res {
        Resource::Genki => s.consumed_genki += have.min(amount),
        Resource::Impression => s.consumed_impression += have.min(amount),
        _ => {}
    }
}

fn install_trigger(s: &mut State, trig: &TriggerData, owner: Option<usize>, at: usize) {
    let expiry = if let Some(until) = trig.until {
        Some(until.max(0) as usize)
    } else if let Some(turns) = trig.turns {
        if turns > 0 {
            let mut exp = at + turns as usize - 1;
            if matches!(trig.event, TriggerEvent::TurnStart | TriggerEvent::TurnDrawn) {
                exp += 1;
            }
            Some(exp)
        } else {
            None
        }
    } else {
        None
    };
    let id = s.next_trigger_id;
    s.next_trigger_id += 1;
    s.triggers.push(TriggerEntry {
        id,
        trigger: Arc::new(trig.clone()),
        left: trig.limit,
        expiry,
        count: 0,
        owner,
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
    });
}

/// Run a slice of effects (`sim.run`).
pub fn apply_effects<R: ExamRng>(
    s: &mut State,
    effects: &[Effect],
    rng: &mut R,
    inst: Option<usize>,
    depth: u8,
) {
    let pool = Arc::clone(&s.pool);
    let mut dirty = 0u16;
    run_effects_inner(s, &pool, effects, rng, inst, depth, None, false, false, false, &mut dirty);
}

/// Run a slice of effects with an explicit `direct` flag (`sim.run(..., direct=...)`).
pub fn apply_effects_direct<R: ExamRng>(
    s: &mut State,
    effects: &[Effect],
    rng: &mut R,
    inst: Option<usize>,
    depth: u8,
    direct: bool,
) {
    let pool = Arc::clone(&s.pool);
    let mut dirty = 0u16;
    run_effects_inner(s, &pool, effects, rng, inst, depth, None, direct, false, direct, &mut dirty);
}

#[allow(clippy::too_many_arguments)]
fn run_effects_inner<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    effects: &[Effect],
    rng: &mut R,
    inst: Option<usize>,
    depth: u8,
    first_genki_idx: Option<usize>,
    direct: bool,
    is_replay: bool,
    pre_eval_ifs: bool,
    dirty: &mut u16,
) {
    let mods = inst.map(|i| s.mods[i]).unwrap_or_default();
    // Top-level card `If` conditions evaluate against the state before the card's own effects run
    // (after costs and `Use` triggers), matching game `playEffects` trigger evaluation.
    let pre_if_mask: Option<u64> = if pre_eval_ifs
        && effects.len() <= 64
        && effects.iter().skip(1).any(|e| matches!(e, Effect::If { .. }))
    {
        let mut mask = 0u64;
        for (i, e) in effects.iter().enumerate() {
            if let Effect::If { cond, .. } = e {
                if eval_cond(s, cond) {
                    mask |= 1u64 << i;
                }
            }
        }
        Some(mask)
    } else {
        None
    };
    for (idx, e) in effects.iter().enumerate() {
        match e {
            Effect::Score {
                value,
                times,
                focus_mult,
                good_mult,
                enth_mult,
                fp_pct,
                per_used,
            } => {
                let mut base = (*value + mods.param) as f64;
                if *fp_pct != 0 {
                    base += s.fullpower_total as f64 * (*fp_pct as f64) / 100.0;
                }
                if let Some((n, inc)) = per_used {
                    if *n > 0 {
                        base += (inc * (s.cards_used / n)) as f64;
                    }
                }
                let hits = (*times + mods.times).max(1);
                for _ in 0..hits {
                    score_hit(s, base, *focus_mult, *good_mult, *enth_mult);
                }
            }
            Effect::Gain {
                res,
                amount,
                mot_mult,
                fixed,
                per_used,
                ..
            } => {
                let is_first = first_genki_idx == Some(idx);
                apply_gain(
                    s, pool, rng, *res, *amount, *mot_mult, *fixed, *per_used, inst, is_first,
                    depth, direct, dirty,
                );
            }
            Effect::ScorePct { res, pct, per } => {
                let v = source_value(s, *res);
                // 好印象 scoring (`%好印象`) does not receive 集中 / 好調 / 絶好調 / 熱意.
                let (fm, gm, em) = if *res == ValueSource::Impression {
                    (0.0, 0.0, 0.0)
                } else {
                    (1.0, 1.0, 1.0)
                };
                if let Some(card_name) = per.strip_prefix("removed:") {
                    let cnt = s
                        .removed
                        .iter()
                        .filter(|&&i| {
                            let c = pool.get(s.cards[i]);
                            c.name.trim_end_matches('+') == card_name || c.name.starts_with(card_name)
                        })
                        .count();
                    if cnt > 0 {
                        score_hit(s, v * pct * (cnt as f64) / 100.0, fm, gm, em);
                    }
                } else {
                    score_hit(s, v * pct / 100.0, fm, gm, em);
                }
            }
            Effect::If { cond, then } => {
                let ok = match pre_if_mask {
                    Some(mask) => (mask & (1u64 << idx)) != 0,
                    None => eval_cond(s, cond),
                };
                if ok {
                    run_effects_inner(s, pool, then, rng, inst, depth, None, direct, is_replay, false, dirty);
                }
            }
            Effect::Draw { n } => {
                if *n > 0 {
                    draw_cards_with_pool(s, pool, rng, *n as usize, dirty);
                }
            }
            Effect::ExtraPlay { n } => {
                s.plays_left += *n;
            }
            Effect::Stance { kind, level } => {
                apply_stance(s, pool, rng, Some(*kind), (*level).max(1) as u8, depth, direct, dirty);
            }
            Effect::Buff {
                kind,
                value,
                turns,
                per,
            } => {
                apply_buff(s, kind, *value, *turns, per, dirty);
            }
            Effect::Delayed {
                turns,
                then,
                at_end,
            } => {
                let at = if *turns < 0 {
                    s.max_turns
                } else {
                    s.turn + *turns as usize
                };
                s.delayed.push(DelayedEntry {
                    at_turn: at,
                    at_end: *at_end,
                    effects: Arc::from(then.as_slice()),
                });
                *dirty |= DIRTY_DELAYED;
            }
            Effect::Trigger(trig) => {
                let turn = s.turn;
                install_trigger(s, trig, inst, turn);
                *dirty |= DIRTY_TRIGGERS;
            }
            Effect::StageStart { then } => {
                run_effects_inner(s, pool, then, rng, inst, depth, None, false, false, false, dirty);
            }
            Effect::Consume { res, amount } | Effect::ResCost { res, amount } => {
                let before_hp = s.stamina;
                consume_res(s, *res, *amount);
                if *res == Resource::Stamina && s.stamina < before_hp && depth < 3 {
                    fire_triggers(
                        s,
                        pool,
                        rng,
                        TriggerEvent::LoseStamina,
                        "",
                        0,
                        None,
                        None,
                        depth + 1,
                        None,
                        direct,
                        dirty,
                    );
                }
            }
            Effect::SetRes { res, value, half } => {
                let new_val = if *half {
                    resource_value(s, *res) / 2
                } else {
                    *value
                };
                set_resource(s, *res, new_val);
            }
            Effect::MulRes { res, factor } => {
                let cur = resource_value(s, *res);
                set_resource(s, *res, ceil_eps_i32(cur as f64 * *factor));
            }
            Effect::Convert { src, pct, dst } => {
                let v = source_value(s, *src);
                apply_gain(
                    s,
                    pool,
                    rng,
                    *dst,
                    v * pct / 100.0,
                    1.0,
                    true,
                    None,
                    None,
                    false,
                    depth,
                    direct,
                    dirty,
                );
            }
            Effect::Heal { amount, pct_max } => {
                if s.tbuff(TurnBuff::NoHeal) == 0 {
                    let pct_amt = ceil_i32(s.max_stamina as f64 * pct_max / 100.0);
                    s.stamina = (s.stamina + amount + pct_amt).min(s.max_stamina);
                }
            }
            Effect::LoseStamina { pct_max } => {
                let before_hp = s.stamina;
                let loss = ceil_i32(s.max_stamina as f64 * pct_max / 100.0);
                s.stamina = (s.stamina - loss).max(0);
                if s.stamina < before_hp && depth < 3 {
                    fire_triggers(
                        s,
                        pool,
                        rng,
                        TriggerEvent::LoseStamina,
                        "",
                        0,
                        None,
                        None,
                        depth + 1,
                        None,
                        direct,
                        dirty,
                    );
                }
            }
            Effect::CardMod(cm) => {
                if cm.field == "impression" && cm.scope == "all" {
                    add_card_impression_mod(s, None, cm.delta, dirty);
                } else {
                    let targets = scope_instances(s, &cm.scope, inst);
                    for target in targets {
                        apply_card_mod(s, target, &cm.field, cm.delta, dirty);
                    }
                }
            }
            Effect::Zone {
                op,
                n,
                src,
                where_,
                name,
            } => {
                apply_zone(s, pool, op, *n, src, where_, name, rng, inst, dirty);
            }
            Effect::RepeatNext {
                n,
                active_only,
                uses,
                turns,
                filter,
            } => {
                let entry = RepeatEntry {
                    n: *n,
                    active_only: *active_only,
                    uses: *uses,
                    turns: *turns,
                    fresh: turns.is_some() && !s.unfresh,
                    filter: filter.clone(),
                };
                if let Some(t) = entry.turns {
                    if let Some(existing) = s.repeat.iter_mut().find(|r| {
                        r.n == entry.n
                            && r.active_only == entry.active_only
                            && r.filter == entry.filter
                            && r.turns.is_some()
                    }) {
                        existing.uses = existing.uses.max(entry.uses);
                        existing.turns = Some(existing.turns.unwrap_or(0).max(t));
                        existing.fresh = existing.fresh || entry.fresh;
                    } else {
                        s.repeat.push(entry);
                    }
                } else {
                    s.repeat.push(entry);
                }
                *dirty |= DIRTY_COLD;
            }
            Effect::NextCost {
                value,
                uses,
                filter,
            } => {
                s.next_cost = Some((*value, *uses));
                s.next_cost_filter = filter.clone();
                *dirty |= DIRTY_COLD;
            }
            Effect::ExtraTurn { n } => {
                if *n > 0 {
                    let add = *n as usize;
                    s.max_turns += add;
                    let last_mult = s.mults.last().copied().unwrap_or(1.0);
                    for _ in 0..add {
                        s.mults.push(last_mult);
                    }
                    if let Some(&last_tt) = s.turn_types.last() {
                        for _ in 0..add {
                            s.turn_types.push(last_tt);
                        }
                    }
                    *dirty |= DIRTY_MULTS;
                }
            }
            Effect::Growth { .. } => {}
            Effect::Replay {
                event,
                limit,
                per_turn,
            } => {
                // `ExamStatusEnchantEncore` is an `isOncePlayEffect` in master data: install once on initial play,
                // never re-install on replay or RepeatNext repetitions.
                if !is_replay && inst.is_some() {
                    let already = s
                        .triggers
                        .iter()
                        .any(|t| t.replay_self && t.owner == inst);
                    if !already {
                        let id = s.next_trigger_id;
                        s.next_trigger_id += 1;
                        s.triggers.push(TriggerEntry {
                            id,
                            trigger: Arc::new(event.data().clone()),
                            left: Some(*limit),
                            expiry: None,
                            count: 0,
                            owner: inst,
                            per_turn: Some(*per_turn),
                            fired_this_turn: 0,
                            replay_self: true,
                        });
                        *dirty |= DIRTY_TRIGGERS;
                    }
                }
            }
            Effect::Unknown { .. } => {
                s.record_skip("Unknown");
                *dirty |= DIRTY_COLD;
            }
            Effect::UseCond { .. } => {
                s.record_skip("UseCond");
                *dirty |= DIRTY_COLD;
            }
            Effect::StaminaCostLine { .. } => {
                s.record_skip("StaminaCostLine");
                *dirty |= DIRTY_COLD;
            }
            Effect::StartInHand {} => {
                s.record_skip("StartInHand");
                *dirty |= DIRTY_COLD;
            }
            Effect::OnceLine {} => {
                s.record_skip("OnceLine");
                *dirty |= DIRTY_COLD;
            }
        }
    }
}

#[inline]
fn card_filter_matches(f: &str, card: Option<&Card>, owner: Option<usize>, inst: Option<usize>) -> bool {
    if f.is_empty() || f == "turn" {
        return true;
    }
    if f == "active" {
        return card.is_some_and(|c| c.card_type == CardType::Active);
    }
    if f == "mental" {
        return card.is_some_and(|c| c.card_type == CardType::Mental);
    }
    if f == "self" {
        return owner == inst;
    }
    if let Some(ct) = f.strip_prefix("turn:") {
        return card.is_some_and(|c| c.card_type.as_str() == ct);
    }
    for part in f.split('+') {
        if part == "active" {
            if !card.is_some_and(|c| c.card_type == CardType::Active) {
                return false;
            }
        } else if part == "mental" {
            if !card.is_some_and(|c| c.card_type == CardType::Mental) {
                return false;
            }
        } else if let Some(tag) = part.strip_prefix("tag:") {
            if !card.is_some_and(|c| c.tags.contains(tag)) {
                return false;
            }
        } else if let Some(rstr) = part.strip_prefix("rarity:") {
            let ok = card.is_some_and(|c| {
                let r = c.rarity.as_str();
                rstr.split(',').any(|w| w.eq_ignore_ascii_case(r))
            });
            if !ok {
                return false;
            }
        } else if let Some(prefix) = part.strip_prefix("name:") {
            if !card.is_some_and(|c| c.name.starts_with(prefix)) {
                return false;
            }
        } else {
            return false;
        }
    }
    true
}

#[inline]
fn trigger_matches(
    trig: &TriggerData,
    filt: &str,
    n: i32,
    card: Option<&Card>,
    owner: Option<usize>,
    inst: Option<usize>,
    direct: bool,
) -> bool {
    if trig.direct && !direct {
        return false;
    }
    let f = trig.filter.as_str();
    match trig.event {
        TriggerEvent::Use | TriggerEvent::Used | TriggerEvent::EveryUse => {
            card_filter_matches(f, card, owner, inst)
        }
        TriggerEvent::Gain => f == filt && n >= trig.n,
        TriggerEvent::GainCount => f == filt,
        TriggerEvent::StanceEnter => f == filt && (trig.n == 0 || trig.n == n),
        TriggerEvent::Move => f == filt && owner == inst,
        _ => true,
    }
}

/// Cost-free self-replay of a card instance (`再演` / `ExamStatusEnchantEncore`).
/// Does not consume plays or costs, does not move the card, and does not re-install `Effect::Replay`.
fn replay_card<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    inst: usize,
    depth: u8,
    dirty: &mut u16,
) {
    play_card_free(s, pool, rng, inst, depth, true, dirty);
}

/// Play a card instance without paying costs or plays_left (used by `再演` replay and `play_gen_upgraded`).
fn play_card_free<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    inst: usize,
    depth: u8,
    is_replay: bool,
    dirty: &mut u16,
) {
    let cid = s.cards[inst];
    let card = pool.get(cid);
    let card_type = card.card_type;

    s.cards_used += 1;
    s.turn_uses += 1;
    match card_type {
        CardType::Active => s.turn_active_uses += 1,
        CardType::Mental => s.turn_mental_uses += 1,
        CardType::Trouble => {}
    }

    fire_triggers(s, pool, rng, TriggerEvent::Use, "", 0, Some(cid), Some(inst), depth + 1, None, false, dirty);

    let reps = consume_repeat(s, card, dirty);

    let before_trigger_id = s.next_trigger_id;
    let first_genki_idx = pool.first_genki_idx(cid);
    let card_effects = &card.effects;
    for _ in 0..reps {
        run_effects_inner(s, pool, card_effects, rng, Some(inst), depth + 1, first_genki_idx, true, is_replay, true, dirty);
    }

    fire_triggers(s, pool, rng, TriggerEvent::Used, "", 0, Some(cid), Some(inst), depth + 1, None, false, dirty);
    fire_triggers(
        s,
        pool,
        rng,
        TriggerEvent::EveryUse,
        "",
        0,
        Some(cid),
        Some(inst),
        depth + 1,
        Some(before_trigger_id),
        false,
        dirty,
    );

    s.last_type = Some(card_type);
}

#[allow(clippy::too_many_arguments)]
fn fire_triggers<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    event: TriggerEvent,
    filt: &str,
    n: i32,
    card_id: Option<crate::pool::CardId>,
    owner: Option<usize>,
    depth: u8,
    skip_every_use_from_id: Option<u64>,
    direct: bool,
    dirty: &mut u16,
) {
    if depth > 3 || !s.triggers.listens(event, s.turn) {
        return;
    }
    let card_ref = card_id.map(|cid| pool.get(cid));
    let is_use_event = matches!(event, TriggerEvent::Use | TriggerEvent::Used | TriggerEvent::EveryUse);
    let mut ids: SmallVec<[(usize, u64); 8]> = SmallVec::new();
    for (idx, t) in s.triggers.iter().enumerate() {
        if t.expiry.is_some_and(|exp| s.turn > exp) {
            ids.push((idx, t.id));
            continue;
        }
        if t.trigger.event != event {
            continue;
        }
        if let Some(min_id) = skip_every_use_from_id {
            if t.id >= min_id && !t.trigger.filter.starts_with("turn") {
                continue;
            }
        }
        if let Some(cap) = t.per_turn {
            if t.fired_this_turn >= cap {
                continue;
            }
        }
        if t.replay_self && is_use_event && t.owner.is_some() && t.owner == owner {
            continue;
        }
        if !trigger_matches(&t.trigger, filt, n, card_ref, owner, t.owner, direct) {
            continue;
        }
        ids.push((idx, t.id));
    }
    if ids.is_empty() {
        return;
    }
    for (hint, tid) in ids {
        let pos = if s.triggers.get(hint).is_some_and(|t| t.id == tid) {
            hint
        } else if let Some(p) = s.triggers.iter().position(|t| t.id == tid) {
            p
        } else {
            continue;
        };
        if let Some(exp) = s.triggers[pos].expiry {
            if s.turn > exp {
                s.triggers.remove(pos);
                *dirty |= DIRTY_TRIGGERS;
                continue;
            }
        }
        if s.triggers[pos].trigger.event != event {
            continue;
        }
        if let Some(cap) = s.triggers[pos].per_turn {
            if s.triggers[pos].fired_this_turn >= cap {
                continue;
            }
        }
        let inst = s.triggers[pos].owner;
        let replay_self = s.triggers[pos].replay_self;
        if event == TriggerEvent::EveryUse {
            s.triggers.counters()[pos].count += 1;
            *dirty |= DIRTY_TRIGGERS;
            let num = match s.triggers[pos].trigger.filter.as_str() {
                "turn" => s.turn_uses,
                "turn:active" => s.turn_active_uses,
                "turn:mental" => s.turn_mental_uses,
                _ => s.triggers[pos].count,
            };
            let denom = s.triggers[pos].trigger.n.max(1);
            if num % denom != 0 {
                continue;
            }
        } else if event == TriggerEvent::EveryTurns {
            s.triggers.counters()[pos].count += 1;
            *dirty |= DIRTY_TRIGGERS;
            let denom = s.triggers[pos].trigger.n.max(1);
            if s.triggers[pos].count % denom != 0 {
                continue;
            }
        } else if matches!(event, TriggerEvent::GainCount | TriggerEvent::StanceChange)
            && s.triggers[pos].trigger.n > 1
        {
            s.triggers.counters()[pos].count += 1;
            *dirty |= DIRTY_TRIGGERS;
            if s.triggers[pos].count % s.triggers[pos].trigger.n != 0 {
                continue;
            }
        }
        if let Some(cond) = &s.triggers[pos].trigger.cond {
            if !eval_cond(s, cond) {
                continue;
            }
        }
        // Unwrap leading single-element `Effect::If` guards (used when multi-condition triggers
        // place `conds[0]` on `Trigger.cond` and nest `conds[1:]` in `then`) before burning
        // `fired_this_turn`, logging `FiredRecord::Trigger`, or decrementing `left`.
        let mut leading_if_depth = 0usize;
        {
            let mut body: &[Effect] = &s.triggers[pos].trigger.then;
            let mut ok = true;
            while let [Effect::If { cond, then }] = body {
                if !eval_cond(s, cond) {
                    ok = false;
                    break;
                }
                body = then;
                leading_if_depth += 1;
            }
            if !ok {
                continue;
            }
        }
        s.triggers.counters()[pos].fired_this_turn += 1;
        *dirty |= DIRTY_TRIGGERS;
        let trig_arc = Arc::clone(&s.triggers[pos].trigger);
        if let Some(log) = &mut s.fired_log {
            log.push(FiredRecord::Trigger {
                owner: inst,
                trigger: Arc::clone(&trig_arc),
            });
            *dirty |= DIRTY_COLD;
        }
        if replay_self {
            if let Some(owner_inst) = inst {
                replay_card(s, pool, rng, owner_inst, depth, dirty);
            }
        } else {
            let mut body: &[Effect] = &trig_arc.then;
            for _ in 0..leading_if_depth {
                if let [Effect::If { then, .. }] = body {
                    body = then;
                }
            }
            run_effects_inner(s, pool, body, rng, inst, depth, None, false, false, false, dirty);
        }
        let cur_pos = if s.triggers.get(pos).is_some_and(|t| t.id == tid) {
            Some(pos)
        } else {
            s.triggers.iter().position(|t| t.id == tid)
        };
        if let Some(cur_pos) = cur_pos {
            if let Some(left) = s.triggers.counters()[cur_pos].left.as_mut() {
                *left -= 1;
                if *left <= 0 {
                    s.triggers.remove(cur_pos);
                }
            }
        }
    }
}

// ───────────────────────────── turn flow ─────────────────────────────

#[inline]
fn check_lesson_done(s: &mut State) -> bool {
    if s.is_lesson_perfect() {
        s.done = true;
        s.turn_over = true;
        return true;
    }
    false
}

fn start_turn_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    first: bool,
    dirty: &mut u16,
) {
    s.plays_left = 1;
    s.turn_uses = 0;
    s.turn_active_uses = 0;
    s.turn_mental_uses = 0;
    s.turn_over = false;
    s.fresh_res = 0;
    s.fresh_tbuff = 0;
    if !s.fresh_no_tag.is_empty() {
        s.fresh_no_tag.clear();
        *dirty |= DIRTY_COLD;
    }
    if !s.pct.is_empty() {
        for p in &mut s.pct {
            p.fresh = false;
        }
        *dirty |= DIRTY_PCT;
    }
    if !s.repeat.is_empty() {
        for r in &mut s.repeat {
            r.fresh = false;
        }
        *dirty |= DIRTY_COLD;
    }
    for t in s.triggers.counters() {
        if t.fired_this_turn != 0 {
            t.fired_this_turn = 0;
            *dirty |= DIRTY_TRIGGERS;
        }
    }
    if !s.whim.is_empty() {
        s.whim.clear();
        *dirty |= DIRTY_COLD;
    }
    s.unfresh = true;

    let mut entered_fp = false;
    if s.stance == Some(StanceKind::Fullpower) {
        s.stance = None;
        s.stance_level = 0;
        fire_triggers(s, pool, rng, TriggerEvent::FullpowerEnd, "", 0, None, None, 0, None, false, dirty);
    }
    if s.fullpower >= FULLPOWER_AT && s.tbuff(TurnBuff::StanceLock) == 0 {
        s.fullpower -= FULLPOWER_AT;
        apply_stance(s, pool, rng, Some(StanceKind::Fullpower), 1, 0, false, dirty);
        entered_fp = true;
    }

    if !s.delayed.is_empty() {
        let due: SmallVec<[Arc<[Effect]>; 4]> = s.delayed
            .extract_if(.., |d| d.at_turn == s.turn && !d.at_end)
            .map(|d| d.effects)
            .collect();
        if !due.is_empty() {
            *dirty |= DIRTY_DELAYED;
        }
        for eff in due {
            if let Some(log) = &mut s.fired_log {
                log.push(FiredRecord::Delayed {
                    at_turn: s.turn,
                    at_end: false,
                    effects: Arc::clone(&eff),
                });
                *dirty |= DIRTY_COLD;
            }
            run_effects_inner(s, pool, &eff, rng, None, 0, None, false, false, false, dirty);
        }
    }

    fire_triggers(s, pool, rng, TriggerEvent::TurnStart, "", 0, None, None, 0, None, false, dirty);
    fire_triggers(s, pool, rng, TriggerEvent::EveryTurns, "", 0, None, None, 0, None, false, dirty);

    let hand_down = s.pct_sum(&PctKind::HandDown) as i32;
    let mut n = (DRAW_PER_TURN as i32 - hand_down).max(0) + s.extra_draw;
    if first {
        let innate_cnt = s
            .deck
            .iter()
            .filter(|&&i| pool.get(s.cards[i]).start_in_hand)
            .count() as i32;
        n = n.max(innate_cnt);
    }
    if n > 0 {
        draw_cards_with_pool(s, pool, rng, n as usize, dirty);
    }

    if entered_fp {
        s.plays_left += 1;
        while !s.held.is_empty() && s.hand.len() < HAND_MAX {
            let inst = s.held.remove(0);
            s.hand.push(inst);
            *dirty |= DIRTY_HELD | DIRTY_HAND;
        }
    }

    if s.tbuff(TurnBuff::Whim) > 0 && !first {
        let hand_copy = s.hand.clone();
        if !hand_copy.is_empty() {
            *dirty |= DIRTY_COLD;
        }
        for inst in hand_copy {
            let cost = WHIM_COSTS[rng.gen_range(WHIM_COSTS.len())];
            s.whim.push((inst, cost));
        }
    }

    fire_triggers(s, pool, rng, TriggerEvent::TurnDrawn, "", 0, None, None, 0, None, false, dirty);
    s.unfresh = false;
    check_lesson_done(s);
}

/// Play one card instance, use a P-drink slot, or rest (`sim.apply`).
/// Sets `s.turn_over` when plays run out, and `s.done` immediately when a lesson reaches `perfect_score`.
pub fn apply<R: ExamRng>(s: &mut State, action: Action, rng: &mut R) {
    let pool = Arc::clone(&s.pool);
    apply_with_pool(s, &pool, action, rng);
}

/// Zero-`Arc::clone` variant of [`apply`] for hot rollout loops that already hold `&CardPool`.
pub(crate) fn apply_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    action: Action,
    rng: &mut R,
) {
    let _ = apply_with_pool_tracked(s, pool, action, rng);
}

/// Variant of [`apply_with_pool`] returning a bitmask of non-scalar `State` fields mutated.
pub(crate) fn apply_with_pool_tracked<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    action: Action,
    rng: &mut R,
) -> u16 {
    let mut dirty = 0u16;
    let inst = match action {
        Action::Rest => {
            s.stamina = (s.stamina + REST_HEAL).min(s.max_stamina);
            fire_triggers(s, pool, rng, TriggerEvent::Skip, "", 0, None, None, 0, None, false, &mut dirty);
            s.turn_over = true;
            return dirty;
        }
        Action::Drink(slot) => {
            if let Some(drink) = s.drinks.get_mut(slot).and_then(Option::take) {
                dirty |= DIRTY_DRINKS;
                run_effects_inner(s, pool, &drink.effects, rng, None, 0, None, false, false, false, &mut dirty);
                check_lesson_done(s);
            }
            return dirty;
        }
        Action::Play(i) => i,
    };

    let cid = s.cards[inst];
    let card = pool.get(cid);
    let cost = stamina_cost_for(s, inst, card);
    if let Some((v, uses)) = s.next_cost {
        if next_card_filter_matches(card, &s.next_cost_filter) {
            if uses > 1 {
                s.next_cost = Some((v, uses - 1));
            } else {
                s.next_cost = None;
                if !s.next_cost_filter.is_empty() {
                    s.next_cost_filter.clear();
                    dirty |= DIRTY_COLD;
                }
            }
        }
    }

    let (direct, card_type, once) = (card.direct, card.card_type, card.once);

    if direct {
        s.stamina -= cost;
        s.consumed_stamina += cost;
        if cost > 0 {
            fire_triggers(s, pool, rng, TriggerEvent::CostStamina, "", 0, None, None, 0, None, false, &mut dirty);
            fire_triggers(s, pool, rng, TriggerEvent::LoseStamina, "", 0, None, None, 0, None, true, &mut dirty);
        }
    } else {
        let g = s.genki.min(cost);
        s.genki -= g;
        s.consumed_genki += g;
        let hp_paid = cost - g;
        s.stamina -= hp_paid;
        s.consumed_stamina += hp_paid;
        if hp_paid > 0 {
            fire_triggers(s, pool, rng, TriggerEvent::CostStamina, "", 0, None, None, 0, None, false, &mut dirty);
        }
    }

    if !card.res_costs.is_empty() {
        for &(res, amt) in &card.res_costs {
            consume_res(s, res, res_cost_amount(s, amt));
        }
        fire_triggers(s, pool, rng, TriggerEvent::CostBuff, "", 0, Some(cid), Some(inst), 0, None, false, &mut dirty);
    }

    if s.stance == Some(StanceKind::Strength) && s.stance_level == 2 {
        s.stamina = (s.stamina - 1).max(0);
    }

    remove_one_hand(&mut s.hand, inst);
    dirty |= DIRTY_HAND;
    s.plays_left -= 1;
    s.cards_used += 1;
    s.turn_uses += 1;
    match card_type {
        CardType::Active => s.turn_active_uses += 1,
        CardType::Mental => s.turn_mental_uses += 1,
        CardType::Trouble => {}
    }

    fire_triggers(s, pool, rng, TriggerEvent::Use, "", 0, Some(cid), Some(inst), 0, None, false, &mut dirty);

    let reps = consume_repeat(s, card, &mut dirty);

    let before_trigger_id = s.next_trigger_id;
    let first_genki_idx = pool.first_genki_idx(cid);
    let card_effects = &card.effects;
    for _ in 0..reps {
        run_effects_inner(s, pool, card_effects, rng, Some(inst), 0, first_genki_idx, true, false, true, &mut dirty);
    }

    if !s.held.contains(&inst) {
        if once {
            s.removed.push(inst);
            dirty |= DIRTY_REMOVED;
            if card_type == CardType::Trouble {
                s.trouble -= 1;
            }
            fire_triggers(s, pool, rng, TriggerEvent::Removed, "", 0, None, None, 0, None, false, &mut dirty);
        } else {
            s.discard.push(inst);
            dirty |= DIRTY_DISCARD;
        }
    }

    fire_triggers(s, pool, rng, TriggerEvent::Used, "", 0, Some(cid), Some(inst), 0, None, false, &mut dirty);
    fire_triggers(
        s,
        pool,
        rng,
        TriggerEvent::EveryUse,
        "",
        0,
        Some(cid),
        Some(inst),
        0,
        Some(before_trigger_id),
        false,
        &mut dirty,
    );

    s.last_type = Some(card_type);
    if check_lesson_done(s) {
        return dirty;
    }
    if s.plays_left <= 0 {
        s.turn_over = true;
    }
    dirty
}

/// Turn end without next-turn start (`sim.close_turn`). Returns `true` if a next turn should start.
pub fn close_turn<R: ExamRng>(s: &mut State, rng: &mut R) -> bool {
    let pool = Arc::clone(&s.pool);
    let mut dirty = 0u16;
    close_turn_with_pool(s, &pool, rng, &mut dirty)
}

fn close_turn_with_pool<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
    dirty: &mut u16,
) -> bool {
    if !s.delayed.is_empty() {
        let due: SmallVec<[Arc<[Effect]>; 4]> = s.delayed
            .extract_if(.., |d| d.at_turn == s.turn && d.at_end)
            .map(|d| d.effects)
            .collect();
        if !due.is_empty() {
            *dirty |= DIRTY_DELAYED;
        }
        for eff in due {
            if let Some(log) = &mut s.fired_log {
                log.push(FiredRecord::Delayed {
                    at_turn: s.turn,
                    at_end: true,
                    effects: Arc::clone(&eff),
                });
                *dirty |= DIRTY_COLD;
            }
            run_effects_inner(s, pool, &eff, rng, None, 0, None, false, false, false, dirty);
        }
    }

    fire_triggers(s, pool, rng, TriggerEvent::TurnEnd, "", 0, None, None, 0, None, false, dirty);

    if s.impression > 0 {
        if let Some(log) = &mut s.fired_log {
            log.push(FiredRecord::ImpressionHit);
            *dirty |= DIRTY_COLD;
        }
        let mut extra_imp = 0.0;
        let mut boost_imp = 0.0;
        if !s.pct.is_empty() {
            for e in &s.pct {
                match e.kind {
                    PctKind::ImpressionExtra => extra_imp += e.value,
                    PctKind::BoostImpression => boost_imp += e.value,
                    _ => {}
                }
            }
        }
        let imp_hits = (1 + extra_imp as i32).max(0);
        for _ in 0..imp_hits {
            if s.impression > 0 {
                let base = s.impression as f64 * (1.0 + boost_imp / 100.0);
                // End-of-turn 好印象 scoring does not receive 集中 / 好調 / 絶好調 / 熱意.
                score_hit(s, base, 0.0, 0.0, 0.0);
            }
        }
    }

    if !s.hand.is_empty() {
        s.discard.extend_from_slice(&s.hand);
        s.hand.clear();
        *dirty |= DIRTY_HAND | DIRTY_DISCARD;
    }

    if check_lesson_done(s) {
        return false;
    }

    if s.turn >= s.max_turns {
        s.turn += 1;
        s.done = true;
        s.turn_over = true;
        return false;
    }

    // Tick turn-count statuses except those newly applied (from 0) during this turn
    if s.good > 0 && (s.fresh_res & FRESH_GOOD) == 0 {
        s.good -= 1;
    }
    if s.perfect > 0 && (s.fresh_res & FRESH_PERFECT) == 0 {
        s.perfect -= 1;
    }
    if s.impression > 0 && (s.fresh_res & FRESH_IMPRESSION) == 0 {
        s.impression -= 1;
    }

    for i in 0..TURN_BUFF_COUNT {
        if s.tbuff[i] > 0 && (s.fresh_tbuff & (1u16 << i)) == 0 {
            s.tbuff[i] = (s.tbuff[i] - 1).max(0);
        }
    }

    if !s.no_tag_buffs.is_empty() {
        let mut next_no_tag = SmallVec::new();
        for (tag, mut rem) in std::mem::take(&mut s.no_tag_buffs) {
            if !s.fresh_no_tag.iter().any(|f| f == &tag) {
                rem -= 1;
            }
            if rem > 0 {
                next_no_tag.push((tag, rem));
            }
        }
        s.no_tag_buffs = next_no_tag;
        *dirty |= DIRTY_COLD;
    }

    if !s.pct.is_empty() {
        s.pct.retain_mut(|entry| {
            if !entry.fresh {
                if let Some(t) = entry.turns.as_mut() {
                    *t -= 1;
                }
            }
            entry.turns.is_none_or(|t| t > 0)
        });
        *dirty |= DIRTY_PCT;
    }

    if !s.repeat.is_empty() {
        s.repeat.retain_mut(|entry| {
            if let Some(t) = entry.turns.as_mut() {
                if entry.fresh {
                    entry.fresh = false;
                } else {
                    *t -= 1;
                }
                *t > 0
            } else {
                true
            }
        });
        *dirty |= DIRTY_COLD;
    }

    if s.tbuff(TurnBuff::EnthusiasmExtend) == 0 {
        s.enthusiasm = 0;
    }

    s.turn += 1;
    if s.meta == MetaPhase::Prep && s.turn - 1 >= s.meta_half {
        s.meta = MetaPhase::Show;
    }
    if s.turn > s.max_turns {
        s.done = true;
        s.turn_over = true;
        return false;
    }
    true
}

/// Turn end followed by next turn start (`sim.end_turn`).
pub fn end_turn<R: ExamRng>(s: &mut State, rng: &mut R) {
    let pool = Arc::clone(&s.pool);
    end_turn_with_pool(s, &pool, rng);
}

pub(crate) fn end_turn_with_pool<R: ExamRng>(s: &mut State, pool: &CardPool, rng: &mut R) {
    let _ = end_turn_with_pool_tracked(s, pool, rng);
}

pub(crate) fn end_turn_with_pool_tracked<R: ExamRng>(
    s: &mut State,
    pool: &CardPool,
    rng: &mut R,
) -> u16 {
    let mut dirty = 0u16;
    if close_turn_with_pool(s, pool, rng, &mut dirty) {
        start_turn_with_pool(s, pool, rng, false, &mut dirty);
    }
    dirty
}

/// Play `action` and automatically advance the turn when `s.turn_over` (`sim.step`).
pub fn step<R: ExamRng>(s: &mut State, action: Action, rng: &mut R) {
    let pool = Arc::clone(&s.pool);
    apply_with_pool(s, &pool, action, rng);
    if s.turn_over && !s.done {
        end_turn_with_pool(s, &pool, rng);
    }
}

/// Install stage events, P items, turn types, and extra draw (`sim.add_stage`).
pub fn add_stage(
    s: &mut State,
    events: &BTreeMap<usize, Vec<Effect>>,
    items: &[Vec<Effect>],
    turn_types: Option<&[TurnType]>,
    extra_draw: i32,
    now: usize,
) {
    let opt_types: Option<SmallVec<[Option<TurnType>; 32]>> =
        turn_types.map(|tts| tts.iter().copied().map(Some).collect());
    add_stage_opt(s, events, items, opt_types.as_deref(), extra_draw, now);
}

fn effects_contain_metamorphosis(effects: &[Effect]) -> bool {
    let mut found = false;
    gk_rules::walk_effects(effects, &mut |e| {
        if matches!(e, Effect::Buff { kind, .. } if kind == "metamorphosis") {
            found = true;
        }
    });
    found
}

/// Install stage events, P items, optional per-turn types (`None` for unknown), and extra draw.
pub fn add_stage_opt(
    s: &mut State,
    events: &BTreeMap<usize, Vec<Effect>>,
    items: &[Vec<Effect>],
    turn_types: Option<&[Option<TurnType>]>,
    extra_draw: i32,
    now: usize,
) {
    if let Some(tts) = turn_types {
        s.turn_types.clear();
        s.turn_types.extend_from_slice(tts);
    }
    s.extra_draw += extra_draw;
    // Stage-after (`開始後`) metamorphosis setup (`なにかが変わる予感`) runs after all
    // stage-start (`開始時` / Challenge) grants so `メタモルフォーゼ（支度）`'s `+1` gain delta
    // never leaks onto earlier `開始時` items regardless of `items[]` ordering.
    for want_meta in [false, true] {
        for (&turn, effs) in events {
            if effects_contain_metamorphosis(effs) == want_meta {
                schedule_stage_effects(s, effs, turn, now);
            }
        }
        for effs in items {
            if effects_contain_metamorphosis(effs) == want_meta {
                schedule_stage_effects(s, effs, 1, now);
            }
        }
    }
}

fn schedule_stage_effects(s: &mut State, effects: &[Effect], at: usize, now: usize) {
    for e in effects {
        match e {
            Effect::StageStart { then } => {
                schedule_stage_effects(s, then, 1, now);
            }
            Effect::Delayed {
                turns,
                then,
                at_end,
            } if *turns >= 0 => {
                let when = at + *turns as usize;
                if *at_end {
                    if when >= now {
                        s.delayed.push(DelayedEntry {
                            at_turn: when,
                            at_end: true,
                            effects: Arc::from(then.as_slice()),
                        });
                    }
                } else {
                    schedule_stage_effects(s, then, when, now);
                }
            }
            Effect::Trigger(trig) if at <= now => {
                install_trigger(s, trig, None, at);
            }
            Effect::Buff {
                kind,
                value,
                turns,
                per,
            } if kind == "metamorphosis" && at <= now => {
                let mut dirty = 0u16;
                apply_buff(s, kind, *value, *turns, per, &mut dirty);
                if s.meta == MetaPhase::Prep && now > s.meta_half {
                    s.meta = MetaPhase::Show;
                }
            }
            _ if at > now => {
                s.delayed.push(DelayedEntry {
                    at_turn: at,
                    at_end: false,
                    effects: Arc::from([e.clone()]),
                });
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ceil_helpers_match_libm_exact() {
        let mut xs = vec![
            0.0,
            -0.0,
            1e-12,
            -1e-12,
            1e-9,
            -1e-9,
            1.0,
            -1.0,
            1.0 + 1e-12,
            1.0 + 1e-9,
            1.0 + 2e-9,
            1.0 - 1e-12,
            1.0 - 1e-9,
            -1.0 + 1e-12,
            -1.0 - 1e-12,
            0.5,
            -0.5,
            2.3,
            -2.3,
            123456.789,
            -123456.789,
            (i32::MAX as f64) - 0.5,
            (i32::MAX as f64),
            (i32::MAX as f64) + 10.0,
            (i32::MIN as f64) + 0.5,
            (i32::MIN as f64),
            (i32::MIN as f64) - 10.0,
            4_503_599_627_370_495.5,
            4_503_599_627_370_496.0,
            -4_503_599_627_370_495.5,
            f64::NAN,
            f64::INFINITY,
            f64::NEG_INFINITY,
        ];
        for n in -200..=200 {
            for frac in [-1e-8, -1e-9, -5e-10, 0.0, 5e-10, 1e-9, 1e-8, 0.25, 0.5, 0.75] {
                xs.push(n as f64 + frac);
            }
        }
        for x in xs {
            assert_eq!(ceil_eps_i64(x), (x - 1e-9).ceil() as i64, "ceil_eps_i64({x:?})");
            assert_eq!(ceil_eps_i32(x), (x - 1e-9).ceil() as i32, "ceil_eps_i32({x:?})");
            assert_eq!(ceil_i32(x), x.ceil() as i32, "ceil_i32({x:?})");
        }
    }
}
