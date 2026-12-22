//! Propose a bounded number of full formations, then use the emulator to choose among them.
//! The estimates below are shortlist priorities in approximate stat points, never reported scores.

use super::{Combo, Search, StepLog};
use crate::loadout::{EventEffect, TriggerKind, MEMORY_SLOTS, OWN_SUPPORT_SLOTS, STAT_KEYS};
use crate::master::IdolPlanInfo;
use crate::pick::ProduceError;
use crate::sim::SupportLoadout;
use gk_rules::{Effect, Resource, ValueSource};

// POLICY[LOADOUT-05] Assign approximate stat prices and fixed trigger opportunities.
/// Approximate the value of a formation with a fixed split of lesson gains. Count SP
/// only up to 100% and value it most on the stat the planner tends to train.
fn priority(lo: &SupportLoadout, share: [f64; 3], sp_cap: f64) -> f64 {
    let mut value = lo.initial_p_points as f64 * 0.3 + lo.bonus_max_stamina as f64 * 8.0;
    let sp = lo.sp_rate_by_stat.unwrap_or_default().as_array();
    for (i, key) in STAT_KEYS.iter().enumerate() {
        value += lo.initial_stats.get(key) as f64;
        // About 3000 trainable points, and ~700 more at all SP vs all normal.
        value += share[i] * (30.0 * lo.para_bonus_pct.as_array()[i] + 7.0 * sp[i].min(sp_cap));
    }
    for t in &lo.triggers {
        let opportunities = match t.on {
            TriggerKind::LessonEnd { stat, sp } => {
                let lessons = stat.map_or(6.0, |i| 6.0 * share[i]);
                if sp.is_some() {
                    lessons * 0.7
                } else {
                    lessons
                }
            }
            TriggerKind::CardGet { .. } | TriggerKind::DrinkGet => 6.0,
            TriggerKind::CardUpgrade { .. } => 4.0,
            TriggerKind::SchoolEnd | TriggerKind::AuditionEnd => 2.0,
            _ => 1.0,
        };
        let uses = if t.max_count == 0 {
            opportunities
        } else {
            opportunities.min(t.max_count as f64)
        };
        value += uses * t.rate * (t.gains.iter().sum::<i32>() as f64 + 0.3 * t.p_points as f64);
    }
    for event in &lo.events {
        for effect in &event.effects {
            value += match effect {
                EventEffect::Stat { amount, .. } => *amount as f64 * (1.0 + event.param_up),
                EventEffect::Upgrade { .. }
                | EventEffect::DeleteSelect
                | EventEffect::Item { .. } => 20.0,
                _ => 0.0,
            };
        }
    }
    for upgrade in &lo.battle_upgrades {
        value += upgrade.permil as f64 * upgrade.stat.map_or(1.0, |i| share[i]);
    }
    value + 20.0 * lo.battle_enchants.iter().map(|e| e.rate).sum::<f64>()
}

impl Search<'_> {
    // POLICY[LOADOUT-05] Add the best marginal support greedily.
    /// Greedy marginal gains, with the rental already equipped. The two splits cover
    /// concentrating on the first stat vs spending more lessons on the second.
    fn support_set(&self, share: [f64; 3]) -> Result<Combo, ProduceError> {
        let mut cur = Combo::default();
        for _ in 0..OWN_SUPPORT_SLOTS {
            let mut best = None;
            let mut best_value = f64::NEG_INFINITY;
            for i in 0..self.cands.supports.len() {
                if cur.sup.contains(&i) {
                    continue;
                }
                let next = cur.with_sup(i);
                let lo = crate::loadout::build_loadout_with_account(
                    self.cats,
                    &self.spec(&next),
                    &self.plan,
                    crate::loadout::AccountBonus::none(),
                )?;
                let v = priority(&lo, share, 100.0 * (1.0 - self.base.effective_base_sp_rate()));
                if v > best_value {
                    best = Some(next);
                    best_value = v;
                }
            }
            let Some(next) = best else { break };
            cur = next;
        }
        Ok(cur)
    }

    fn memory_sets(&self, share: [f64; 3]) -> Result<Vec<Vec<usize>>, ProduceError> {
        let mut ranked = Vec::new();
        for (i, mem) in self.cands.memories.iter().enumerate() {
            let spec = crate::loadout::LoadoutSpec {
                supports: vec![],
                memories: vec![mem.clone()],
            };
            let lo = crate::loadout::build_loadout_with_account(
                self.cats,
                &spec,
                &self.plan,
                crate::loadout::AccountBonus::none(),
            )?;
            let mut v = priority(&lo, share, 100.0);
            if let Some(c) = &mem.card {
                if let Some(card) = self.env.cards.get(&c.name) {
                    // POLICY[LOADOUT-06] Price card traits and discount arrivals after midterm.
                    let mut points = 40.0;
                    if card.upgraded {
                        points += 35.0;
                    }
                    if !c.custom_picks.is_empty() {
                        points += 20.0;
                    }
                    if card.rarity == "SSR" {
                        points += 25.0;
                    }
                    for effect in &card.effects {
                        points += effect_priority(effect);
                    }
                    v += points * if c.after_midterm { 0.5 } else { 1.0 };
                }
            }
            ranked.push((i, v));
        }
        ranked.sort_by(|a, b| b.1.total_cmp(&a.1));
        // Prefer distinct produce cards. Try replacing each of the two lowest
        // priorities with the runner-up, keeping the highest-value core together.
        // POLICY[LOADOUT-06] Prefer distinct cards and vary only the bottom two slots.
        let mut names = std::collections::BTreeSet::new();
        ranked.retain(|&(i, _)| {
            self.cands.memories[i]
                .card
                .as_ref()
                .is_none_or(|c| names.insert(c.name.trim_end_matches('+')))
        });
        let mut top: Vec<_> = ranked.iter().take(MEMORY_SLOTS).map(|x| x.0).collect();
        let mut sets = vec![top.clone()];
        if let Some(&(next, _)) = ranked.get(MEMORY_SLOTS) {
            for i in (0..MEMORY_SLOTS).rev().take(2) {
                top[i] = next;
                sets.push(top.clone());
                top[i] = ranked[i].0;
            }
        }
        Ok(sets)
    }

    pub(super) fn fast_race(
        &mut self,
        info: &IdolPlanInfo,
    ) -> Result<(Combo, StepLog), ProduceError> {
        let split = |weights: [f64; 3]| {
            STAT_KEYS.map(|key| {
                weights[info
                    .stat_bias
                    .iter()
                    .position(|s| s == key)
                    .unwrap_or(2)
                    .min(2)]
            })
        };
        // POLICY[LOADOUT-05] Try only two assumed lesson splits for supports.
        let main = split([0.70, 0.20, 0.10]);
        let memories = self.memory_sets(main)?;
        let mut pool = Vec::new();
        for share in [main, split([0.45, 0.40, 0.15])] {
            let supports = self.support_set(share)?;
            for mem in &memories {
                let mut c = supports.clone();
                c.mem = mem.clone();
                c.mem.sort_unstable();
                if pool.iter().any(|(other, _)| other == &c) {
                    continue;
                }
                let ids = c
                    .sup
                    .iter()
                    .map(|&i| self.cands.supports[i].id.as_str())
                    .collect::<Vec<_>>();
                let indices = c
                    .mem
                    .iter()
                    .map(|&i| self.cands.memories[i].idx)
                    .collect::<Vec<_>>();
                pool.push((c, format!("{} + memories {indices:?}", ids.join(","))));
            }
        }
        // Compare with the top static proposal, which is itself eligible to win.
        let (order, _, top) = self
            .race(&pool[0].0, &pool)?
            .expect("at least the initial formation");
        let (winner, label) = pool[order[0]].clone();
        Ok((
            winner,
            StepLog {
                step: format!("formation race vs {}", pool[0].1),
                candidates: pool.len(),
                top,
                chosen: Some(label),
                confirm: None,
                confirms: vec![],
            },
        ))
    }
}

/// Shortlist priority points contributed by a single card effect.
///
/// Mirrors Sense (`Good`/`Focus` +80, `Perfect` +110) with symmetric pricing for Logic
/// (`Impression`/`Motivation` +80, `Genki` +40, `boost_impression`/`MulRes` +110,
/// `gain_impression`/`gain_motivation`/`ScorePct` +80) and Anomaly (`Fullpower`/`Enthusiasm` +80,
/// `Stance` +60), without altering Sense or universal (`ExtraPlay`/`Draw`) weights.
fn effect_priority(effect: &Effect) -> f64 {
    match effect {
        Effect::ExtraPlay { .. } => 140.0,
        Effect::Gain {
            res:
                Resource::Good
                | Resource::Focus
                | Resource::Impression
                | Resource::Motivation
                | Resource::Fullpower
                | Resource::Enthusiasm,
            ..
        } => 80.0,
        Effect::Gain {
            res: Resource::Perfect,
            ..
        } => 110.0,
        Effect::Gain {
            res: Resource::Genki,
            ..
        } => 40.0,
        Effect::Buff { kind, .. } if kind == "boost_impression" => 110.0,
        Effect::Buff { kind, .. } if kind == "gain_impression" || kind == "gain_motivation" => 80.0,
        Effect::MulRes {
            res: Resource::Impression | Resource::Motivation,
            ..
        } => 110.0,
        Effect::ScorePct {
            res: ValueSource::Impression | ValueSource::Motivation | ValueSource::Genki,
            ..
        } => 80.0,
        Effect::Stance { .. } => 60.0,
        Effect::Draw { .. } => 45.0,
        _ => 0.0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use gk_rules::StanceKind;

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

    #[test]
    fn effect_priority_scores_logic_and_anomaly_above_filler() {
        let filler = Effect::Score {
            value: 5,
            times: 1,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        };
        assert_eq!(effect_priority(&filler), 0.0);

        // Sense weights unchanged.
        assert_eq!(effect_priority(&gain(Resource::Good, 3.0)), 80.0);
        assert_eq!(effect_priority(&gain(Resource::Focus, 3.0)), 80.0);
        assert_eq!(effect_priority(&gain(Resource::Perfect, 2.0)), 110.0);
        assert_eq!(effect_priority(&Effect::ExtraPlay { n: 1 }), 140.0);
        assert_eq!(effect_priority(&Effect::Draw { n: 1 }), 45.0);

        // Logic (review & aggressive) effects score positively above blank/filler.
        assert_eq!(effect_priority(&gain(Resource::Impression, 4.0)), 80.0);
        assert_eq!(effect_priority(&gain(Resource::Motivation, 4.0)), 80.0);
        assert_eq!(effect_priority(&gain(Resource::Genki, 6.0)), 40.0);
        assert_eq!(
            effect_priority(&Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 50.0,
                turns: None,
                per: String::new(),
            }),
            110.0
        );
        assert_eq!(
            effect_priority(&Effect::Buff {
                kind: "gain_impression".to_string(),
                value: 50.0,
                turns: Some(3),
                per: String::new(),
            }),
            80.0
        );
        assert_eq!(
            effect_priority(&Effect::MulRes {
                res: Resource::Impression,
                factor: 1.5,
            }),
            110.0
        );
        assert_eq!(
            effect_priority(&Effect::ScorePct {
                res: ValueSource::Impression,
                pct: 100.0,
                per: String::new(),
            }),
            80.0
        );
        assert_eq!(
            effect_priority(&Effect::ScorePct {
                res: ValueSource::Genki,
                pct: 100.0,
                per: String::new(),
            }),
            80.0
        );

        // Anomaly effects score positively above filler.
        assert_eq!(effect_priority(&gain(Resource::Fullpower, 5.0)), 80.0);
        assert_eq!(effect_priority(&gain(Resource::Enthusiasm, 5.0)), 80.0);
        assert_eq!(
            effect_priority(&Effect::Stance {
                kind: StanceKind::Strength,
                level: 1,
            }),
            60.0
        );
    }
}
