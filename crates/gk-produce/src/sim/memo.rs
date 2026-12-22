//! One namespace per terminal seed. Worker threads are scoped to one request,
//! so library definitions and the optional policy model stay immutable.
use super::*;
use crate::loadout::{CardFilter, TriggerKind};
use gk_exam::{CardId, DeckEvalRow, PoolVocabMap, ScoreCurve};
use gk_rules::{CardModData, Cond, Cost, TriggerData};
use std::collections::HashMap;
use std::collections::hash_map::DefaultHasher;
use std::hash::{BuildHasher, Hash, Hasher};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Mutex, OnceLock};

const TABLE_SHARDS: usize = 64;
const EXC_CANON_BIT: u32 = 0x8000_0000;

#[inline]
fn mix64(mut x: u64) -> u64 {
    x ^= x >> 30;
    x = x.wrapping_mul(0xbf58476d1ce4e5b9);
    x ^= x >> 27;
    x = x.wrapping_mul(0x94d049bb133111eb);
    x ^ (x >> 31)
}

#[inline]
fn hash_key<K: Hash>(key: &K) -> u64 {
    let mut hasher = DefaultHasher::new();
    key.hash(&mut hasher);
    hasher.finish()
}

#[derive(Default)]
struct PrehashedHasher(u64);

impl Hasher for PrehashedHasher {
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }

    #[inline]
    fn write(&mut self, _bytes: &[u8]) {
        unreachable!("HashedKey hashes via write_u64")
    }

    #[inline]
    fn write_u64(&mut self, i: u64) {
        self.0 = i;
    }
}

#[derive(Clone, Default)]
struct PrehashedBuildHasher;

impl BuildHasher for PrehashedBuildHasher {
    type Hasher = PrehashedHasher;

    #[inline]
    fn build_hasher(&self) -> PrehashedHasher {
        PrehashedHasher(0)
    }
}

struct HashedKey<K> {
    hash: u64,
    key: K,
}

impl<K: PartialEq> PartialEq for HashedKey<K> {
    #[inline]
    fn eq(&self, other: &Self) -> bool {
        self.hash == other.hash && self.key == other.key
    }
}

impl<K: Eq> Eq for HashedKey<K> {}

impl<K> Hash for HashedKey<K> {
    #[inline]
    fn hash<H: Hasher>(&self, state: &mut H) {
        // Mix so the 6 low shard-selection bits do not reduce HashMap bucket/tag entropy.
        state.write_u64(mix64(self.hash));
    }
}

#[repr(align(64))]
struct TableShard<K, V>(Mutex<HashMap<HashedKey<K>, Arc<OnceLock<V>>, PrehashedBuildHasher>>);

impl<K, V> Default for TableShard<K, V> {
    fn default() -> Self {
        Self(Mutex::new(HashMap::with_hasher(PrehashedBuildHasher)))
    }
}

pub(crate) struct Table<K, V> {
    shards: Box<[TableShard<K, V>; TABLE_SHARDS]>,
}

impl<K, V> Default for Table<K, V> {
    fn default() -> Self {
        let shards: Vec<TableShard<K, V>> = (0..TABLE_SHARDS)
            .map(|_| TableShard::default())
            .collect();
        let shards: Box<[TableShard<K, V>; TABLE_SHARDS]> = shards
            .into_boxed_slice()
            .try_into()
            .ok()
            .expect("shard count matches TABLE_SHARDS");
        Self { shards }
    }
}

impl<K: Eq + Hash, V> Table<K, V> {
    pub(super) fn slot(&self, key: K) -> Arc<OnceLock<V>> {
        // Hash outside the mutex so key traversal never holds a shard lock.
        let hash = hash_key(&key);
        let shard = &self.shards[(hash as usize) & (TABLE_SHARDS - 1)];
        let hkey = HashedKey { hash, key };
        shard.0.lock().unwrap().entry(hkey).or_default().clone()
    }

    pub(crate) fn len(&self) -> usize {
        self.shards.iter().map(|s| s.0.lock().unwrap().len()).sum()
    }
}

// ───────────────────────────── compact typed key hashing ─────────────────────────────

#[inline]
pub(super) fn f64_bits(v: f64) -> u64 {
    if v == 0.0 {
        0.0f64.to_bits()
    } else {
        v.to_bits()
    }
}

#[inline]
fn hash_f64<H: Hasher>(v: f64, state: &mut H) {
    f64_bits(v).hash(state);
}

#[inline]
fn eq_f64(a: f64, b: f64) -> bool {
    f64_bits(a) == f64_bits(b)
}

#[inline]
fn hash_f64_slice<H: Hasher>(xs: &[f64], state: &mut H) {
    xs.len().hash(state);
    for &x in xs {
        hash_f64(x, state);
    }
}

#[inline]
fn eq_f64_slice(a: &[f64], b: &[f64]) -> bool {
    a.len() == b.len() && a.iter().zip(b).all(|(&x, &y)| eq_f64(x, y))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct KeyRng(pub(super) Rng);

impl Hash for KeyRng {
    #[inline]
    fn hash<H: Hasher>(&self, state: &mut H) {
        // Two Xoshiro256++ outputs mix all 256 state bits without allocations.
        let mut copy = self.0;
        copy.next_u64().hash(state);
        copy.next_u64().hash(state);
    }
}

fn hash_cond<H: Hasher>(c: &Cond, state: &mut H) {
    std::mem::discriminant(c).hash(state);
    match c {
        Cond::Res { res, op, value } => {
            res.hash(state);
            op.hash(state);
            hash_f64(*value, state);
        }
        Cond::Active { res } | Cond::Inactive { res } => res.hash(state),
        Cond::StaminaPct { op, value } => {
            op.hash(state);
            hash_f64(*value, state);
        }
        Cond::Stance {
            name,
            value,
            negate,
        } => {
            name.hash(state);
            value.hash(state);
            negate.hash(state);
        }
        Cond::AnyStance { negate } | Cond::LastTurn { negate } => negate.hash(state),
        Cond::TurnGe { value, negate }
        | Cond::TurnsLeftLe { value, negate }
        | Cond::TurnEq { value, negate }
        | Cond::TroubleGe { value, negate }
        | Cond::PileTroubleGe { value, negate }
        | Cond::PileGe { value, negate } => {
            value.hash(state);
            negate.hash(state);
        }
        Cond::RemovedGe { op, value, negate }
        | Cond::DebuffCount { op, value, negate }
        | Cond::StanceChanges { op, value, negate }
        | Cond::FullpowerTotalGe { op, value, negate }
        | Cond::HandTroubleGe { op, value, negate } => {
            op.hash(state);
            value.hash(state);
            negate.hash(state);
        }
        Cond::RemovedRarity {
            name,
            op,
            value,
            negate,
        }
        | Cond::DeckRarityGe {
            name,
            op,
            value,
            negate,
        }
        | Cond::HandNamedGe {
            name,
            op,
            value,
            negate,
        } => {
            name.hash(state);
            op.hash(state);
            value.hash(state);
            negate.hash(state);
        }
        Cond::StanceCount {
            name,
            op,
            value,
            negate,
        } => {
            name.hash(state);
            op.hash(state);
            value.hash(state);
            negate.hash(state);
        }
        Cond::ClearPctLe { value, negate } => {
            hash_f64(*value, state);
            negate.hash(state);
        }
        Cond::LastType { name, negate } => {
            name.hash(state);
            negate.hash(state);
        }
        Cond::TurnType { name, negate } => {
            name.hash(state);
            negate.hash(state);
        }
        Cond::Buff { name, negate } => {
            name.hash(state);
            negate.hash(state);
        }
        Cond::Never {} => {}
    }
}

fn hash_card_mod<H: Hasher>(m: &CardModData, state: &mut H) {
    m.scope.hash(state);
    m.field.hash(state);
    m.delta.hash(state);
    m.limit.hash(state);
}

fn hash_trigger_data<H: Hasher>(t: &TriggerData, state: &mut H) {
    t.event.hash(state);
    hash_effects(&t.then, state);
    t.filter.hash(state);
    t.n.hash(state);
    t.limit.hash(state);
    t.turns.hash(state);
    t.cond.is_some().hash(state);
    if let Some(c) = &t.cond {
        hash_cond(c, state);
    }
    t.until.hash(state);
    t.direct.hash(state);
}

fn hash_effect<H: Hasher>(e: &Effect, state: &mut H) {
    std::mem::discriminant(e).hash(state);
    match e {
        Effect::Unknown { text } => text.hash(state),
        Effect::Score {
            value,
            times,
            focus_mult,
            good_mult,
            enth_mult,
            fp_pct,
            per_used,
        } => {
            value.hash(state);
            times.hash(state);
            hash_f64(*focus_mult, state);
            hash_f64(*good_mult, state);
            hash_f64(*enth_mult, state);
            fp_pct.hash(state);
            per_used.hash(state);
        }
        Effect::ScorePct { res, pct, per } => {
            res.hash(state);
            hash_f64(*pct, state);
            per.hash(state);
        }
        Effect::Gain {
            res,
            amount,
            mot_mult,
            fixed,
            per_used,
            turns,
        } => {
            res.hash(state);
            hash_f64(*amount, state);
            hash_f64(*mot_mult, state);
            fixed.hash(state);
            per_used.hash(state);
            turns.hash(state);
        }
        Effect::Consume { res, amount } | Effect::ResCost { res, amount } => {
            res.hash(state);
            amount.hash(state);
        }
        Effect::SetRes { res, value, half } => {
            res.hash(state);
            value.hash(state);
            half.hash(state);
        }
        Effect::MulRes { res, factor } => {
            res.hash(state);
            hash_f64(*factor, state);
        }
        Effect::Convert { src, pct, dst } => {
            src.hash(state);
            hash_f64(*pct, state);
            dst.hash(state);
        }
        Effect::Heal { amount, pct_max } => {
            amount.hash(state);
            hash_f64(*pct_max, state);
        }
        Effect::LoseStamina { pct_max } => hash_f64(*pct_max, state),
        Effect::Buff {
            kind,
            value,
            turns,
            per,
        } => {
            kind.hash(state);
            hash_f64(*value, state);
            turns.hash(state);
            per.hash(state);
        }
        Effect::Draw { n } | Effect::ExtraPlay { n } | Effect::ExtraTurn { n } => n.hash(state),
        Effect::Stance { kind, level } => {
            kind.hash(state);
            level.hash(state);
        }
        Effect::Zone {
            op,
            n,
            src,
            where_,
            name,
        } => {
            op.hash(state);
            n.hash(state);
            src.hash(state);
            where_.hash(state);
            name.hash(state);
        }
        Effect::CardMod(m) => hash_card_mod(m, state),
        Effect::RepeatNext {
            n,
            active_only,
            uses,
            turns,
        } => {
            n.hash(state);
            active_only.hash(state);
            uses.hash(state);
            turns.hash(state);
        }
        Effect::NextCost {
            value,
            uses,
            filter,
        } => {
            value.hash(state);
            uses.hash(state);
            filter.hash(state);
        }
        Effect::If { cond, then } => {
            hash_cond(cond, state);
            hash_effects(then, state);
        }
        Effect::Delayed {
            turns,
            then,
            at_end,
        } => {
            turns.hash(state);
            hash_effects(then, state);
            at_end.hash(state);
        }
        Effect::Trigger(t) => hash_trigger_data(t, state),
        Effect::StageStart { then } => hash_effects(then, state),
        Effect::Growth { event, mods } => {
            hash_trigger_data(event.data(), state);
            mods.len().hash(state);
            for m in mods {
                hash_card_mod(m.data(), state);
            }
        }
        Effect::Replay {
            event,
            limit,
            per_turn,
        } => {
            hash_trigger_data(event.data(), state);
            limit.hash(state);
            per_turn.hash(state);
        }
        Effect::UseCond { cond } => hash_cond(cond, state),
        Effect::StaminaCostLine { value } => value.hash(state),
        Effect::StartInHand {} | Effect::OnceLine {} => {}
    }
}

fn hash_effects<H: Hasher>(effects: &[Effect], state: &mut H) {
    effects.len().hash(state);
    for e in effects {
        hash_effect(e, state);
    }
}

fn hash_cost<H: Hasher>(cost: &Cost, state: &mut H) {
    cost.stamina.hash(state);
    cost.direct.hash(state);
    cost.resources.hash(state);
}

fn hash_card_rule<H: Hasher>(r: &CardRule, state: &mut H) {
    r.search_tag.hash(state);
    r.plan.hash(state);
    r.card_type.hash(state);
    r.rarity.hash(state);
    r.upgraded.hash(state);
    hash_cost(&r.cost, state);
    r.flags.hash(state);
    r.use_if.len().hash(state);
    for c in &r.use_if {
        hash_cond(c, state);
    }
    hash_effects(&r.rules, state);
    r.rule_text.hash(state);
    r.source_text.hash(state);
    r.status.hash(state);
    r.icon.hash(state);
    r.alias_of.hash(state);
}

fn hash_card<H: Hasher>(c: &Card, state: &mut H) {
    c.name.hash(state);
    c.plan.hash(state);
    c.card_type.hash(state);
    c.rarity.hash(state);
    c.upgraded.hash(state);
    c.cost.hash(state);
    c.direct.hash(state);
    c.res_costs.hash(state);
    c.conds.len().hash(state);
    for cond in &c.conds {
        hash_cond(cond, state);
    }
    hash_effects(&c.effects, state);
    c.once.hash(state);
    c.unique.hash(state);
    c.start_in_hand.hash(state);
    c.lines.hash(state);
    c.unknown.hash(state);
    c.tags.hash(state);
}

fn hash_drink<H: Hasher>(d: &Drink, state: &mut H) {
    d.name.hash(state);
    d.plan.hash(state);
    d.rarity.hash(state);
    hash_effects(&d.effects, state);
    d.lines.hash(state);
    d.unknown.hash(state);
}

fn hash_stage_setup<H: Hasher>(s: &StageSetup, state: &mut H) {
    hash_f64_slice(&s.mults, state);
    s.turn_types.hash(state);
    s.stamina.hash(state);
    s.max_stamina.hash(state);
    s.extra_draw.hash(state);
    s.events.len().hash(state);
    for (k, v) in &s.events {
        k.hash(state);
        hash_effects(v, state);
    }
    s.items.len().hash(state);
    for it in &s.items {
        hash_effects(it, state);
    }
    s.type_counts.hash(state);
    hash_f64_slice(&s.mult_by_type, state);
}

fn eq_stage_setup(a: &StageSetup, b: &StageSetup) -> bool {
    eq_f64_slice(&a.mults, &b.mults)
        && a.turn_types == b.turn_types
        && a.stamina == b.stamina
        && a.max_stamina == b.max_stamina
        && a.extra_draw == b.extra_draw
        && a.events == b.events
        && a.items == b.items
        && a.type_counts == b.type_counts
        && eq_f64_slice(&a.mult_by_type, &b.mult_by_type)
}

fn hash_score_curve<H: Hasher>(c: &ScoreCurve, state: &mut H) {
    std::mem::discriminant(c).hash(state);
    match c {
        ScoreCurve::Linear => {}
        ScoreCurve::Piecewise {
            segments,
            fail_score,
            fail_slope,
        } => {
            segments.len().hash(state);
            for &(hi, slope, base) in segments {
                hi.hash(state);
                hash_f64(slope, state);
                hash_f64(base, state);
            }
            fail_score.hash(state);
            hash_f64(*fail_slope, state);
        }
    }
}

fn hash_battle_utility<H: Hasher>(u: &BattleUtility, state: &mut H) {
    hash_f64(u.hp_weight, state);
    hash_f64(u.drink_weight, state);
    u.drink_values.is_some().hash(state);
    if let Some(dv) = &u.drink_values {
        hash_f64_slice(dv, state);
    }
    hash_score_curve(&u.score_curve, state);
    hash_f64(u.clear_bonus, state);
}

fn hash_support_upgrade<H: Hasher>(u: &SupportUpgrade, state: &mut H) {
    u.permil.hash(state);
    u.turn_type.hash(state);
    u.key.hash(state);
}

fn hash_stat_map<H: Hasher>(m: StatMap, state: &mut H) {
    hash_f64(m.vo, state);
    hash_f64(m.da, state);
    hash_f64(m.vi, state);
}

fn hash_stat_ints<H: Hasher>(m: StatInts, state: &mut H) {
    m.vo.hash(state);
    m.da.hash(state);
    m.vi.hash(state);
}

fn hash_card_filter<H: Hasher>(f: &CardFilter, state: &mut H) {
    std::mem::discriminant(f).hash(state);
    if let CardFilter::Group(g) = f {
        g.hash(state);
    }
}

fn hash_trigger_kind<H: Hasher>(k: &TriggerKind, state: &mut H) {
    std::mem::discriminant(k).hash(state);
    match k {
        TriggerKind::LessonEnd { stat, sp } => {
            stat.hash(state);
            sp.hash(state);
        }
        TriggerKind::CardGet { filter }
        | TriggerKind::CardUpgrade { filter }
        | TriggerKind::CardDelete { filter }
        | TriggerKind::CardChange { filter } => hash_card_filter(filter, state),
        _ => {}
    }
}

fn hash_map_trigger<H: Hasher>(t: &MapTrigger, state: &mut H) {
    t.source.hash(state);
    t.text.hash(state);
    hash_trigger_kind(&t.on, state);
    t.gains.hash(state);
    t.stamina.hash(state);
    t.p_points.hash(state);
    hash_f64(t.p_point_pct, state);
    t.drink_sr_plus.hash(state);
    t.random_upgrade.hash(state);
    hash_f64(t.rate, state);
    t.max_count.hash(state);
    t.stat_min.hash(state);
    t.deck_min.hash(state);
    t.owned_min.is_some().hash(state);
    if let Some((f, n)) = &t.owned_min {
        hash_card_filter(f, state);
        n.hash(state);
    }
}

fn hash_event_effect<H: Hasher>(e: &EventEffect, state: &mut H) {
    std::mem::discriminant(e).hash(state);
    match e {
        EventEffect::Stat { idx, amount } => {
            idx.hash(state);
            amount.hash(state);
        }
        EventEffect::PPoints { amount } | EventEffect::Stamina { amount } => amount.hash(state),
        EventEffect::Card { name } | EventEffect::Item { name } | EventEffect::Drink { name } => {
            name.hash(state)
        }
        EventEffect::Upgrade { select } => select.hash(state),
        EventEffect::ChangeStarter | EventEffect::DeleteTrouble | EventEffect::DeleteSelect => {}
    }
}

fn hash_support_event_spec<H: Hasher>(e: &SupportEventSpec, state: &mut H) {
    e.source.hash(state);
    e.number.hash(state);
    e.text.hash(state);
    e.effects.len().hash(state);
    for eff in &e.effects {
        hash_event_effect(eff, state);
    }
    hash_f64(e.param_up, state);
    hash_f64(e.p_point_up, state);
    hash_f64(e.stamina_up, state);
}

fn hash_battle_upgrade_spec<H: Hasher>(u: &BattleUpgradeSpec, state: &mut H) {
    u.source.hash(state);
    u.permil.hash(state);
    u.stat.hash(state);
}

fn hash_enchant_at<H: Hasher>(a: &EnchantAt, state: &mut H) {
    std::mem::discriminant(a).hash(state);
    match a {
        EnchantAt::Lesson { stat, sp_only } => {
            stat.hash(state);
            sp_only.hash(state);
        }
        EnchantAt::Exam { kind } => kind.hash(state),
    }
}

fn hash_battle_enchant<H: Hasher>(e: &BattleEnchant, state: &mut H) {
    e.source.hash(state);
    e.text.hash(state);
    hash_enchant_at(&e.at, state);
    hash_f64(e.rate, state);
    hash_effects(&e.effects, state);
}

fn hash_support_loadout<H: Hasher>(s: &SupportLoadout, state: &mut H) {
    hash_stat_ints(s.initial_stats, state);
    s.initial_p_points.hash(state);
    s.bonus_max_stamina.hash(state);
    hash_f64(s.sp_rate_bonus_pct, state);
    hash_stat_map(s.para_bonus_pct, state);
    s.memory_cards.hash(state);
    s.support_items.hash(state);
    s.signature_item_upgraded.hash(state);
    s.sp_rate_by_stat.is_some().hash(state);
    if let Some(m) = s.sp_rate_by_stat {
        hash_stat_map(m, state);
    }
    s.battle_upgrades.len().hash(state);
    for u in &s.battle_upgrades {
        hash_battle_upgrade_spec(u, state);
    }
    s.triggers.len().hash(state);
    for t in &s.triggers {
        hash_map_trigger(t, state);
    }
    s.events.len().hash(state);
    for e in &s.events {
        hash_support_event_spec(e, state);
    }
    s.battle_enchants.len().hash(state);
    for e in &s.battle_enchants {
        hash_battle_enchant(e, state);
    }
    s.memory_customs.hash(state);
    s.memory_cards_after_midterm.hash(state);
    hash_f64(s.drink_discount_pct, state);
    s.notes.hash(state);
}

fn hash_challenge_exam_buff<H: Hasher>(b: ChallengeExamBuff, state: &mut H) {
    std::mem::discriminant(&b).hash(state);
    match b {
        ChallengeExamBuff::Focus(v)
        | ChallengeExamBuff::Impression(v)
        | ChallengeExamBuff::Motivation(v)
        | ChallengeExamBuff::StrengthParam(v)
        | ChallengeExamBuff::FullpowerParam(v) => v.hash(state),
    }
}

fn hash_challenge_loadout<H: Hasher>(c: &ChallengeLoadout, state: &mut H) {
    c.enabled.hash(state);
    c.items.hash(state);
    c.lesson_limit_up.hash(state);
    hash_f64(c.rival_score_mult, state);
    hash_f64(c.rival_pct_on_17, state);
    hash_f64(c.rival_pct_school_end, state);
    hash_f64(c.rival_pct_every_3, state);
    hash_f64(c.rival_pct_flat, state);
    c.stat_on_17_stat.hash(state);
    c.school_end_family.hash(state);
    c.school_end_exam_buff.is_some().hash(state);
    if let Some(b) = c.school_end_exam_buff {
        hash_challenge_exam_buff(b, state);
    }
    c.every_3_cards_exam_buff.is_some().hash(state);
    if let Some(b) = c.every_3_cards_exam_buff {
        hash_challenge_exam_buff(b, state);
    }
    hash_f64(c.every_3_cards_param_up_pct, state);
}

fn hash_challenge_triggers<H: Hasher>(t: ChallengeTriggers, state: &mut H) {
    t.cards_acquired.hash(state);
    t.slot1.hash(state);
    t.school_end.hash(state);
    t.every3.hash(state);
}

fn hash_exam_trace<H: Hasher>(e: &ExamTrace, state: &mut H) {
    e.kind.hash(state);
    e.stats.hash(state);
    e.stamina.hash(state);
    e.max_stamina.hash(state);
    e.deck.hash(state);
    e.drinks.hash(state);
    e.drinks_left.hash(state);
    hash_f64_slice(&e.mults, state);
    e.turn_types.hash(state);
    hash_f64(e.rival_mult, state);
    e.rivals.hash(state);
    e.pass_line.hash(state);
    e.score.hash(state);
    e.rank.hash(state);
    e.end_stamina.hash(state);
}

fn hash_support_event_fired<H: Hasher>(e: &SupportEventFired, state: &mut H) {
    e.week.hash(state);
    e.source.hash(state);
    e.number.hash(state);
    e.deleted.hash(state);
}

fn hash_venue<H: Hasher>(v: activity::Venue, state: &mut H) {
    std::mem::discriminant(&v).hash(state);
}

fn hash_activity_decision<H: Hasher>(d: &activity::Decision, state: &mut H) {
    hash_venue(d.heuristic, state);
    hash_venue(d.chosen, state);
    d.screen.len().hash(state);
    for r in &d.screen {
        hash_venue(r.venue, state);
        r.grades.hash(state);
        r.ss_plus.hash(state);
    }
    d.validation.len().hash(state);
    for r in &d.validation {
        hash_venue(r.venue, state);
        r.grades.hash(state);
        r.ss_plus.hash(state);
    }
}

fn hash_reward_policy<H: Hasher>(p: RewardPolicy, state: &mut H) {
    std::mem::discriminant(&p).hash(state);
}

fn hash_trained<H: Hasher>(m: &BTreeMap<usize, (Vec<usize>, CardRule)>, state: &mut H) {
    m.len().hash(state);
    for (k, (picks, rule)) in m {
        k.hash(state);
        picks.hash(state);
        hash_card_rule(rule, state);
    }
}

fn hash_custom_rules<H: Hasher>(m: &BTreeMap<String, CardRule>, state: &mut H) {
    m.len().hash(state);
    for (k, rule) in m {
        k.hash(state);
        hash_card_rule(rule, state);
    }
}

// ───────────────────────────── typed cache keys ─────────────────────────────

#[derive(Clone, Debug)]
pub(super) struct PreparedKey(pub(super) Vec<Card>);

impl PartialEq for PreparedKey {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}
impl Eq for PreparedKey {}
impl Hash for PreparedKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.0.len().hash(state);
        for c in &self.0 {
            hash_card(c, state);
        }
    }
}

#[derive(Clone, Debug)]
struct CardKey(Card);

impl PartialEq for CardKey {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}
impl Eq for CardKey {}
impl Hash for CardKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        hash_card(&self.0, state);
    }
}

#[derive(Clone, Copy, Debug)]
struct CardKeyRef<'a>(&'a Card);

impl PartialEq for CardKeyRef<'_> {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}
impl Eq for CardKeyRef<'_> {}
impl Hash for CardKeyRef<'_> {
    fn hash<H: Hasher>(&self, state: &mut H) {
        hash_card(self.0, state);
    }
}

#[derive(Clone, Debug)]
struct CustomKey(BTreeMap<String, Card>);

impl PartialEq for CustomKey {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}
impl Eq for CustomKey {}
impl Hash for CustomKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.0.len().hash(state);
        for (k, v) in &self.0 {
            k.hash(state);
            hash_card(v, state);
        }
    }
}

#[derive(Clone, Debug)]
struct PoolKey {
    has_model: bool,
    custom_id: u32,
    exceptions: Vec<Card>,
}

impl PartialEq for PoolKey {
    fn eq(&self, other: &Self) -> bool {
        self.has_model == other.has_model
            && self.custom_id == other.custom_id
            && self.exceptions == other.exceptions
    }
}
impl Eq for PoolKey {}
impl Hash for PoolKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.has_model.hash(state);
        self.custom_id.hash(state);
        self.exceptions.len().hash(state);
        for c in &self.exceptions {
            hash_card(c, state);
        }
    }
}

#[derive(Clone, Debug)]
struct RowKey {
    has_model: bool,
    custom_id: u32,
    canon_ids: Vec<u32>,
    stage: StageSetup,
    drinks: Vec<Option<Arc<Drink>>>,
    lesson: (bool, Option<i64>, Option<i64>),
    seed: u64,
    deals: usize,
}

impl PartialEq for RowKey {
    fn eq(&self, other: &Self) -> bool {
        self.has_model == other.has_model
            && self.custom_id == other.custom_id
            && self.seed == other.seed
            && self.deals == other.deals
            && self.lesson == other.lesson
            && self.canon_ids == other.canon_ids
            && eq_stage_setup(&self.stage, &other.stage)
            && self.drinks.len() == other.drinks.len()
            && self
                .drinks
                .iter()
                .zip(&other.drinks)
                .all(|(a, b)| match (a, b) {
                    (Some(x), Some(y)) => Arc::ptr_eq(x, y) || x == y,
                    (None, None) => true,
                    _ => false,
                })
    }
}
impl Eq for RowKey {}
impl Hash for RowKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.has_model.hash(state);
        self.custom_id.hash(state);
        self.canon_ids.hash(state);
        hash_stage_setup(&self.stage, state);
        self.drinks.len().hash(state);
        for slot in &self.drinks {
            slot.is_some().hash(state);
            if let Some(d) = slot {
                hash_drink(d, state);
            }
        }
        self.lesson.hash(state);
        self.seed.hash(state);
        self.deals.hash(state);
    }
}

#[derive(Clone, Debug)]
pub(super) struct BattleKey {
    pub deck: Vec<String>,
    pub trained: BTreeMap<usize, (Vec<usize>, CardRule)>,
    pub custom_rules: BTreeMap<String, CardRule>,
    pub drinks: Vec<String>,
    pub setup: Arc<StageSetup>,
    pub battle_seed: u64,
    pub ups: Vec<SupportUpgrade>,
    pub clear_score: Option<i64>,
    pub perfect_score: Option<i64>,
    pub utility: Option<BattleUtility>,
    pub projecting: bool,
    pub activity_validation: bool,
    pub exam_rollouts: Option<usize>,
    pub lesson_rollouts: Option<usize>,
    pub deals: usize,
    pub has_model: bool,
    pub inner_policy: u8,
}

impl PartialEq for BattleKey {
    fn eq(&self, other: &Self) -> bool {
        self.battle_seed == other.battle_seed
            && self.inner_policy == other.inner_policy
            && self.clear_score == other.clear_score
            && self.perfect_score == other.perfect_score
            && self.projecting == other.projecting
            && self.activity_validation == other.activity_validation
            && self.exam_rollouts == other.exam_rollouts
            && self.lesson_rollouts == other.lesson_rollouts
            && self.deals == other.deals
            && self.has_model == other.has_model
            && self.deck == other.deck
            && self.drinks == other.drinks
            && self.ups == other.ups
            && self.trained == other.trained
            && self.custom_rules == other.custom_rules
            && self.utility == other.utility
            && (Arc::ptr_eq(&self.setup, &other.setup) || eq_stage_setup(&self.setup, &other.setup))
    }
}
impl Eq for BattleKey {}
impl Hash for BattleKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.deck.hash(state);
        hash_trained(&self.trained, state);
        hash_custom_rules(&self.custom_rules, state);
        self.drinks.hash(state);
        hash_stage_setup(&self.setup, state);
        self.battle_seed.hash(state);
        self.ups.len().hash(state);
        for u in &self.ups {
            hash_support_upgrade(u, state);
        }
        self.clear_score.hash(state);
        self.perfect_score.hash(state);
        self.utility.is_some().hash(state);
        if let Some(u) = &self.utility {
            hash_battle_utility(u, state);
        }
        self.projecting.hash(state);
        self.activity_validation.hash(state);
        self.exam_rollouts.hash(state);
        self.lesson_rollouts.hash(state);
        self.deals.hash(state);
        self.has_model.hash(state);
        self.inner_policy.hash(state);
    }
}

#[derive(Clone, Debug)]
pub(super) struct ContinuationKey {
    seed: u64,
    week: u32,
    rng: KeyRng,
    world_rng: KeyRng,
    proc_rng: KeyRng,
    decision_counter: u64,
    event_weeks: Shared<BTreeMap<u32, Vec<usize>>>,
    stats: [i32; 3],
    support: Shared<SupportLoadout>,
    stamina: i32,
    max_stamina: i32,
    min_hp_reached: i32,
    p_points: i32,
    deck: Vec<String>,
    trained: BTreeMap<usize, (Vec<usize>, CardRule)>,
    custom_rules: BTreeMap<String, CardRule>,
    custom_picks: BTreeMap<String, Vec<usize>>,
    drinks: Vec<String>,
    held_items: Vec<String>,
    signature_item_upgraded: bool,
    rests_used: u32,
    upgrade_count: i32,
    delete_count: i32,
    custom_count: usize,
    rerolls_left: u32,
    triggers: ChallengeTriggers,
    support_events: Vec<SupportEventFired>,
    trig_counts: Vec<u32>,
    item_triggers: Vec<MapTrigger>,
    item_counts: Vec<u32>,
    exam_log: Vec<ExamTrace>,
    lesson_pp_base: i32,
    lesson_stat: Option<usize>,
    projecting: bool,
    activity_sp: Option<u64>,
    deck_sp: Option<u64>,
    activity_validation: bool,
    activity_decision: Option<activity::Decision>,
    deck_decisions: u32,
    deck_overrides: u32,
    deck_failures: u32,
    inner_policy: u8,
    challenge: Arc<ChallengeLoadout>,
    textbook_lesson_effects: Arc<Vec<Effect>>,
}

impl ContinuationKey {
    pub(super) fn from_state(s: &SimState<'_>) -> Self {
        Self {
            seed: s.seed,
            week: s.week,
            rng: KeyRng(s.rng),
            world_rng: KeyRng(s.world_rng),
            proc_rng: KeyRng(s.proc_rng),
            decision_counter: s.decision_counter,
            event_weeks: s.event_weeks.clone(),
            stats: s.stats,
            support: s.support.clone(),
            stamina: s.stamina,
            max_stamina: s.max_stamina,
            min_hp_reached: s.min_hp_reached,
            p_points: s.p_points,
            deck: s.deck.clone(),
            trained: s.trained.clone(),
            custom_rules: s.custom_rules.clone(),
            custom_picks: s.custom_picks.clone(),
            drinks: s.drinks.clone(),
            held_items: s.held_items.clone(),
            signature_item_upgraded: s.signature_item_upgraded,
            rests_used: s.rests_used,
            upgrade_count: s.upgrade_count,
            delete_count: s.delete_count,
            custom_count: s.custom_count,
            rerolls_left: s.rerolls_left,
            triggers: s.triggers,
            support_events: s.support_events.clone(),
            trig_counts: s.trig_counts.clone(),
            item_triggers: s.item_triggers.clone(),
            item_counts: s.item_counts.clone(),
            exam_log: s.exam_log.clone(),
            lesson_pp_base: s.lesson_pp_base,
            lesson_stat: s.lesson_stat,
            projecting: s.projecting,
            activity_sp: s.activity_sp.map(f64_bits),
            deck_sp: s.deck_sp.map(f64_bits),
            activity_validation: s.activity_validation,
            activity_decision: s.activity_decision.clone(),
            deck_decisions: s.deck_decisions,
            deck_overrides: s.deck_overrides,
            deck_failures: s.deck_failures,
            inner_policy: s.inner_policy.as_u8(),
            challenge: Arc::clone(&s.challenge),
            textbook_lesson_effects: Arc::clone(&s.textbook_lesson_effects),
        }
    }
}

impl PartialEq for ContinuationKey {
    fn eq(&self, other: &Self) -> bool {
        self.seed == other.seed
            && self.week == other.week
            && self.inner_policy == other.inner_policy
            && self.rng == other.rng
            && self.world_rng == other.world_rng
            && self.proc_rng == other.proc_rng
            && self.decision_counter == other.decision_counter
            && self.stats == other.stats
            && self.stamina == other.stamina
            && self.max_stamina == other.max_stamina
            && self.min_hp_reached == other.min_hp_reached
            && self.p_points == other.p_points
            && self.signature_item_upgraded == other.signature_item_upgraded
            && self.rests_used == other.rests_used
            && self.upgrade_count == other.upgrade_count
            && self.delete_count == other.delete_count
            && self.custom_count == other.custom_count
            && self.rerolls_left == other.rerolls_left
            && self.triggers == other.triggers
            && self.lesson_pp_base == other.lesson_pp_base
            && self.lesson_stat == other.lesson_stat
            && self.projecting == other.projecting
            && self.activity_sp == other.activity_sp
            && self.deck_sp == other.deck_sp
            && self.activity_validation == other.activity_validation
            && self.deck_decisions == other.deck_decisions
            && self.deck_overrides == other.deck_overrides
            && self.deck_failures == other.deck_failures
            && self.deck == other.deck
            && self.drinks == other.drinks
            && self.held_items == other.held_items
            && self.trig_counts == other.trig_counts
            && self.item_counts == other.item_counts
            && self.event_weeks == other.event_weeks
            && self.trained == other.trained
            && self.custom_rules == other.custom_rules
            && self.custom_picks == other.custom_picks
            && self.support_events == other.support_events
            && self.item_triggers == other.item_triggers
            && self.exam_log == other.exam_log
            && self.activity_decision == other.activity_decision
            && self.support == other.support
            && (Arc::ptr_eq(&self.challenge, &other.challenge) || self.challenge == other.challenge)
            && (Arc::ptr_eq(&self.textbook_lesson_effects, &other.textbook_lesson_effects)
                || self.textbook_lesson_effects == other.textbook_lesson_effects)
    }
}
impl Eq for ContinuationKey {}
impl Hash for ContinuationKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.seed.hash(state);
        self.week.hash(state);
        self.inner_policy.hash(state);
        self.rng.hash(state);
        self.world_rng.hash(state);
        self.proc_rng.hash(state);
        self.decision_counter.hash(state);
        (*self.event_weeks).hash(state);
        self.stats.hash(state);
        hash_support_loadout(&self.support, state);
        self.stamina.hash(state);
        self.max_stamina.hash(state);
        self.min_hp_reached.hash(state);
        self.p_points.hash(state);
        self.deck.hash(state);
        hash_trained(&self.trained, state);
        hash_custom_rules(&self.custom_rules, state);
        self.custom_picks.hash(state);
        self.drinks.hash(state);
        self.held_items.hash(state);
        self.signature_item_upgraded.hash(state);
        self.rests_used.hash(state);
        self.upgrade_count.hash(state);
        self.delete_count.hash(state);
        self.custom_count.hash(state);
        self.rerolls_left.hash(state);
        hash_challenge_triggers(self.triggers, state);
        self.support_events.len().hash(state);
        for e in &self.support_events {
            hash_support_event_fired(e, state);
        }
        self.trig_counts.hash(state);
        self.item_triggers.len().hash(state);
        for t in &self.item_triggers {
            hash_map_trigger(t, state);
        }
        self.item_counts.hash(state);
        self.exam_log.len().hash(state);
        for e in &self.exam_log {
            hash_exam_trace(e, state);
        }
        self.lesson_pp_base.hash(state);
        self.lesson_stat.hash(state);
        self.projecting.hash(state);
        self.activity_sp.hash(state);
        self.deck_sp.hash(state);
        self.activity_validation.hash(state);
        self.activity_decision.is_some().hash(state);
        if let Some(d) = &self.activity_decision {
            hash_activity_decision(d, state);
        }
        self.deck_decisions.hash(state);
        self.deck_overrides.hash(state);
        self.deck_failures.hash(state);
        hash_challenge_loadout(&self.challenge, state);
        hash_effects(&self.textbook_lesson_effects, state);
    }
}

/// Canonical week-boundary key for `memo.weeks` DAG transposition table.
///
/// Built right after `sim.begin_week(week)` (which has already reset `rng`,
/// `world_rng`, `proc_rng`, `decision_counter`, and `activity_decision`, and
/// fired any scheduled support events for `week`). Excludes write-only traces
/// (`min_hp_reached`, `deck_decisions`, `deck_overrides`, `deck_failures`),
/// reduces `exam_log` to `(midterm_score, midterm_rank)`, canonicalizes
/// pre-exam recovery on exam weeks, and drops post-exam-only fields on the
/// final exam week.
#[derive(Clone, Debug)]
pub(super) struct WeekKey {
    week: u32,
    seed: u64,
    base_sp_rate: u64,
    reward: Option<String>,
    final_exam_week: bool,
    rng: KeyRng,
    world_rng: KeyRng,
    proc_rng: KeyRng,
    decision_counter: u64,
    stats: [i32; 3],
    stamina: i32,
    max_stamina: i32,
    deck: Vec<String>,
    trained: BTreeMap<usize, (Vec<usize>, CardRule)>,
    custom_rules: BTreeMap<String, CardRule>,
    drinks: Vec<String>,
    held_items: Vec<String>,
    signature_item_upgraded: bool,
    triggers: ChallengeTriggers,
    support: Shared<SupportLoadout>,
    challenge: Arc<ChallengeLoadout>,
    textbook_lesson_effects: Arc<Vec<Effect>>,
    item_triggers: Vec<MapTrigger>,
    trig_counts: Vec<u32>,
    item_counts: Vec<u32>,
    midterm: Option<(i64, u8)>,
    projecting: bool,
    activity_validation: bool,
    exam_rollouts: Option<usize>,
    lesson_rollouts: Option<usize>,
    deals: usize,
    inner_policy: u8,
    use_battle_utility: bool,
    legacy_mechanics: bool,
    rank_by_evaluation: bool,
    // Non-final-exam-week continuation state:
    event_weeks: BTreeMap<u32, Vec<usize>>,
    p_points: i32,
    custom_picks: BTreeMap<String, Vec<usize>>,
    rests_used: u32,
    upgrade_count: i32,
    delete_count: i32,
    custom_count: usize,
    rerolls_left: u32,
    support_events: Vec<SupportEventFired>,
    activity_sp: Option<u64>,
    deck_sp: Option<u64>,
    reward_policy: RewardPolicy,
    lesson_pp_base: i32,
    lesson_stat: Option<usize>,
}

impl WeekKey {
    pub(super) fn from_state(s: &SimState<'_>, base_sp_rate: f64, reward: Option<&str>) -> Self {
        let week = s.week;
        let steps = s
            .env
            .master
            .week_schedule(week)
            .map(|sc| sc.steps.as_slice())
            .unwrap_or(&[]);
        let is_midterm = steps.iter().any(|st| st == "midterm_exam");
        let is_final = steps.iter().any(|st| st == "final_exam");
        let stamina = if is_midterm || is_final {
            pre_exam_stamina(s)
        } else {
            s.stamina
        };
        let midterm = s
            .exam_log
            .iter()
            .find(|e| e.kind == "midterm")
            .map(|e| (e.score, e.rank));
        let keep_reward = week <= s.env.master.midterm_week();
        let audition_cascades = s
            .support
            .triggers
            .iter()
            .chain(s.item_triggers.iter())
            .any(|t| {
                t.fires_on(&MapEvent::AuditionEnd, None) && (t.random_upgrade || t.drink_sr_plus)
            });
        let (trig_counts, item_counts) = if is_final && !audition_cascades {
            let tc = s
                .support
                .triggers
                .iter()
                .zip(&s.trig_counts)
                .map(|(t, &c)| {
                    if t.fires_on(&MapEvent::AuditionEnd, None) {
                        c
                    } else {
                        0
                    }
                })
                .collect();
            let ic = s
                .item_triggers
                .iter()
                .zip(&s.item_counts)
                .map(|(t, &c)| {
                    if t.fires_on(&MapEvent::AuditionEnd, None) {
                        c
                    } else {
                        0
                    }
                })
                .collect();
            (tc, ic)
        } else {
            (s.trig_counts.clone(), s.item_counts.clone())
        };
        let (
            event_weeks,
            p_points,
            custom_picks,
            rests_used,
            upgrade_count,
            delete_count,
            custom_count,
            rerolls_left,
            support_events,
            activity_sp,
            deck_sp,
            reward_policy,
            lesson_pp_base,
            lesson_stat,
        ) = if is_final {
            (
                BTreeMap::new(),
                0,
                BTreeMap::new(),
                0,
                0,
                0,
                0,
                0,
                Vec::new(),
                None,
                None,
                RewardPolicy::Observed,
                0,
                None,
            )
        } else {
            let future_events = s
                .event_weeks
                .range((week + 1)..)
                .map(|(&w, v)| (w, v.clone()))
                .collect();
            (
                future_events,
                s.p_points,
                s.custom_picks.clone(),
                s.rests_used,
                s.upgrade_count,
                s.delete_count,
                s.custom_count,
                s.rerolls_left,
                s.support_events.clone(),
                s.activity_sp.map(f64_bits),
                s.deck_sp.map(f64_bits),
                s.reward_policy,
                s.lesson_pp_base,
                s.lesson_stat,
            )
        };
        Self {
            week,
            seed: s.seed,
            base_sp_rate: f64_bits(base_sp_rate),
            reward: keep_reward.then(|| reward.map(str::to_owned)).flatten(),
            final_exam_week: is_final,
            rng: KeyRng(s.rng),
            world_rng: KeyRng(s.world_rng),
            proc_rng: KeyRng(s.proc_rng),
            decision_counter: s.decision_counter,
            stats: s.stats,
            stamina,
            max_stamina: s.max_stamina,
            deck: s.deck.clone(),
            trained: s.trained.clone(),
            custom_rules: s.custom_rules.clone(),
            drinks: s.drinks.clone(),
            held_items: s.held_items.clone(),
            signature_item_upgraded: s.signature_item_upgraded,
            triggers: s.triggers,
            support: s.support.clone(),
            challenge: Arc::clone(&s.challenge),
            textbook_lesson_effects: Arc::clone(&s.textbook_lesson_effects),
            item_triggers: s.item_triggers.clone(),
            trig_counts,
            item_counts,
            midterm,
            projecting: s.projecting,
            activity_validation: s.activity_validation,
            exam_rollouts: s.exam_rollouts,
            lesson_rollouts: s.lesson_rollouts,
            deals: s.deals,
            inner_policy: s.inner_policy.as_u8(),
            use_battle_utility: s.use_battle_utility,
            legacy_mechanics: s.legacy_mechanics,
            rank_by_evaluation: s.rank_by_evaluation,
            event_weeks,
            p_points,
            custom_picks,
            rests_used,
            upgrade_count,
            delete_count,
            custom_count,
            rerolls_left,
            support_events,
            activity_sp,
            deck_sp,
            reward_policy,
            lesson_pp_base,
            lesson_stat,
        }
    }
}

pub(super) fn pre_exam_stamina(s: &SimState<'_>) -> i32 {
    let pre_rec_permil = s
        .env
        .master
        .scenario
        .settings
        .before_audition_refresh_stamina_recovery_permil;
    let rec_ratio = if pre_rec_permil > 0 {
        pre_rec_permil as f64 / 1000.0
    } else {
        0.70
    };
    let amt = ((s.max_stamina as f64) * rec_ratio).floor() as i32;
    (s.stamina + amt).clamp(0, s.max_stamina)
}

impl PartialEq for WeekKey {
    fn eq(&self, other: &Self) -> bool {
        self.week == other.week
            && self.seed == other.seed
            && self.base_sp_rate == other.base_sp_rate
            && self.final_exam_week == other.final_exam_week
            && self.stats == other.stats
            && self.stamina == other.stamina
            && self.max_stamina == other.max_stamina
            && self.midterm == other.midterm
            && self.p_points == other.p_points
            && self.rests_used == other.rests_used
            && self.upgrade_count == other.upgrade_count
            && self.delete_count == other.delete_count
            && self.custom_count == other.custom_count
            && self.rerolls_left == other.rerolls_left
            && self.signature_item_upgraded == other.signature_item_upgraded
            && self.triggers == other.triggers
            && self.projecting == other.projecting
            && self.activity_validation == other.activity_validation
            && self.exam_rollouts == other.exam_rollouts
            && self.lesson_rollouts == other.lesson_rollouts
            && self.deals == other.deals
            && self.inner_policy == other.inner_policy
            && self.use_battle_utility == other.use_battle_utility
            && self.legacy_mechanics == other.legacy_mechanics
            && self.rank_by_evaluation == other.rank_by_evaluation
            && self.activity_sp == other.activity_sp
            && self.deck_sp == other.deck_sp
            && self.reward_policy == other.reward_policy
            && self.lesson_pp_base == other.lesson_pp_base
            && self.lesson_stat == other.lesson_stat
            && self.decision_counter == other.decision_counter
            && self.rng == other.rng
            && self.world_rng == other.world_rng
            && self.proc_rng == other.proc_rng
            && self.reward == other.reward
            && self.deck == other.deck
            && self.drinks == other.drinks
            && self.held_items == other.held_items
            && self.trig_counts == other.trig_counts
            && self.item_counts == other.item_counts
            && self.trained == other.trained
            && self.custom_rules == other.custom_rules
            && self.custom_picks == other.custom_picks
            && self.event_weeks == other.event_weeks
            && self.support_events == other.support_events
            && self.item_triggers == other.item_triggers
            && self.support == other.support
            && (Arc::ptr_eq(&self.challenge, &other.challenge) || self.challenge == other.challenge)
            && (Arc::ptr_eq(&self.textbook_lesson_effects, &other.textbook_lesson_effects)
                || self.textbook_lesson_effects == other.textbook_lesson_effects)
    }
}
impl Eq for WeekKey {}
impl Hash for WeekKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.week.hash(state);
        self.seed.hash(state);
        self.base_sp_rate.hash(state);
        self.reward.hash(state);
        self.final_exam_week.hash(state);
        self.rng.hash(state);
        self.world_rng.hash(state);
        self.proc_rng.hash(state);
        self.decision_counter.hash(state);
        self.stats.hash(state);
        self.stamina.hash(state);
        self.max_stamina.hash(state);
        self.deck.hash(state);
        hash_trained(&self.trained, state);
        hash_custom_rules(&self.custom_rules, state);
        self.drinks.hash(state);
        self.held_items.hash(state);
        self.signature_item_upgraded.hash(state);
        hash_challenge_triggers(self.triggers, state);
        hash_support_loadout(&self.support, state);
        hash_challenge_loadout(&self.challenge, state);
        hash_effects(&self.textbook_lesson_effects, state);
        self.item_triggers.len().hash(state);
        for t in &self.item_triggers {
            hash_map_trigger(t, state);
        }
        self.trig_counts.hash(state);
        self.item_counts.hash(state);
        self.midterm.hash(state);
        self.projecting.hash(state);
        self.activity_validation.hash(state);
        self.exam_rollouts.hash(state);
        self.lesson_rollouts.hash(state);
        self.deals.hash(state);
        self.inner_policy.hash(state);
        self.use_battle_utility.hash(state);
        self.legacy_mechanics.hash(state);
        self.rank_by_evaluation.hash(state);
        self.event_weeks.hash(state);
        self.p_points.hash(state);
        self.custom_picks.hash(state);
        self.rests_used.hash(state);
        self.upgrade_count.hash(state);
        self.delete_count.hash(state);
        self.custom_count.hash(state);
        self.rerolls_left.hash(state);
        self.support_events.len().hash(state);
        for e in &self.support_events {
            hash_support_event_fired(e, state);
        }
        self.activity_sp.hash(state);
        self.deck_sp.hash(state);
        hash_reward_policy(self.reward_policy, state);
        self.lesson_pp_base.hash(state);
        self.lesson_stat.hash(state);
    }
}

// ───────────────────────────── per-seed memo namespace ─────────────────────────────

/// Stage- and seed-independent caches (`prepared`, `pools`, `rows`, and their
/// canonical interning maps) that can be shared across Stage 1 → Stage 2 (and
/// across seeds) for the same immutable card library and optional policy model.
#[derive(Default)]
pub(crate) struct SharedCaches {
    prepared: Table<PreparedKey, Arc<battle_pool::Prepared>>,
    rows: Table<RowKey, DeckEvalRow>,
    pools: Table<PoolKey, Arc<Compiled>>,
    card_intern: Table<CardKey, u32>,
    next_card_id: AtomicU32,
    custom_intern: Table<CustomKey, u32>,
    next_custom_id: AtomicU32,
}

impl SharedCaches {
    fn intern_card(&self, card: &Card) -> u32 {
        *self
            .card_intern
            .slot(CardKey(card.clone()))
            .get_or_init(|| {
                let id = self.next_card_id.fetch_add(1, Ordering::Relaxed);
                EXC_CANON_BIT | id
            })
    }

    fn intern_custom(&self, custom: &BTreeMap<String, Card>) -> u32 {
        if custom.is_empty() {
            return 0;
        }
        *self
            .custom_intern
            .slot(CustomKey(custom.clone()))
            .get_or_init(|| self.next_custom_id.fetch_add(1, Ordering::Relaxed) + 1)
    }

    #[allow(dead_code)]
    pub(crate) fn pools_len(&self) -> usize {
        self.pools.len()
    }

    #[allow(dead_code)]
    pub(crate) fn rows_len(&self) -> usize {
        self.rows.len()
    }

    #[allow(dead_code)]
    pub(crate) fn prepared_len(&self) -> usize {
        self.prepared.len()
    }
}

#[derive(Default)]
pub(crate) struct Memo {
    pub(super) roots: Table<ContinuationKey, Result<(i32, bool), ProduceError>>,
    pub(super) weeks: Table<WeekKey, Result<(i32, bool), ProduceError>>,
    pub(super) battles: Table<BattleKey, ((i64, i32, i32), Vec<String>)>,
    shared: Arc<SharedCaches>,
}

thread_local! {
    static ACTIVE: std::cell::RefCell<Option<Arc<Memo>>> = const { std::cell::RefCell::new(None) };
}

struct ActiveGuard(Option<Arc<Memo>>);

impl Drop for ActiveGuard {
    fn drop(&mut self) {
        ACTIVE.set(self.0.take());
    }
}

pub(super) fn enter<T>(memo: Arc<Memo>, run: impl FnOnce() -> T) -> T {
    let _guard = ActiveGuard(ACTIVE.replace(Some(memo)));
    run()
}

pub(crate) fn active() -> Option<Arc<Memo>> {
    ACTIVE.with_borrow(Clone::clone)
}

pub(crate) struct Compiled {
    pub pool: Arc<CardPool>,
    pub map: Option<PoolVocabMap>,
    exceptions: Vec<CardId>,
    lib_len: usize,
    exc_canon: Vec<u32>,
    custom_id: u32,
    has_model: bool,
}

impl Compiled {
    #[inline]
    fn canonical_card_id(&self, id: CardId) -> u32 {
        let idx = id.0 as usize;
        if idx < self.lib_len {
            idx as u32
        } else {
            self.exc_canon[idx - self.lib_len]
        }
    }
}

pub(crate) fn prepare(
    memo: Option<&Memo>,
    decks: &[Vec<Card>],
    lib: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
    model: Option<&DistillModel>,
) -> (Arc<Compiled>, Vec<CardId>) {
    if let Some(memo) = memo {
        return memo.compile(decks, lib, custom, model);
    }
    let all: Vec<_> = decks.iter().flatten().cloned().collect();
    let (pool, ids) = CardPool::build(&all, lib);
    let lib_len = pool.len();
    let map = model.map(|m| m.map_pool(&pool));
    (
        Arc::new(Compiled {
            pool: Arc::new(pool),
            map,
            exceptions: Vec::new(),
            lib_len,
            exc_canon: Vec::new(),
            custom_id: 0,
            has_model: model.is_some(),
        }),
        ids,
    )
}

impl Memo {
    /// Construct a fresh per-stage `Memo` (empty `roots`/`weeks`/`battles`) backed by
    /// shared `pools`, `prepared`, and `rows` tables.
    #[allow(dead_code)]
    pub(crate) fn with_shared(shared: Arc<SharedCaches>) -> Self {
        Self {
            roots: Table::default(),
            weeks: Table::default(),
            battles: Table::default(),
            shared,
        }
    }

    /// Return the shareable `pools`/`prepared`/`rows` tables so a subsequent stage
    /// (e.g. Stage 2 after Stage 1) can reuse compiled pools and rollout rows.
    #[allow(dead_code)]
    pub(crate) fn shared(&self) -> Arc<SharedCaches> {
        Arc::clone(&self.shared)
    }

    /// Derive a fresh per-stage `Memo` (empty `roots`/`weeks`/`battles`) that shares
    /// this `Memo`'s `pools`, `prepared`, and `rows` tables.
    #[allow(dead_code)]
    pub(crate) fn fork_stage(&self) -> Self {
        Self::with_shared(self.shared())
    }

    pub(super) fn prepared_slot(&self, key: PreparedKey) -> Arc<OnceLock<Arc<battle_pool::Prepared>>> {
        self.shared.prepared.slot(key)
    }

    #[allow(dead_code)]
    pub(crate) fn pools_len(&self) -> usize {
        self.shared.pools_len()
    }

    #[allow(dead_code)]
    pub(crate) fn rows_len(&self) -> usize {
        self.shared.rows_len()
    }

    #[allow(dead_code)]
    pub(crate) fn prepared_len(&self) -> usize {
        self.shared.prepared_len()
    }

    // CardPool::build inserts library cards first. Deduplicate exceptional cards
    // across decks by `(Card, intra_deck_occ)` so every deck sees distinct IDs for
    // its own repeated copies while batches of different sizes share one `Compiled`.
    pub(crate) fn compile(
        &self,
        decks: &[Vec<Card>],
        lib: &BTreeMap<String, Card>,
        custom: &BTreeMap<String, Card>,
        model: Option<&DistillModel>,
    ) -> (Arc<Compiled>, Vec<CardId>) {
        let exceptional = |c: &Card| c.name == "眠気" || lib.get(&c.name) != Some(c);
        let mut exceptions: Vec<Card> = Vec::new();
        let mut exc_slots: Vec<usize> = Vec::new();
        let mut exc_index: HashMap<(CardKeyRef<'_>, usize), usize> = HashMap::new();
        let mut deck_occ: HashMap<CardKeyRef<'_>, usize> = HashMap::new();

        for deck in decks {
            if !deck_occ.is_empty() {
                deck_occ.clear();
            }
            for c in deck {
                if exceptional(c) {
                    let cref = CardKeyRef(c);
                    let occ = {
                        let entry = deck_occ.entry(cref).or_insert(0);
                        let cur = *entry;
                        *entry += 1;
                        cur
                    };
                    let slot_idx = *exc_index.entry((cref, occ)).or_insert_with(|| {
                        let idx = exceptions.len();
                        exceptions.push(c.clone());
                        idx
                    });
                    exc_slots.push(slot_idx);
                }
            }
        }

        let custom_id = self.shared.intern_custom(custom);
        let has_model = model.is_some();
        let key = PoolKey {
            has_model,
            custom_id,
            exceptions: exceptions.clone(),
        };
        let slot = self.shared.pools.slot(key);
        let compiled = slot
            .get_or_init(|| {
                let (pool, exception_ids) = if custom.is_empty() {
                    if exceptions.is_empty() {
                        let base_slot = self.shared.prepared.slot(PreparedKey(Vec::new()));
                        let prepared = base_slot
                            .get_or_init(|| {
                                Arc::new(battle_pool::Prepared::new(
                                    Vec::new(),
                                    Vec::new(),
                                    Arc::new(CardPool::from_lib(lib)),
                                ))
                            })
                            .clone();
                        (prepared.pool(), Vec::new())
                    } else {
                        let pslot = self
                            .shared
                            .prepared
                            .slot(PreparedKey(exceptions.clone()));
                        let prepared = pslot
                            .get_or_init(|| {
                                let base_slot = self.shared.prepared.slot(PreparedKey(Vec::new()));
                                let base = base_slot
                                    .get_or_init(|| {
                                        Arc::new(battle_pool::Prepared::new(
                                            Vec::new(),
                                            Vec::new(),
                                            Arc::new(CardPool::from_lib(lib)),
                                        ))
                                    })
                                    .clone();
                                let (pool, exception_ids) =
                                    base.pool().extend_from_base_with_ids(&exceptions);
                                Arc::new(battle_pool::Prepared::new(
                                    exceptions.clone(),
                                    exception_ids,
                                    Arc::new(pool),
                                ))
                            })
                            .clone();
                        (prepared.pool(), prepared.exception_ids().to_vec())
                    }
                } else {
                    let (pool, exception_ids) = CardPool::build(&exceptions, lib);
                    (Arc::new(pool), exception_ids)
                };
                let has_sleepy_trouble = lib
                    .get("眠気")
                    .is_some_and(|c| c.card_type == CardType::Trouble);
                let lib_len = 1 + lib.len() - usize::from(has_sleepy_trouble);
                let exc_canon = (lib_len..pool.len())
                    .map(|idx| self.shared.intern_card(pool.get(CardId(idx as u16))))
                    .collect();
                let map = model.map(|m| m.map_pool(&pool));
                Arc::new(Compiled {
                    pool,
                    map,
                    exceptions: exception_ids,
                    lib_len,
                    exc_canon,
                    custom_id,
                    has_model,
                })
            })
            .clone();

        let total_cards: usize = decks.iter().map(Vec::len).sum();
        let mut ids = Vec::with_capacity(total_cards);
        let mut exc_iter = exc_slots.into_iter();
        for c in decks.iter().flatten() {
            if exceptional(c) {
                let slot_idx = exc_iter.next().unwrap();
                ids.push(compiled.exceptions[slot_idx]);
            } else {
                ids.push(compiled.pool.id_by_name(&c.name).unwrap());
            }
        }
        (compiled, ids)
    }

    pub(crate) fn row(
        &self,
        compiled: &Compiled,
        ids: &[CardId],
        stage: &StageSetup,
        drinks: &[Option<Arc<Drink>>],
        lesson: (bool, Option<i64>, Option<i64>),
        seed: u64,
        deals: usize,
        run: impl FnOnce() -> DeckEvalRow,
    ) -> DeckEvalRow {
        let canon_ids: Vec<u32> = ids
            .iter()
            .map(|&id| compiled.canonical_card_id(id))
            .collect();
        let key = RowKey {
            has_model: compiled.has_model,
            custom_id: compiled.custom_id,
            canon_ids,
            stage: stage.clone(),
            drinks: drinks.to_vec(),
            lesson,
            seed,
            deals,
        };
        self.shared.rows.slot(key).get_or_init(run).clone()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    #[test]
    fn compiled_batch_dedups_exceptions_across_decks_and_preserves_intra_deck_copies() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let memo = Memo::default();
        let card = env.cards["視線の基本"].clone();
        let mut edited = card.clone();
        edited.cost += 1;
        let sleepy = env.cards["眠気"].clone();
        let decks = vec![
            vec![card.clone(), edited.clone()],
            vec![sleepy.clone(), edited.clone()],
        ];
        let (first, ids) = memo.compile(&decks, &env.cards, &BTreeMap::new(), None);
        // Every mapped CardId points to the exact card definition.
        for (expected, &id) in decks.iter().flatten().zip(&ids) {
            assert_eq!(first.pool.get(id), expected);
        }
        // `(edited, 0)` is deduplicated across decks 0 and 1.
        assert_eq!(ids[1], ids[3]);

        // Adding another library card does not change exceptions -> reuses exact Compiled Arc.
        let mut other = decks.clone();
        other[0].push(card.clone());
        let (second, _) = memo.compile(&other, &env.cards, &BTreeMap::new(), None);
        assert!(Arc::ptr_eq(&first, &second));

        // A single-deck batch with `[card, edited]` and a 4-deck batch all containing
        // `(edited, 0)` once share the exact same Compiled Arc!
        let one_deck = vec![vec![card.clone(), edited.clone()]];
        let four_decks = vec![
            vec![card.clone(), edited.clone()],
            vec![card.clone(), edited.clone(), card.clone()],
            vec![edited.clone()],
            vec![card.clone(), edited.clone()],
        ];
        let (c1, _) = memo.compile(&one_deck, &env.cards, &BTreeMap::new(), None);
        let (c4, _) = memo.compile(&four_decks, &env.cards, &BTreeMap::new(), None);
        assert!(Arc::ptr_eq(&c1, &c4));

        // Intra-deck duplicates `[edited, edited]` receive distinct `(edited, 0)` and `(edited, 1)` IDs.
        let dup_deck = vec![vec![edited.clone(), edited.clone()]];
        let (c_dup, dup_ids) = memo.compile(&dup_deck, &env.cards, &BTreeMap::new(), None);
        assert_eq!(dup_ids.len(), 2);
        assert_ne!(dup_ids[0], dup_ids[1]);
        assert_eq!(c_dup.pool.get(dup_ids[0]), &edited);
        assert_eq!(c_dup.pool.get(dup_ids[1]), &edited);

        // Mutating an exception produces a distinct Compiled Arc.
        other[0][1].cost += 1;
        let (third, _) = memo.compile(&other, &env.cards, &BTreeMap::new(), None);
        assert!(!Arc::ptr_eq(&first, &third));
    }

    #[test]
    fn canonical_row_key_hits_across_different_compiled_batches_and_forked_stages() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let memo_s1 = Memo::default();
        let base_card = env.cards["視線の基本"].clone();
        let mut trained = base_card.clone();
        trained.cost += 1;
        let mut custom_variant = base_card.clone();
        custom_variant.cost += 2;

        // Batch A (like price_drinks): 1 deck with trained card.
        let batch_a = vec![vec![base_card.clone(), trained.clone()]];
        let (comp_a, ids_a) = memo_s1.compile(&batch_a, &env.cards, &BTreeMap::new(), None);

        // Batch B (like rank_customs): base deck + variant deck -> DIFFERENT Compiled pool!
        let batch_b = vec![
            vec![base_card.clone(), custom_variant.clone()],
            vec![base_card.clone(), trained.clone()],
        ];
        let (comp_b, ids_b) = memo_s1.compile(&batch_b, &env.cards, &BTreeMap::new(), None);
        assert!(!Arc::ptr_eq(&comp_a, &comp_b));
        // Notice trained has a different raw CardId in comp_a vs comp_b!
        assert_ne!(ids_a[1], ids_b[3]);

        let stage = StageSetup {
            mults: vec![1.0],
            turn_types: vec![TurnType::Vo],
            stamina: 30,
            max_stamina: Some(30),
            extra_draw: 0,
            events: BTreeMap::new(),
            items: Vec::new(),
            type_counts: None,
            mult_by_type: [1.0, 1.0, 1.0],
        };
        let calls = AtomicUsize::new(0);
        let make_row = || {
            let n = calls.fetch_add(1, Ordering::Relaxed) + 1;
            DeckEvalRow {
                mean: n as f64,
                p10: n as f64,
                p50: n as f64,
                p90: n as f64,
                sd: 0.0,
                scores: vec![n as f64],
            }
        };

        let row_a = memo_s1.row(&comp_a, &ids_a, &stage, &[], (false, None, None), 7, 4, make_row);
        let row_b = memo_s1.row(
            &comp_b,
            &ids_b[2..4],
            &stage,
            &[],
            (false, None, None),
            7,
            4,
            make_row,
        );
        assert_eq!(row_a.scores, row_b.scores);
        assert_eq!(calls.load(Ordering::Relaxed), 1, "cross-batch RowKey must hit");

        // Stage 2 forked from Stage 1 reuses pools, prepared, and rows while resetting roots/weeks.
        let memo_s2 = memo_s1.fork_stage();
        let (comp_s2, ids_s2) = memo_s2.compile(&batch_a, &env.cards, &BTreeMap::new(), None);
        assert!(Arc::ptr_eq(&comp_a, &comp_s2));
        let row_s2 = memo_s2.row(&comp_s2, &ids_s2, &stage, &[], (false, None, None), 7, 4, make_row);
        assert_eq!(row_a.scores, row_s2.scores);
        assert_eq!(calls.load(Ordering::Relaxed), 1, "fork_stage must share rows");
    }

    #[test]
    fn sharded_table_concurrent_hits_and_many_keys() {
        let table: Table<usize, usize> = Table::default();
        let total_inits = AtomicUsize::new(0);
        let n_keys = 512usize;
        std::thread::scope(|scope| {
            let table_ref = &table;
            let inits_ref = &total_inits;
            for t in 0..12 {
                scope.spawn(move || {
                    for round in 0..4 {
                        for i in 0..n_keys {
                            let k = (i + t * 17 + round * 31) % n_keys;
                            let slot = table_ref.slot(k);
                            let v = *slot.get_or_init(|| {
                                inits_ref.fetch_add(1, Ordering::Relaxed);
                                k * 3 + 1
                            });
                            assert_eq!(v, k * 3 + 1);
                        }
                    }
                });
            }
        });
        assert_eq!(table.len(), n_keys);
        assert_eq!(total_inits.into_inner(), n_keys);
    }

    #[test]
    fn concurrent_hits_compute_once() {
        let table: Table<String, usize> = Table::default();
        let count = AtomicUsize::new(0);
        std::thread::scope(|scope| {
            for _ in 0..12 {
                scope.spawn(|| {
                    let slot = table.slot("same".into());
                    assert_eq!(
                        *slot.get_or_init(|| count.fetch_add(1, Ordering::Relaxed)),
                        0
                    );
                });
            }
        });
        assert_eq!(count.into_inner(), 1);
    }

    #[test]
    fn enter_restores_previous_memo_even_on_panic() {
        assert!(active().is_none());
        let outer = Arc::new(Memo::default());
        let inner = Arc::new(Memo::default());
        enter(outer.clone(), || {
            assert!(Arc::ptr_eq(&active().unwrap(), &outer));
            let res = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                enter(inner.clone(), || {
                    assert!(Arc::ptr_eq(&active().unwrap(), &inner));
                    panic!("simulated failure");
                });
            }));
            assert!(res.is_err());
            assert!(Arc::ptr_eq(&active().unwrap(), &outer));
        });
        assert!(active().is_none());
    }

    #[test]
    fn week_key_canonicalizes_pre_exam_stamina_and_final_week_noise() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut a = initial_state(&env, &ProduceSimConfig::default(), None, 77).unwrap();
        a.begin_week(env.master.final_week());
        a.stamina = 17;
        a.max_stamina = 36;
        a.p_points = 550;
        a.rests_used = 1;
        a.min_hp_reached = 5;

        let mut b = a.clone();
        b.stamina = 36;
        b.p_points = 0;
        b.rests_used = 2;
        b.min_hp_reached = 36;
        assert_eq!(
            WeekKey::from_state(&a, DEFAULT_BASE_SP_RATE, None),
            WeekKey::from_state(&b, DEFAULT_BASE_SP_RATE, None)
        );

        // If pre-exam recovery does not saturate both to the same HP, keys must differ.
        b.stamina = 1;
        assert_ne!(
            WeekKey::from_state(&a, DEFAULT_BASE_SP_RATE, None),
            WeekKey::from_state(&b, DEFAULT_BASE_SP_RATE, None)
        );
    }

    #[test]
    fn inner_policy_isolates_week_continuation_and_battle_keys() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut full = initial_state(&env, &ProduceSimConfig::default(), None, 91).unwrap();
        full.begin_week(8);
        let mut screen = full.clone();
        screen.inner_policy = InnerPolicy::Screen;
        let mut fast = full.clone();
        fast.inner_policy = InnerPolicy::FastInner;

        assert_ne!(
            WeekKey::from_state(&full, DEFAULT_BASE_SP_RATE, None),
            WeekKey::from_state(&screen, DEFAULT_BASE_SP_RATE, None)
        );
        assert_ne!(
            WeekKey::from_state(&full, DEFAULT_BASE_SP_RATE, None),
            WeekKey::from_state(&fast, DEFAULT_BASE_SP_RATE, None)
        );
        assert_ne!(
            WeekKey::from_state(&screen, DEFAULT_BASE_SP_RATE, None),
            WeekKey::from_state(&fast, DEFAULT_BASE_SP_RATE, None)
        );

        assert_ne!(
            ContinuationKey::from_state(&full),
            ContinuationKey::from_state(&screen)
        );
        assert_ne!(
            ContinuationKey::from_state(&full),
            ContinuationKey::from_state(&fast)
        );
        assert_ne!(
            ContinuationKey::from_state(&screen),
            ContinuationKey::from_state(&fast)
        );

        let setup = Arc::new(StageSetup {
            mults: vec![1.0; 6],
            turn_types: vec![],
            stamina: 25,
            max_stamina: Some(36),
            extra_draw: 0,
            events: BTreeMap::new(),
            items: Vec::new(),
            type_counts: None,
            mult_by_type: [1.0, 1.0, 1.0],
        });
        let mk_battle = |policy: InnerPolicy| BattleKey {
            deck: full.deck.clone(),
            trained: BTreeMap::new(),
            custom_rules: BTreeMap::new(),
            drinks: Vec::new(),
            setup: Arc::clone(&setup),
            battle_seed: 1234,
            ups: Vec::new(),
            clear_score: None,
            perfect_score: None,
            utility: None,
            projecting: false,
            activity_validation: false,
            exam_rollouts: Some(16),
            lesson_rollouts: Some(8),
            deals: 4,
            has_model: false,
            inner_policy: policy.as_u8(),
        };
        assert_ne!(mk_battle(InnerPolicy::Full), mk_battle(InnerPolicy::Screen));
        assert_ne!(mk_battle(InnerPolicy::Full), mk_battle(InnerPolicy::FastInner));
        assert_ne!(mk_battle(InnerPolicy::Screen), mk_battle(InnerPolicy::FastInner));
    }
}
