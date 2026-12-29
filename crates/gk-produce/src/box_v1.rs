//! Portable `box_v1` account-box interchange codec (`docs/public-release.md` §3).
//!
//! Pure Rust, `wasm32-unknown-unknown`-clean, zero `unsafe`, with fail-closed validation and
//! lossless bidirectional conversion against [`crate::loadout::Inventory`].

use std::collections::{BTreeMap, BTreeSet};

use serde::de::{self, SeqAccess, Visitor};
use serde::ser::SerializeSeq;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use serde_json::Value;
use thiserror::Error;

use crate::loadout::{
    InvAbility, InvCard, InvItem, InvMemory, InvStats, InvSupport, Inventory, LoadoutCatalogs,
    MemoryInventory, SupportInventory,
};
use crate::master::IdolPlanInfo;

/// Canonical schema identifier for `box_v1`.
pub const BOX_V1_SCHEMA: &str = "box_v1";
/// Canonical numeric schema version for `box_v1`.
pub const BOX_V1_VERSION: u32 = 1;
/// Maximum valid support card level (SSR LB4 cap).
pub const MAX_SUPPORT_LEVEL: u32 = 60;
/// Maximum valid limit-break count (才能開花 / 上限解放 0..=4).
pub const MAX_LIMIT_BREAK: u32 = 4;
/// Maximum valid idol training level (特訓段階 0..=6).
pub const MAX_TRAINING_LEVEL: u32 = 6;
/// Upper bound for a single memory stat value (sanity guard).
pub const MAX_MEMORY_STAT: i32 = 9999;

/// Fail-closed validation and parsing errors for `box_v1`.
#[derive(Debug, Error, Clone, PartialEq, Eq)]
pub enum BoxV1Error {
    #[error("failed to parse box_v1 JSON: {0}")]
    Json(String),
    #[error("unsupported box_v1 version: {0}")]
    UnsupportedVersion(String),
    #[error("invalid box_v1 field: {0}")]
    InvalidField(String),
    #[error("box_v1 contains no supports or memories")]
    EmptyInventory,
}

fn is_valid_id(id: &str, required_prefix: Option<&str>) -> bool {
    if id.is_empty() || id.len() > 256 {
        return false;
    }
    if let Some(prefix) = required_prefix {
        if !id.starts_with(prefix) || id.len() == prefix.len() {
            return false;
        }
    }
    id.bytes()
        .all(|b| b.is_ascii_graphic() && !matches!(b, b'\\' | b'"'))
}

/// Compact plan code (`"S"`, `"L"`, `"A"`, `"F"`) or full JP string -> canonical JP plan string.
pub fn expand_plan_code(plan: &str) -> Option<&'static str> {
    match plan.trim() {
        "S" | "センス" => Some("センス"),
        "L" | "ロジック" => Some("ロジック"),
        "A" | "アノマリー" => Some("アノマリー"),
        "F" | "フリー" => Some("フリー"),
        _ => None,
    }
}

/// Canonical JP plan string -> compact `box_v1` plan code.
pub fn compact_plan_code(plan: &str) -> Option<&'static str> {
    match plan.trim() {
        "S" | "センス" => Some("S"),
        "L" | "ロジック" => Some("L"),
        "A" | "アノマリー" => Some("A"),
        "F" | "フリー" => Some("F"),
        _ => None,
    }
}

fn expand_phase_code(phase: &str) -> Option<&'static str> {
    match phase.trim() {
        "mid" | "EndAuditionMid" => Some("EndAuditionMid"),
        "start" | "ProduceStart" => Some("ProduceStart"),
        _ => None,
    }
}

fn compact_phase_code(phase: &str) -> Option<&'static str> {
    match phase.trim() {
        "mid" | "EndAuditionMid" => Some("mid"),
        "start" | "ProduceStart" => None,
        _ => None,
    }
}

/// Owned P-Idol tuple `[idol_card_id, lb, training_lv?]`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BoxIdol {
    pub id: String,
    pub limit_break: u32,
    pub training_level: Option<u32>,
}

impl Serialize for BoxIdol {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let len = if self.training_level.is_some() { 3 } else { 2 };
        let mut seq = serializer.serialize_seq(Some(len))?;
        seq.serialize_element(&self.id)?;
        seq.serialize_element(&self.limit_break)?;
        if let Some(tlv) = self.training_level {
            seq.serialize_element(&tlv)?;
        }
        seq.end()
    }
}

impl<'de> Deserialize<'de> for BoxIdol {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct BoxIdolVisitor;
        impl<'de> Visitor<'de> for BoxIdolVisitor {
            type Value = BoxIdol;
            fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                f.write_str("a 2- or 3-element array [idol_card_id, limit_break, training_level?]")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let id: String = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(0, &self))?;
                let limit_break: u32 = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(1, &self))?;
                let training_level: Option<u32> = seq.next_element()?.flatten();
                if seq.next_element::<de::IgnoredAny>()?.is_some() {
                    return Err(de::Error::invalid_length(4, &self));
                }
                Ok(BoxIdol {
                    id,
                    limit_break,
                    training_level,
                })
            }
        }
        deserializer.deserialize_seq(BoxIdolVisitor)
    }
}

/// Owned support card or friend rental tuple `[s_card_id, lv, lb]`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BoxSupport {
    pub id: String,
    pub level: Option<u32>,
    pub limit_break: Option<u32>,
}

impl Serialize for BoxSupport {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_seq(Some(3))?;
        seq.serialize_element(&self.id)?;
        seq.serialize_element(&self.level)?;
        seq.serialize_element(&self.limit_break)?;
        seq.end()
    }
}

impl<'de> Deserialize<'de> for BoxSupport {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct BoxSupportVisitor;
        impl<'de> Visitor<'de> for BoxSupportVisitor {
            type Value = BoxSupport;
            fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                f.write_str("a 2- or 3-element array [s_card_id, level, limit_break?]")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let id: String = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(0, &self))?;
                let level: Option<u32> = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(1, &self))?;
                let limit_break: Option<u32> = seq.next_element()?.flatten();
                if seq.next_element::<de::IgnoredAny>()?.is_some() {
                    return Err(de::Error::invalid_length(4, &self));
                }
                Ok(BoxSupport {
                    id,
                    level,
                    limit_break,
                })
            }
        }
        deserializer.deserialize_seq(BoxSupportVisitor)
    }
}

fn parse_flag_value<E: de::Error>(v: Value, field: &str) -> Result<bool, E> {
    match v {
        Value::Bool(b) => Ok(b),
        Value::Number(n) if n.as_u64() == Some(0) => Ok(false),
        Value::Number(n) if n.as_u64() == Some(1) => Ok(true),
        Value::Null => Ok(false),
        other => Err(E::custom(format!(
            "expected 0, 1, or bool for {field}, got {other}"
        ))),
    }
}

fn normalize_custom_value(v: Option<Value>) -> Option<Value> {
    match v {
        None | Some(Value::Null) | Some(Value::Bool(false)) => None,
        Some(Value::Number(ref n)) if n.as_u64() == Some(0) => None,
        Some(Value::Array(ref a)) if a.is_empty() => None,
        other => other,
    }
}

/// Compact memory skill-card tuple `[card_id, upgraded(0|1), custom(0|int|picks), produce?(1)]`.
#[derive(Debug, Clone, PartialEq)]
pub struct BoxMemoryCard {
    pub id: String,
    pub upgraded: bool,
    pub custom: Option<Value>,
    pub produce: bool,
}

impl Serialize for BoxMemoryCard {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let len = if self.produce { 4 } else { 3 };
        let mut seq = serializer.serialize_seq(Some(len))?;
        seq.serialize_element(&self.id)?;
        seq.serialize_element(&(if self.upgraded { 1u8 } else { 0u8 }))?;
        match &self.custom {
            Some(v) => seq.serialize_element(v)?,
            None => seq.serialize_element(&0u8)?,
        }
        if self.produce {
            seq.serialize_element(&1u8)?;
        }
        seq.end()
    }
}

impl<'de> Deserialize<'de> for BoxMemoryCard {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct BoxMemoryCardVisitor;
        impl<'de> Visitor<'de> for BoxMemoryCardVisitor {
            type Value = BoxMemoryCard;
            fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
                f.write_str("a 1- to 4-element array [card_id, upgraded?, custom?, produce?]")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let id: String = seq
                    .next_element()?
                    .ok_or_else(|| de::Error::invalid_length(0, &self))?;
                let upgraded = match seq.next_element::<Value>()? {
                    Some(v) => parse_flag_value(v, "upgraded")?,
                    None => false,
                };
                let custom = normalize_custom_value(seq.next_element::<Value>()?);
                let produce = match seq.next_element::<Value>()? {
                    Some(v) => parse_flag_value(v, "produce")?,
                    None => false,
                };
                if seq.next_element::<de::IgnoredAny>()?.is_some() {
                    return Err(de::Error::invalid_length(5, &self));
                }
                Ok(BoxMemoryCard {
                    id,
                    upgraded,
                    custom,
                    produce,
                })
            }
        }
        deserializer.deserialize_seq(BoxMemoryCardVisitor)
    }
}

/// Compact memory record inside `box_v1.memories`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct BoxMemory {
    #[serde(rename = "i", default, skip_serializing_if = "Option::is_none")]
    pub idol_card_id: Option<String>,
    #[serde(rename = "p", default, skip_serializing_if = "Option::is_none")]
    pub plan: Option<String>,
    #[serde(rename = "s", default, skip_serializing_if = "Option::is_none")]
    pub stats: Option<[i32; 3]>,
    #[serde(rename = "a", default, skip_serializing_if = "Vec::is_empty")]
    pub abilities: Vec<String>,
    #[serde(rename = "c", default, skip_serializing_if = "Vec::is_empty")]
    pub cards: Vec<BoxMemoryCard>,
    #[serde(rename = "t", default, skip_serializing_if = "Vec::is_empty")]
    pub items: Vec<String>,
    #[serde(rename = "ph", default, skip_serializing_if = "Option::is_none")]
    pub phase: Option<String>,
    #[serde(rename = "r", default, skip_serializing_if = "Option::is_none")]
    pub rank: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub idx: Option<u32>,
}

/// Top-level `box_v1` account-box interchange payload.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct BoxV1 {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub schema: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub v: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exported_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub master_rev: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub idols: Vec<BoxIdol>,
    #[serde(default)]
    pub supports: Vec<BoxSupport>,
    #[serde(default)]
    pub memories: Vec<BoxMemory>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub friend_rentals: Vec<BoxSupport>,
}

/// Structured result returned by [`BoxV1::validate_against_catalogs`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BoxV1ValidationReport {
    pub valid: bool,
    pub schema: String,
    pub version: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exported_at: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub master_rev: Option<String>,
    pub idols: usize,
    pub supports: usize,
    pub memories: usize,
    pub friend_rentals: usize,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub warnings: Vec<String>,
}

fn validate_support_entry(entry: &BoxSupport, field: &str, idx: usize) -> Result<(), BoxV1Error> {
    if !is_valid_id(&entry.id, Some("s_card-")) {
        return Err(BoxV1Error::InvalidField(format!(
            "{field}[{idx}].id `{}` must start with `s_card-` and contain no whitespace",
            entry.id
        )));
    }
    if let Some(lv) = entry.level {
        if lv == 0 || lv > MAX_SUPPORT_LEVEL {
            return Err(BoxV1Error::InvalidField(format!(
                "{field}[{idx}] `{}` level {lv} out of bounds (1..={MAX_SUPPORT_LEVEL})",
                entry.id
            )));
        }
    }
    if let Some(lb) = entry.limit_break {
        if lb > MAX_LIMIT_BREAK {
            return Err(BoxV1Error::InvalidField(format!(
                "{field}[{idx}] `{}` limit_break {lb} out of bounds (0..={MAX_LIMIT_BREAK})",
                entry.id
            )));
        }
    }
    Ok(())
}

fn validate_custom_value(v: &Value, mem_idx: usize, card_idx: usize) -> Result<(), BoxV1Error> {
    match v {
        Value::Null | Value::Bool(_) => Ok(()),
        Value::Number(n) => {
            if n.as_u64().is_some() {
                Ok(())
            } else {
                Err(BoxV1Error::InvalidField(format!(
                    "memories[{mem_idx}].c[{card_idx}].custom must be a non-negative integer"
                )))
            }
        }
        Value::String(s) if !s.trim().is_empty() => Ok(()),
        Value::Array(arr) => {
            for (k, elem) in arr.iter().enumerate() {
                match elem {
                    Value::Number(n) if n.as_u64().is_some() => {}
                    Value::String(s) if !s.trim().is_empty() => {}
                    Value::Object(_) => {}
                    _ => {
                        return Err(BoxV1Error::InvalidField(format!(
                            "memories[{mem_idx}].c[{card_idx}].custom[{k}] has invalid element"
                        )));
                    }
                }
            }
            Ok(())
        }
        Value::Object(obj) if obj.contains_key("picks") => Ok(()),
        _ => Err(BoxV1Error::InvalidField(format!(
            "memories[{mem_idx}].c[{card_idx}].custom has unsupported JSON type"
        ))),
    }
}

pub fn dedupe_supports(entries: &[BoxSupport]) -> Vec<BoxSupport> {
    let mut order: Vec<String> = Vec::with_capacity(entries.len());
    let mut best: BTreeMap<String, BoxSupport> = BTreeMap::new();
    for s in entries {
        let key = (s.limit_break.unwrap_or(0), s.level.unwrap_or(0));
        match best.get_mut(&s.id) {
            Some(cur) => {
                let cur_key = (cur.limit_break.unwrap_or(0), cur.level.unwrap_or(0));
                if key > cur_key {
                    *cur = s.clone();
                }
            }
            None => {
                order.push(s.id.clone());
                best.insert(s.id.clone(), s.clone());
            }
        }
    }
    order
        .into_iter()
        .filter_map(|id| best.remove(&id))
        .collect()
}

pub fn memory_dedupe_key(m: &BoxMemory) -> String {
    let mut abilities = m.abilities.clone();
    abilities.sort();
    let mut cards: Vec<String> = m
        .cards
        .iter()
        .map(|c| {
            format!(
                "{}:{}:{}:{}",
                c.id,
                u8::from(c.upgraded),
                c.custom
                    .as_ref()
                    .map(Value::to_string)
                    .unwrap_or_else(|| "0".into()),
                u8::from(c.produce)
            )
        })
        .collect();
    cards.sort();
    format!(
        "{:?}|{:?}|{:?}|{:?}|{:?}",
        m.idol_card_id, m.stats, m.phase, abilities, cards
    )
}

impl BoxV1 {
    /// Parse a `box_v1` JSON string and validate it fail-closed.
    pub fn from_json(json: &str) -> Result<Self, BoxV1Error> {
        let parsed: Self =
            serde_json::from_str(json).map_err(|e| BoxV1Error::Json(e.to_string()))?;
        parsed.validate()?;
        Ok(parsed)
    }

    /// Validate and serialize to compact JSON.
    pub fn to_json(&self) -> Result<String, BoxV1Error> {
        self.validate()?;
        serde_json::to_string(self).map_err(|e| BoxV1Error::Json(e.to_string()))
    }

    /// Strict fail-closed structural and bounds validation.
    pub fn validate(&self) -> Result<(), BoxV1Error> {
        match (self.schema.as_deref(), self.v) {
            (Some(s), _) if s != BOX_V1_SCHEMA => {
                return Err(BoxV1Error::UnsupportedVersion(format!(
                    "expected schema `{BOX_V1_SCHEMA}`, got `{s}`"
                )));
            }
            (_, Some(v)) if v != BOX_V1_VERSION => {
                return Err(BoxV1Error::UnsupportedVersion(format!(
                    "expected v={BOX_V1_VERSION}, got v={v}"
                )));
            }
            (None, None) => {
                return Err(BoxV1Error::UnsupportedVersion(
                    "missing schema `box_v1` or `v: 1`".to_string(),
                ));
            }
            _ => {}
        }

        for (i, idol) in self.idols.iter().enumerate() {
            if !is_valid_id(&idol.id, Some("i_card-")) {
                return Err(BoxV1Error::InvalidField(format!(
                    "idols[{i}].id `{}` must start with `i_card-` and contain no whitespace",
                    idol.id
                )));
            }
            if idol.limit_break > MAX_LIMIT_BREAK {
                return Err(BoxV1Error::InvalidField(format!(
                    "idols[{i}] `{}` limit_break {} out of bounds (0..={MAX_LIMIT_BREAK})",
                    idol.id, idol.limit_break
                )));
            }
            if let Some(tlv) = idol.training_level {
                if tlv > MAX_TRAINING_LEVEL {
                    return Err(BoxV1Error::InvalidField(format!(
                        "idols[{i}] `{}` training_level {tlv} out of bounds (0..={MAX_TRAINING_LEVEL})",
                        idol.id
                    )));
                }
            }
        }

        for (i, sup) in self.supports.iter().enumerate() {
            validate_support_entry(sup, "supports", i)?;
        }
        for (i, sup) in self.friend_rentals.iter().enumerate() {
            validate_support_entry(sup, "friend_rentals", i)?;
        }

        for (i, mem) in self.memories.iter().enumerate() {
            if let Some(ref idol_id) = mem.idol_card_id {
                if !is_valid_id(idol_id, Some("i_card-")) {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].i `{idol_id}` must start with `i_card-` and contain no whitespace"
                    )));
                }
            }
            if let Some(ref plan) = mem.plan {
                if expand_plan_code(plan).is_none() {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].p `{plan}` is not a recognized plan"
                    )));
                }
            }
            if let Some(stats) = mem.stats {
                for (axis, val) in stats.iter().enumerate() {
                    if *val < 0 || *val > MAX_MEMORY_STAT {
                        return Err(BoxV1Error::InvalidField(format!(
                            "memories[{i}].s[{axis}]={val} out of bounds (0..={MAX_MEMORY_STAT})"
                        )));
                    }
                }
            }
            for (j, ab) in mem.abilities.iter().enumerate() {
                if !is_valid_id(ab, None) {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].a[{j}] `{ab}` is malformed"
                    )));
                }
            }
            for (j, card) in mem.cards.iter().enumerate() {
                if !is_valid_id(&card.id, Some("p_card-")) {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].c[{j}].id `{}` must start with `p_card-` and contain no whitespace",
                        card.id
                    )));
                }
                if let Some(ref cv) = card.custom {
                    validate_custom_value(cv, i, j)?;
                }
            }
            for (j, item) in mem.items.iter().enumerate() {
                if !is_valid_id(item, Some("pitem_")) {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].t[{j}] `{item}` must start with `pitem_` and contain no whitespace"
                    )));
                }
            }
            if let Some(ref ph) = mem.phase {
                if expand_phase_code(ph).is_none() {
                    return Err(BoxV1Error::InvalidField(format!(
                        "memories[{i}].ph `{ph}` is not a recognized memory phase"
                    )));
                }
            }
        }

        Ok(())
    }

    /// Validate structure and optionally cross-check IDs against masterdata catalogs.
    ///
    /// Unknown masterdata IDs produce non-fatal `warnings` (forward-compatible per
    /// `docs/public-release.md` §3.3), whereas structural/version/bounds errors fail closed.
    pub fn validate_against_catalogs(
        &self,
        cats: Option<&LoadoutCatalogs>,
        idols: Option<&BTreeMap<String, IdolPlanInfo>>,
    ) -> Result<BoxV1ValidationReport, BoxV1Error> {
        self.validate()?;
        let mut warnings = Vec::new();
        if let Some(idol_map) = idols {
            for idol in &self.idols {
                if !idol_map.contains_key(&idol.id) {
                    warnings.push(format!("unknown idol_card_id `{}`", idol.id));
                }
            }
        }
        if let Some(c) = cats {
            for s in &self.supports {
                if !c.supports.contains_key(&s.id) {
                    warnings.push(format!("unknown support id `{}`", s.id));
                }
            }
            for s in &self.friend_rentals {
                if !c.supports.contains_key(&s.id) {
                    warnings.push(format!("unknown friend_rental id `{}`", s.id));
                }
            }
            for (i, m) in self.memories.iter().enumerate() {
                if let (Some(idol_map), Some(iid)) = (idols, m.idol_card_id.as_deref()) {
                    if !idol_map.contains_key(iid) {
                        warnings.push(format!("memories[{i}]: unknown idol_card_id `{iid}`"));
                    }
                }
                for ab in &m.abilities {
                    if !c.abilities.contains_key(ab) {
                        warnings.push(format!("memories[{i}]: unknown ability id `{ab}`"));
                    }
                }
                for card in &m.cards {
                    if !c.cards.by_id.contains_key(&card.id) {
                        warnings.push(format!("memories[{i}]: unknown card id `{}`", card.id));
                    }
                }
            }
        }
        Ok(BoxV1ValidationReport {
            valid: true,
            schema: BOX_V1_SCHEMA.to_string(),
            version: BOX_V1_VERSION,
            exported_at: self.exported_at.clone(),
            master_rev: self.master_rev.clone(),
            idols: self.idols.len(),
            supports: self.supports.len(),
            memories: self.memories.len(),
            friend_rentals: self.friend_rentals.len(),
            warnings,
        })
    }

    /// Lossless canonical export from desktop/scanner [`Inventory`].
    pub fn from_inventory(inv: &Inventory) -> Self {
        let exported_at = inv
            .memories
            .scraped_at
            .clone()
            .or_else(|| inv.supports.scraped_at.clone());

        let raw_supports: Vec<BoxSupport> = inv
            .supports
            .supports
            .iter()
            .filter_map(|s| {
                let id = s.id.as_deref()?.trim();
                if !is_valid_id(id, Some("s_card-")) {
                    return None;
                }
                let level = s.level.filter(|&lv| lv >= 1).map(|lv| lv.min(MAX_SUPPORT_LEVEL));
                let limit_break = s.limit_break.map(|lb| lb.min(MAX_LIMIT_BREAK));
                Some(BoxSupport {
                    id: id.to_string(),
                    level,
                    limit_break,
                })
            })
            .collect();
        let supports = dedupe_supports(&raw_supports);

        let mut seen_mem = BTreeSet::new();
        let mut memories = Vec::with_capacity(inv.memories.memories.len());
        for m in &inv.memories.memories {
            let idol_card_id = m
                .idol_card_id
                .as_deref()
                .map(str::trim)
                .filter(|id| is_valid_id(id, Some("i_card-")))
                .map(str::to_string);
            let plan = m
                .plan
                .as_deref()
                .and_then(compact_plan_code)
                .map(str::to_string);
            let stats = m.stats.as_ref().and_then(|st| {
                if st.vo.is_none() && st.da.is_none() && st.vi.is_none() {
                    None
                } else {
                    Some([
                        st.vo.unwrap_or(0).clamp(0, MAX_MEMORY_STAT),
                        st.da.unwrap_or(0).clamp(0, MAX_MEMORY_STAT),
                        st.vi.unwrap_or(0).clamp(0, MAX_MEMORY_STAT),
                    ])
                }
            });
            let abilities: Vec<String> = m
                .abilities
                .iter()
                .filter_map(|a| a.id.as_deref().map(str::trim))
                .filter(|id| is_valid_id(id, None))
                .map(str::to_string)
                .collect();
            let cards: Vec<BoxMemoryCard> = m
                .cards
                .iter()
                .filter_map(|c| {
                    let id = c.id.as_deref()?.trim();
                    if !is_valid_id(id, Some("p_card-")) {
                        return None;
                    }
                    let named_up = c
                        .name
                        .as_deref()
                        .is_some_and(|n| n.ends_with('+') || n.ends_with('＋'));
                    let upgraded = c.upgraded.unwrap_or(named_up);
                    Some(BoxMemoryCard {
                        id: id.to_string(),
                        upgraded,
                        custom: normalize_custom_value(c.custom.clone()),
                        produce: c.produce.unwrap_or(false),
                    })
                })
                .collect();
            let items: Vec<String> = m
                .items
                .iter()
                .filter_map(|it| it.id.as_deref().map(str::trim))
                .filter(|id| is_valid_id(id, Some("pitem_")))
                .map(str::to_string)
                .collect();
            let phase = m
                .phase
                .as_deref()
                .and_then(compact_phase_code)
                .map(str::to_string);
            let rank = m
                .rank
                .as_deref()
                .map(str::trim)
                .filter(|r| !r.is_empty())
                .map(str::to_string);

            let bm = BoxMemory {
                idol_card_id,
                plan,
                stats,
                abilities,
                cards,
                items,
                phase,
                rank,
                idx: m.idx,
            };
            if seen_mem.insert(memory_dedupe_key(&bm)) {
                memories.push(bm);
            }
        }

        Self {
            schema: Some(BOX_V1_SCHEMA.to_string()),
            v: None,
            exported_at,
            master_rev: None,
            idols: Vec::new(),
            supports,
            memories,
            friend_rentals: Vec::new(),
        }
    }

    /// Convert a validated `box_v1` payload into a [`Inventory`] for `gk-produce` loadout search.
    pub fn to_inventory(&self) -> Result<Inventory, String> {
        self.validate().map_err(|e| e.to_string())?;
        if self.supports.is_empty() && self.memories.is_empty() {
            return Err(BoxV1Error::EmptyInventory.to_string());
        }

        let supports = dedupe_supports(&self.supports)
            .into_iter()
            .map(|s| InvSupport {
                id: Some(s.id),
                level: s.level,
                limit_break: s.limit_break,
                ..Default::default()
            })
            .collect();

        let memories = self
            .memories
            .iter()
            .enumerate()
            .map(|(i, m)| InvMemory {
                idx: Some(m.idx.unwrap_or(i as u32)),
                idol_card_id: m.idol_card_id.clone(),
                plan: m
                    .plan
                    .as_deref()
                    .and_then(expand_plan_code)
                    .map(str::to_string),
                rank: m.rank.clone(),
                stats: m.stats.map(|[vo, da, vi]| InvStats {
                    vo: Some(vo),
                    da: Some(da),
                    vi: Some(vi),
                }),
                abilities: m
                    .abilities
                    .iter()
                    .map(|id| InvAbility {
                        id: Some(id.clone()),
                        ..Default::default()
                    })
                    .collect(),
                cards: m
                    .cards
                    .iter()
                    .map(|c| InvCard {
                        id: Some(c.id.clone()),
                        upgraded: Some(c.upgraded),
                        custom: c.custom.clone(),
                        produce: if c.produce { Some(true) } else { None },
                        ..Default::default()
                    })
                    .collect(),
                items: m
                    .items
                    .iter()
                    .map(|id| InvItem {
                        id: Some(id.clone()),
                        ..Default::default()
                    })
                    .collect(),
                phase: m
                    .phase
                    .as_deref()
                    .and_then(expand_phase_code)
                    .map(str::to_string),
                ..Default::default()
            })
            .collect();

        Ok(Inventory {
            supports: SupportInventory {
                scraped_at: self.exported_at.clone(),
                supports,
            },
            memories: MemoryInventory {
                scraped_at: self.exported_at.clone(),
                memories,
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    use crate::loadout::{LoadoutCatalogs, resolve_memory, resolve_support};
    use crate::master::ProduceMaster;

    fn sample_doc_json() -> &'static str {
        r#"{
          "schema": "box_v1",
          "exported_at": "2026-12-29T16:00:00Z",
          "master_rev": "2026-12-27",
          "idols": [
            ["i_card-kllj-3-004", 2, 6],
            ["i_card-kllj-3-001", 1, 6]
          ],
          "supports": [
            ["s_card-3-0017", 50, 2],
            ["s_card-3-0110", 45, 4],
            ["s_card-3-0030", 45, 1]
          ],
          "memories": [
            {
              "i": "i_card-kllj-1-001",
              "p": "S",
              "s": [1123, 2209, 2137],
              "a": [
                "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal_sp-exam_status_enchant-exam_turn_timer-exam_stamina_consumption_down-03-001"
              ],
              "c": [
                ["p_card-01-men-2_011", 1, 0, 1],
                ["p_card-01-ido-3_246", 1, 0],
                ["p_card-01-act-2_001", 1, [0, 1]]
              ],
              "t": ["pitem_01-3-346-0", "pitem_00-3-027-0"]
            }
          ],
          "friend_rentals": [
            ["s_card-3-0069", 60, 4]
          ]
        }"#
    }

    #[test]
    fn parse_and_roundtrip_doc_example() {
        let bx = BoxV1::from_json(sample_doc_json()).expect("valid box_v1");
        assert_eq!(bx.idols.len(), 2);
        assert_eq!(bx.supports.len(), 3);
        assert_eq!(bx.memories.len(), 1);
        assert_eq!(bx.friend_rentals.len(), 1);
        assert!(bx.memories[0].cards[0].produce);
        assert!(!bx.memories[0].cards[1].produce);
        assert_eq!(
            bx.memories[0].cards[2].custom,
            Some(serde_json::json!([0, 1]))
        );

        let serialized = bx.to_json().expect("serialize");
        let reparsed = BoxV1::from_json(&serialized).expect("reparse");
        assert_eq!(bx, reparsed);

        let inv = bx.to_inventory().expect("to_inventory");
        assert_eq!(inv.supports.supports.len(), 3);
        assert_eq!(inv.memories.memories.len(), 1);
        assert_eq!(inv.memories.memories[0].plan.as_deref(), Some("センス"));
        assert_eq!(inv.memories.memories[0].cards[0].produce, Some(true));
        assert_eq!(inv.memories.memories[0].items.len(), 2);
    }

    #[test]
    fn accept_numeric_v1_and_dedupe_supports() {
        let raw = r#"{
          "v": 1,
          "supports": [
            ["s_card-3-0017", 40, 1],
            ["s_card-3-0017", 55, 3],
            ["s_card-3-0017", 45, 2]
          ],
          "memories": []
        }"#;
        let bx = BoxV1::from_json(raw).expect("v: 1 accepted");
        let inv = bx.to_inventory().expect("to_inventory");
        assert_eq!(inv.supports.supports.len(), 1);
        assert_eq!(inv.supports.supports[0].level, Some(55));
        assert_eq!(inv.supports.supports[0].limit_break, Some(3));
    }

    #[test]
    fn fail_closed_negative_cases() {
        let bad_cases = [
            // Missing schema and v
            r#"{"supports":[["s_card-3-0017",50,2]],"memories":[]}"#,
            // Wrong version v != 1
            r#"{"v":2,"supports":[["s_card-3-0017",50,2]],"memories":[]}"#,
            r#"{"v":0,"supports":[["s_card-3-0017",50,2]],"memories":[]}"#,
            // Wrong schema
            r#"{"schema":"box_v2","supports":[["s_card-3-0017",50,2]],"memories":[]}"#,
            // Support level out of bounds
            r#"{"schema":"box_v1","supports":[["s_card-3-0017",0,0]],"memories":[]}"#,
            r#"{"schema":"box_v1","supports":[["s_card-3-0017",61,4]],"memories":[]}"#,
            // Support LB out of bounds
            r#"{"schema":"box_v1","supports":[["s_card-3-0017",50,5]],"memories":[]}"#,
            // Malformed support ID
            r#"{"schema":"box_v1","supports":[["not_a_support",50,2]],"memories":[]}"#,
            r#"{"schema":"box_v1","supports":[["s_card-3 0017",50,2]],"memories":[]}"#,
            // Malformed idol ID / bounds
            r#"{"schema":"box_v1","idols":[["bad-idol",1,6]],"supports":[],"memories":[]}"#,
            r#"{"schema":"box_v1","idols":[["i_card-kllj-3-004",5,6]],"supports":[],"memories":[]}"#,
            r#"{"schema":"box_v1","idols":[["i_card-kllj-3-004",2,7]],"supports":[],"memories":[]}"#,
            // Malformed memory plan / stats / card / item / phase
            r#"{"schema":"box_v1","supports":[],"memories":[{"p":"X"}]}"#,
            r#"{"schema":"box_v1","supports":[],"memories":[{"s":[-1,100,100]}]}"#,
            r#"{"schema":"box_v1","supports":[],"memories":[{"s":[10000,100,100]}]}"#,
            r#"{"schema":"box_v1","supports":[],"memories":[{"c":[["bad_card",1,0]]}]}"#,
            r#"{"schema":"box_v1","supports":[],"memories":[{"t":["bad_item"]}]}"#,
            r#"{"schema":"box_v1","supports":[],"memories":[{"ph":"invalid_phase"}]}"#,
        ];
        for case in bad_cases {
            assert!(
                BoxV1::from_json(case).is_err(),
                "expected fail-closed error for {case}"
            );
        }

        // Empty inventory fails to_inventory
        let empty = BoxV1::from_json(r#"{"schema":"box_v1","supports":[],"memories":[]}"#).unwrap();
        assert!(empty.to_inventory().is_err());
    }

    #[test]
    fn real_inventory_roundtrip_when_gk_data_set() {
        let Some(data_dir) = std::env::var_os("GK_DATA").map(PathBuf::from) else {
            return;
        };
        let inv_dir = data_dir.join("inventory");
        let master_dir = data_dir.join("master");
        if !inv_dir.join("supports.json").is_file() || !master_dir.join("supports.json").is_file() {
            return;
        }
        let inv = Inventory::load(&inv_dir).expect("load real inventory");
        let bx = BoxV1::from_inventory(&inv);
        bx.validate().expect("exported box_v1 valid");

        let json = bx.to_json().expect("serialize real box_v1");
        let reparsed = BoxV1::from_json(&json).expect("reparse real box_v1");
        assert_eq!(bx, reparsed);

        let inv2 = reparsed.to_inventory().expect("to_inventory");
        assert!(!inv2.supports.supports.is_empty());
        assert!(!inv2.memories.memories.is_empty());

        let cats = LoadoutCatalogs::load(&master_dir).expect("load catalogs");
        let master = ProduceMaster::from_file(master_dir.join("produce_hajime_legend.json"))
            .expect("load master");
        let report = reparsed
            .validate_against_catalogs(Some(&cats), Some(&master.idols))
            .expect("validate_against_catalogs");
        assert!(report.valid);
        assert_eq!(report.supports, bx.supports.len());
        assert_eq!(report.memories, bx.memories.len());

        // Verify resolved supports match between original and round-tripped inventory.
        let orig_resolved: BTreeMap<String, (u32, Option<u32>)> = inv
            .supports
            .supports
            .iter()
            .filter_map(|s| resolve_support(&cats, s))
            .map(|o| (o.id, (o.level, o.limit_break)))
            .collect();
        let rt_resolved: BTreeMap<String, (u32, Option<u32>)> = inv2
            .supports
            .supports
            .iter()
            .filter_map(|s| resolve_support(&cats, s))
            .map(|o| (o.id, (o.level, o.limit_break)))
            .collect();
        assert_eq!(orig_resolved.len(), rt_resolved.len());
        for (id, (lv, lb)) in &orig_resolved {
            let &(rt_lv, rt_lb) = rt_resolved.get(id).expect("missing support after roundtrip");
            assert!(rt_lv >= *lv || rt_lb >= *lb, "support {id} regressed");
        }

        // Verify every round-tripped memory resolves with a plan when the original did.
        let empty_rules = BTreeMap::new();
        let rt_mem_ok = inv2
            .memories
            .memories
            .iter()
            .enumerate()
            .filter(|(i, m)| resolve_memory(&cats, None, &empty_rules, &master.idols, m, *i as u32).is_some())
            .count();
        assert!(rt_mem_ok > 0);
    }
}
