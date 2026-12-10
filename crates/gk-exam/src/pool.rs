use std::collections::{BTreeMap, BTreeSet, HashMap};

use gk_rules::{Card, CardType, Effect, Resource, ValueSource};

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

/// Shared, immutable catalogue of card definitions referenced by `State`.
/// Cloning `State` only clones `Arc<CardPool>` (O(1)).
#[derive(Debug, Clone)]
pub struct CardPool {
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

        let first_genki_idx: Vec<Option<usize>> = cards
            .iter()
            .map(|c| {
                c.effects
                    .iter()
                    .position(|e| matches!(e, Effect::Gain { res: Resource::Genki, .. }))
            })
            .collect();

        let eval_info: Vec<CardEvalInfo> = cards.iter().map(compute_eval_info).collect();

        // Precompute upgrade targets (including the katakana 一 -> ー fallback from sim.py:391)
        let upgrade_of: Vec<Option<CardId>> = cards
            .iter()
            .map(|c| {
                if c.upgraded {
                    return None;
                }
                let direct = format!("{}+", c.name);
                if let Some(&u) = by_name.get(&direct) {
                    return Some(u);
                }
                let alt = format!("{}+", replace_katakana_kanji_one(&c.name));
                by_name.get(&alt).copied()
            })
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
            cards,
            first_genki_idx,
            eval_info,
            by_name,
            upgrade_of,
            sleepy_id,
            free_upgraded,
            all_upgraded,
            basic_cards,
        };
        (pool, deck_ids)
    }

    /// Build a pool containing only the library cards (plus `眠気`).
    pub fn from_lib(lib: &BTreeMap<String, Card>) -> Self {
        Self::build(&[], lib).0
    }

    /// Add (or reuse an exact match for) a card definition in this pool, returning its `CardId`.
    pub fn add_card(&mut self, card: Card) -> CardId {
        if card.name == "眠気" && card.card_type == CardType::Trouble && card.effects.is_empty() {
            return self.sleepy_id;
        }
        if let Some(&existing) = self.by_name.get(&card.name) {
            if self.cards[existing.0 as usize] == card {
                return existing;
            }
        }
        let id = CardId(self.cards.len() as u16);
        let first_genki = card
            .effects
            .iter()
            .position(|e| matches!(e, Effect::Gain { res: Resource::Genki, .. }));
        let info = compute_eval_info(&card);
        let upg = if card.upgraded {
            None
        } else {
            let direct = format!("{}+", card.name);
            self.by_name.get(&direct).copied().or_else(|| {
                let alt = format!("{}+", replace_katakana_kanji_one(&card.name));
                self.by_name.get(&alt).copied()
            })
        };
        self.by_name.entry(card.name.clone()).or_insert(id);
        self.cards.push(card);
        self.first_genki_idx.push(first_genki);
        self.eval_info.push(info);
        self.upgrade_of.push(upg);
        id
    }

    #[inline]
    pub fn get(&self, id: CardId) -> &Card {
        &self.cards[id.0 as usize]
    }

    #[inline]
    pub fn first_genki_idx(&self, id: CardId) -> Option<usize> {
        self.first_genki_idx[id.0 as usize]
    }

    #[inline]
    pub fn eval_info(&self, id: CardId) -> CardEvalInfo {
        self.eval_info[id.0 as usize]
    }

    #[inline]
    pub fn upgrade_of(&self, id: CardId) -> Option<CardId> {
        self.upgrade_of[id.0 as usize]
    }

    #[inline]
    pub fn sleepy_id(&self) -> CardId {
        self.sleepy_id
    }

    #[inline]
    pub fn free_upgraded(&self) -> &[CardId] {
        &self.free_upgraded
    }

    #[inline]
    pub fn all_upgraded(&self) -> &[CardId] {
        &self.all_upgraded
    }

    #[inline]
    pub fn basic_cards(&self) -> &[CardId] {
        &self.basic_cards
    }

    pub fn id_by_name(&self, name: &str) -> Option<CardId> {
        self.by_name.get(name).copied()
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.cards.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.cards.is_empty()
    }

    #[inline]
    pub fn cards(&self) -> &[Card] {
        &self.cards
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
