use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Deserializer, Serialize};

fn default_one_i32() -> i32 {
    1
}

fn default_one_f64() -> f64 {
    1.0
}

fn default_ge() -> CmpOp {
    CmpOp::Ge
}

fn is_one_i32(v: &i32) -> bool {
    *v == 1
}

fn is_one_f64(v: &f64) -> bool {
    (*v - 1.0).abs() < f64::EPSILON
}

fn is_zero_i32(v: &i32) -> bool {
    *v == 0
}

fn is_zero_f64(v: &f64) -> bool {
    *v == 0.0
}

fn is_false(v: &bool) -> bool {
    !*v
}

fn is_default_ge(v: &CmpOp) -> bool {
    *v == CmpOp::Ge
}

fn deserialize_null_default<'de, D, T>(deserializer: D) -> Result<T, D::Error>
where
    T: Default + Deserialize<'de>,
    D: Deserializer<'de>,
{
    let opt = Option::deserialize(deserializer)?;
    Ok(opt.unwrap_or_default())
}

/// Core mutable resources tracked on battle state.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Resource {
    Genki,
    Impression,
    Focus,
    Motivation,
    Good,
    Perfect,
    Fullpower,
    Stamina,
    Enthusiasm,
}

impl Resource {
    pub fn as_str(self) -> &'static str {
        match self {
            Resource::Genki => "genki",
            Resource::Impression => "impression",
            Resource::Focus => "focus",
            Resource::Motivation => "motivation",
            Resource::Good => "good",
            Resource::Perfect => "perfect",
            Resource::Fullpower => "fullpower",
            Resource::Stamina => "stamina",
            Resource::Enthusiasm => "enthusiasm",
        }
    }
}

/// Any readable numeric value on state, used by `ScorePct`, `Convert.src`, and `Cond::Res`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ValueSource {
    Genki,
    Impression,
    Focus,
    Motivation,
    Good,
    Perfect,
    Fullpower,
    Stamina,
    Enthusiasm,
    Score,
    FullpowerTotal,
    ConsumedGenki,
    ConsumedImpression,
    ConsumedStamina,
}

impl ValueSource {
    pub fn as_str(self) -> &'static str {
        match self {
            ValueSource::Genki => "genki",
            ValueSource::Impression => "impression",
            ValueSource::Focus => "focus",
            ValueSource::Motivation => "motivation",
            ValueSource::Good => "good",
            ValueSource::Perfect => "perfect",
            ValueSource::Fullpower => "fullpower",
            ValueSource::Stamina => "stamina",
            ValueSource::Enthusiasm => "enthusiasm",
            ValueSource::Score => "score",
            ValueSource::FullpowerTotal => "fullpower_total",
            ValueSource::ConsumedGenki => "consumed_genki",
            ValueSource::ConsumedImpression => "consumed_impression",
            ValueSource::ConsumedStamina => "consumed_stamina",
        }
    }
}

/// Stance (`指針`) kinds.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StanceKind {
    Strength,
    Preserve,
    Fullpower,
    Leisure,
}

impl StanceKind {
    pub fn as_str(self) -> &'static str {
        match self {
            StanceKind::Strength => "strength",
            StanceKind::Preserve => "preserve",
            StanceKind::Fullpower => "fullpower",
            StanceKind::Leisure => "leisure",
        }
    }
}

/// Skill card category.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CardType {
    #[default]
    Active,
    Mental,
    Trouble,
}

impl CardType {
    pub fn as_str(self) -> &'static str {
        match self {
            CardType::Active => "active",
            CardType::Mental => "mental",
            CardType::Trouble => "trouble",
        }
    }
}

/// Card-level boolean flags in `cards.json`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CardFlag {
    Once,
    Unique,
    StartInHand,
}

/// Turn criterion type (`ボーカル` / `ダンス` / `ビジュアル`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TurnType {
    Vo,
    Da,
    Vi,
}

impl TurnType {
    pub fn as_str(self) -> &'static str {
        match self {
            TurnType::Vo => "vo",
            TurnType::Da => "da",
            TurnType::Vi => "vi",
        }
    }
}

/// Comparison operator used in conditions (`res`, `stamina_pct`, `stance_count`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
pub enum CmpOp {
    #[default]
    #[serde(rename = ">=")]
    Ge,
    #[serde(rename = "<=")]
    Le,
    #[serde(rename = "==")]
    Eq,
    #[serde(rename = "<")]
    Lt,
    #[serde(rename = ">")]
    Gt,
}

impl CmpOp {
    pub fn eval_f64(self, lhs: f64, rhs: f64) -> bool {
        match self {
            CmpOp::Ge => lhs >= rhs,
            CmpOp::Le => lhs <= rhs,
            CmpOp::Eq => (lhs - rhs).abs() < 1e-9,
            CmpOp::Lt => lhs < rhs,
            CmpOp::Gt => lhs > rhs,
        }
    }

    pub fn as_text(self) -> &'static str {
        match self {
            CmpOp::Ge => ">=",
            CmpOp::Le => "<=",
            CmpOp::Eq => "=",
            CmpOp::Lt => "<",
            CmpOp::Gt => ">",
        }
    }
}

/// Event names fired by the engine and matched by `Trigger`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TriggerEvent {
    TurnStart,
    TurnDrawn,
    TurnEnd,
    #[serde(rename = "use")]
    Use,
    Used,
    EveryUse,
    Gain,
    GainCount,
    Skip,
    CostStamina,
    CostBuff,
    LoseStamina,
    Removed,
    StanceEnter,
    FullpowerEnd,
    StanceChange,
    #[serde(rename = "move")]
    Move,
    EveryTurns,
}

impl TriggerEvent {
    pub fn as_str(self) -> &'static str {
        match self {
            TriggerEvent::TurnStart => "turn_start",
            TriggerEvent::TurnDrawn => "turn_drawn",
            TriggerEvent::TurnEnd => "turn_end",
            TriggerEvent::Use => "use",
            TriggerEvent::Used => "used",
            TriggerEvent::EveryUse => "every_use",
            TriggerEvent::Gain => "gain",
            TriggerEvent::GainCount => "gain_count",
            TriggerEvent::Skip => "skip",
            TriggerEvent::CostStamina => "cost_stamina",
            TriggerEvent::CostBuff => "cost_buff",
            TriggerEvent::LoseStamina => "lose_stamina",
            TriggerEvent::Removed => "removed",
            TriggerEvent::StanceEnter => "stance_enter",
            TriggerEvent::FullpowerEnd => "fullpower_end",
            TriggerEvent::StanceChange => "stance_change",
            TriggerEvent::Move => "move",
            TriggerEvent::EveryTurns => "every_turns",
        }
    }
}

/// State predicate (`{"test": ...}`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "test", rename_all = "snake_case")]
pub enum Cond {
    Res {
        res: ValueSource,
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        #[serde(default)]
        value: f64,
    },
    Active {
        res: Resource,
    },
    Inactive {
        res: Resource,
    },
    StaminaPct {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        #[serde(default)]
        value: f64,
    },
    Stance {
        name: StanceKind,
        #[serde(default, skip_serializing_if = "is_zero_i32")]
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    AnyStance {
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    TurnGe {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    TurnsLeftLe {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    LastTurn {
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    TurnEq {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    TroubleGe {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    PileTroubleGe {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    RemovedGe {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    RemovedRarity {
        name: String,
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    DeckRarityGe {
        name: String,
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    DebuffCount {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    PileGe {
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    StanceCount {
        name: StanceKind,
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    StanceChanges {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    ClearPctLe {
        value: f64,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    FullpowerTotalGe {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    HandNamedGe {
        name: String,
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    HandTroubleGe {
        #[serde(default = "default_ge", skip_serializing_if = "is_default_ge")]
        op: CmpOp,
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    LastType {
        name: CardType,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    TurnType {
        name: TurnType,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    Buff {
        name: String,
        #[serde(default, skip_serializing_if = "is_false")]
        negate: bool,
    },
    Never {},
}

/// Payload of a `trigger` rule (shared by `Effect::Trigger`, `Growth.event`, and `Replay.event`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TriggerData {
    pub event: TriggerEvent,
    #[serde(default)]
    pub then: Vec<Effect>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub filter: String,
    #[serde(default, skip_serializing_if = "is_zero_i32")]
    pub n: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub limit: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub turns: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cond: Option<Cond>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub until: Option<i32>,
    #[serde(default, skip_serializing_if = "is_false")]
    pub direct: bool,
}

/// Tagged wrapper matching `{"do": "trigger", ...}` inside `Growth` and `Replay`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "do", rename_all = "snake_case")]
pub enum TriggerRule {
    Trigger(TriggerData),
}

impl TriggerRule {
    pub fn data(&self) -> &TriggerData {
        match self {
            TriggerRule::Trigger(d) => d,
        }
    }
}

/// Payload of a `card_mod` rule (shared by `Effect::CardMod` and `Growth.mods`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CardModData {
    pub scope: String,
    pub field: String,
    pub delta: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub limit: Option<i32>,
}

/// Tagged wrapper matching `{"do": "card_mod", ...}` inside `Growth.mods`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "do", rename_all = "snake_case")]
pub enum CardModRule {
    CardMod(CardModData),
}

impl CardModRule {
    pub fn data(&self) -> &CardModData {
        match self {
            CardModRule::CardMod(d) => d,
        }
    }
}

/// Alias for `Effect` matching `rulelang.py` terminology.
pub type Rule = Effect;

/// Typed effect AST (`{"do": ...}`), mirroring every `Effect` dataclass in `server/gk/exam/effects.py`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "do", rename_all = "snake_case")]
pub enum Effect {
    Unknown {
        text: String,
    },
    Score {
        value: i32,
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        times: i32,
        #[serde(default = "default_one_f64", skip_serializing_if = "is_one_f64")]
        focus_mult: f64,
        #[serde(default = "default_one_f64", skip_serializing_if = "is_one_f64")]
        good_mult: f64,
        #[serde(default = "default_one_f64", skip_serializing_if = "is_one_f64")]
        enth_mult: f64,
        #[serde(default, skip_serializing_if = "is_zero_i32")]
        fp_pct: i32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        per_used: Option<(i32, i32)>,
    },
    ScorePct {
        res: ValueSource,
        pct: f64,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        per: String,
    },
    Gain {
        res: Resource,
        amount: f64,
        #[serde(default = "default_one_f64", skip_serializing_if = "is_one_f64")]
        mot_mult: f64,
        #[serde(default, skip_serializing_if = "is_false")]
        fixed: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        per_used: Option<(i32, i32)>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        turns: Option<i32>,
    },
    Consume {
        res: Resource,
        amount: i32,
    },
    SetRes {
        res: Resource,
        #[serde(default, skip_serializing_if = "is_zero_i32")]
        value: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        half: bool,
    },
    MulRes {
        res: Resource,
        factor: f64,
    },
    Convert {
        src: ValueSource,
        pct: f64,
        dst: Resource,
    },
    Heal {
        #[serde(default, skip_serializing_if = "is_zero_i32")]
        amount: i32,
        #[serde(default, skip_serializing_if = "is_zero_f64")]
        pct_max: f64,
    },
    LoseStamina {
        pct_max: f64,
    },
    Buff {
        kind: String,
        #[serde(default, skip_serializing_if = "is_zero_f64")]
        value: f64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        turns: Option<i32>,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        per: String,
    },
    Draw {
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        n: i32,
    },
    ExtraPlay {
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        n: i32,
    },
    ExtraTurn {
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        n: i32,
    },
    Stance {
        kind: StanceKind,
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        level: i32,
    },
    Zone {
        op: String,
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        n: i32,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        src: String,
        #[serde(rename = "where", default, skip_serializing_if = "String::is_empty")]
        where_: String,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        name: String,
    },
    CardMod(CardModData),
    RepeatNext {
        n: i32,
        #[serde(default, skip_serializing_if = "is_false")]
        active_only: bool,
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        uses: i32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        turns: Option<i32>,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        filter: String,
    },
    NextCost {
        value: i32,
        #[serde(default = "default_one_i32", skip_serializing_if = "is_one_i32")]
        uses: i32,
        #[serde(default, skip_serializing_if = "String::is_empty")]
        filter: String,
    },
    If {
        cond: Cond,
        then: Vec<Effect>,
    },
    Delayed {
        turns: i32,
        then: Vec<Effect>,
        #[serde(default, skip_serializing_if = "is_false")]
        at_end: bool,
    },
    Trigger(TriggerData),
    StageStart {
        then: Vec<Effect>,
    },
    Growth {
        event: TriggerRule,
        mods: Vec<CardModRule>,
    },
    Replay {
        event: TriggerRule,
        limit: i32,
        per_turn: i32,
    },
    // Card-level items (normally lifted out of `rules` by the compiler, kept for full AST parity)
    UseCond {
        cond: Cond,
    },
    ResCost {
        res: Resource,
        amount: i32,
    },
    StaminaCostLine {
        value: i32,
    },
    StartInHand {},
    OnceLine {},
}

/// Stamina and resource costs of a skill card.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Cost {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub stamina: i32,
    #[serde(default, skip_serializing_if = "is_false", deserialize_with = "deserialize_null_default")]
    pub direct: bool,
    #[serde(
        default,
        skip_serializing_if = "BTreeMap::is_empty",
        deserialize_with = "deserialize_null_default"
    )]
    pub resources: BTreeMap<Resource, i32>,
}

/// One entry in `rules/cards.json` (or `StageRules.custom`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct CardRule {
    /// Master ProduceCard.searchTag. Distinct from noDeckDuplication.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub search_tag: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub plan: String,
    #[serde(rename = "type", default, deserialize_with = "deserialize_null_default")]
    pub card_type: CardType,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rarity: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub upgraded: bool,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub cost: Cost,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub flags: Vec<CardFlag>,
    #[serde(
        default,
        skip_serializing_if = "Vec::is_empty",
        deserialize_with = "deserialize_null_default"
    )]
    pub use_if: Vec<Cond>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rules: Vec<Effect>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rule_text: Option<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub source_text: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub status: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub icon: Option<String>,
    /// For an OCR-alias key (`POW!`, `步`): the master name it stands for, the one canonical spelling.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub alias_of: Option<String>,
}

impl CardRule {
    pub fn has_flag(&self, flag: CardFlag) -> bool {
        self.flags.contains(&flag)
    }

    pub fn to_card(&self, name: impl Into<String>) -> Card {
        let unknown = collect_unknowns(&self.rules);
        let mut tags = collect_effect_tags(&self.rules);
        if self.search_tag == "idol-unique" {
            tags.insert(self.search_tag.clone());
        }
        Card {
            name: name.into(),
            plan: self.plan.clone(),
            card_type: self.card_type,
            rarity: self.rarity.clone(),
            upgraded: self.upgraded,
            cost: self.cost.stamina,
            direct: self.cost.direct,
            res_costs: self.cost.resources.iter().map(|(&r, &a)| (r, a)).collect(),
            conds: self.use_if.clone(),
            effects: self.rules.clone(),
            once: self.has_flag(CardFlag::Once),
            unique: self.has_flag(CardFlag::Unique),
            start_in_hand: self.has_flag(CardFlag::StartInHand),
            lines: self.source_text.clone(),
            unknown,
            tags,
        }
    }
}

/// Runtime-ready skill card (equivalent to `gk.exam.effects.Card`).
#[derive(Debug, Clone, PartialEq)]
pub struct Card {
    pub name: String,
    pub plan: String,
    pub card_type: CardType,
    pub rarity: String,
    pub upgraded: bool,
    pub cost: i32,
    pub direct: bool,
    pub res_costs: Vec<(Resource, i32)>,
    pub conds: Vec<Cond>,
    pub effects: Vec<Effect>,
    pub once: bool,
    pub unique: bool,
    pub start_in_hand: bool,
    pub lines: Vec<String>,
    pub unknown: Vec<String>,
    pub tags: BTreeSet<String>,
}

impl Card {
    pub fn parsed(&self) -> bool {
        self.unknown.is_empty()
    }

    pub fn source_text(&self) -> &[String] {
        &self.lines
    }
}

/// One entry in `rules/items.json`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ItemRule {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub plan: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rarity: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub upgraded: bool,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rules: Vec<Effect>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rule_text: Option<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub source_text: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub status: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub icon: Option<String>,
    /// For an OCR-alias key (`POW!`, `步`): the master name it stands for, the one canonical spelling.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub alias_of: Option<String>,
}

/// One entry in `rules/drinks.json`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct DrinkRule {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub plan: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rarity: String,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub rules: Vec<Effect>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rule_text: Option<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub source_text: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub status: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub icon: Option<String>,
    /// For an OCR-alias key (`POW!`, `步`): the master name it stands for, the one canonical spelling.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub alias_of: Option<String>,
}

impl DrinkRule {
    pub fn to_drink(&self, name: impl Into<String>) -> Drink {
        let unknown = collect_unknowns(&self.rules);
        Drink {
            name: name.into(),
            plan: self.plan.clone(),
            rarity: self.rarity.clone(),
            effects: self.rules.clone(),
            lines: self.source_text.clone(),
            unknown,
        }
    }
}

/// Runtime-ready P drink (equivalent to `gk.exam.effects.Drink`).
#[derive(Debug, Clone, PartialEq)]
pub struct Drink {
    pub name: String,
    pub plan: String,
    pub rarity: String,
    pub effects: Vec<Effect>,
    pub lines: Vec<String>,
    pub unknown: Vec<String>,
}

impl Drink {
    pub fn parsed(&self) -> bool {
        self.unknown.is_empty()
    }

    pub fn source_text(&self) -> &[String] {
        &self.lines
    }
}

/// An entry in `rules/overrides.json`: either a replacement `rules` list or a partial object patch.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum CardOverride {
    Rules(Vec<Effect>),
    Patch(CardOverridePatch),
}

/// Partial field patch in `rules/overrides.json` (comment fields like `_why` are ignored).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct CardOverridePatch {
    pub plan: Option<String>,
    #[serde(rename = "type")]
    pub card_type: Option<CardType>,
    pub rarity: Option<String>,
    pub upgraded: Option<bool>,
    pub cost: Option<Cost>,
    pub flags: Option<Vec<CardFlag>>,
    pub use_if: Option<Vec<Cond>>,
    pub rules: Option<Vec<Effect>>,
    pub source_text: Option<Vec<String>>,
    pub icon: Option<String>,
}

/// One turn entry in a stage config (`{"type": "vi", "mult": 2.0}`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnSpec {
    #[serde(rename = "type")]
    pub turn_type: TurnType,
    pub mult: f64,
}

/// Compiled `rules` section inside a stage config (`compiler.compile_stage`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct StageRules {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub events: BTreeMap<String, Vec<Effect>>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub event_text: BTreeMap<String, String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub items: Vec<Vec<Effect>>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub item_text: Vec<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub custom: BTreeMap<String, CardRule>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub partial: Vec<String>,
}

/// Parsed stage configuration (`data/road/stages/<key>.json` or emulator config).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct StageConfig {
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub idol: String,
    #[serde(default)]
    pub stage: u32,
    #[serde(default)]
    pub stamina: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_stamina: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pass_rank: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub from_turn: Option<usize>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub turns: Vec<TurnSpec>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub extra_draw: i32,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub deck: Vec<String>,
    #[serde(default, deserialize_with = "deserialize_null_default")]
    pub drinks: Vec<String>,
    #[serde(default, skip_serializing_if = "is_false")]
    pub is_lesson: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub clear_score: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub perfect_score: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rules: Option<StageRules>,
}

/// Walk an effect tree, descending into `If`, `Delayed`, `Trigger`, and `StageStart` bodies
/// (matches `effects._walk`).
pub fn walk_effects<'a>(effects: &'a [Effect], f: &mut impl FnMut(&'a Effect)) {
    for e in effects {
        f(e);
        match e {
            Effect::If { then, .. }
            | Effect::Delayed { then, .. }
            | Effect::StageStart { then } => walk_effects(then, f),
            Effect::Trigger(t) => walk_effects(&t.then, f),
            _ => {}
        }
    }
}

/// Collect effect family tags (matches `effects._effect_tags`).
pub fn collect_effect_tags(effects: &[Effect]) -> BTreeSet<String> {
    let mut tags = BTreeSet::new();
    walk_effects(effects, &mut |e| match e {
        Effect::Gain { res, .. } => {
            tags.insert(res.as_str().to_string());
        }
        Effect::Stance { kind, .. } => {
            tags.insert(kind.as_str().to_string());
        }
        Effect::Heal { .. } => {
            tags.insert("heal".to_string());
        }
        _ => {}
    });
    tags
}

/// Collect any unparsed `Unknown` text fragments (matches `effects.parse_card` / `rulelang.card_from_rule`).
pub fn collect_unknowns(effects: &[Effect]) -> Vec<String> {
    let mut out = Vec::new();
    walk_effects(effects, &mut |e| {
        if let Effect::Unknown { text } = e {
            out.push(text.clone());
        }
    });
    out
}
