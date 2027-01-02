//! Real **support card + memory loadouts** for the produce emulator (`sim.rs`).
//!
//! Turns the masterdata catalogs (`supports.json`, `memories.json`, `cards.json` under
//! `$GK_DATA/master`) and the scraped inventory (`$GK_DATA/inventory/{supports,memories}.json`)
//! into a [`SupportLoadout`] the simulator plays: starting stats / P / max stamina, parameter
//! bonus %, per-stat SP lesson rates, the skill-card upgrade chance on offers, produce-map skill
//! triggers ([`MapTrigger`]), support events ([`SupportEventSpec`]), memory cards (with upgrade
//! and customisation) and memory battle abilities ([`BattleEnchant`]).
//!
//! The plan filter is hard: [`build_loadout`] refuses any support card or memory whose plan is
//! neither the idol's nor `フリー` ([`plan_allows`]).

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fs;
use std::path::Path;

use gk_exam::{BattlePolicyMode, PlanWeights};
use gk_rules::{Card, CardModData, CardType, Effect, Resource, StanceKind};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;

use crate::master::{IdolPlanInfo, StatInts, StatMap};
use crate::pick::ProduceError;
use crate::resolve::fold_key;
use crate::sim::{CustomCatalog, SupportLoadout};

/// Stat keys in the simulator's order (`stats[0..3]`).
pub const STAT_KEYS: [&str; 3] = ["vo", "da", "vi"];

/// Produce group of 定期公演『初』 (memory abilities limited to other groups never fire here).
pub const HAJIME_PRODUCE_GROUP: &str = "produce_group-001";

/// Own support slots in a saved formation; the sixth slot is the game's rental-only slot.
pub const OWN_SUPPORT_SLOTS: usize = 5;
/// Memory slots in a saved formation.
pub const MEMORY_SLOTS: usize = 4;

// POLICY[LOADOUT-07] Assumed event frequency affects formation comparisons.
/// Probability that each unlocked support event fires (sequentially: event 2 needs event 1).
/// Not in the master (an approximation; docs/architecture.md, Loadouts).
pub const SUPPORT_EVENT_FIRE_P: f64 = 0.8;

fn null_default<'de, D, T>(d: D) -> Result<T, D::Error>
where
    T: Default + Deserialize<'de>,
    D: Deserializer<'de>,
{
    Ok(Option::<T>::deserialize(d)?.unwrap_or_default())
}

/// `true` when an entry of `entry_plan` may be used by an idol of `idol_plan`
/// (same plan, or the entry is plan-neutral `フリー`). Unknown / empty plans are refused.
pub fn plan_allows(idol_plan: &str, entry_plan: &str) -> bool {
    let e = entry_plan.trim();
    !e.is_empty() && (e == "フリー" || e == idol_plan.trim())
}

fn stat_idx_jp(s: &str) -> Option<usize> {
    if s.starts_with("ボーカル") {
        Some(0)
    } else if s.starts_with("ダンス") {
        Some(1)
    } else if s.starts_with("ビジュアル") {
        Some(2)
    } else {
        None
    }
}

// ───────────────────────────── masterdata catalogs ─────────────────────────────

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterReward {
    #[serde(default, deserialize_with = "null_default")]
    pub kind: String,
    #[serde(default, deserialize_with = "null_default")]
    pub id: String,
    #[serde(default, deserialize_with = "null_default")]
    pub name: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterEffect {
    #[serde(rename = "type", default, deserialize_with = "null_default")]
    pub kind: String,
    #[serde(default, deserialize_with = "null_default")]
    pub min: i64,
    #[serde(default, deserialize_with = "null_default")]
    pub max: i64,
    #[serde(default, deserialize_with = "null_default")]
    pub rewards: Vec<MasterReward>,
    #[serde(default, deserialize_with = "null_default")]
    pub search: String,
    #[serde(default, deserialize_with = "null_default")]
    pub pick: Vec<i64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterSkillLevel {
    #[serde(default, deserialize_with = "null_default")]
    pub skill_level: u32,
    #[serde(default, deserialize_with = "null_default")]
    pub card_level: u32,
    #[serde(default, deserialize_with = "null_default")]
    pub text: String,
    #[serde(default, deserialize_with = "null_default")]
    pub effect: MasterEffect,
    #[serde(default, deserialize_with = "null_default")]
    pub rate_permil: i64,
    #[serde(default, deserialize_with = "null_default")]
    pub count: i64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterSupportSkill {
    #[serde(default, deserialize_with = "null_default")]
    pub skill_id: String,
    #[serde(default, deserialize_with = "null_default")]
    pub kind: String,
    #[serde(default, deserialize_with = "null_default")]
    pub trigger: String,
    #[serde(default, deserialize_with = "null_default")]
    pub levels: Vec<MasterSkillLevel>,
}

impl MasterSupportSkill {
    /// The skill level an owned card of `card_level` has (highest unlocked), if any.
    pub fn level_for(&self, card_level: u32) -> Option<&MasterSkillLevel> {
        self.levels
            .iter()
            .filter(|l| l.card_level <= card_level)
            .max_by_key(|l| (l.card_level, l.skill_level))
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterSupportEvent {
    #[serde(default, deserialize_with = "null_default")]
    pub number: u32,
    #[serde(default, deserialize_with = "null_default")]
    pub card_level: u32,
    #[serde(default, deserialize_with = "null_default")]
    pub text: String,
    #[serde(default, deserialize_with = "null_default")]
    pub effects: Vec<MasterEffect>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterSupport {
    pub id: String,
    #[serde(default, deserialize_with = "null_default")]
    pub name: String,
    #[serde(default, deserialize_with = "null_default")]
    pub rarity: String,
    #[serde(rename = "type", default, deserialize_with = "null_default")]
    pub kind: String,
    #[serde(default, deserialize_with = "null_default")]
    pub plan: String,
    #[serde(default, deserialize_with = "null_default")]
    pub level_caps: Vec<u32>,
    #[serde(default, deserialize_with = "null_default")]
    pub max_level: u32,
    #[serde(default, deserialize_with = "null_default")]
    pub upgrade_permil: i64,
    #[serde(default, deserialize_with = "null_default")]
    pub skills: Vec<MasterSupportSkill>,
    #[serde(default, deserialize_with = "null_default")]
    pub events: Vec<MasterSupportEvent>,
}

impl MasterSupport {
    /// Highest level reachable at `limit_break` (0..4); `max_level` when unknown.
    pub fn level_cap(&self, limit_break: Option<u32>) -> u32 {
        match limit_break {
            Some(lb) if !self.level_caps.is_empty() => {
                self.level_caps[(lb as usize).min(self.level_caps.len() - 1)]
            }
            _ => self.max_level.max(1),
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
struct SupportsFile {
    #[serde(default, deserialize_with = "null_default")]
    supports: Vec<MasterSupport>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterAbility {
    pub id: String,
    #[serde(default, deserialize_with = "null_default")]
    pub name: String,
    #[serde(default, deserialize_with = "null_default")]
    pub plan: String,
    #[serde(default, deserialize_with = "null_default")]
    pub rarity: String,
    #[serde(default, deserialize_with = "null_default")]
    pub trigger: String,
    #[serde(default, deserialize_with = "null_default")]
    pub rate_permil: i64,
    #[serde(default, deserialize_with = "null_default")]
    pub effect: MasterEffect,
    #[serde(default, deserialize_with = "null_default")]
    pub produce_group_ids: Vec<String>,
}

impl MasterAbility {
    /// Whether the ability can fire in 定期公演『初』 (no group limit, or 初 among them).
    pub fn active_in_hajime(&self) -> bool {
        self.produce_group_ids.is_empty()
            || self.produce_group_ids.iter().any(|g| g == HAJIME_PRODUCE_GROUP)
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
struct MemoriesFile {
    #[serde(default, deserialize_with = "null_default")]
    abilities: Vec<MasterAbility>,
}

/// One row of `master/cards.json` (a card at one upgrade count).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MasterCardRow {
    pub id: String,
    #[serde(default, deserialize_with = "null_default")]
    pub name: String,
    #[serde(default, deserialize_with = "null_default")]
    pub upgrade: i32,
    #[serde(default, deserialize_with = "null_default")]
    pub plan: String,
    #[serde(rename = "type", default, deserialize_with = "null_default")]
    pub kind: String,
    #[serde(default, deserialize_with = "null_default")]
    pub rarity: String,
    /// The card's text lines (the family pools of the offer model read them).
    #[serde(default, deserialize_with = "null_default")]
    pub lines: Vec<String>,
    /// `unlockProducerLevel`: a produce offers the card only from this producer level on
    /// (0 in an extract older than this field: treated as always unlocked).
    #[serde(default, deserialize_with = "null_default")]
    pub unlock_plv: u32,
}

/// The id segment that tells where a skill card comes from: `act` / `men` (the random reward
/// pools), `sup` (a support card's event only), `ido` (an idol card's own), `acc` (trouble).
pub fn card_id_origin(id: &str) -> &str {
    id.split('-').nth(2).unwrap_or("")
}

/// `true` for an id the produce's random card rewards can offer: an `act` / `men` card that is
/// not a starter (`-0_`) or a legend card (`-100_`). Support-event (`sup`) and idol-own (`ido`)
/// cards never appear in offers.
pub fn is_offer_pool_id(id: &str) -> bool {
    let origin = card_id_origin(id);
    if origin != "act" && origin != "men" {
        return false;
    }
    let tail = id.rsplit('-').next().unwrap_or("");
    !(tail.starts_with("0_") || tail.starts_with("100_"))
}

/// Id ↔ name index over `master/cards.json`.
#[derive(Debug, Clone, Default)]
pub struct MasterCardIndex {
    /// Base row (upgrade 0, else the lowest) per id.
    pub by_id: BTreeMap<String, MasterCardRow>,
    /// Base name → id.
    pub id_by_name: BTreeMap<String, String>,
}

impl MasterCardIndex {
    pub fn from_rows(rows: Vec<MasterCardRow>) -> Self {
        let mut by_id: BTreeMap<String, MasterCardRow> = BTreeMap::new();
        for r in rows {
            match by_id.get(&r.id) {
                Some(cur) if cur.upgrade <= r.upgrade => {}
                _ => {
                    by_id.insert(r.id.clone(), r);
                }
            }
        }
        let mut id_by_name = BTreeMap::new();
        for (id, r) in &by_id {
            id_by_name.entry(r.name.clone()).or_insert_with(|| id.clone());
        }
        Self { by_id, id_by_name }
    }

    pub fn from_json(s: &str) -> Result<Self, serde_json::Error> {
        Ok(Self::from_rows(serde_json::from_str(s)?))
    }

    /// Base names of every card the random rewards can offer.
    pub fn offer_pool_names(&self) -> HashSet<String> {
        self.by_id
            .iter()
            .filter(|(id, _)| is_offer_pool_id(id))
            .map(|(_, r)| r.name.clone())
            .collect()
    }

    /// Producer level the base card called `name` needs before a produce offers it (0 = any).
    pub fn unlock_plv_of(&self, name: &str) -> u32 {
        self.id_by_name
            .get(name.trim_end_matches('+'))
            .and_then(|id| self.by_id.get(id))
            .map_or(0, |r| r.unlock_plv)
    }

    /// Text lines of the base card called `name`.
    pub fn lines_of(&self, name: &str) -> Option<&[String]> {
        let id = self.id_by_name.get(name)?;
        self.by_id.get(id).map(|r| r.lines.as_slice())
    }

    pub fn name_of(&self, id: &str) -> Option<&str> {
        self.by_id.get(id).map(|r| r.name.as_str())
    }
}

/// Every masterdata catalog a loadout needs.
#[derive(Debug, Clone, Default)]
pub struct LoadoutCatalogs {
    pub supports: BTreeMap<String, MasterSupport>,
    pub abilities: BTreeMap<String, MasterAbility>,
    /// Folded ability text → first id with that text.
    pub ability_by_text: BTreeMap<String, String>,
    pub cards: MasterCardIndex,
}

impl LoadoutCatalogs {
    /// Build from the raw JSON of `supports.json`, `memories.json` and `cards.json`.
    pub fn from_json(supports: &str, memories: &str, cards: &str) -> Result<Self, ProduceError> {
        let err = |what: &str, e: serde_json::Error| {
            ProduceError::InvalidConfig(format!("failed to parse {what}: {e}"))
        };
        let sf: SupportsFile = serde_json::from_str(supports).map_err(|e| err("supports.json", e))?;
        let mf: MemoriesFile = serde_json::from_str(memories).map_err(|e| err("memories.json", e))?;
        let cards = MasterCardIndex::from_json(cards).map_err(|e| err("cards.json", e))?;
        let supports = sf.supports.into_iter().map(|s| (s.id.clone(), s)).collect();
        let mut abilities = BTreeMap::new();
        let mut ability_by_text = BTreeMap::new();
        for a in mf.abilities {
            ability_by_text
                .entry(fold_key(&a.name))
                .or_insert_with(|| a.id.clone());
            abilities.insert(a.id.clone(), a);
        }
        Ok(Self {
            supports,
            abilities,
            ability_by_text,
            cards,
        })
    }

    /// Load `supports.json`, `memories.json` and `cards.json` from `master_dir`.
    pub fn load(master_dir: impl AsRef<Path>) -> Result<Self, ProduceError> {
        let d = master_dir.as_ref();
        let read = |f: &str| {
            fs::read_to_string(d.join(f))
                .map_err(|e| ProduceError::InvalidConfig(format!("failed to read {f}: {e}")))
        };
        Self::from_json(&read("supports.json")?, &read("memories.json")?, &read("cards.json")?)
    }

    pub fn support_by_name(&self, name: &str) -> Option<&MasterSupport> {
        let key = fold_key(name);
        self.supports
            .values()
            .find(|s| s.name == name)
            .or_else(|| self.supports.values().find(|s| fold_key(&s.name) == key))
    }

    /// Ability by exact id, else by (folded) text.
    pub fn ability(&self, id: Option<&str>, text: Option<&str>) -> Option<&MasterAbility> {
        if let Some(a) = id.and_then(|i| self.abilities.get(i)) {
            return Some(a);
        }
        let t = text?;
        let id = self.ability_by_text.get(&fold_key(t))?;
        self.abilities.get(id)
    }
}

// ───────────────────────────── map triggers ─────────────────────────────

/// Which owned skill cards a card-event trigger counts.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CardFilter {
    All,
    Active,
    Mental,
    Ssr,
    Trouble,
    /// Cards whose name contains 「基本」.
    Starter,
    /// An effect group: `parameter_buff` (好調), `lesson_buff` (集中), `review` (好印象),
    /// `card_play_aggressive` (やる気), `preservation` (温存), `full_power` (全力), `block` (元気).
    Group(String),
}

impl CardFilter {
    fn from_search(search: &str) -> Self {
        if let Some(pos) = search.find("exam_") {
            let rest = &search[pos + 5..];
            let g = rest.split('-').next().unwrap_or("");
            return CardFilter::Group(g.to_string());
        }
        if search.contains("active_skill") {
            CardFilter::Active
        } else if search.contains("mental_skill") {
            CardFilter::Mental
        } else if search.contains("-ssr-") {
            CardFilter::Ssr
        } else if search.contains("trouble") {
            CardFilter::Trouble
        } else if search.contains("starter") {
            CardFilter::Starter
        } else {
            CardFilter::All
        }
    }

    pub fn matches(&self, name: &str, card: Option<&Card>) -> bool {
        match self {
            CardFilter::All => card.is_none_or(|c| c.card_type != CardType::Trouble),
            CardFilter::Active => card.is_some_and(|c| c.card_type == CardType::Active),
            CardFilter::Mental => card.is_some_and(|c| c.card_type == CardType::Mental),
            CardFilter::Ssr => card.is_some_and(|c| c.rarity.eq_ignore_ascii_case("SSR")),
            CardFilter::Trouble => card.is_some_and(|c| c.card_type == CardType::Trouble),
            CardFilter::Starter => name.contains("基本"),
            CardFilter::Group(g) => card.is_some_and(|c| card_effect_groups(c).contains(&g.as_str())),
        }
    }
}

/// Effect groups a card shows, approximated from its compiled effects (the master's
/// `effectGroupIds` are not extracted): 好調/絶好調 → `parameter_buff`, 集中 → `lesson_buff`,
/// 好印象 → `review`, やる気 → `card_play_aggressive`, 温存 → `preservation`,
/// 全力 → `full_power`, 元気 → `block`.
pub fn card_effect_groups(card: &Card) -> Vec<&'static str> {
    let mut out: Vec<&'static str> = Vec::new();
    let mut push = |g: &'static str| {
        if !out.contains(&g) {
            out.push(g);
        }
    };
    gk_rules::walk_effects(&card.effects, &mut |e| match e {
        Effect::Gain { res, .. } => match res {
            Resource::Good | Resource::Perfect => push("parameter_buff"),
            Resource::Focus => push("lesson_buff"),
            Resource::Impression => push("review"),
            Resource::Motivation => push("card_play_aggressive"),
            Resource::Fullpower => push("full_power"),
            Resource::Genki => push("block"),
            _ => {}
        },
        Effect::Stance { kind, .. } => match kind {
            StanceKind::Preserve => push("preservation"),
            StanceKind::Strength => push("concentration"),
            StanceKind::Fullpower => push("full_power"),
            _ => {}
        },
        _ => {}
    });
    out
}

/// A produce-map moment a [`MapTrigger`] listens to.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "on", rename_all = "snake_case")]
pub enum TriggerKind {
    /// レッスン終了時 (`stat` None = any lesson; `sp` None = SP or normal).
    LessonEnd { stat: Option<usize>, sp: Option<bool> },
    /// 授業・営業終了時.
    SchoolEnd,
    /// おでかけ終了時.
    ActivityEnd,
    /// 活動支給・差し入れ選択時.
    Present,
    /// 相談選択時.
    ShopStart,
    /// 相談でスキルカード交換後.
    ShopBuyCard,
    /// 相談でPドリンク交換後.
    ShopBuyDrink,
    /// 休む選択時.
    Rest,
    /// 特別指導開始時.
    CustomizeStart,
    /// スキルカードカスタマイズ時.
    Customize,
    /// 試験・オーディション終了時.
    AuditionEnd,
    /// Pアイテム獲得時.
    ItemGet,
    /// Pドリンク獲得時.
    DrinkGet,
    CardGet { filter: CardFilter },
    CardUpgrade { filter: CardFilter },
    CardDelete { filter: CardFilter },
    CardChange { filter: CardFilter },
}

/// What happened on the produce map (passed to [`MapTrigger::fires_on`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MapEvent<'a> {
    LessonEnd { stat: usize, sp: bool },
    SchoolEnd,
    ActivityEnd,
    Present,
    ShopStart,
    ShopBuyCard,
    ShopBuyDrink,
    Rest,
    CustomizeStart,
    Customize,
    AuditionEnd,
    ItemGet,
    DrinkGet,
    CardGet(&'a str),
    CardUpgrade(&'a str),
    CardDelete(&'a str),
    CardChange(&'a str),
}

/// One produce-map skill: a support card skill, a memory ability or a P-item's map effect.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MapTrigger {
    /// Where it comes from (`support:<id>`, `memory:<idx>`, `item:<name>`).
    pub source: String,
    pub text: String,
    #[serde(flatten)]
    pub on: TriggerKind,
    /// Vo/Da/Vi gains.
    #[serde(default)]
    pub gains: [i32; 3],
    #[serde(default)]
    pub stamina: i32,
    #[serde(default)]
    pub p_points: i32,
    /// Lesson P-point gain increase in % (`LessonPresentProducePointUp`, LessonEnd only).
    #[serde(default)]
    pub p_point_pct: f64,
    /// Gives a random P drink (SR or better).
    #[serde(default)]
    pub drink_sr_plus: bool,
    /// Permanently upgrade one random eligible deck card before other rewards.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub random_upgrade: bool,
    /// Chance to fire (1.0 = always).
    #[serde(default = "one")]
    pub rate: f64,
    /// プロデュース中N回 (0 = unlimited).
    #[serde(default)]
    pub max_count: u32,
    /// Only when this stat is at least the value.
    #[serde(default)]
    pub stat_min: Option<(usize, i32)>,
    /// Only when the deck holds at least this many cards.
    #[serde(default)]
    pub deck_min: Option<usize>,
    /// Only when the deck holds at least N cards matching the filter.
    #[serde(default)]
    pub owned_min: Option<(CardFilter, usize)>,
}

fn one() -> f64 {
    1.0
}

impl MapTrigger {
    fn new(source: String, text: String, on: TriggerKind) -> Self {
        Self {
            source,
            text,
            on,
            gains: [0; 3],
            stamina: 0,
            p_points: 0,
            p_point_pct: 0.0,
            drink_sr_plus: false,
            random_upgrade: false,
            rate: 1.0,
            max_count: 0,
            stat_min: None,
            deck_min: None,
            owned_min: None,
        }
    }

    /// Whether this trigger listens to `ev` (filters on the event card; counters, rates and
    /// conditions are the simulator's).
    pub fn fires_on(&self, ev: &MapEvent, card: Option<&Card>) -> bool {
        match (&self.on, ev) {
            (TriggerKind::LessonEnd { stat, sp }, MapEvent::LessonEnd { stat: s, sp: p }) => {
                stat.is_none_or(|x| x == *s) && sp.is_none_or(|x| x == *p)
            }
            (TriggerKind::SchoolEnd, MapEvent::SchoolEnd)
            | (TriggerKind::ActivityEnd, MapEvent::ActivityEnd)
            | (TriggerKind::Present, MapEvent::Present)
            | (TriggerKind::ShopStart, MapEvent::ShopStart)
            | (TriggerKind::ShopBuyCard, MapEvent::ShopBuyCard)
            | (TriggerKind::ShopBuyDrink, MapEvent::ShopBuyDrink)
            | (TriggerKind::Rest, MapEvent::Rest)
            | (TriggerKind::CustomizeStart, MapEvent::CustomizeStart)
            | (TriggerKind::Customize, MapEvent::Customize)
            | (TriggerKind::AuditionEnd, MapEvent::AuditionEnd)
            | (TriggerKind::ItemGet, MapEvent::ItemGet)
            | (TriggerKind::DrinkGet, MapEvent::DrinkGet) => true,
            (TriggerKind::CardGet { filter }, MapEvent::CardGet(n))
            | (TriggerKind::CardUpgrade { filter }, MapEvent::CardUpgrade(n))
            | (TriggerKind::CardDelete { filter }, MapEvent::CardDelete(n))
            | (TriggerKind::CardChange { filter }, MapEvent::CardChange(n)) => {
                filter.matches(n, card)
            }
            _ => false,
        }
    }
}

/// Parse a master trigger id (`ProduceTrigger` without `p_trigger-`) into a [`TriggerKind`]
/// and its count conditions. `None` for `produce_start-*` (applied once at start) and unknown ids.
fn parse_trigger_id(trigger: &str) -> Option<(TriggerKind, Option<usize>, Option<(CardFilter, usize)>)> {
    let head = trigger.split('-').next().unwrap_or("");
    // `…-produce_card_count-0020_0000` / `…-produce_card_search_count-…-0008_0000`
    let count_tail = || -> Option<usize> {
        let last = trigger.rsplit('-').next()?;
        let n = last.split('_').next()?.parse::<usize>().ok()?;
        Some(n)
    };
    let on_card = |make: fn(CardFilter) -> TriggerKind| {
        if trigger.contains("produce_card_search_count") {
            // trigger on any card event, condition: owned cards matching the filter ≥ N
            let n = count_tail().unwrap_or(1);
            Some((make(CardFilter::All), None, Some((CardFilter::from_search(trigger), n))))
        } else {
            Some((make(CardFilter::from_search(trigger)), None, None))
        }
    };
    match head {
        "end_lesson" | "end_lesson_before_present" => {
            let lesson = trigger.split('-').nth(1).unwrap_or("lesson");
            let stat = ["vocal", "dance", "visual"]
                .iter()
                .position(|s| lesson.contains(s));
            let sp = if lesson.ends_with("_sp") || lesson == "lesson_sp" {
                Some(true)
            } else if lesson.ends_with("_normal") {
                Some(false)
            } else {
                None
            };
            let deck_min = if trigger.contains("produce_card_count") {
                count_tail()
            } else {
                None
            };
            Some((TriggerKind::LessonEnd { stat, sp }, deck_min, None))
        }
        "end_step_event_activity" => Some((TriggerKind::ActivityEnd, None, None)),
        "end_step_event_school" => Some((TriggerKind::SchoolEnd, None, None)),
        "start_present" => Some((TriggerKind::Present, None, None)),
        "start_shop" => Some((TriggerKind::ShopStart, None, None)),
        "start_refresh" => Some((TriggerKind::Rest, None, None)),
        "start_customize" => Some((TriggerKind::CustomizeStart, None, None)),
        "customize_produce_card" => Some((TriggerKind::Customize, None, None)),
        "get_produce_item" => Some((TriggerKind::ItemGet, None, None)),
        "get_produce_drink" => Some((TriggerKind::DrinkGet, None, None)),
        "buy_shop_item_produce_card" => Some((TriggerKind::ShopBuyCard, None, None)),
        "buy_shop_item_produce_drink" => Some((TriggerKind::ShopBuyDrink, None, None)),
        "end_audition" => {
            let deck_min = if trigger.contains("produce_card_search_count") {
                count_tail()
            } else {
                None
            };
            Some((TriggerKind::AuditionEnd, deck_min, None))
        }
        "get_produce_card" => on_card(|f| TriggerKind::CardGet { filter: f }),
        "upgrade_produce_card" => on_card(|f| TriggerKind::CardUpgrade { filter: f }),
        "delete_produce_card" => on_card(|f| TriggerKind::CardDelete { filter: f }),
        "change_produce_card" => on_card(|f| TriggerKind::CardChange { filter: f }),
        _ => None,
    }
}

/// Parse a P-item's produce-map text (「活動支給・差し入れ選択時、ボーカルが400以上の場合、
/// ボーカル上昇+20・体力回復3（プロデュース中2回）」) into a trigger. `None` when the text is a
/// battle effect or a form the simulator does not model.
pub fn parse_map_item_text(source: &str, text: &str) -> Option<MapTrigger> {
    let desc = crate::pitem::parse(text)?;
    project_map_item(source, text, &desc)
}

/// Project only complete, executable map rules. Do not silently ignore a second
/// output, a different event filter, or an unmodeled condition.
pub fn project_map_item(source: &str, text: &str, desc: &crate::pitem::Description) -> Option<MapTrigger> {
    if desc.domain != "map" || desc.hard || desc.every.is_some() || desc.limit_scope == Some("lesson") {
        return None;
    }
    let on = map_trigger_phrase(&desc.event)?;
    let mut trig = MapTrigger::new(source.to_string(), text.to_string(), on);
    trig.max_count = desc.limit.unwrap_or_default() as u32;
    if let Some(c) = &desc.condition {
        if c.cmp != "ge" { return None; }
        if c.field == "所持スキルカード" {
            trig.deck_min = Some(c.value as usize);
        } else {
            trig.stat_min = Some((stat_idx_jp(&c.field)?, c.value));
        }
    }
    if desc.effects.iter().any(|e| e.op == "random_upgrade") {
        // Only project the observed ordered forms. Upgrade-on-upgrade items
        // need independent evidence on whether they can trigger themselves.
        let [first, rest @ ..] = desc.effects.as_slice() else { return None };
        if (first.op, first.target.as_str(), first.amount) != ("random_upgrade", "all", 1) {
            return None;
        }
        match (&trig.on, rest) {
            (TriggerKind::LessonEnd { stat: Some(_), sp: Some(true) }, []) => {}
            (TriggerKind::ShopStart, [e]) if (e.op, e.target.as_str()) == ("gain", "points") => {}
            (TriggerKind::Present, [e]) if (e.op, e.target.as_str()) == ("heal", "hp") => {}
            _ => return None,
        }
    }
    for e in &desc.effects {
        if e.timing.is_some() || e.turns.is_some() { return None; }
        match (e.op, e.target.as_str()) {
            ("stat", stat) => {
                let i = stat_idx_jp(stat)?;
                trig.gains[i] = trig.gains[i].checked_add(e.amount)?;
            }
            ("random_upgrade", "all") => trig.random_upgrade = true,
            ("heal", "hp") => trig.stamina = trig.stamina.checked_add(e.amount)?,
            ("gain", "points") => trig.p_points = trig.p_points.checked_add(e.amount)?,
            ("random_drink", "sr_plus") if e.amount == 1 && !trig.drink_sr_plus => trig.drink_sr_plus = true,
            _ => return None,
        }
    }
    Some(trig)
}

fn map_trigger_phrase(head: &str) -> Option<TriggerKind> {
    let h = head.strip_suffix('時')?;
    let card_filter = |prefix: &str| -> Option<CardFilter> {
        Some(match prefix {
            "" => CardFilter::All,
            "好調" => CardFilter::Group("parameter_buff".into()),
            "集中" => CardFilter::Group("lesson_buff".into()),
            "好印象" => CardFilter::Group("review".into()),
            "やる気" => CardFilter::Group("card_play_aggressive".into()),
            "温存" => CardFilter::Group("preservation".into()),
            "強気" => CardFilter::Group("concentration".into()),
            "全力" => CardFilter::Group("full_power".into()),
            "元気" => CardFilter::Group("block".into()),
            "アクティブ" => CardFilter::Active,
            "メンタル" => CardFilter::Mental,
            "SSR" => CardFilter::Ssr,
            _ => return None,
        })
    };
    let card_kind = |suffix: &str| -> Option<(String, ())> {
        let pos = h.find("スキルカード")?;
        let (pre, post) = h.split_at(pos);
        (post == format!("スキルカード{suffix}")).then(|| (pre.trim_end_matches("効果の").to_string(), ()))
    };
    Some(match h {
        "活動支給・差し入れ選択" => TriggerKind::Present,
        "授業・営業終了" => TriggerKind::SchoolEnd,
        "おでかけ終了" => TriggerKind::ActivityEnd,
        "相談選択" => TriggerKind::ShopStart,
        "休む選択" => TriggerKind::Rest,
        "特別指導開始" => TriggerKind::CustomizeStart,
        "スキルカードカスタマイズ" => TriggerKind::Customize,
        "試験・オーディション終了" => TriggerKind::AuditionEnd,
        "Pドリンク獲得" => TriggerKind::DrinkGet,
        "Pアイテム獲得" => TriggerKind::ItemGet,
        _ => {
            if let Some(lesson) = h.strip_suffix("レッスン終了") {
                let (st_part, sp) = match lesson.strip_suffix("SP") {
                    Some(s) => (s, Some(true)),
                    None => (lesson, None),
                };
                let stat = if st_part.is_empty() {
                    None
                } else {
                    Some(stat_idx_jp(st_part)?)
                };
                TriggerKind::LessonEnd { stat, sp }
            } else if let Some((pre, _)) = card_kind("獲得") {
                TriggerKind::CardGet { filter: card_filter(&pre)? }
            } else if let Some((pre, _)) = card_kind("強化") {
                TriggerKind::CardUpgrade { filter: card_filter(&pre)? }
            } else if let Some((pre, _)) = card_kind("削除") {
                TriggerKind::CardDelete { filter: card_filter(&pre)? }
            } else if let Some((pre, _)) = card_kind("チェンジ") {
                TriggerKind::CardChange { filter: card_filter(&pre)? }
            } else {
                return None;
            }
        }
    })
}

// ───────────────────────────── support events & battle enchants ─────────────────────────────

/// One effect of a support event.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "do", rename_all = "snake_case")]
pub enum EventEffect {
    Stat { idx: usize, amount: i32 },
    PPoints { amount: i32 },
    Stamina { amount: i32 },
    Card { name: String },
    Item { name: String },
    Drink { name: String },
    /// 強化: a random card, or the best by `rank_upgrades` when `select`.
    Upgrade { select: bool },
    /// Change a random 「基本」 card into another card.
    ChangeStarter,
    /// Delete a random trouble card (search `p_card_search-trouble-*`).
    DeleteTrouble,
    /// 「スキルカードを選択して削除」 (search `p_card_search-deck_all`): delete the card whose
    /// removal `rank_deletes` values most (forced: the event deletes one).
    DeleteSelect,
}

/// One support event (number 1..3) of an equipped support card.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SupportEventSpec {
    pub source: String,
    pub number: u32,
    pub text: String,
    pub effects: Vec<EventEffect>,
    /// Stat gains ×(1 + this) (このサポートカードのイベントによるパラメータ上昇をN%増加).
    #[serde(default)]
    pub param_up: f64,
    #[serde(default)]
    pub p_point_up: f64,
    #[serde(default)]
    pub stamina_up: f64,
}

// POLICY[LOADOUT-07] Assume timing windows for later event value.
/// Window of weeks event `number` may fire in (approximation; events fire in order).
pub fn support_event_window(number: u32) -> (u32, u32) {
    match number {
        1 => (1, 6),
        2 => (5, 13),
        _ => (11, 17),
    }
}

/// One support card's in-battle card upgrade (スキルカードサポート): `permil` =
/// floor(`upgrade_permil` × (1 + Σ その発生率 increases)); `stat` = the card's type (its lesson /
/// turn type), `None` for assist cards (any). Rolled by `gk_exam` as cards enter the hand.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BattleUpgradeSpec {
    pub source: String,
    pub permil: u32,
    pub stat: Option<usize>,
}

/// When a [`BattleEnchant`] applies.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "at", rename_all = "snake_case")]
pub enum EnchantAt {
    /// Lesson start (`stat` None = any; `sp_only` = SP lessons only).
    Lesson { stat: Option<usize>, sp_only: bool },
    /// Exam start (`kind` = `midterm` / `final`, None = both).
    Exam { kind: Option<String> },
}

/// A memory ability that puts a status on the player at the start of a lesson or exam.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BattleEnchant {
    pub source: String,
    pub text: String,
    #[serde(flatten)]
    pub at: EnchantAt,
    pub rate: f64,
    pub effects: Vec<Effect>,
}

fn gain(res: Resource, amount: f64) -> Effect {
    Effect::Gain {
        res,
        amount,
        mot_mult: 1.0,
        fixed: false,
        per_used: None,
        turns: None,
    }
}

fn number_after(s: &str, key: &str) -> Option<i32> {
    let pos = s.find(key)?;
    let tail = &s[pos + key.len()..];
    let n: String = tail.chars().take_while(|c| c.is_ascii_digit()).collect();
    n.parse().ok()
}

/// Effects of an ExamStatusEnchant ability text (the master's effect carries no value).
pub fn parse_enchant_effects(text: &str) -> Vec<Effect> {
    let t = text.replace('＋', "+");
    let body = t.rsplit('、').next().unwrap_or(&t);
    let mut out = Vec::new();
    if let Some(n) = number_after(body, "絶好調") {
        out.push(gain(Resource::Perfect, n as f64));
    } else if let Some(n) = number_after(body, "好調") {
        out.push(gain(Resource::Good, n as f64));
    }
    if let Some(n) = number_after(body, "集中+") {
        out.push(gain(Resource::Focus, n as f64));
    }
    if let Some(n) = number_after(body, "元気+") {
        out.push(gain(Resource::Genki, n as f64));
    }
    if let Some(n) = number_after(body, "やる気+") {
        out.push(gain(Resource::Motivation, n as f64));
    }
    if let Some(n) = number_after(body, "好印象+") {
        out.push(gain(Resource::Impression, n as f64));
    }
    if let Some(n) = number_after(body, "全力値+") {
        out.push(gain(Resource::Fullpower, n as f64));
    }
    if let Some(n) = number_after(body, "消費体力減少") {
        out.push(Effect::Buff {
            kind: "half_cost".to_string(),
            value: 0.0,
            turns: Some(n),
            per: String::new(),
        });
    }
    if body.contains("温存に変更") {
        out.push(Effect::Stance {
            kind: StanceKind::Preserve,
            level: 1,
        });
    }
    if let Some(n) = number_after(body, "パラメータ値増加+") {
        out.push(Effect::CardMod(CardModData {
            scope: "all".to_string(),
            field: "param".to_string(),
            delta: n,
            limit: None,
        }));
    }
    out
}

// ───────────────────────────── inventory schema ─────────────────────────────

fn de_opt_u32<'de, D: Deserializer<'de>>(d: D) -> Result<Option<u32>, D::Error> {
    let v = Option::<Value>::deserialize(d)?;
    Ok(match v {
        Some(Value::Number(n)) => n.as_f64().filter(|x| *x >= 0.0).map(|x| x.round() as u32),
        Some(Value::String(s)) => s.trim().trim_start_matches(['L', 'v', '.']).parse().ok(),
        _ => None,
    })
}

fn de_opt_i32<'de, D: Deserializer<'de>>(d: D) -> Result<Option<i32>, D::Error> {
    let v = Option::<Value>::deserialize(d)?;
    Ok(match v {
        Some(Value::Number(n)) => n.as_f64().map(|x| x.round() as i32),
        Some(Value::String(s)) => s.trim().parse().ok(),
        _ => None,
    })
}

/// `$GK_DATA/inventory/supports.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SupportInventory {
    #[serde(default)]
    pub scraped_at: Option<String>,
    #[serde(default, deserialize_with = "null_default")]
    pub supports: Vec<InvSupport>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvSupport {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub rarity: Option<String>,
    #[serde(rename = "type", default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default, deserialize_with = "de_opt_u32")]
    pub level: Option<u32>,
    #[serde(default, deserialize_with = "de_opt_u32")]
    pub limit_break: Option<u32>,
    #[serde(default)]
    pub confidence: Option<f64>,
    #[serde(default)]
    pub ocr: Option<Value>,
}

/// `$GK_DATA/inventory/memories.json`.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MemoryInventory {
    #[serde(default)]
    pub scraped_at: Option<String>,
    #[serde(default, deserialize_with = "null_default")]
    pub memories: Vec<InvMemory>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvStats {
    #[serde(default, deserialize_with = "de_opt_i32")]
    pub vo: Option<i32>,
    #[serde(default, deserialize_with = "de_opt_i32")]
    pub da: Option<i32>,
    #[serde(default, deserialize_with = "de_opt_i32")]
    pub vi: Option<i32>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvAbility {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub text: Option<String>,
    #[serde(default, deserialize_with = "de_opt_u32")]
    pub level: Option<u32>,
    #[serde(default)]
    pub confidence: Option<f64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvCard {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub upgraded: Option<bool>,
    /// Customisation: null/false = none; a list of option labels / option ids, a picks vector
    /// (`[0, 1]`) or `{"picks": [...]}`. `true` alone (customised, unknown how) counts as none.
    #[serde(default)]
    pub custom: Option<Value>,
    #[serde(default)]
    pub confidence: Option<f64>,
    /// Optional: marks the memory's produce card (the one a produce carries). Without it the
    /// first card is taken.
    #[serde(default)]
    pub produce: Option<bool>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvItem {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub confidence: Option<f64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvMemory {
    #[serde(default, deserialize_with = "de_opt_u32")]
    pub idx: Option<u32>,
    #[serde(default)]
    pub idol_card_id: Option<String>,
    #[serde(default)]
    pub idol_name: Option<String>,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default)]
    pub rank: Option<String>,
    #[serde(default)]
    pub stats: Option<InvStats>,
    #[serde(default, deserialize_with = "null_default")]
    pub abilities: Vec<InvAbility>,
    #[serde(default, deserialize_with = "null_default")]
    pub cards: Vec<InvCard>,
    #[serde(default, deserialize_with = "null_default")]
    pub items: Vec<InvItem>,
    #[serde(default)]
    pub locked: Option<bool>,
    #[serde(default)]
    pub confidence: Option<f64>,
    #[serde(default)]
    pub ocr: Option<Value>,
    /// Optional: `ProduceStart` (default) or `EndAuditionMid`, when the memory's card drops.
    #[serde(default)]
    pub phase: Option<String>,
}

/// Both inventory files.
#[derive(Debug, Clone, Default)]
pub struct Inventory {
    pub supports: SupportInventory,
    pub memories: MemoryInventory,
}

impl Inventory {
    /// Parse `supports.json` and `memories.json` from optional JSON strings.
    pub fn from_json(supports: Option<&str>, memories: Option<&str>) -> Result<Self, ProduceError> {
        let supports: SupportInventory = match supports {
            Some(s) => serde_json::from_str(s).map_err(|e| {
                ProduceError::InvalidConfig(format!("inventory supports.json: {e}"))
            })?,
            None => SupportInventory::default(),
        };
        let memories: MemoryInventory = match memories {
            Some(s) => serde_json::from_str(s).map_err(|e| {
                ProduceError::InvalidConfig(format!("inventory memories.json: {e}"))
            })?,
            None => MemoryInventory::default(),
        };
        if supports.supports.is_empty() && memories.memories.is_empty() {
            return Err(ProduceError::InvalidConfig(
                "no inventory in supports.json / memories.json".into(),
            ));
        }
        Ok(Self { supports, memories })
    }

    /// Filenames consulted by [`Inventory::load`].
    pub const WATCHED_FILES: &'static [&'static str] = &["supports.json", "memories.json"];

    /// Exact ordered list of on-disk paths consulted by [`Inventory::load`].
    pub fn watched_files(dir: impl AsRef<Path>) -> Vec<std::path::PathBuf> {
        let d = dir.as_ref();
        Self::WATCHED_FILES.iter().map(|f| d.join(f)).collect()
    }

    /// Load `supports.json` and `memories.json` from `dir` (a missing file is an empty list).
    pub fn load(dir: impl AsRef<Path>) -> Result<Self, ProduceError> {
        let d = dir.as_ref();
        let read = |f: &str| -> Result<Option<String>, ProduceError> {
            let p = d.join(f);
            if !p.is_file() {
                return Ok(None);
            }
            fs::read_to_string(&p)
                .map(Some)
                .map_err(|e| ProduceError::InvalidConfig(format!("failed to read {}: {e}", p.display())))
        };
        let supports = read("supports.json")?;
        let memories = read("memories.json")?;
        Self::from_json(supports.as_deref(), memories.as_deref()).map_err(|e| match e {
            ProduceError::InvalidConfig(msg) if msg.starts_with("no inventory in ") => {
                ProduceError::InvalidConfig(format!(
                    "no inventory in {} (supports.json / memories.json)",
                    d.display()
                ))
            }
            other => other,
        })
    }
}

// ───────────────────────────── resolved owned entries ─────────────────────────────

/// A support card the player owns, resolved against the master.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OwnedSupport {
    pub id: String,
    pub name: String,
    pub rarity: String,
    #[serde(rename = "type")]
    pub kind: String,
    /// The master's plan (authoritative over the scrape).
    pub plan: String,
    pub level: u32,
    pub limit_break: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub confidence: Option<f64>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub notes: Vec<String>,
}

/// The skill card a memory brings into a produce.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MemoryCard {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    /// Deck name (with `+` when upgraded).
    pub name: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub custom_picks: Vec<usize>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub custom_labels: Vec<String>,
    /// The card drops after the midterm (`EndAuditionMid`) instead of at the start.
    #[serde(default)]
    pub after_midterm: bool,
}

/// A memory the player owns, resolved against the master.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OwnedMemory {
    pub idx: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub idol_card_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub idol_name: Option<String>,
    pub plan: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rank: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub card: Option<MemoryCard>,
    /// Master ability ids.
    pub abilities: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ability_texts: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub notes: Vec<String>,
}

/// Resolve one scraped support card. `None` when it cannot be tied to a master entry.
/// Nulls are taken conservatively: unknown level → 1, level above the limit-break cap → the cap.
pub fn resolve_support(cats: &LoadoutCatalogs, inv: &InvSupport) -> Option<OwnedSupport> {
    let m = inv
        .id
        .as_deref()
        .and_then(|id| cats.supports.get(id))
        .or_else(|| inv.name.as_deref().and_then(|n| cats.support_by_name(n)))?;
    let mut notes = Vec::new();
    let cap = m.level_cap(inv.limit_break);
    let level = match inv.level {
        Some(l) if l >= 1 => {
            if l > cap {
                notes.push(format!("level {l} above the cap {cap} for its limit break; using {cap}"));
            }
            l.min(cap)
        }
        _ => {
            notes.push("level unknown; assumed 1".to_string());
            1
        }
    };
    if let Some(p) = inv.plan.as_deref() {
        if !p.is_empty() && p != m.plan {
            notes.push(format!("scraped plan {p} differs from the master's {}", m.plan));
        }
    }
    Some(OwnedSupport {
        id: m.id.clone(),
        name: m.name.clone(),
        rarity: m.rarity.clone(),
        kind: m.kind.clone(),
        plan: m.plan.clone(),
        level,
        limit_break: inv.limit_break,
        confidence: inv.confidence,
        notes,
    })
}

fn custom_picks(
    customs: Option<&CustomCatalog>,
    card_name: &str,
    v: &Value,
) -> (Vec<usize>, Vec<String>) {
    let Some(entry) = customs.and_then(|c| c.get(card_name)) else {
        return (Vec::new(), Vec::new());
    };
    let n = entry.options.len();
    let mut picks = vec![0usize; n];
    let mut labels = Vec::new();
    let mut mark = |s: &str, picks: &mut Vec<usize>| {
        let fk = fold_key(s);
        if let Some(i) = entry
            .options
            .iter()
            .position(|o| o.id == s || o.label == s || fold_key(&o.label) == fk)
        {
            picks[i] = (picks[i] + 1).min(entry.options[i].points.len().max(1));
            labels.push(entry.options[i].label.clone());
        }
    };
    match v {
        Value::Array(a) if a.iter().all(|x| x.is_u64()) && a.len() == n => {
            for (i, x) in a.iter().enumerate() {
                picks[i] = x.as_u64().unwrap_or(0) as usize;
                if picks[i] > 0 {
                    labels.push(entry.options[i].label.clone());
                }
            }
        }
        Value::Array(a) => {
            for x in a {
                if let Some(s) = x.as_str() {
                    mark(s, &mut picks);
                } else if let Some(s) = x.get("label").and_then(Value::as_str) {
                    mark(s, &mut picks);
                } else if let Some(s) = x.get("id").and_then(Value::as_str) {
                    mark(s, &mut picks);
                }
            }
        }
        Value::String(s) => mark(s, &mut picks),
        Value::Object(o) => {
            if let Some(p) = o.get("picks") {
                return custom_picks(customs, card_name, p);
            }
        }
        _ => {}
    }
    if picks.iter().all(|&p| p == 0) {
        (Vec::new(), Vec::new())
    } else {
        (picks, labels)
    }
}

/// Authoritative idol identity and plan inferred for a scraped memory.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InferredMemoryPlan {
    pub idol_card_id: Option<String>,
    pub idol_name: Option<String>,
    pub plan: String,
    pub notes: Vec<String>,
}

/// Infer a scraped memory's authoritative `idol_card_id`, `idol_name`, and `plan` from its cards
/// and masterdata.
///
/// Priority:
/// 1. Unique idol signature card (`-ido-` / [`IdolPlanInfo::signature_card_id`] or
///    [`IdolPlanInfo::signature_card_name`]) present in `inv.cards` overrides a conflicting
///    scraped portrait / default-R fallback.
/// 2. Unanimous plan-exclusive cards (non-`フリー` entries in `cats.cards`) present in `inv.cards`
///    determine `plan` when no unique signature card matched.
/// 3. Fallback to the scraped `idol_card_id`'s master plan in `idols`, else the scraped `plan`.
pub fn infer_memory_idol_and_plan(
    cats: &LoadoutCatalogs,
    idols: &BTreeMap<String, IdolPlanInfo>,
    inv: &InvMemory,
) -> Option<InferredMemoryPlan> {
    let mut notes = Vec::new();
    let scraped_plan = inv
        .plan
        .as_deref()
        .map(str::trim)
        .filter(|p| !p.is_empty())
        .map(str::to_string);

    // 1. Check for a unique idol signature card in `inv.cards`.
    let mut sig_idols: BTreeMap<&str, &IdolPlanInfo> = BTreeMap::new();
    for c in &inv.cards {
        let base_name = c
            .name
            .as_deref()
            .map(|n| n.trim_end_matches(['+', '＋']).trim())
            .filter(|n| !n.is_empty());
        let card_id = c
            .id
            .as_deref()
            .filter(|id| !id.is_empty())
            .or_else(|| base_name.and_then(|n| cats.cards.id_by_name.get(n).map(String::as_str)));
        let matched = card_id
            .filter(|id| card_id_origin(id) == "ido")
            .and_then(|cid| {
                idols
                    .values()
                    .find(|i| !i.signature_card_id.is_empty() && i.signature_card_id == cid)
            })
            .or_else(|| {
                card_id.and_then(|cid| {
                    idols
                        .values()
                        .find(|i| !i.signature_card_id.is_empty() && i.signature_card_id == cid)
                })
            })
            .or_else(|| {
                let name = base_name.or_else(|| card_id.and_then(|id| cats.cards.name_of(id)))?;
                idols
                    .values()
                    .find(|i| !i.signature_card_name.is_empty() && i.signature_card_name == name)
            });
        if let Some(idol) = matched {
            if !idol.plan.trim().is_empty() {
                sig_idols.insert(idol.id.as_str(), idol);
            }
        }
    }
    if sig_idols.len() == 1 {
        let idol = *sig_idols.values().next().unwrap();
        let plan = idol.plan.trim().to_string();
        if let Some(old_id) = inv.idol_card_id.as_deref().filter(|id| !id.is_empty()) {
            if old_id != idol.id {
                notes.push(format!(
                    "scraped idol card {old_id} differs from signature card {}'s {} ({plan}); using {}",
                    idol.signature_card_name, idol.id, idol.id
                ));
            }
        }
        if let Some(p) = scraped_plan.as_deref() {
            if p != plan {
                notes.push(format!(
                    "scraped plan {p} differs from signature card {}'s {plan}; using {plan}",
                    idol.signature_card_name
                ));
            }
        }
        let idol_name = if !idol.full_name.trim().is_empty() {
            Some(idol.full_name.clone())
        } else {
            inv.idol_name.clone()
        };
        return Some(InferredMemoryPlan {
            idol_card_id: Some(idol.id.clone()),
            idol_name,
            plan,
            notes,
        });
    }

    // 2. Unanimous plan-exclusive cards in `inv.cards`.
    let mut card_plans: BTreeSet<&str> = BTreeSet::new();
    for c in &inv.cards {
        let row = c
            .id
            .as_deref()
            .and_then(|id| cats.cards.by_id.get(id))
            .or_else(|| {
                let base = c
                    .name
                    .as_deref()
                    .map(|n| n.trim_end_matches(['+', '＋']).trim())
                    .filter(|n| !n.is_empty())?;
                cats.cards
                    .id_by_name
                    .get(base)
                    .and_then(|id| cats.cards.by_id.get(id))
            });
        if let Some(row) = row {
            let p = row.plan.trim();
            if !p.is_empty() && p != "フリー" {
                card_plans.insert(p);
            }
        }
    }
    if card_plans.len() == 1 {
        let plan = card_plans.into_iter().next().unwrap().to_string();
        if let Some(old_id) = inv.idol_card_id.as_deref().filter(|id| !id.is_empty()) {
            if let Some(old_plan) = idols
                .get(old_id)
                .map(|i| i.plan.trim())
                .filter(|p| !p.is_empty())
            {
                if old_plan != plan {
                    notes.push(format!(
                        "scraped idol card {old_id}'s plan {old_plan} differs from plan-exclusive cards' {plan}; using {plan}"
                    ));
                }
            }
        }
        if let Some(p) = scraped_plan.as_deref() {
            if p != plan {
                notes.push(format!(
                    "scraped plan {p} differs from plan-exclusive cards' {plan}; using {plan}"
                ));
            }
        }
        return Some(InferredMemoryPlan {
            idol_card_id: inv.idol_card_id.clone(),
            idol_name: inv.idol_name.clone(),
            plan,
            notes,
        });
    }

    // 3. Fallback: scraped idol_card_id -> master idol plan, else scraped plan.
    let master_plan = inv
        .idol_card_id
        .as_deref()
        .and_then(|id| idols.get(id))
        .map(|i| i.plan.trim().to_string())
        .filter(|p| !p.is_empty());
    if let (Some(p), Some(ip), Some(id)) = (
        scraped_plan.as_deref(),
        master_plan.as_deref(),
        inv.idol_card_id.as_deref(),
    ) {
        if ip != p {
            notes.push(format!(
                "scraped plan {p} differs from idol card {id}'s {ip}; using {ip}"
            ));
        }
    }
    let plan = master_plan.or(scraped_plan)?;
    Some(InferredMemoryPlan {
        idol_card_id: inv.idol_card_id.clone(),
        idol_name: inv.idol_name.clone(),
        plan,
        notes,
    })
}

/// Resolve one scraped memory. Its idol card and plan are inferred via
/// [`infer_memory_idol_and_plan`] (unique signature card → unanimous plan-exclusive cards →
/// scraped `idol_card_id` master plan → scraped `plan`); `None` without any resolvable plan.
pub fn resolve_memory(
    cats: &LoadoutCatalogs,
    customs: Option<&CustomCatalog>,
    rules_cards: &BTreeMap<String, Card>,
    idols: &BTreeMap<String, IdolPlanInfo>,
    inv: &InvMemory,
    fallback_idx: u32,
) -> Option<OwnedMemory> {
    let inferred = infer_memory_idol_and_plan(cats, idols, inv)?;
    let mut notes = inferred.notes;
    let plan = inferred.plan;
    let pick = inv
        .cards
        .iter()
        .find(|c| c.produce == Some(true))
        .or_else(|| inv.cards.first());
    let card = pick.and_then(|c| {
        let base = c
            .id
            .as_deref()
            .and_then(|id| cats.cards.name_of(id))
            .map(str::to_string)
            .or_else(|| c.name.as_deref().map(|n| n.trim_end_matches(['+', '＋']).to_string()))?;
        let named_up = c.name.as_deref().is_some_and(|n| n.ends_with('+') || n.ends_with('＋'));
        let upgraded = c.upgraded.unwrap_or(named_up);
        let name = if upgraded { format!("{base}+") } else { base.clone() };
        let name = if rules_cards.contains_key(&name) {
            name
        } else if rules_cards.contains_key(&base) {
            notes.push(format!("{name} not in the rules DB; using {base}"));
            base.clone()
        } else {
            notes.push(format!("card {name} not in the rules DB; memory brings no card"));
            return None;
        };
        let (custom_picks, custom_labels) = match c.custom.as_ref() {
            Some(Value::Bool(true)) => {
                notes.push(format!("{name}: customised but options unknown; taken as not customised"));
                (Vec::new(), Vec::new())
            }
            Some(v) => custom_picks(customs, &name, v),
            None => (Vec::new(), Vec::new()),
        };
        Some(MemoryCard {
            id: c.id.clone().or_else(|| cats.cards.id_by_name.get(&base).cloned()),
            name,
            custom_picks,
            custom_labels,
            after_midterm: inv.phase.as_deref() == Some("EndAuditionMid"),
        })
    });
    let mut abilities = Vec::new();
    let mut ability_texts = Vec::new();
    for a in &inv.abilities {
        match cats.ability(a.id.as_deref(), a.text.as_deref()) {
            Some(m) => {
                abilities.push(m.id.clone());
                ability_texts.push(m.name.clone());
            }
            None => notes.push(format!(
                "ability {} unresolved; ignored",
                a.text.as_deref().or(a.id.as_deref()).unwrap_or("?")
            )),
        }
    }
    Some(OwnedMemory {
        idx: inv.idx.unwrap_or(fallback_idx),
        idol_card_id: inferred.idol_card_id,
        idol_name: inferred.idol_name,
        plan,
        rank: inv.rank.clone(),
        card,
        abilities,
        ability_texts,
        notes,
    })
}

// ───────────────────────────── loadout building ─────────────────────────────

/// Account-wide / idol-training bonuses applied on top of idol base + support cards + memories.
///
/// Live observed values (verified across archived Agitato runs and live Hakusen runs):
/// +25/+45/+50 initial Vo/Da/Vi, +4.0%/+4.0%/+0.0% Vo/Da/Vi growth, +8 max stamina, +30 initial P.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct AccountBonus {
    pub initial_stats: StatInts,
    pub para_bonus_pct: StatMap,
    pub bonus_max_stamina: i32,
    pub initial_p_points: i32,
}

impl AccountBonus {
    /// Zero bonus (raw idol + supports + memories only; for pure unit tests or explicit opt-out).
    pub const fn none() -> Self {
        Self {
            initial_stats: StatInts { vo: 0, da: 0, vi: 0 },
            para_bonus_pct: StatMap { vo: 0.0, da: 0.0, vi: 0.0 },
            bonus_max_stamina: 0,
            initial_p_points: 0,
        }
    }

    /// Observed live account / idol-training bonuses.
    pub const fn live_default() -> Self {
        Self {
            initial_stats: StatInts { vo: 25, da: 45, vi: 50 },
            para_bonus_pct: StatMap { vo: 4.0, da: 4.0, vi: 0.0 },
            bonus_max_stamina: 8,
            initial_p_points: 30,
        }
    }

    /// Apply these bonuses to a freshly built `SupportLoadout`.
    pub fn apply(&self, mut s: SupportLoadout) -> SupportLoadout {
        s.initial_stats.vo += self.initial_stats.vo;
        s.initial_stats.da += self.initial_stats.da;
        s.initial_stats.vi += self.initial_stats.vi;
        s.para_bonus_pct.vo += self.para_bonus_pct.vo;
        s.para_bonus_pct.da += self.para_bonus_pct.da;
        s.para_bonus_pct.vi += self.para_bonus_pct.vi;
        s.bonus_max_stamina += self.bonus_max_stamina;
        s.initial_p_points += self.initial_p_points;
        s
    }
}

impl Default for AccountBonus {
    fn default() -> Self {
        Self::live_default()
    }
}

/// Saved loadout JSON schema (compatible with both `SearchReport` output and plain `LoadoutSpec`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SavedLoadoutFile {
    #[serde(default)]
    pub idol: Option<String>,
    #[serde(default)]
    pub plan: Option<String>,
    #[serde(default)]
    pub supports: Vec<OwnedSupport>,
    #[serde(default)]
    pub rental_support: Option<OwnedSupport>,
    #[serde(default)]
    pub memories: Vec<OwnedMemory>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_weights: Option<PlanWeights>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub battle_policy: Option<BattlePolicyMode>,
}

/// Parse a CLI rental support spec `<id>[:level[:limit_break]]` against the support catalog.
/// Defaults to max level (`u32::MAX`, clamped to the limit-break cap) and `limit_break = 4`.
pub fn parse_rental_support(cats: &LoadoutCatalogs, spec: &str) -> Result<OwnedSupport, ProduceError> {
    let mut it = spec.split(':');
    let id = it.next().unwrap_or("").trim().to_string();
    let level = match it.next() {
        Some(x) if !x.is_empty() => Some(x.parse::<u32>().map_err(|e| {
            ProduceError::InvalidConfig(format!("invalid rental level `{x}` in `{spec}`: {e}"))
        })?),
        _ => None,
    };
    let lb = match it.next() {
        Some(x) if !x.is_empty() => Some(x.parse::<u32>().map_err(|e| {
            ProduceError::InvalidConfig(format!("invalid rental limit_break `{x}` in `{spec}`: {e}"))
        })?),
        _ => None,
    };
    resolve_support(
        cats,
        &InvSupport {
            id: Some(id.clone()),
            level: level.or(Some(u32::MAX)),
            limit_break: lb.or(Some(4)),
            ..Default::default()
        },
    )
    .ok_or_else(|| ProduceError::InvalidConfig(format!("rental support `{id}` not in supports.json")))
}

/// Parse a saved loadout JSON string (`SearchReport` or `LoadoutSpec`), returning both
/// the built [`SupportLoadout`] and the parsed [`SavedLoadoutFile`] metadata (including
/// optional per-loadout `plan_weights` and `battle_policy`).
pub fn load_saved_loadout_json_file(
    json: &str,
    cats: &LoadoutCatalogs,
    plan: &str,
    rental_override: Option<&OwnedSupport>,
    account: AccountBonus,
) -> Result<(SupportLoadout, SavedLoadoutFile), ProduceError> {
    let saved: SavedLoadoutFile = serde_json::from_str(json).map_err(|e| {
        ProduceError::InvalidConfig(format!("failed to parse loadout JSON: {e}"))
    })?;
    let mut supports = saved.supports.clone();
    if let Some(r) = rental_override.or(saved.rental_support.as_ref()) {
        supports.push(r.clone());
    }
    let spec = LoadoutSpec {
        supports,
        memories: saved.memories.clone(),
    };
    let loadout = build_loadout_with_account(cats, &spec, plan, account)?;
    Ok((loadout, saved))
}

/// Parse a saved loadout JSON string (`SearchReport` or `LoadoutSpec`) and build a [`SupportLoadout`].
/// If `rental_override` is `Some`, it attaches/replaces the JSON's `rental_support`.
pub fn load_saved_loadout_json(
    json: &str,
    cats: &LoadoutCatalogs,
    plan: &str,
    rental_override: Option<&OwnedSupport>,
    account: AccountBonus,
) -> Result<SupportLoadout, ProduceError> {
    load_saved_loadout_json_file(json, cats, plan, rental_override, account).map(|(lo, _)| lo)
}

/// Load a saved loadout JSON (`SearchReport` or `LoadoutSpec`), returning both the built
/// [`SupportLoadout`] and the parsed [`SavedLoadoutFile`] metadata.
pub fn load_saved_loadout_file(
    path: impl AsRef<Path>,
    cats: &LoadoutCatalogs,
    plan: &str,
    rental_override: Option<&OwnedSupport>,
    account: AccountBonus,
) -> Result<(SupportLoadout, SavedLoadoutFile), ProduceError> {
    let p = path.as_ref();
    let text = fs::read_to_string(p).map_err(|e| {
        ProduceError::InvalidConfig(format!("failed to read loadout {}: {e}", p.display()))
    })?;
    load_saved_loadout_json_file(&text, cats, plan, rental_override, account).map_err(|e| match e {
        ProduceError::InvalidConfig(msg) if msg.starts_with("failed to parse loadout JSON:") => {
            ProduceError::InvalidConfig(msg.replacen(
                "failed to parse loadout JSON:",
                &format!("failed to parse loadout {}:", p.display()),
                1,
            ))
        }
        other => other,
    })
}

/// Load a saved loadout JSON (`SearchReport` or `LoadoutSpec`) and build a [`SupportLoadout`].
/// If `rental_override` is `Some`, it attaches/replaces the file's `rental_support`.
pub fn load_saved_loadout(
    path: impl AsRef<Path>,
    cats: &LoadoutCatalogs,
    plan: &str,
    rental_override: Option<&OwnedSupport>,
    account: AccountBonus,
) -> Result<SupportLoadout, ProduceError> {
    load_saved_loadout_file(path, cats, plan, rental_override, account).map(|(lo, _)| lo)
}

/// Attach a rental support card to an existing preset [`SupportLoadout`] without adding
/// account bonuses a second time.
pub fn attach_rental_to_loadout(
    cats: &LoadoutCatalogs,
    base: &mut SupportLoadout,
    rental: &OwnedSupport,
    plan: &str,
) -> Result<(), ProduceError> {
    let spec = LoadoutSpec {
        supports: vec![rental.clone()],
        memories: Vec::new(),
    };
    let extra = build_loadout_with_account(cats, &spec, plan, AccountBonus::none())?;
    base.initial_stats.vo += extra.initial_stats.vo;
    base.initial_stats.da += extra.initial_stats.da;
    base.initial_stats.vi += extra.initial_stats.vi;
    base.initial_p_points += extra.initial_p_points;
    base.bonus_max_stamina += extra.bonus_max_stamina;
    base.para_bonus_pct.vo += extra.para_bonus_pct.vo;
    base.para_bonus_pct.da += extra.para_bonus_pct.da;
    base.para_bonus_pct.vi += extra.para_bonus_pct.vi;
    if let Some(extra_sp) = extra.sp_rate_by_stat {
        let base_sp = base
            .sp_rate_by_stat
            .get_or_insert(StatMap::uniform(base.sp_rate_bonus_pct));
        base_sp.vo += extra_sp.vo;
        base_sp.da += extra_sp.da;
        base_sp.vi += extra_sp.vi;
    }
    base.battle_upgrades.extend(extra.battle_upgrades);
    base.triggers.extend(extra.triggers);
    base.events.extend(extra.events);
    base.drink_discount_pct += extra.drink_discount_pct;
    base.notes.extend(extra.notes);
    Ok(())
}

/// A concrete formation: own support cards (plus an optional rental) and memories.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LoadoutSpec {
    pub supports: Vec<OwnedSupport>,
    pub memories: Vec<OwnedMemory>,
}

fn base_loadout() -> SupportLoadout {
    SupportLoadout {
        initial_stats: StatInts::new(0, 0, 0),
        initial_p_points: 0,
        bonus_max_stamina: 0,
        sp_rate_bonus_pct: 0.0,
        para_bonus_pct: StatMap::uniform(0.0),
        memory_cards: Vec::new(),
        support_items: Vec::new(),
        signature_item_upgraded: false,
        sp_rate_by_stat: Some(StatMap::uniform(0.0)),
        battle_upgrades: Vec::new(),
        triggers: Vec::new(),
        events: Vec::new(),
        battle_enchants: Vec::new(),
        memory_customs: BTreeMap::new(),
        memory_cards_after_midterm: Vec::new(),
        drink_discount_pct: 0.0,
        notes: Vec::new(),
    }
}

fn add_stat_i(s: &mut StatInts, idx: usize, v: i32) {
    match idx {
        0 => s.vo += v,
        1 => s.da += v,
        _ => s.vi += v,
    }
}

fn add_stat_f(s: &mut StatMap, idx: usize, v: f64) {
    match idx {
        0 => s.vo += v,
        1 => s.da += v,
        _ => s.vi += v,
    }
}

fn effect_stat_idx(kind: &str) -> Option<usize> {
    if kind.starts_with("Vocal") {
        Some(0)
    } else if kind.starts_with("Dance") {
        Some(1)
    } else if kind.starts_with("Visual") {
        Some(2)
    } else {
        None
    }
}

/// Apply one support skill / memory ability (at its resolved level) to the loadout.
/// Returns a note when the effect is not modeled.
fn apply_skill(
    out: &mut SupportLoadout,
    source: &str,
    trigger: &str,
    lv: &MasterSkillLevel,
    rate_permil: i64,
    per_support: &mut (f64, f64, f64, f64),
) -> Option<String> {
    let e = &lv.effect;
    let v = e.min;
    let rate = if rate_permil > 0 {
        rate_permil as f64 / 1000.0
    } else {
        1.0
    };
    if trigger.starts_with("produce_start") || trigger.starts_with("start_shop-no_description") {
        match e.kind.as_str() {
            k if k.ends_with("GrowthRateAddition") => {
                add_stat_f(&mut out.para_bonus_pct, effect_stat_idx(k)?, v as f64 / 10.0)
            }
            "VocalAddition" | "DanceAddition" | "VisualAddition" => {
                add_stat_i(&mut out.initial_stats, effect_stat_idx(&e.kind)?, v as i32)
            }
            "ProducePointAdditionDisableTrigger" | "ProducePointAddition" => {
                out.initial_p_points += v as i32
            }
            "MaxStaminaAddition" => out.bonus_max_stamina += v as i32,
            "LessonSpChangeRatePermilAddition" => {
                let m = out.sp_rate_by_stat.get_or_insert(StatMap::uniform(0.0));
                for i in 0..3 {
                    add_stat_f(m, i, v as f64 / 10.0);
                }
            }
            k if k.starts_with("Lesson") && k.ends_with("SpChangeRatePermilAddition") => {
                let idx = effect_stat_idx(&k["Lesson".len()..])?;
                let m = out.sp_rate_by_stat.get_or_insert(StatMap::uniform(0.0));
                add_stat_f(m, idx, v as f64 / 10.0);
            }
            "SupportCardEventParameterAdditionValueUp" => per_support.0 += v as f64 / 1000.0,
            "SupportCardEventProducePointAdditionValueUp" => per_support.1 += v as f64 / 1000.0,
            "SupportCardEventStaminaRecoverUp" => per_support.2 += v as f64 / 1000.0,
            "SupportCardProduceCardUpgradeProbabilityUp" => per_support.3 += v as f64 / 1000.0,
            "ShopProduceDrinkPriceDiscountMultiple" => out.drink_discount_pct += v as f64 / 10.0,
            _ => return Some(format!("{source}: {} not modeled", lv.text)),
        }
        return None;
    }
    let Some((on, deck_min, owned_min)) = parse_trigger_id(trigger) else {
        return Some(format!("{source}: trigger {trigger} not modeled ({})", lv.text));
    };
    let mut t = MapTrigger::new(source.to_string(), lv.text.clone(), on);
    t.rate = rate;
    t.max_count = lv.count.max(0) as u32;
    t.deck_min = deck_min;
    t.owned_min = owned_min;
    match e.kind.as_str() {
        "VocalAddition" | "DanceAddition" | "VisualAddition" => {
            t.gains[effect_stat_idx(&e.kind)?] = v as i32
        }
        "StaminaRecoverFix" => t.stamina = v as i32,
        "ProducePointAddition" => t.p_points = v as i32,
        "LessonPresentProducePointUp" => t.p_point_pct = v as f64 / 10.0,
        _ => return Some(format!("{source}: {} not modeled", lv.text)),
    }
    out.triggers.push(t);
    None
}

fn event_effects(cats: &LoadoutCatalogs, ev: &MasterSupportEvent) -> (Vec<EventEffect>, Vec<String>) {
    let mut out = Vec::new();
    let mut notes = Vec::new();
    for e in &ev.effects {
        match e.kind.as_str() {
            k @ ("VocalAddition" | "DanceAddition" | "VisualAddition") => out.push(EventEffect::Stat {
                idx: effect_stat_idx(k).unwrap_or(2),
                amount: e.min as i32,
            }),
            "ProducePointAddition" => out.push(EventEffect::PPoints { amount: e.min as i32 }),
            "StaminaRecoverFix" => out.push(EventEffect::Stamina { amount: e.min as i32 }),
            "ProduceReward" => {
                for r in &e.rewards {
                    let name = if r.name.is_empty() {
                        cats.cards.name_of(&r.id).unwrap_or_default().to_string()
                    } else {
                        r.name.clone()
                    };
                    match r.kind.as_str() {
                        "producecard" => out.push(EventEffect::Card { name }),
                        "produceitem" => out.push(EventEffect::Item { name }),
                        "producedrink" => out.push(EventEffect::Drink { name }),
                        other => notes.push(format!("reward kind {other} not modeled")),
                    }
                }
            }
            "ProduceCardUpgrade" => out.push(EventEffect::Upgrade {
                select: ev.text.contains("選択"),
            }),
            "ProduceCardChange" => out.push(EventEffect::ChangeStarter),
            "ProduceCardDelete" => {
                if e.search.contains("trouble") {
                    out.push(EventEffect::DeleteTrouble)
                } else if e.search == "p_card_search-deck_all" || e.search.is_empty() {
                    out.push(EventEffect::DeleteSelect)
                } else {
                    notes.push(format!("delete search {} not modeled ({})", e.search, ev.text))
                }
            }
            other => notes.push(format!("event effect {other} not modeled ({})", ev.text)),
        }
    }
    (out, notes)
}

/// Build the simulator loadout of `spec` for an idol of `plan`, applying the default live
/// [`AccountBonus`]. Every support card and memory must pass [`plan_allows`]; a wrong-plan
/// entry is an error, never silently used.
///
/// Use [`build_loadout_with_account`] with [`AccountBonus::none()`] for raw-base math without
/// account/idol-training bonuses.
pub fn build_loadout(
    cats: &LoadoutCatalogs,
    spec: &LoadoutSpec,
    plan: &str,
) -> Result<SupportLoadout, ProduceError> {
    build_loadout_with_account(cats, spec, plan, AccountBonus::default())
}

/// Build the simulator loadout of `spec` for an idol of `plan` with an explicit [`AccountBonus`].
pub fn build_loadout_with_account(
    cats: &LoadoutCatalogs,
    spec: &LoadoutSpec,
    plan: &str,
    account: AccountBonus,
) -> Result<SupportLoadout, ProduceError> {
    let mut out = base_loadout();
    let mut seen = HashSet::new();
    for s in &spec.supports {
        if !seen.insert(s.id.clone()) {
            return Err(ProduceError::InvalidConfig(format!(
                "support {} equipped twice",
                s.id
            )));
        }
        let m = cats.supports.get(&s.id).ok_or_else(|| {
            ProduceError::InvalidConfig(format!("support {} not in supports.json", s.id))
        })?;
        if !plan_allows(plan, &m.plan) {
            return Err(ProduceError::InvalidConfig(format!(
                "support {} {} is {} (idol plan {plan})",
                m.id, m.name, m.plan
            )));
        }
        let source = format!("support:{}", m.id);
        let mut per = (0.0, 0.0, 0.0, 0.0);
        for sk in &m.skills {
            if let Some(lv) = sk.level_for(s.level) {
                if let Some(n) = apply_skill(&mut out, &source, &sk.trigger, lv, lv.rate_permil, &mut per) {
                    out.notes.push(n);
                }
            }
        }
        out.battle_upgrades.push(BattleUpgradeSpec {
            source: source.clone(),
            permil: ((m.upgrade_permil.max(0) as f64) * (1.0 + per.3)).floor() as u32,
            stat: ["vo", "da", "vi"].iter().position(|k| *k == m.kind),
        });
        let mut events: Vec<&MasterSupportEvent> =
            m.events.iter().filter(|e| e.card_level <= s.level).collect();
        events.sort_by_key(|e| e.number);
        for ev in events {
            let (effects, notes) = event_effects(cats, ev);
            out.notes.extend(notes.into_iter().map(|n| format!("{source}: {n}")));
            if effects.is_empty() {
                continue;
            }
            out.events.push(SupportEventSpec {
                source: source.clone(),
                number: ev.number,
                text: ev.text.clone(),
                effects,
                param_up: per.0,
                p_point_up: per.1,
                stamina_up: per.2,
            });
        }
    }

    for mem in &spec.memories {
        if !plan_allows(plan, &mem.plan) {
            return Err(ProduceError::InvalidConfig(format!(
                "memory #{} is {} (idol plan {plan})",
                mem.idx, mem.plan
            )));
        }
        let source = format!("memory:{}", mem.idx);
        if let Some(c) = &mem.card {
            if c.after_midterm {
                out.memory_cards_after_midterm.push(c.name.clone());
            } else {
                out.memory_cards.push(c.name.clone());
            }
            if !c.custom_picks.is_empty() {
                out.memory_customs.insert(c.name.clone(), c.custom_picks.clone());
            }
        }
        let mut per = (0.0, 0.0, 0.0, 0.0);
        for aid in &mem.abilities {
            let Some(a) = cats.abilities.get(aid) else {
                continue;
            };
            if !a.active_in_hajime() {
                continue;
            }
            if a.effect.kind == "ExamStatusEnchant" {
                if !plan_allows(plan, &a.plan) {
                    continue;
                }
                let at = if let Some(lesson) = a.trigger.strip_prefix("start_lesson-") {
                    EnchantAt::Lesson {
                        stat: ["vocal", "dance", "visual"].iter().position(|s| lesson.contains(s)),
                        sp_only: lesson.ends_with("_sp"),
                    }
                } else if a.trigger.starts_with("start_audition") {
                    EnchantAt::Exam {
                        kind: if a.trigger.contains("final") {
                            Some("final".into())
                        } else if a.trigger.contains("mid") {
                            Some("midterm".into())
                        } else {
                            None
                        },
                    }
                } else {
                    out.notes.push(format!("{source}: {} not modeled", a.name));
                    continue;
                };
                let effects = parse_enchant_effects(&a.name);
                if effects.is_empty() {
                    out.notes.push(format!("{source}: {} not modeled", a.name));
                    continue;
                }
                out.battle_enchants.push(BattleEnchant {
                    source: source.clone(),
                    text: a.name.clone(),
                    at,
                    rate: if a.rate_permil > 0 {
                        a.rate_permil as f64 / 1000.0
                    } else {
                        1.0
                    },
                    effects,
                });
                continue;
            }
            let lv = MasterSkillLevel {
                skill_level: 1,
                card_level: 1,
                text: a.name.clone(),
                effect: a.effect.clone(),
                rate_permil: a.rate_permil,
                count: 0,
            };
            if let Some(n) = apply_skill(&mut out, &source, &a.trigger, &lv, a.rate_permil, &mut per) {
                out.notes.push(n);
            }
        }
    }
    Ok(account.apply(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture_cats() -> LoadoutCatalogs {
        let supports = r#"{"commit":"test","supports":[
          {"id":"s_card-3-9001","name":"テストSSR","rarity":"SSR","type":"vi","plan":"センス",
           "level_caps":[40,45,50,55,60],"max_level":60,"upgrade_permil":40,
           "skills":[
             {"skill_id":"a","kind":"パラメータボーナス+","trigger":"produce_start-no_description","levels":[
               {"skill_level":1,"card_level":1,"text":"ビジュアルパラメータボーナス+2.5%","effect":{"type":"VisualGrowthRateAddition","min":25,"max":25},"rate_permil":0,"count":1},
               {"skill_level":2,"card_level":40,"text":"ビジュアルパラメータボーナス+6.5%","effect":{"type":"VisualGrowthRateAddition","min":65,"max":65},"rate_permil":0,"count":1}]},
             {"skill_id":"b","kind":"初期パラメータ上昇","trigger":"produce_start-initial","levels":[
               {"skill_level":1,"card_level":1,"text":"初期ビジュアル上昇+20","effect":{"type":"VisualAddition","min":20,"max":20},"rate_permil":0,"count":1}]},
             {"skill_id":"c","kind":"SPレッスン発生率+","trigger":"produce_start-no_description","levels":[
               {"skill_level":1,"card_level":10,"text":"ビジュアルSPレッスン発生率+10.5%","effect":{"type":"LessonVisualSpChangeRatePermilAddition","min":105,"max":105},"rate_permil":0,"count":1}]},
             {"skill_id":"d","kind":"SPレッスン終了時パラメータ上昇","trigger":"end_lesson-lesson_visual_sp","levels":[
               {"skill_level":1,"card_level":10,"text":"ビジュアルSPレッスン終了時、ビジュアル上昇+13","effect":{"type":"VisualAddition","min":13,"max":13},"rate_permil":0,"count":0}]},
             {"skill_id":"e","kind":"","trigger":"produce_start-no_description","levels":[
               {"skill_level":1,"card_level":30,"text":"このサポートカードのイベントによるパラメータ上昇を100%増加","effect":{"type":"SupportCardEventParameterAdditionValueUp","min":1000,"max":1000},"rate_permil":0,"count":1}]},
             {"skill_id":"g","kind":"","trigger":"produce_start-no_description","levels":[
               {"skill_level":1,"card_level":2,"text":"このサポートカードのスキルカードサポート発生率を100%増加","effect":{"type":"SupportCardProduceCardUpgradeProbabilityUp","min":1000,"max":1000},"rate_permil":0,"count":1}]},
             {"skill_id":"f","kind":"好調効果のスキルカード獲得時パラメータ上昇","trigger":"get_produce_card-0000_0000-p_card_search-deck_all-effect_group-visible-exam_parameter_buff-000","levels":[
               {"skill_level":1,"card_level":1,"text":"好調効果のスキルカード獲得時、ビジュアル上昇+3","effect":{"type":"VisualAddition","min":3,"max":3},"rate_permil":0,"count":0}]}
           ],
           "events":[
             {"number":1,"card_level":1,"text":"魅惑のパフォーマンスを獲得","effects":[{"type":"ProduceReward","min":1,"max":1,"rewards":[{"kind":"producecard","id":"p_card-01-act-3_010","name":"魅惑のパフォーマンス"}]}]},
             {"number":2,"card_level":20,"text":"ビジュアル上昇+20","effects":[{"type":"VisualAddition","min":20,"max":20}]},
             {"number":3,"card_level":50,"text":"ランダムなスキルカードを強化","effects":[{"type":"ProduceCardUpgrade","min":1,"max":1,"search":"p_card_search-deck_all","pick":[1,1]}]}
           ]},
          {"id":"s_card-3-9002","name":"ロジックSSR","rarity":"SSR","type":"vo","plan":"ロジック","level_caps":[40,45,50,55,60],"max_level":60,"upgrade_permil":40,"skills":[],"events":[]},
          {"id":"s_card-2-9003","name":"フリーSR","rarity":"SR","type":"da","plan":"フリー","level_caps":[30,35,40,45,50],"max_level":50,"upgrade_permil":20,"skills":[],"events":[]}
        ]}"#;
        let memories = r#"{"commit":"test","abilities":[
          {"id":"ab-1","name":"【センス専用】ビジュアルレッスン開始時、60%の確率で好調3ターン","plan":"センス","rarity":"SSR","trigger":"start_lesson-lesson_visual","rate_permil":600,"effect":{"type":"ExamStatusEnchant","min":0,"max":0},"produce_group_ids":["produce_group-001"]},
          {"id":"ab-2","name":"ビジュアルパラメータボーナス+3%","plan":"フリー","rarity":"SSR","trigger":"produce_start-no_description","rate_permil":0,"effect":{"type":"VisualGrowthRateAddition","min":30,"max":30},"produce_group_ids":[]},
          {"id":"ab-3","name":"【センス専用】最終オーディション開始時、90%の確率で集中+1","plan":"センス","rarity":"SSR","trigger":"start_audition_final","rate_permil":900,"effect":{"type":"ExamStatusEnchant","min":0,"max":0},"produce_group_ids":["produce_group-002"]}
        ]}"#;
        let cards = r#"[
          {"id":"p_card-01-act-3_010","name":"魅惑のパフォーマンス","upgrade":0,"plan":"センス","type":"active","rarity":"SSR"},
          {"id":"p_card-01-act-3_010","name":"魅惑のパフォーマンス","upgrade":1,"plan":"センス","type":"active","rarity":"SSR"},
          {"id":"p_card-01-act-2_001","name":"シュプレヒコール","upgrade":0,"plan":"センス","type":"active","rarity":"SR"},
          {"id":"p_card-00-sup-2_025","name":"お姉ちゃんだもの！","upgrade":0,"plan":"フリー","type":"mental","rarity":"SR"},
          {"id":"p_card-01-act-0_001","name":"ステップの基本","upgrade":0,"plan":"センス","type":"active","rarity":"N"}
        ]"#;
        LoadoutCatalogs::from_json(supports, memories, cards).unwrap()
    }

    fn test_card(name: &str) -> Card {
        Card {
            name: name.into(),
            plan: "センス".into(),
            card_type: CardType::Active,
            rarity: "SR".into(),
            upgraded: name.ends_with('+'),
            cost: 0,
            direct: false,
            res_costs: vec![],
            conds: vec![],
            effects: vec![],
            once: false,
            unique: true,
            start_in_hand: false,
            lines: vec![],
            unknown: vec![],
            tags: Default::default(),
        }
    }

    fn owned(cats: &LoadoutCatalogs, id: &str, level: Option<u32>, lb: Option<u32>) -> OwnedSupport {
        resolve_support(
            cats,
            &InvSupport {
                id: Some(id.into()),
                level,
                limit_break: lb,
                ..Default::default()
            },
        )
        .unwrap()
    }

    #[test]
    fn plan_filter_is_hard() {
        assert!(plan_allows("センス", "センス"));
        assert!(plan_allows("センス", "フリー"));
        assert!(!plan_allows("センス", "ロジック"));
        assert!(!plan_allows("センス", ""));
        let cats = fixture_cats();
        let spec = LoadoutSpec {
            supports: vec![owned(&cats, "s_card-3-9002", Some(60), Some(4))],
            memories: vec![],
        };
        assert!(build_loadout(&cats, &spec, "センス").is_err());
        let spec = LoadoutSpec {
            supports: vec![owned(&cats, "s_card-2-9003", Some(50), Some(4))],
            memories: vec![],
        };
        assert!(build_loadout(&cats, &spec, "センス").is_ok());
        let mem = OwnedMemory {
            idx: 3,
            idol_card_id: None,
            idol_name: None,
            plan: "アノマリー".into(),
            rank: None,
            card: None,
            abilities: vec![],
            ability_texts: vec![],
            notes: vec![],
        };
        let spec = LoadoutSpec {
            supports: vec![],
            memories: vec![mem],
        };
        assert!(build_loadout(&cats, &spec, "センス").is_err());
    }

    #[test]
    fn support_levels_and_effects() {
        let cats = fixture_cats();
        // Level 60: all skills at top level, all 3 events (raw base without account bonus).
        let s = owned(&cats, "s_card-3-9001", Some(60), Some(4));
        let l = build_loadout_with_account(
            &cats,
            &LoadoutSpec { supports: vec![s], memories: vec![] },
            "センス",
            AccountBonus::none(),
        )
        .unwrap();
        assert!((l.para_bonus_pct.vi - 6.5).abs() < 1e-9);
        assert_eq!(l.initial_stats.vi, 20);
        assert!((l.sp_rate_by_stat.unwrap().vi - 10.5).abs() < 1e-9);
        assert_eq!(l.battle_upgrades.len(), 1);
        assert_eq!(l.battle_upgrades[0].permil, 80);
        assert_eq!(l.battle_upgrades[0].stat, Some(2));
        assert_eq!(l.events.len(), 3);
        assert!((l.events[1].param_up - 1.0).abs() < 1e-9);
        assert_eq!(l.triggers.len(), 2);
        assert!(matches!(
            l.triggers[0].on,
            TriggerKind::LessonEnd { stat: Some(2), sp: Some(true) }
        ));
        assert!(matches!(
            &l.triggers[1].on,
            TriggerKind::CardGet { filter: CardFilter::Group(g) } if g == "parameter_buff"
        ));
        // Level unknown → 1: only level-1 skills, event 1 only.
        let s = owned(&cats, "s_card-3-9001", None, None);
        assert_eq!(s.level, 1);
        let l = build_loadout_with_account(
            &cats,
            &LoadoutSpec { supports: vec![s], memories: vec![] },
            "センス",
            AccountBonus::none(),
        )
        .unwrap();
        assert!((l.para_bonus_pct.vi - 2.5).abs() < 1e-9);
        assert_eq!(l.events.len(), 1);
        assert!(l.sp_rate_by_stat.unwrap().vi.abs() < 1e-9);
        // Level above the limit-break cap is clamped.
        let s = owned(&cats, "s_card-3-9001", Some(60), Some(0));
        assert_eq!(s.level, 40);
        // Duplicate support is refused.
        let s = owned(&cats, "s_card-3-9001", Some(60), Some(4));
        assert!(build_loadout(
            &cats,
            &LoadoutSpec { supports: vec![s.clone(), s], memories: vec![] },
            "センス"
        )
        .is_err());
    }

    #[test]
    fn memory_resolution_and_abilities() {
        let cats = fixture_cats();
        let mut rules = BTreeMap::new();
        for n in ["シュプレヒコール", "シュプレヒコール+"] {
            rules.insert(n.to_string(), test_card(n));
        }
        let inv: InvMemory = serde_json::from_str(
            r#"{"idx":7,"idol_card_id":"i_card-kllj-3-000","idol_name":null,"plan":null,"rank":"SS",
                "stats":{"vo":null,"da":800,"vi":"1200"},
                "abilities":[{"id":null,"text":"ビジュアルパラメータボーナス+3%","level":null,"confidence":0.9},
                             {"id":"ab-1","text":null,"level":2,"confidence":0.8},
                             {"id":"ab-3","text":null,"level":1,"confidence":0.8},
                             {"id":null,"text":"読めない","level":null,"confidence":0.1}],
                "cards":[{"id":"p_card-01-act-2_001","name":null,"upgraded":true,"custom":null,"confidence":0.9},
                         {"id":null,"name":"魅惑のパフォーマンス","upgraded":null,"custom":null,"confidence":0.9}],
                "items":null,"locked":null,"confidence":0.8,"ocr":null}"#,
        )
        .unwrap();
        let mut idols = BTreeMap::new();
        idols.insert(
            "i_card-kllj-3-000".to_string(),
            IdolPlanInfo {
                id: "i_card-kllj-3-000".into(),
                full_name: "葛城リーリヤ【テスト】".into(),
                plan: "センス".into(),
                ..Default::default()
            },
        );
        let m = resolve_memory(&cats, None, &rules, &idols, &inv, 0).unwrap();
        assert_eq!(m.plan, "センス");
        assert_eq!(m.card.as_ref().unwrap().name, "シュプレヒコール+");
        assert_eq!(m.abilities, vec!["ab-2", "ab-1", "ab-3"]);
        assert!(m.notes.iter().any(|n| n.contains("読めない")));
        let l = build_loadout_with_account(
            &cats,
            &LoadoutSpec { supports: vec![], memories: vec![m] },
            "センス",
            AccountBonus::none(),
        )
        .unwrap();
        assert_eq!(l.memory_cards, vec!["シュプレヒコール+"]);
        assert!((l.para_bonus_pct.vi - 3.0).abs() < 1e-9);
        // ab-3 is NIA-only (produce_group-002): not active in 初.
        assert_eq!(l.battle_enchants.len(), 1);
        assert!((l.battle_enchants[0].rate - 0.6).abs() < 1e-9);
        assert_eq!(l.battle_enchants[0].effects, vec![gain(Resource::Good, 3.0)]);
        // A memory without a plan or idol card is not resolvable.
        let bare = InvMemory::default();
        assert!(resolve_memory(&cats, None, &rules, &BTreeMap::new(), &bare, 0).is_none());
    }

    #[test]
    fn memory_signature_card_overrides_wrong_default_r_idol() {
        let cards = r#"[
          {"id":"p_card-00-men-3_012","name":"テレビ出演","upgrade":0,"plan":"フリー","type":"mental","rarity":"SSR"},
          {"id":"p_card-02-ido-3_019","name":"もう怖くないから","upgrade":0,"plan":"ロジック","type":"active","rarity":"SSR"},
          {"id":"p_card-02-act-3_050","name":"輝くキミへ","upgrade":0,"plan":"ロジック","type":"active","rarity":"SSR"}
        ]"#;
        let cats = LoadoutCatalogs::from_json(
            r#"{"supports":[]}"#,
            r#"{"abilities":[]}"#,
            cards,
        )
        .unwrap();
        let mut idols = BTreeMap::new();
        idols.insert(
            "i_card-kllj-1-001".to_string(),
            IdolPlanInfo {
                id: "i_card-kllj-1-001".into(),
                full_name: "葛城リーリヤ【初心】".into(),
                plan: "センス".into(),
                signature_card_id: "p_card-01-ido-1_001".into(),
                signature_card_name: "初心のポーズ".into(),
                ..Default::default()
            },
        );
        idols.insert(
            "i_card-kllj-3-000".to_string(),
            IdolPlanInfo {
                id: "i_card-kllj-3-000".into(),
                full_name: "葛城リーリヤ【白線】".into(),
                plan: "ロジック".into(),
                signature_card_id: "p_card-02-ido-3_019".into(),
                signature_card_name: "もう怖くないから".into(),
                ..Default::default()
            },
        );
        let mut rules = BTreeMap::new();
        let mut tv = test_card("テレビ出演");
        tv.plan = "フリー".into();
        rules.insert("テレビ出演".to_string(), tv);

        let inv: InvMemory = serde_json::from_str(
            r#"{"idx":0,"idol_card_id":"i_card-kllj-1-001","idol_name":"葛城リーリヤ【初心】","plan":"センス",
                "cards":[
                  {"id":"p_card-00-men-3_012","name":"テレビ出演","upgraded":false,"produce":true},
                  {"id":"p_card-02-ido-3_019","name":"もう怖くないから+","upgraded":true},
                  {"id":"p_card-02-act-3_050","name":"輝くキミへ+","upgraded":true}
                ]}"#,
        )
        .unwrap();
        let m = resolve_memory(&cats, None, &rules, &idols, &inv, 0).unwrap();
        assert_eq!(m.idol_card_id.as_deref(), Some("i_card-kllj-3-000"));
        assert_eq!(m.idol_name.as_deref(), Some("葛城リーリヤ【白線】"));
        assert_eq!(m.plan, "ロジック");
        assert!(m.notes.iter().any(|n| n.contains("signature card")));

        // Also works when signature card has name only (id is null).
        let inv_name_only: InvMemory = serde_json::from_str(
            r#"{"idx":1,"idol_card_id":"i_card-kllj-1-001","idol_name":"葛城リーリヤ【初心】","plan":"センス",
                "cards":[
                  {"id":null,"name":"もう怖くないから+","upgraded":true}
                ]}"#,
        )
        .unwrap();
        let inf = infer_memory_idol_and_plan(&cats, &idols, &inv_name_only).unwrap();
        assert_eq!(inf.idol_card_id.as_deref(), Some("i_card-kllj-3-000"));
        assert_eq!(inf.idol_name.as_deref(), Some("葛城リーリヤ【白線】"));
        assert_eq!(inf.plan, "ロジック");
    }

    #[test]
    fn memory_plan_exclusive_cards_fallback_without_signature_card() {
        let cards = r#"[
          {"id":"p_card-00-men-3_012","name":"テレビ出演","upgrade":0,"plan":"フリー","type":"mental","rarity":"SSR"},
          {"id":"p_card-02-act-3_039","name":"届いて！","upgrade":0,"plan":"ロジック","type":"active","rarity":"SSR"},
          {"id":"p_card-01-act-2_001","name":"シュプレヒコール","upgrade":0,"plan":"センス","type":"active","rarity":"SR"}
        ]"#;
        let cats = LoadoutCatalogs::from_json(
            r#"{"supports":[]}"#,
            r#"{"abilities":[]}"#,
            cards,
        )
        .unwrap();
        let mut idols = BTreeMap::new();
        idols.insert(
            "i_card-shro-3-022".to_string(),
            IdolPlanInfo {
                id: "i_card-shro-3-022".into(),
                full_name: "篠澤広【め】".into(),
                plan: "アノマリー".into(),
                signature_card_id: "p_card-03-ido-3_099".into(),
                signature_card_name: "ダミー".into(),
                ..Default::default()
            },
        );
        let mut rules = BTreeMap::new();
        let mut reach = test_card("届いて！+");
        reach.plan = "ロジック".into();
        rules.insert("届いて！+".to_string(), reach);

        // No signature card, unanimous Logic exclusive card overrides wrong Anomaly portrait.
        let inv: InvMemory = serde_json::from_str(
            r#"{"idx":52,"idol_card_id":"i_card-shro-3-022","idol_name":"篠澤広【め】","plan":"アノマリー",
                "cards":[
                  {"id":"p_card-00-men-3_012","name":"テレビ出演","upgraded":false},
                  {"id":"p_card-02-act-3_039","name":"届いて！+","upgraded":true,"produce":true}
                ]}"#,
        )
        .unwrap();
        let m = resolve_memory(&cats, None, &rules, &idols, &inv, 52).unwrap();
        assert_eq!(m.plan, "ロジック");
        assert!(m.notes.iter().any(|n| n.contains("plan-exclusive cards")));

        // Mixed-plan cards (ambiguous) fall back to scraped idol_card_id -> master plan.
        let mixed: InvMemory = serde_json::from_str(
            r#"{"idx":53,"idol_card_id":"i_card-shro-3-022","idol_name":"篠澤広【め】","plan":"アノマリー",
                "cards":[
                  {"id":"p_card-02-act-3_039","name":"届いて！+","upgraded":true},
                  {"id":"p_card-01-act-2_001","name":"シュプレヒコール","upgraded":false}
                ]}"#,
        )
        .unwrap();
        let inf = infer_memory_idol_and_plan(&cats, &idols, &mixed).unwrap();
        assert_eq!(inf.plan, "アノマリー");
    }

    #[test]
    fn map_item_text_and_enchant_parsing() {
        let t = parse_map_item_text(
            "item:仲良しアルバム",
            "活動支給・差し入れ選択時、ボーカルが400以上の場合、ボーカル上昇+20・体力回復3（プロデュース中2回）",
        )
        .unwrap();
        assert_eq!(t.on, TriggerKind::Present);
        assert_eq!(t.stat_min, Some((0, 400)));
        assert_eq!(t.gains, [20, 0, 0]);
        assert_eq!(t.stamina, 3);
        assert_eq!(t.max_count, 2);
        let t = parse_map_item_text(
            "item:x",
            "好調効果のスキルカード獲得時、ダンスが200以上の場合、ランダムなPドリンク（SR以上）を獲得（プロデュース中4回）",
        )
        .unwrap();
        assert!(matches!(&t.on, TriggerKind::CardGet { filter: CardFilter::Group(g) } if g == "parameter_buff"));
        assert!(t.drink_sr_plus);
        let t = parse_map_item_text("item:y", "ビジュアルSPレッスン終了時、ビジュアル上昇+15").unwrap();
        assert_eq!(t.on, TriggerKind::LessonEnd { stat: Some(2), sp: Some(true) });
        assert!(parse_map_item_text("item:z", "ターン開始時、集中+4").is_none());
        assert_eq!(
            parse_enchant_effects("【センス専用】ダンスSPレッスン開始時、50%の確率で集中+1"),
            vec![gain(Resource::Focus, 1.0)]
        );
        assert!(matches!(
            parse_enchant_effects("ボーカルレッスン開始時、30%の確率で消費体力減少2ターン")[0],
            Effect::Buff { ref kind, turns: Some(2), .. } if kind == "half_cost"
        ));
    }

    #[test]
    fn offer_pool_ids() {
        assert!(is_offer_pool_id("p_card-01-act-3_010"));
        assert!(is_offer_pool_id("p_card-01-men-2_034"));
        assert!(!is_offer_pool_id("p_card-00-sup-2_025"));
        assert!(!is_offer_pool_id("p_card-01-ido-3_001"));
        assert!(!is_offer_pool_id("p_card-01-act-0_001"));
        assert!(!is_offer_pool_id("p_card-01-act-100_003"));
        let cats = fixture_cats();
        let pool = cats.cards.offer_pool_names();
        assert!(pool.contains("魅惑のパフォーマンス"));
        assert!(!pool.contains("お姉ちゃんだもの！"));
        assert!(!pool.contains("ステップの基本"));
    }

    #[test]
    fn account_bonus_applied_by_default_and_opt_out() {
        let cats = fixture_cats();
        let spec = LoadoutSpec::default();
        let with_acct = build_loadout(&cats, &spec, "センス").unwrap();
        assert_eq!(with_acct.initial_stats, StatInts::new(25, 45, 50));
        assert!((with_acct.para_bonus_pct.vo - 4.0).abs() < 1e-9);
        assert!((with_acct.para_bonus_pct.da - 4.0).abs() < 1e-9);
        assert!(with_acct.para_bonus_pct.vi.abs() < 1e-9);
        assert_eq!(with_acct.bonus_max_stamina, 8);
        assert_eq!(with_acct.initial_p_points, 30);

        let raw = build_loadout_with_account(&cats, &spec, "センス", AccountBonus::none()).unwrap();
        assert_eq!(raw.initial_stats, StatInts::new(0, 0, 0));
        assert!(raw.para_bonus_pct.vo.abs() < 1e-9);
        assert!(raw.para_bonus_pct.da.abs() < 1e-9);
        assert!(raw.para_bonus_pct.vi.abs() < 1e-9);
        assert_eq!(raw.bonus_max_stamina, 0);
        assert_eq!(raw.initial_p_points, 0);
    }

    #[test]
    fn saved_loadout_file_roundtrips_plan_weights_and_battle_policy() {
        let empty = SavedLoadoutFile::default();
        let empty_json = serde_json::to_string(&empty).unwrap();
        assert!(!empty_json.contains("plan_weights"));
        assert!(!empty_json.contains("battle_policy"));

        let custom = SavedLoadoutFile {
            idol: Some("idol_a".into()),
            plan: Some("センス".into()),
            plan_weights: Some(PlanWeights::sense()),
            battle_policy: Some(BattlePolicyMode::Heuristic),
            ..Default::default()
        };
        let raw = serde_json::to_string(&custom).unwrap();
        let rt: SavedLoadoutFile = serde_json::from_str(&raw).unwrap();
        assert_eq!(rt.plan_weights, Some(PlanWeights::sense()));
        assert_eq!(rt.battle_policy, Some(BattlePolicyMode::Heuristic));

        assert!(
            serde_json::from_str::<SavedLoadoutFile>(r#"{"battle_policy":"bogus"}"#).is_err(),
            "malformed battle_policy must fail closed"
        );
        assert!(
            serde_json::from_str::<SavedLoadoutFile>(r#"{"plan_weights":{"bogus":1.0}}"#).is_err(),
            "malformed plan_weights must fail closed"
        );
    }
}
