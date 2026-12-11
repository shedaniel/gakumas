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

/// Load a raw `cards.json` file without applying overrides.
pub fn load_cards_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, CardRule>, RulesError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    serde_json::from_str(&text).map_err(|source| RulesError::Json {
        path: path.to_path_buf(),
        source,
    })
}

/// Load `overrides.json`, ignoring `_`-prefixed comment entries.
pub fn load_overrides_file(
    path: impl AsRef<Path>,
) -> Result<BTreeMap<String, CardOverride>, RulesError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let raw: BTreeMap<String, serde_json::Value> =
        serde_json::from_str(&text).map_err(|source| RulesError::Json {
            path: path.to_path_buf(),
            source,
        })?;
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

/// Load `cards.json` from `rules_dir` and overlay `overrides.json` if present.
pub fn load_card_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, CardRule>, RulesError> {
    let root = rules_dir.as_ref();
    let mut db = load_cards_file(root.join("cards.json"))?;
    let ov_path = root.join("overrides.json");
    if ov_path.is_file() {
        let overrides = load_overrides_file(&ov_path)?;
        for (name, ov) in overrides {
            let base = db.get(&name).cloned().unwrap_or_default();
            db.insert(name, apply_override(&base, &ov));
        }
    }
    Ok(db)
}

/// Load runtime `Card` objects from `rules_dir` (`cards.json` + `overrides.json`).
pub fn load_cards(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, Card>, RulesError> {
    let db = load_card_db(rules_dir)?;
    Ok(db
        .into_iter()
        .map(|(name, rule)| {
            let card = rule.to_card(name.clone());
            (name, card)
        })
        .collect())
}

/// Load an `items.json` file directly.
pub fn load_items_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, ItemRule>, RulesError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    serde_json::from_str(&text).map_err(|source| RulesError::Json {
        path: path.to_path_buf(),
        source,
    })
}

/// Load `items.json` from `rules_dir` (returns empty map if absent, matching `rulelang.item_db`).
pub fn load_item_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, ItemRule>, RulesError> {
    let path = rules_dir.as_ref().join("items.json");
    if !path.is_file() {
        return Ok(BTreeMap::new());
    }
    load_items_file(&path)
}

/// Load a `drinks.json` file directly.
pub fn load_drinks_file(path: impl AsRef<Path>) -> Result<BTreeMap<String, DrinkRule>, RulesError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    serde_json::from_str(&text).map_err(|source| RulesError::Json {
        path: path.to_path_buf(),
        source,
    })
}

/// Load `drinks.json` from `rules_dir` (returns empty map if absent, matching `rulelang.drink_db`).
pub fn load_drink_db(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, DrinkRule>, RulesError> {
    let path = rules_dir.as_ref().join("drinks.json");
    if !path.is_file() {
        return Ok(BTreeMap::new());
    }
    load_drinks_file(&path)
}

/// Load runtime `Drink` objects from `rules_dir` (`drinks.json`).
pub fn load_drinks(rules_dir: impl AsRef<Path>) -> Result<BTreeMap<String, Drink>, RulesError> {
    let db = load_drink_db(rules_dir)?;
    Ok(db
        .into_iter()
        .map(|(name, rule)| {
            let drink = rule.to_drink(name.clone());
            (name, drink)
        })
        .collect())
}

/// Load a compiled stage config JSON file.
pub fn load_stage_config(path: impl AsRef<Path>) -> Result<StageConfig, RulesError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| RulesError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    serde_json::from_str(&text).map_err(|source| RulesError::Json {
        path: path.to_path_buf(),
        source,
    })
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
    /// Read the aliases of the rule DBs under `rules_dir` (missing item / drink files give none).
    pub fn load(rules_dir: impl AsRef<Path>) -> Result<Self, RulesError> {
        let dir = rules_dir.as_ref();
        Ok(Self {
            cards: load_card_db(dir)?
                .into_iter()
                .filter_map(|(k, r)| r.alias_of.map(|a| (k, a)))
                .collect(),
            items: load_item_db(dir)?
                .into_iter()
                .filter_map(|(k, r)| r.alias_of.map(|a| (k, a)))
                .collect(),
            drinks: load_drink_db(dir)?
                .into_iter()
                .filter_map(|(k, r)| r.alias_of.map(|a| (k, a)))
                .collect(),
        })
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
