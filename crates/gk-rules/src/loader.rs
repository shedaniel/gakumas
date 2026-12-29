use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use thiserror::Error;

use crate::ast::{Card, CardOverride, CardRule, Drink, DrinkRule, Effect, ItemRule, StageConfig};
use crate::render::render_card;

#[derive(Debug, Error)]
pub enum RulesError {
    #[error("failed to read {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("failed to parse JSON in {path}: {source}")]
    Json {
        path: PathBuf,
        #[source]
        source: serde_json::Error,
    },
    #[error("invalid override for card `{name}`: {source}")]
    Override {
        name: String,
        #[source]
        source: serde_json::Error,
    },
    #[error("stage config has no compiled `rules` section")]
    UncompiledStage,
    #[error("invalid turn key `{key}` in stage rules.events: keys must be turn numbers")]
    InvalidEventTurn { key: String },
}

/// Apply a `CardOverride` onto a `CardRule`, matching `gk.exam.rulelang.apply_override`.
pub fn apply_override(entry: &CardRule, ov: &CardOverride) -> CardRule {
    let mut out = entry.clone();
    match ov {
        CardOverride::Rules(rules) => {
            out.rules = rules.clone();
        }
        CardOverride::Patch(patch) => {
            if let Some(plan) = &patch.plan {
                out.plan = plan.clone();
            }
            if let Some(card_type) = patch.card_type {
                out.card_type = card_type;
            }
            if let Some(rarity) = &patch.rarity {
                out.rarity = rarity.clone();
            }
            if let Some(upgraded) = patch.upgraded {
                out.upgraded = upgraded;
            }
            if let Some(cost) = &patch.cost {
                out.cost = cost.clone();
            }
            if let Some(flags) = &patch.flags {
                out.flags = flags.clone();
            }
            if let Some(use_if) = &patch.use_if {
                out.use_if = use_if.clone();
            }
            if let Some(rules) = &patch.rules {
                out.rules = rules.clone();
            }
            if let Some(source_text) = &patch.source_text {
                out.source_text = source_text.clone();
            }
            if let Some(icon) = &patch.icon {
                out.icon = Some(icon.clone());
            }
        }
    }
    out.status = Some("override".to_string());
    out.rule_text = Some(render_card(&out.to_card("")));
    out
}

fn parse_json<T: serde::de::DeserializeOwned>(
    text: &str,
    path: impl Into<PathBuf>,
) -> Result<T, RulesError> {
    serde_json::from_str(text).map_err(|source| RulesError::Json {
        path: path.into(),
        source,
    })
}

fn read_text(path: &Path) -> Result<String, RulesError> {
    fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })
}

/// Parse raw `cards.json` text without applying overrides.
pub fn parse_cards_json(json: &str) -> Result<BTreeMap<String, CardRule>, RulesError> {
    parse_json(json, "cards.json")
}

/// Load a raw `cards.json` file without applying overrides.
pub fn load_cards_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, CardRule>, RulesError> {
    let path = path.as_ref();
    let text = read_text(path)?;
    parse_json(&text, path)
}

fn parse_overrides_with_path(
    text: &str,
    path: impl Into<PathBuf>,
) -> Result<BTreeMap<String, CardOverride>, RulesError> {
    let raw: BTreeMap<String, serde_json::Value> = parse_json(text, path)?;
    let mut out = BTreeMap::new();
    for (name, val) in raw {
        if name.starts_with('_') {
            continue;
        }
        let ov: CardOverride = serde_json::from_value(val).map_err(|source| RulesError::Override {
            name: name.clone(),
            source,
        })?;
        out.insert(name, ov);
    }
    Ok(out)
}

/// Parse `overrides.json` text, ignoring `_`-prefixed comment entries.
pub fn parse_overrides_json(json: &str) -> Result<BTreeMap<String, CardOverride>, RulesError> {
    parse_overrides_with_path(json, "overrides.json")
}

/// Load `overrides.json`, ignoring `_`-prefixed comment entries.
pub fn load_overrides_file(
    path: impl AsRef<Path>,
) -> Result<BTreeMap<String, CardOverride>, RulesError> {
    let path = path.as_ref();
    let text = read_text(path)?;
    parse_overrides_with_path(&text, path)
}

fn merge_card_overrides(
    mut db: BTreeMap<String, CardRule>,
    overrides: BTreeMap<String, CardOverride>,
) -> BTreeMap<String, CardRule> {
    for (name, ov) in overrides {
        let base = db.get(&name).cloned().unwrap_or_default();
        db.insert(name, apply_override(&base, &ov));
    }
    db
}

/// Parse `cards.json` text and optionally overlay `overrides.json` text.
pub fn load_card_db_from_json(
    cards_json: &str,
    overrides_json: Option<&str>,
) -> Result<BTreeMap<String, CardRule>, RulesError> {
    let db = parse_cards_json(cards_json)?;
    match overrides_json {
        Some(ov) => Ok(merge_card_overrides(db, parse_overrides_json(ov)?)),
        None => Ok(db),
    }
}

/// Load `cards.json` from `rules_dir` and overlay `overrides.json` if present.
pub fn load_card_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, CardRule>, RulesError> {
    let root = rules_dir.as_ref();
    let db = load_cards_file(root.join("cards.json"))?;
    let ov_path = root.join("overrides.json");
    if ov_path.is_file() {
        Ok(merge_card_overrides(db, load_overrides_file(&ov_path)?))
    } else {
        Ok(db)
    }
}

fn card_db_to_cards(db: BTreeMap<String, CardRule>) -> BTreeMap<String, Card> {
    db.into_iter()
        .map(|(name, rule)| {
            let card = rule.to_card(name.clone());
            (name, card)
        })
        .collect()
}

/// Parse runtime `Card` objects from `cards.json` and optional `overrides.json` text.
pub fn load_cards_from_json(
    cards_json: &str,
    overrides_json: Option<&str>,
) -> Result<BTreeMap<String, Card>, RulesError> {
    Ok(card_db_to_cards(load_card_db_from_json(
        cards_json,
        overrides_json,
    )?))
}

/// Load runtime `Card` objects from `rules_dir` (`cards.json` + `overrides.json`).
pub fn load_cards(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, Card>, RulesError> {
    Ok(card_db_to_cards(load_card_db(rules_dir)?))
}

/// Parse `items.json` text directly.
pub fn parse_items_json(json: &str) -> Result<BTreeMap<String, ItemRule>, RulesError> {
    parse_json(json, "items.json")
}

/// Load an `items.json` file directly.
pub fn load_items_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, ItemRule>, RulesError> {
    let path = path.as_ref();
    let text = read_text(path)?;
    parse_json(&text, path)
}

/// Load `items.json` from `rules_dir` (returns empty map if absent, matching `rulelang.item_db`).
pub fn load_item_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, ItemRule>, RulesError> {
    let path = rules_dir.as_ref().join("items.json");
    if !path.is_file() {
        return Ok(BTreeMap::new());
    }
    load_items_file(&path)
}

/// Parse `drinks.json` text directly.
pub fn parse_drinks_json(json: &str) -> Result<BTreeMap<String, DrinkRule>, RulesError> {
    parse_json(json, "drinks.json")
}

/// Load a `drinks.json` file directly.
pub fn load_drinks_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, DrinkRule>, RulesError> {
    let path = path.as_ref();
    let text = read_text(path)?;
    parse_json(&text, path)
}

/// Load `drinks.json` from `rules_dir` (returns empty map if absent, matching `rulelang.drink_db`).
pub fn load_drink_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, DrinkRule>, RulesError> {
    let path = rules_dir.as_ref().join("drinks.json");
    if !path.is_file() {
        return Ok(BTreeMap::new());
    }
    load_drinks_file(&path)
}

fn drink_db_to_drinks(db: BTreeMap<String, DrinkRule>) -> BTreeMap<String, Drink> {
    db.into_iter()
        .map(|(name, rule)| {
            let drink = rule.to_drink(name.clone());
            (name, drink)
        })
        .collect()
}

/// Parse runtime `Drink` objects from `drinks.json` text.
pub fn load_drinks_from_json(drinks_json: &str) -> Result<BTreeMap<String, Drink>, RulesError> {
    Ok(drink_db_to_drinks(parse_drinks_json(drinks_json)?))
}

/// Load runtime `Drink` objects from `rules_dir` (`drinks.json`).
pub fn load_drinks(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, Drink>, RulesError> {
    Ok(drink_db_to_drinks(load_drink_db(rules_dir)?))
}

/// Parse a compiled stage config JSON string.
pub fn parse_stage_config_json(json: &str) -> Result<StageConfig, RulesError> {
    parse_json(json, "stage_config.json")
}

/// Load a compiled stage config JSON file.
pub fn load_stage_config(path: impl AsRef<Path>) -> Result<StageConfig, RulesError> {
    let path = path.as_ref();
    let text = read_text(path)?;
    parse_json(&text, path)
}

/// Parsed runtime stage rules (matches the tuple returned by `rulelang.stage_rules`).
#[derive(Debug, Clone, PartialEq)]
pub struct ParsedStageRules {
    pub events: BTreeMap<usize, Vec<Effect>>,
    pub items: Vec<Vec<Effect>>,
    pub custom: BTreeMap<String, Card>,
}

/// Extract typed `(events, items, custom)` from a compiled `StageConfig`.
pub fn stage_rules(config: &StageConfig) -> Result<ParsedStageRules, RulesError> {
    let r = config.rules.as_ref().ok_or(RulesError::UncompiledStage)?;
    let mut events = BTreeMap::new();
    for (k, v) in &r.events {
        let turn: usize = k.parse().map_err(|_| RulesError::InvalidEventTurn {
            key: k.clone(),
        })?;
        events.insert(turn, v.clone());
    }
    let items = r.items.clone();
    let custom = r
        .custom
        .iter()
        .map(|(name, rule)| (name.clone(), rule.to_card(name.clone())))
        .collect();
    Ok(ParsedStageRules {
        events,
        items,
        custom,
    })
}

/// OCR-alias key → canonical (master) name for each rule DB (`alias_of` of `cards.json`, `items.json`,
/// `drinks.json`). One card / item / drink has one canonical spelling everywhere: the master name.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct RuleAliases {
    pub cards: BTreeMap<String, String>,
    pub items: BTreeMap<String, String>,
    pub drinks: BTreeMap<String, String>,
}

impl RuleAliases {
    /// Extract aliases from already-loaded rule DBs.
    pub fn from_dbs(
        card_db: &BTreeMap<String, CardRule>,
        item_db: &BTreeMap<String, ItemRule>,
        drink_db: &BTreeMap<String, DrinkRule>,
    ) -> Self {
        Self {
            cards: card_db
                .iter()
                .filter_map(|(k, r)| r.alias_of.as_ref().map(|a| (k.clone(), a.clone())))
                .collect(),
            items: item_db
                .iter()
                .filter_map(|(k, r)| r.alias_of.as_ref().map(|a| (k.clone(), a.clone())))
                .collect(),
            drinks: drink_db
                .iter()
                .filter_map(|(k, r)| r.alias_of.as_ref().map(|a| (k.clone(), a.clone())))
                .collect(),
        }
    }

    /// Parse aliases from raw rule JSON slices (`items_json` / `drinks_json` optional).
    pub fn from_json(
        cards_json: &str,
        overrides_json: Option<&str>,
        items_json: Option<&str>,
        drinks_json: Option<&str>,
    ) -> Result<Self, RulesError> {
        let card_db = load_card_db_from_json(cards_json, overrides_json)?;
        let item_db = match items_json {
            Some(s) => parse_items_json(s)?,
            None => BTreeMap::new(),
        };
        let drink_db = match drinks_json {
            Some(s) => parse_drinks_json(s)?,
            None => BTreeMap::new(),
        };
        Ok(Self::from_dbs(&card_db, &item_db, &drink_db))
    }

    /// Read the aliases of the rule DBs under `rules_dir` (missing item / drink files give none).
    pub fn load(rules_dir: impl AsRef<Path>) -> Result<Self, RulesError> {
        let dir = rules_dir.as_ref();
        Ok(Self::from_dbs(
            &load_card_db(dir)?,
            &load_item_db(dir)?,
            &load_drink_db(dir)?,
        ))
    }

    /// The canonical spelling of a card name (`name` itself unless it is an alias).
    pub fn card<'a>(&'a self, name: &'a str) -> &'a str {
        self.cards.get(name).map_or(name, String::as_str)
    }
    pub fn item<'a>(&'a self, name: &'a str) -> &'a str {
        self.items.get(name).map_or(name, String::as_str)
    }
    pub fn drink<'a>(&'a self, name: &'a str) -> &'a str {
        self.drinks.get(name).map_or(name, String::as_str)
    }
}
