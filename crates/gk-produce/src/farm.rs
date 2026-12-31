//! Memory-farm preferences over already verified legal terminal choices.
use crate::{ProduceError, ProduceSimEnv, sim::base_name};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FarmPolicy {
    pub version: u32,
    pub targets: Vec<String>,
    #[serde(default)]
    pub banned: Vec<String>,
    pub max_acquired: Option<u32>,
    pub min_final_grade: Option<i32>,
    pub pass_floor: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct FarmState {
    pub week: u32,
    pub acquired: Vec<String>,
    pub deck: Vec<String>,
    pub pass_estimate: Option<f64>,
    pub stamina: i32,
    pub p_points: i32,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum FarmDecision {
    Decided { index: usize, rule: String },
    Defer { reason: String },
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum RewardOffer {
    Save,
    Card {
        name: String,
        #[serde(default)]
        price: i32,
    },
    #[serde(other)]
    Other,
}

pub type ShopOption = RewardOffer;

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ScheduleOption {
    Activity {
        name: String,
    },
    #[serde(other)]
    Other,
}

impl FarmPolicy {
    pub fn validate(&self, env: &ProduceSimEnv) -> Result<(), ProduceError> {
        if self.version != 1
            || self.targets.is_empty()
            || !(0.0..=1.0).contains(&self.pass_floor)
            || self.min_final_grade.is_some_and(|g| g < 0)
        {
            return Err(ProduceError::InvalidConfig(
                "expected farm v1, targets, pass_floor in [0,1] and nonnegative grade".into(),
            ));
        }
        let mut seen = HashSet::new();
        for name in self.targets.iter().chain(&self.banned) {
            let Some(card) = env.cards.get(name) else {
                return Err(ProduceError::UnknownCards(vec![name.clone()]));
            };
            if !seen.insert(base_name(name)) {
                return Err(ProduceError::InvalidConfig(format!(
                    "duplicate or conflicting farm card {name}"
                )));
            }
            if self.targets.contains(name)
                && (name.contains("基本") || card.card_type == gk_rules::CardType::Trouble)
            {
                return Err(ProduceError::InvalidConfig(format!(
                    "ineligible farm target {name}"
                )));
            }
        }
        Ok(())
    }

    fn wants(&self, s: &FarmState, name: &str) -> bool {
        let matches = |other: &String| base_name(other) == base_name(name);
        self.targets.iter().any(matches)
            && !self.banned.iter().any(matches)
            && !s.acquired.iter().any(matches)
    }

    // POLICY[FARM-01] Missing, invalid or insufficient survival evidence requires evaluation.
    fn safe(&self, s: &FarmState) -> bool {
        s.pass_estimate
            .is_some_and(|v| (self.pass_floor..=1.0).contains(&v))
    }
}

fn defer(reason: &str) -> FarmDecision {
    FarmDecision::Defer {
        reason: reason.into(),
    }
}

fn pick(index: usize, rule: &str) -> FarmDecision {
    FarmDecision::Decided {
        index,
        rule: rule.into(),
    }
}

// POLICY[FARM-02] A missing target outranks the soft cap. Keep deleted cards in the pool.
pub fn pool_size(acquired: &[String]) -> usize {
    acquired.iter().filter(|c| !c.contains("基本")).count()
}

pub fn decide_reward(p: &FarmPolicy, s: &FarmState, offers: &[RewardOffer]) -> FarmDecision {
    if !p.safe(s) {
        return defer("exam risk");
    }
    if let Some(i) = offers
        .iter()
        .position(|o| matches!(o, RewardOffer::Card { name, price: 0 } if p.wants(s, name)))
    {
        return pick(i, "missing target");
    }
    let capped = p
        .max_acquired
        .is_some_and(|n| pool_size(&s.acquired) >= n as usize);
    if let Some(i) = offers.iter().position(|o| matches!(o, RewardOffer::Save)) {
        return pick(
            i,
            if capped {
                "pool cap"
            } else {
                "skip off-target reward"
            },
        );
    }
    if !capped {
        let mut allowed = offers.iter().enumerate().filter(|(_, o)| matches!(o,
            RewardOffer::Card { name, price: 0 } if !p.banned.iter().any(|c| base_name(c) == base_name(name))));
        if let (Some((i, _)), None) = (allowed.next(), allowed.next()) {
            return pick(i, "only unbanned card");
        }
    }
    defer("mandatory or ambiguous reward")
}

// POLICY[FARM-03] Allowance adds resources without a card. Recheck survival before committing.
pub fn decide_schedule(p: &FarmPolicy, s: &FarmState, options: &[ScheduleOption]) -> FarmDecision {
    if !p.safe(s) {
        return defer("exam risk");
    }
    let mut rows = options
        .iter()
        .enumerate()
        .filter(|(_, o)| matches!(o, ScheduleOption::Activity { name } if name == "allowance"));
    match (rows.next(), rows.next()) {
        (Some((i, _)), None) => pick(i, "allowance"),
        _ => defer("no unique allowance"),
    }
}

// POLICY[FARM-04] Buy only a missing affordable target, otherwise save.
pub fn decide_shop(p: &FarmPolicy, s: &FarmState, options: &[ShopOption]) -> FarmDecision {
    if !p.safe(s) {
        return defer("exam risk");
    }
    let target = options
        .iter()
        .enumerate()
        .filter_map(|(i, o)| match o {
            ShopOption::Card { name, price }
                if (1..=s.p_points).contains(price) && p.wants(s, name) =>
            {
                Some((*price, i))
            }
            _ => None,
        })
        .min();
    if let Some((_, i)) = target {
        return pick(i, "buy missing target");
    }
    options
        .iter()
        .position(|o| matches!(o, ShopOption::Save))
        .map_or_else(|| defer("no exit"), |i| pick(i, "exit shop"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fixture() -> (FarmPolicy, FarmState) {
        (serde_json::from_value(json!({"version":1,"targets":["情熱ターン"],"banned":["眠気"],"pass_floor":0.8,"max_acquired":1})).unwrap(),
         FarmState { week: 8, acquired: vec!["視線の基本".into()], deck: vec![], pass_estimate: Some(0.9), stamina: 20, p_points: 50 })
    }

    #[test]
    fn validation() {
        let Some(env) = crate::sim::offer_tests::load_env() else {
            return;
        };
        let (p, _) = fixture();
        p.validate(&env).unwrap();
        for name in ["情熱ターン+", "視線の基本", "眠気", "missing"] {
            let mut invalid = p.clone();
            invalid.targets.push(name.into());
            assert!(invalid.validate(&env).is_err());
        }
        assert!(
            FarmPolicy {
                pass_floor: 1.1,
                ..p
            }
            .validate(&env)
            .is_err()
        );
    }

    #[test]
    fn rewards_and_pool() {
        let (p, mut s) = fixture();
        let card = |name: &str| RewardOffer::Card {
            name: name.into(),
            price: 0,
        };
        let offers = [
            card("眠気"),
            card("楽観的"),
            RewardOffer::Save,
            card("情熱ターン+"),
        ];
        assert_eq!(
            decide_reward(&p, &s, &offers[..2]),
            pick(1, "only unbanned card")
        );
        assert_eq!(
            decide_reward(&p, &s, &offers[..3]),
            pick(2, "skip off-target reward")
        );
        s.acquired.push("楽観的".into());
        assert_eq!(decide_reward(&p, &s, &offers[..3]), pick(2, "pool cap"));
        assert_eq!(decide_reward(&p, &s, &offers), pick(3, "missing target"));
        s.acquired.push("情熱ターン".into());
        assert_eq!(decide_reward(&p, &s, &offers), pick(2, "pool cap"));
        assert!(matches!(
            decide_reward(&p, &s, &offers[..2]),
            FarmDecision::Defer { .. }
        ));
    }

    #[test]
    fn survival_and_routine_choices() {
        let (p, mut s) = fixture();
        let menu = [ScheduleOption::Activity {
            name: "allowance".into(),
        }];
        let shop = [
            ShopOption::Save,
            ShopOption::Card {
                name: "情熱ターン".into(),
                price: 50,
            },
        ];
        assert_eq!(decide_schedule(&p, &s, &menu), pick(0, "allowance"));
        assert_eq!(decide_shop(&p, &s, &shop), pick(1, "buy missing target"));
        s.p_points -= 1;
        assert_eq!(decide_shop(&p, &s, &shop), pick(0, "exit shop"));
        for estimate in [None, Some(0.79), Some(f64::NAN)] {
            s.pass_estimate = estimate;
            assert_eq!(decide_schedule(&p, &s, &menu), defer("exam risk"));
            assert_eq!(decide_shop(&p, &s, &shop), defer("exam risk"));
            assert_eq!(decide_reward(&p, &s, &shop), defer("exam risk"));
        }
    }
}
