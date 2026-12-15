use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, OnceLock};

use gk_rules::{Card, CardType, Effect, Resource, ValueSource};

static NEXT_POOL_ID: AtomicU64 = AtomicU64::new(1);

/// Precomputed per-card summary used by the search heuristic (`search::value_timed`).
#[derive(Debug, Clone, Copy, Default)]
pub struct CardEvalInfo {
    pub once: bool,
    pub is_trouble: bool,
    pub genki_pct: f64,
    pub mot_pct: f64,
    pub imp_pct: f64,
}

fn compute_eval_info(card: &Card) -> CardEvalInfo {
    let mut info = CardEvalInfo {
        once: card.once,
        is_trouble: card.card_type == CardType::Trouble,
        genki_pct: 0.0,
        mot_pct: 0.0,
        imp_pct: 0.0,
    };
    fn walk(effs: &[Effect], info: &mut CardEvalInfo) {
        for e in effs {
            match e {
                Effect::ScorePct { res, pct, .. } => match res {
                    ValueSource::Genki => info.genki_pct += pct / 100.0,
                    ValueSource::Motivation => info.mot_pct += pct / 100.0,
                    ValueSource::Impression => info.imp_pct += pct / 100.0,
                    _ => {}
                },
                Effect::If { then, .. } => walk(then, info),
                _ => {}
            }
        }
    }
    walk(&card.effects, &mut info);
    info
}

/// Compact index into a `CardPool`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct CardId(pub u16);

/// Build the `眠気` trouble card matching `sim.SLEEPY`.
pub fn sleepy_card() -> Card {
    Card {
        name: "眠気".to_string(),
        plan: String::new(),
        card_type: CardType::Trouble,
        rarity: String::new(),
        upgraded: false,
        cost: 0,
        direct: false,
        res_costs: Vec::new(),
        conds: Vec::new(),
        effects: Vec::new(),
        once: true,
        unique: false,
        start_in_hand: false,
        lines: Vec::new(),
        unknown: Vec::new(),
        tags: BTreeSet::new(),
    }
}

#[inline]
fn first_genki_index(card: &Card) -> Option<usize> {
    card.effects
        .iter()
        .position(|e| matches!(e, Effect::Gain { res: Resource::Genki, .. }))
}

fn resolve_upgrade(card: &Card, lookup: impl Fn(&str) -> Option<CardId>) -> Option<CardId> {
    if card.upgraded {
        return None;
    }
    let direct = format!("{}+", card.name);
    if let Some(u) = lookup(&direct) {
        return Some(u);
    }
    let alt = format!("{}+", replace_katakana_kanji_one(&card.name));
    lookup(&alt)
}

#[derive(Debug)]
struct BasePool {
    cards: Vec<Card>,
    first_genki_idx: Vec<Option<usize>>,
    eval_info: Vec<CardEvalInfo>,
    by_name: HashMap<String, CardId>,
    upgrade_of: Vec<Option<CardId>>,
    sleepy_id: CardId,
    free_upgraded: Vec<CardId>,
    all_upgraded: Vec<CardId>,
    basic_cards: Vec<CardId>,
}

/// Shared, immutable catalogue of card definitions referenced by `State`.
/// Cloning `State` only clones `Arc<CardPool>` (O(1)), and [`CardPool::extend_from_base`]
/// shares the underlying `Arc<BasePool>` so extending a 1,045-card library with a handful
/// of customized cards avoids cloning or rehashing the base catalogue.
#[derive(Debug)]
pub struct CardPool {
    base: Arc<BasePool>,
    pool_id: u64,
    extra_cards: Vec<Card>,
    extra_first_genki_idx: Vec<Option<usize>>,
    extra_eval_info: Vec<CardEvalInfo>,
    extra_upgrade_of: Vec<Option<CardId>>,
    base_upgrade_overrides: HashMap<CardId, CardId>,
    extra_by_name: HashMap<String, CardId>,
    flat_cards: OnceLock<Vec<Card>>,
}

impl Clone for CardPool {
    fn clone(&self) -> Self {
        Self {
            base: Arc::clone(&self.base),
            pool_id: self.pool_id,
            extra_cards: self.extra_cards.clone(),
            extra_first_genki_idx: self.extra_first_genki_idx.clone(),
            extra_eval_info: self.extra_eval_info.clone(),
            extra_upgrade_of: self.extra_upgrade_of.clone(),
            base_upgrade_overrides: self.base_upgrade_overrides.clone(),
            extra_by_name: self.extra_by_name.clone(),
            flat_cards: OnceLock::new(),
        }
    }
}

impl CardPool {
    /// Build a pool from an explicit library (`name -> Card`) and deck cards.
    /// Any deck card not present in `lib` (or customized with different effects) gets its own `CardId`.
    pub fn build(deck: &[Card], lib: &BTreeMap<String, Card>) -> (Self, Vec<CardId>) {
        let mut cards = Vec::with_capacity(lib.len() + deck.len() + 1);
        let mut by_name = HashMap::with_capacity(lib.len() + deck.len() + 1);

        // Slot 0 is always SLEEPY
        let sleepy_id = CardId(0);
        cards.push(sleepy_card());
        by_name.insert("眠気".to_string(), sleepy_id);

        for (name, card) in lib {
            if name == "眠気" && card.card_type == CardType::Trouble {
                continue;
            }
            let id = CardId(cards.len() as u16);
            cards.push(card.clone());
            by_name.insert(name.clone(), id);
        }

        let mut deck_ids = Vec::with_capacity(deck.len());
        for c in deck {
            if let Some(&existing) = by_name.get(&c.name) {
                if &cards[existing.0 as usize] == c {
                    deck_ids.push(existing);
                    continue;
                }
            }
            let id = CardId(cards.len() as u16);
            cards.push(c.clone());
            by_name.entry(c.name.clone()).or_insert(id);
            deck_ids.push(id);
        }

        let first_genki_idx: Vec<Option<usize>> = cards.iter().map(first_genki_index).collect();
        let eval_info: Vec<CardEvalInfo> = cards.iter().map(compute_eval_info).collect();

        // Precompute upgrade targets (including the katakana 一 -> ー fallback from sim.py:391)
        let upgrade_of: Vec<Option<CardId>> = cards
            .iter()
            .map(|c| resolve_upgrade(c, |name| by_name.get(name).copied()))
            .collect();

        // Free-plan upgraded non-trouble cards from lib (for gen_upgraded_to_hand),
        // all upgraded non-trouble cards (for play_gen_upgraded),
        // and non-upgraded basic cards whose name contains 「基本」 (for pad_deck_basic).
        let mut free_upgraded = Vec::new();
        let mut all_upgraded = Vec::new();
        let mut basic_cards = Vec::new();
        for (name, c) in lib {
            if c.card_type == CardType::Trouble {
                continue;
            }
            if let Some(&id) = by_name.get(name) {
                if c.upgraded {
                    all_upgraded.push(id);
                    if c.plan.is_empty() || c.plan == "フリー" {
                        free_upgraded.push(id);
                    }
                } else if c.name.contains("基本") {
                    basic_cards.push(id);
                }
            }
        }

        let pool = Self {
            base: Arc::new(BasePool {
                cards,
                first_genki_idx,
                eval_info,
                by_name,
                upgrade_of,
                sleepy_id,
                free_upgraded,
                all_upgraded,
                basic_cards,
            }),
            pool_id: NEXT_POOL_ID.fetch_add(1, Ordering::Relaxed),
            extra_cards: Vec::new(),
            extra_first_genki_idx: Vec::new(),
            extra_eval_info: Vec::new(),
            extra_upgrade_of: Vec::new(),
            base_upgrade_overrides: HashMap::new(),
            extra_by_name: HashMap::new(),
            flat_cards: OnceLock::new(),
        };
        (pool, deck_ids)
    }

    /// Build a pool containing only the library cards (plus `眠気`).
    pub fn from_lib(lib: &BTreeMap<String, Card>) -> Self {
        Self::build(&[], lib).0
    }

    /// Incrementally extend `self` with `extra_cards`, sharing the underlying base catalogue
    /// without cloning or rehashing base cards.
    ///
    /// Produces bit-exact `CardId`s, card entries, name lookups, and `upgrade_of` links
    /// compared to `CardPool::build(extra_cards, lib)` when `self` was built via `from_lib(lib)`.
    pub fn extend_from_base_with_ids(&self, extra_cards: &[Card]) -> (Self, Vec<CardId>) {
        let mut out = self.clone();
        let mut ids = Vec::with_capacity(extra_cards.len());
        if extra_cards.is_empty() {
            return (out, ids);
        }

        let base_len = out.base.cards.len();
        let newly_added_start = out.len();
        let mut any_new_plus_name = false;

        for c in extra_cards {
            if let Some(existing) = out.id_by_name(&c.name) {
                if out.get(existing) == c {
                    ids.push(existing);
                    continue;
                }
            }
            let id = CardId(out.len() as u16);
            let first_genki = first_genki_index(c);
            let info = compute_eval_info(c);
            if out.id_by_name(&c.name).is_none() {
                if c.name.ends_with('+') {
                    any_new_plus_name = true;
                }
                out.extra_by_name.insert(c.name.clone(), id);
            }
            out.extra_cards.push(c.clone());
            out.extra_first_genki_idx.push(first_genki);
            out.extra_eval_info.push(info);
            out.extra_upgrade_of.push(None);
            ids.push(id);
        }

        let total_len = out.len();
        for idx in newly_added_start..total_len {
            let upg = resolve_upgrade(out.get(CardId(idx as u16)), |name| out.id_by_name(name));
            out.extra_upgrade_of[idx - base_len] = upg;
        }

        let mut override_changed = false;
        if any_new_plus_name {
            for idx in 0..newly_added_start {
                let cid = CardId(idx as u16);
                let cur_upg = out.upgrade_of(cid);
                if let Some(upg) = resolve_upgrade(out.get(cid), |name| out.id_by_name(name)) {
                    if Some(upg) != cur_upg {
                        if idx < base_len {
                            out.base_upgrade_overrides.insert(cid, upg);
                        } else {
                            out.extra_upgrade_of[idx - base_len] = Some(upg);
                        }
                        override_changed = true;
                    }
                }
            }
        }
        if total_len > newly_added_start || override_changed {
            out.pool_id = NEXT_POOL_ID.fetch_add(1, Ordering::Relaxed);
        }

        (out, ids)
    }

    /// Incrementally extend `self` with `extra_cards`, sharing the underlying base catalogue
    /// without cloning or rehashing base cards.
    pub fn extend_from_base(&self, extra_cards: &[Card]) -> Self {
        self.extend_from_base_with_ids(extra_cards).0
    }

    /// Add (or reuse an exact match for) a card definition in this pool, returning its `CardId`.
    pub fn add_card(&mut self, card: Card) -> CardId {
        if card.name == "眠気" && card.card_type == CardType::Trouble && card.effects.is_empty() {
            return self.base.sleepy_id;
        }
        if let Some(existing) = self.id_by_name(&card.name) {
            if self.get(existing) == &card {
                return existing;
            }
        }
        let id = CardId(self.len() as u16);
        let first_genki = first_genki_index(&card);
        let info = compute_eval_info(&card);
        let upg = resolve_upgrade(&card, |name| self.id_by_name(name));
        if self.id_by_name(&card.name).is_none() {
            self.extra_by_name.insert(card.name.clone(), id);
        }
        self.extra_cards.push(card);
        self.extra_first_genki_idx.push(first_genki);
        self.extra_eval_info.push(info);
        self.extra_upgrade_of.push(upg);
        self.pool_id = NEXT_POOL_ID.fetch_add(1, Ordering::Relaxed);
        self.flat_cards = OnceLock::new();
        id
    }

    #[inline]
    pub fn pool_id(&self) -> u64 {
        self.pool_id
    }

    #[inline]
    pub fn get(&self, id: CardId) -> &Card {
        let idx = id.0 as usize;
        let base_len = self.base.cards.len();
        if idx < base_len {
            &self.base.cards[idx]
        } else {
            &self.extra_cards[idx - base_len]
        }
    }

    #[inline]
    pub fn first_genki_idx(&self, id: CardId) -> Option<usize> {
        let idx = id.0 as usize;
        let base_len = self.base.first_genki_idx.len();
        if idx < base_len {
            self.base.first_genki_idx[idx]
        } else {
            self.extra_first_genki_idx[idx - base_len]
        }
    }

    #[inline]
    pub fn eval_info(&self, id: CardId) -> CardEvalInfo {
        let idx = id.0 as usize;
        let base_len = self.base.eval_info.len();
        if idx < base_len {
            self.base.eval_info[idx]
        } else {
            self.extra_eval_info[idx - base_len]
        }
    }

    #[inline]
    pub fn upgrade_of(&self, id: CardId) -> Option<CardId> {
        let idx = id.0 as usize;
        let base_len = self.base.upgrade_of.len();
        if idx < base_len {
            if !self.base_upgrade_overrides.is_empty() {
                if let Some(&upg) = self.base_upgrade_overrides.get(&id) {
                    return Some(upg);
                }
            }
            self.base.upgrade_of[idx]
        } else {
            self.extra_upgrade_of[idx - base_len]
        }
    }

    #[inline]
    pub fn sleepy_id(&self) -> CardId {
        self.base.sleepy_id
    }

    #[inline]
    pub fn free_upgraded(&self) -> &[CardId] {
        &self.base.free_upgraded
    }

    #[inline]
    pub fn all_upgraded(&self) -> &[CardId] {
        &self.base.all_upgraded
    }

    #[inline]
    pub fn basic_cards(&self) -> &[CardId] {
        &self.base.basic_cards
    }

    #[inline]
    pub fn id_by_name(&self, name: &str) -> Option<CardId> {
        if let Some(&id) = self.base.by_name.get(name) {
            return Some(id);
        }
        if self.extra_by_name.is_empty() {
            return None;
        }
        self.extra_by_name.get(name).copied()
    }

    #[inline]
    pub fn base_len(&self) -> usize {
        self.base.cards.len()
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.base.cards.len() + self.extra_cards.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Iterate over all cards in `CardId` order (`0..self.len()`) without materializing
    /// a contiguous slice when `extend_from_base` added extra cards.
    #[inline]
    pub fn iter_cards(&self) -> impl Iterator<Item = &Card> + '_ {
        self.base.cards.iter().chain(self.extra_cards.iter())
    }

    #[inline]
    pub fn cards(&self) -> &[Card] {
        if self.extra_cards.is_empty() {
            &self.base.cards
        } else {
            self.flat_cards.get_or_init(|| {
                let mut v = Vec::with_capacity(self.len());
                v.extend_from_slice(&self.base.cards);
                v.extend_from_slice(&self.extra_cards);
                v
            })
        }
    }
}

/// Replaces kanji `一` immediately preceded by a katakana character `[ァ-ヶ]` with `ー`,
/// matching `re.sub(r"(?<=[ァ-ヶ])一", "ー", name)` in `sim.py`.
fn replace_katakana_kanji_one(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    let mut prev_katakana = false;
    for ch in name.chars() {
        if ch == '一' && prev_katakana {
            out.push('ー');
            prev_katakana = false;
        } else {
            out.push(ch);
            prev_katakana = ('\u{30A1}'..='\u{30F6}').contains(&ch);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn make_card(name: &str, upgraded: bool, cost: i32, effects: Vec<Effect>) -> Card {
        Card {
            name: name.to_string(),
            plan: "フリー".to_string(),
            card_type: CardType::Active,
            rarity: "R".to_string(),
            upgraded,
            cost,
            direct: false,
            res_costs: Vec::new(),
            conds: Vec::new(),
            effects,
            once: false,
            unique: false,
            start_in_hand: false,
            lines: Vec::new(),
            unknown: Vec::new(),
            tags: BTreeSet::new(),
        }
    }

    fn assert_pools_bit_exact(expected: &CardPool, actual: &CardPool, names: &[&str]) {
        assert_eq!(expected.len(), actual.len());
        assert_eq!(expected.sleepy_id(), actual.sleepy_id());
        assert_eq!(expected.free_upgraded(), actual.free_upgraded());
        assert_eq!(expected.all_upgraded(), actual.all_upgraded());
        assert_eq!(expected.basic_cards(), actual.basic_cards());
        assert_eq!(expected.cards(), actual.cards());
        let iter_cards: Vec<&Card> = actual.iter_cards().collect();
        assert_eq!(iter_cards.len(), expected.len());
        for idx in 0..expected.len() {
            let cid = CardId(idx as u16);
            assert_eq!(expected.get(cid), actual.get(cid), "card mismatch at {idx}");
            assert_eq!(iter_cards[idx], expected.get(cid), "iter_cards mismatch at {idx}");
            assert_eq!(
                expected.first_genki_idx(cid),
                actual.first_genki_idx(cid),
                "first_genki_idx mismatch at {idx}"
            );
            let ei_e = expected.eval_info(cid);
            let ei_a = actual.eval_info(cid);
            assert_eq!(ei_e.once, ei_a.once);
            assert_eq!(ei_e.is_trouble, ei_a.is_trouble);
            assert_eq!(ei_e.genki_pct.to_bits(), ei_a.genki_pct.to_bits());
            assert_eq!(ei_e.mot_pct.to_bits(), ei_a.mot_pct.to_bits());
            assert_eq!(ei_e.imp_pct.to_bits(), ei_a.imp_pct.to_bits());
            assert_eq!(
                expected.upgrade_of(cid),
                actual.upgrade_of(cid),
                "upgrade_of mismatch at {idx} ({})",
                expected.get(cid).name
            );
        }
        for name in names {
            assert_eq!(
                expected.id_by_name(name),
                actual.id_by_name(name),
                "id_by_name mismatch for {name}"
            );
        }
    }

    #[test]
    fn extend_from_base_matches_full_build_with_overrides_duplicates_and_upgrades() {
        let mut lib = BTreeMap::new();
        let genki_eff = Effect::Gain {
            res: Resource::Genki,
            amount: 5.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        };
        let score_pct_eff = Effect::ScorePct {
            res: ValueSource::Genki,
            pct: 120.0,
            per: String::new(),
        };
        let base_a = make_card("アピールの基本", false, 2, vec![genki_eff.clone()]);
        let base_a_plus = make_card("アピールの基本+", true, 1, vec![genki_eff.clone()]);
        let base_no_upg = make_card("孤立カード", false, 3, vec![score_pct_eff.clone()]);
        let base_kata = make_card("スト一リ", false, 2, vec![]);
        lib.insert(base_a.name.clone(), base_a.clone());
        lib.insert(base_a_plus.name.clone(), base_a_plus.clone());
        lib.insert(base_no_upg.name.clone(), base_no_upg.clone());
        lib.insert(base_kata.name.clone(), base_kata.clone());

        let base_pool = CardPool::from_lib(&lib);

        // Customized overrides (including duplicate override of same lib card),
        // non-canonical sleepy, brand-new pair in reverse order, retroactive base upgrade,
        // and katakana 一 -> ー retroactive upgrade.
        let mut custom_a = base_a.clone();
        custom_a.cost = 0;
        let mut custom_sleepy = sleepy_card();
        custom_sleepy.rarity = "T".to_string();
        let new_card = make_card("新規カード", false, 1, vec![score_pct_eff]);
        let new_card_plus = make_card("新規カード+", true, 0, vec![genki_eff]);
        let retro_plus = make_card("孤立カード+", true, 2, vec![]);
        let retro_kata_plus = make_card("ストーリ+", true, 1, vec![]);

        let extra = vec![
            base_a.clone(),
            custom_a.clone(),
            custom_a.clone(),
            sleepy_card(),
            custom_sleepy,
            new_card_plus.clone(),
            new_card.clone(),
            new_card.clone(),
            retro_plus,
            retro_kata_plus,
        ];

        let (expected_pool, expected_ids) = CardPool::build(&extra, &lib);
        let (actual_pool, actual_ids) = base_pool.extend_from_base_with_ids(&extra);
        let actual_pool_no_ids = base_pool.extend_from_base(&extra);

        assert_eq!(expected_ids, actual_ids);
        assert!(Arc::ptr_eq(&base_pool.base, &actual_pool.base));
        assert!(Arc::ptr_eq(&base_pool.base, &actual_pool_no_ids.base));

        let names = [
            "眠気",
            "アピールの基本",
            "アピールの基本+",
            "孤立カード",
            "孤立カード+",
            "スト一リ",
            "ストーリ+",
            "新規カード",
            "新規カード+",
            "存在しない",
        ];
        assert_pools_bit_exact(&expected_pool, &actual_pool, &names);
        assert_pools_bit_exact(&expected_pool, &actual_pool_no_ids, &names);

        // Chained extension must also match building from the concatenated list.
        let extra2 = vec![make_card("追加カード", false, 2, vec![])];
        let mut combined = extra.clone();
        combined.extend(extra2.iter().cloned());
        let (expected_chained, expected_chained_ids) = CardPool::build(&combined, &lib);
        let (actual_chained, actual_extra2_ids) = actual_pool.extend_from_base_with_ids(&extra2);
        assert!(Arc::ptr_eq(&base_pool.base, &actual_chained.base));
        assert_eq!(
            &expected_chained_ids[extra.len()..],
            actual_extra2_ids.as_slice()
        );
        assert_pools_bit_exact(&expected_chained, &actual_chained, &names);
    }

    #[test]
    fn extend_from_base_shares_real_1045_card_library_without_cloning_base() {
        let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
        let Ok(lib) = gk_rules::load_cards(&rules_dir) else {
            return;
        };
        assert!(lib.len() > 500, "expected full rule library, got {}", lib.len());

        let base_pool = CardPool::from_lib(&lib);
        let sample = lib.values().next().unwrap().clone();
        let mut custom1 = sample.clone();
        custom1.cost += 1;
        let mut custom2 = lib.values().nth(10).unwrap().clone();
        custom2.cost += 2;
        let brand_new = make_card("テスト固有カード", false, 1, vec![]);

        let extra = vec![sample.clone(), custom1, custom2, brand_new];
        let (expected_pool, expected_ids) = CardPool::build(&extra, &lib);
        let (actual_pool, actual_ids) = base_pool.extend_from_base_with_ids(&extra);

        assert!(Arc::ptr_eq(&base_pool.base, &actual_pool.base));
        assert_eq!(actual_pool.base_len(), base_pool.len());
        assert_eq!(actual_pool.len(), base_pool.len() + 3);
        assert_eq!(expected_ids, actual_ids);
        assert_pools_bit_exact(
            &expected_pool,
            &actual_pool,
            &["眠気", &sample.name, "テスト固有カード"],
        );
    }

    #[test]
    fn pool_id_tracks_structural_distinctness_and_direct_upgrade_precedence() {
        let mut lib = BTreeMap::new();
        let kata_base = make_card("スト一リ", false, 1, vec![]);
        let kata_alt_plus = make_card("ストーリ+", true, 1, vec![]);
        let card_a = make_card("カードA", false, 1, vec![]);
        lib.insert(kata_base.name.clone(), kata_base.clone());
        lib.insert(kata_alt_plus.name.clone(), kata_alt_plus);
        lib.insert(card_a.name.clone(), card_a.clone());

        let base_pool = CardPool::from_lib(&lib);
        assert_eq!(base_pool.pool_id(), base_pool.clone().pool_id());
        // Extending solely with an already-present base card preserves pool_id.
        let noop_extend = base_pool.extend_from_base(&[card_a]);
        assert_eq!(noop_extend.pool_id(), base_pool.pool_id());

        // Adding direct "スト一リ+" overrides base's alt "ストーリ+" fallback identically to CardPool::build.
        let direct_plus = make_card("スト一リ+", true, 1, vec![]);
        let (built, built_ids) = CardPool::build(&[direct_plus.clone()], &lib);
        let (extended, ext_ids) = base_pool.extend_from_base_with_ids(&[direct_plus]);
        assert_ne!(extended.pool_id(), base_pool.pool_id());
        assert_eq!(built_ids, ext_ids);
        assert_pools_bit_exact(&built, &extended, &["スト一リ", "ストーリ+", "スト一リ+"]);

        // Two distinct custom pools of identical length get distinct pool_ids.
        let custom_b1 = make_card("固有カード", false, 1, vec![]);
        let custom_b2 = make_card("固有カード", false, 2, vec![]);
        let p1 = base_pool.extend_from_base(&[custom_b1]);
        let mut p2 = base_pool.extend_from_base(&[custom_b2]);
        assert_eq!(p1.len(), p2.len());
        assert_ne!(p1.pool_id(), p2.pool_id());
        let before_mut = p2.pool_id();
        p2.add_card(make_card("さらにもう一枚", false, 1, vec![]));
        assert_ne!(p2.pool_id(), before_mut);
    }
}
