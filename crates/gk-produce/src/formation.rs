//! Archived Agitato inputs. The HUD is an independent cross-check, never an extra bonus.
use crate::loadout::{
    build_loadout, resolve_support, AccountBonus, InvSupport, LoadoutSpec, OwnedMemory,
};
use crate::sim::{ChallengeLoadout, ProduceSimConfig, ProduceSimEnv, StartChoice, SupportLoadout};
use crate::ProduceError::{self, InvalidConfig};
use gk_exam::{BattlePolicyMode, PlanWeights};
use serde::Deserialize;

#[derive(Deserialize)]
struct Opening {
    stats: [i32; 3],
    growth_pct: [f64; 3],
    max_stamina: i32,
    p_points: i32,
}

#[derive(Deserialize)]
struct Fixture {
    idol: String,
    producer_level: u32,
    supports: [InvSupport; 5],
    rental: InvSupport,
    challenge: [String; 3],
    memories: [u32; 4],
    opening: Opening,
    opening_deck: Vec<String>,
    midterm_item: String,
}

fn parse<T: serde::de::DeserializeOwned>(s: &str) -> Result<T, ProduceError> {
    serde_json::from_str(s).map_err(|e| InvalidConfig(e.to_string()))
}

/// Apply the common difference between both dated openings and the base idol
/// plus six supports and four reconstructed memories. Only call on a raw build
/// (e.g. `build_loadout_with_account(..., AccountBonus::none())`); `build_loadout`
/// already applies [`AccountBonus::live_default()`].
pub fn with_account(s: SupportLoadout) -> SupportLoadout {
    AccountBonus::live_default().apply(s)
}

/// Inferred identities, phase and ability corrections shared by replay and candidate tests.
pub fn inferred_memories() -> Result<Vec<OwnedMemory>, ProduceError> {
    parse(include_str!("../fixtures/agitato/memories.json"))
}

fn load(env: &ProduceSimEnv, json: &str) -> Result<ProduceSimConfig, ProduceError> {
    let f: Fixture = parse(json)?;
    let cats = env
        .catalogs
        .as_ref()
        .ok_or_else(|| InvalidConfig("missing loadout catalogs".into()))?;
    let info = env
        .master
        .idol_plan(&f.idol)
        .ok_or_else(|| InvalidConfig(f.idol.clone()))?;
    let mut spec = LoadoutSpec::default();
    for slot in f.supports.iter().chain([&f.rental]) {
        let card = resolve_support(cats, slot)
            .filter(|c| {
                Some(c.level) == slot.level
                    && Some(&c.name) == slot.name.as_ref()
                    && Some(&c.id) == slot.id.as_ref()
            })
            .ok_or_else(|| InvalidConfig(format!("invalid support {:?}", slot.id)))?;
        spec.supports.push(card);
    }
    spec.memories = inferred_memories()?;
    if spec.memories.iter().map(|m| m.idx).ne(f.memories)
        || spec.memories.iter().any(|m| {
            m.abilities.iter().any(|a| !cats.abilities.contains_key(a))
                || m.card
                    .as_ref()
                    .is_none_or(|c| !env.cards.contains_key(&c.name))
        })
        || f.opening_deck.iter().any(|c| !env.cards.contains_key(c))
    {
        return Err(InvalidConfig("Agitato memory or deck mismatch".into()));
    }
    let s = build_loadout(cats, &spec, &info.plan)?;
    let base = &info.base_stats;
    let growth = &info.growth_rate_permil;
    let stats = [
        base.vo + s.initial_stats.vo,
        base.da + s.initial_stats.da,
        base.vi + s.initial_stats.vi,
    ];
    let pct = [
        growth.vo as f64 / 10.0 + s.para_bonus_pct.vo,
        growth.da as f64 / 10.0 + s.para_bonus_pct.da,
        growth.vi as f64 / 10.0 + s.para_bonus_pct.vi,
    ];
    let hp = info.stamina + s.bonus_max_stamina;
    let p = env.master.scenario.settings.initial_produce_point + s.initial_p_points;
    if f.opening.stats != stats
        || f.opening
            .growth_pct
            .iter()
            .zip(pct)
            .any(|(a, b)| (a - b).abs() > 1e-6)
        || hp != f.opening.max_stamina
        || p != f.opening.p_points
    {
        return Err(InvalidConfig(format!(
            "Agitato opening mismatch {stats:?} {pct:?} HP {hp} P {p}"
        )));
    }
    Ok(ProduceSimConfig {
        idol: f.idol,
        producer_level: f.producer_level,
        support: Some(s),
        challenge: Some(ChallengeLoadout::from_items(f.challenge.into(), info)),
        midterm_item: Some(f.midterm_item),
        opening_deck: Some(f.opening_deck),
        start_choice: StartChoice::Whey,
        offer_rerolls: 5,
        ..Default::default()
    })
}

/// First December 12 campaign, with the Lv60 Visual rental.
pub fn first(env: &ProduceSimEnv) -> Result<ProduceSimConfig, ProduceError> {
    load(env, include_str!("../fixtures/agitato/first.json"))
}

/// Second December 12 campaign, with the Lv60 Vocal rental.
pub fn second(env: &ProduceSimEnv) -> Result<ProduceSimConfig, ProduceError> {
    load(env, include_str!("../fixtures/agitato/second.json"))
}

#[derive(Deserialize)]
struct SetupMemory {
    idx: u32,
    card: crate::loadout::MemoryCard,
}

fn default_producer_level() -> u32 {
    crate::sim::DEFAULT_PRODUCER_LEVEL
}

#[derive(Deserialize)]
struct Setup {
    idol: String,
    supports: [InvSupport; 5],
    #[serde(default)]
    rental_support: Option<InvSupport>,
    memories: [SetupMemory; 4],
    #[serde(default)]
    challenge: Vec<String>,
    #[serde(default = "default_producer_level")]
    producer_level: u32,
    #[serde(default)]
    plan_weights: Option<PlanWeights>,
    #[serde(default)]
    battle_policy: Option<BattlePolicyMode>,
}

/// Resolved formation loadout ready to apply onto a [`ProduceSimConfig`].
#[derive(Debug, Clone, PartialEq)]
pub struct RestoredSetup {
    pub support: SupportLoadout,
    pub challenge: Option<ChallengeLoadout>,
    pub producer_level: u32,
    pub plan_weights: Option<PlanWeights>,
    pub battle_policy: Option<BattlePolicyMode>,
}

impl RestoredSetup {
    /// Apply all resolved loadout fields onto `config`.
    pub fn apply(&self, config: &mut ProduceSimConfig) {
        config.support = Some(self.support.clone());
        config.challenge = self.challenge.clone();
        config.producer_level = self.producer_level;
        config.plan_weights = self.plan_weights;
        config.battle_policy = self.battle_policy;
    }
}

/// Resolve a recorded setup using its original support levels and memory identities
/// from an already-loaded [`crate::loadout::Inventory`].
pub fn resolve_setup_with_inventory(
    env: &ProduceSimEnv,
    inv: &crate::loadout::Inventory,
    idol: &str,
    json: &str,
) -> Result<RestoredSetup, ProduceError> {
    let setup: Setup = parse(json)?;
    let info = env
        .master
        .idol_plan(idol)
        .filter(|_| setup.idol == idol)
        .ok_or_else(|| InvalidConfig("setup idol mismatch".into()))?;
    let cats = env
        .catalogs
        .as_ref()
        .ok_or_else(|| InvalidConfig("missing catalogs".into()))?;
    let pool = crate::loadout_search::candidates(env, cats, inv, &info.plan);
    let inferred = inferred_memories()?;
    let mut spec = LoadoutSpec::default();
    for slot in setup.supports.iter().chain(setup.rental_support.as_ref()) {
        let card = resolve_support(cats, slot)
            .filter(|c| {
                Some(c.level) == slot.level
                    && Some(&c.id) == slot.id.as_ref()
                    && Some(&c.name) == slot.name.as_ref()
            })
            .ok_or_else(|| InvalidConfig(format!("invalid support {:?}", slot.id)))?;
        spec.supports.push(card);
    }
    for slot in setup.memories {
        let mut mem = pool
            .memories
            .iter()
            .find(|m| m.idx == slot.idx && m.card.as_ref() == Some(&slot.card))
            .ok_or_else(|| InvalidConfig(format!("invalid memory {}", slot.idx)))?
            .clone();
        if let Some(m) = inferred
            .iter()
            .find(|m| m.idx == slot.idx && m.card == mem.card)
        {
            mem.abilities.clone_from(&m.abilities);
        }
        spec.memories.push(mem);
    }
    Ok(RestoredSetup {
        support: build_loadout(cats, &spec, &info.plan)?,
        challenge: if setup.challenge.is_empty() {
            None
        } else {
            Some(ChallengeLoadout::from_items(setup.challenge, info))
        },
        producer_level: setup.producer_level,
        plan_weights: setup.plan_weights,
        battle_policy: setup.battle_policy,
    })
}

/// Resolve a recorded setup using its original support levels and memory identities.
pub fn resolve_setup(
    env: &ProduceSimEnv,
    inventory: &std::path::Path,
    idol: &str,
    json: &str,
) -> Result<RestoredSetup, ProduceError> {
    let inv = crate::loadout::Inventory::load(inventory)?;
    resolve_setup_with_inventory(env, &inv, idol, json)
}

/// Restore a recorded setup using its original support levels and memory identities
/// from an already-loaded [`crate::loadout::Inventory`].
pub fn restore_setup_with_inventory(
    env: &ProduceSimEnv,
    inv: &crate::loadout::Inventory,
    config: &mut ProduceSimConfig,
    json: &str,
) -> Result<(), ProduceError> {
    let restored = resolve_setup_with_inventory(env, inv, &config.idol, json)?;
    restored.apply(config);
    Ok(())
}

/// Restore a recorded setup using its original support levels and memory identities.
pub fn restore_setup(
    env: &ProduceSimEnv,
    inventory: &std::path::Path,
    config: &mut ProduceSimConfig,
    json: &str,
) -> Result<(), ProduceError> {
    let inv = crate::loadout::Inventory::load(inventory)?;
    restore_setup_with_inventory(env, &inv, config, json)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn setup_schema_parses_and_validates_plan_weights_and_battle_policy() {
        let valid = serde_json::json!({
            "idol": "idol_a",
            "supports": [{}, {}, {}, {}, {}],
            "memories": [
                {"idx": 0, "card": {"name": "a"}},
                {"idx": 1, "card": {"name": "b"}},
                {"idx": 2, "card": {"name": "c"}},
                {"idx": 3, "card": {"name": "d"}}
            ],
            "plan_weights": {"focus": 11.5, "timed": true},
            "battle_policy": "heuristic"
        });
        let parsed: Setup = parse(&valid.to_string()).expect("valid setup");
        assert_eq!(parsed.battle_policy, Some(BattlePolicyMode::Heuristic));
        assert_eq!(parsed.plan_weights.unwrap().focus, 11.5);
        assert!(parsed.plan_weights.unwrap().timed);

        let bad_policy = serde_json::json!({
            "idol": "idol_a",
            "supports": [{}, {}, {}, {}, {}],
            "memories": [
                {"idx": 0, "card": {"name": "a"}},
                {"idx": 1, "card": {"name": "b"}},
                {"idx": 2, "card": {"name": "c"}},
                {"idx": 3, "card": {"name": "d"}}
            ],
            "battle_policy": "invalid_mode"
        });
        assert!(parse::<Setup>(&bad_policy.to_string()).is_err());

        let bad_weights = serde_json::json!({
            "idol": "idol_a",
            "supports": [{}, {}, {}, {}, {}],
            "memories": [
                {"idx": 0, "card": {"name": "a"}},
                {"idx": 1, "card": {"name": "b"}},
                {"idx": 2, "card": {"name": "c"}},
                {"idx": 3, "card": {"name": "d"}}
            ],
            "plan_weights": {"unknown_field": 1.0}
        });
        assert!(parse::<Setup>(&bad_weights.to_string()).is_err());
    }
}
