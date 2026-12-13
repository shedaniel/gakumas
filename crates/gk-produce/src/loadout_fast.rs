//! Propose a bounded number of full formations, then use the emulator to choose among them.
//! The estimates below are shortlist priorities in approximate stat points, never reported scores.

use super::{Combo, Search, StepLog};
use crate::loadout::{EventEffect, TriggerKind, MEMORY_SLOTS, OWN_SUPPORT_SLOTS, STAT_KEYS};
use crate::master::IdolPlanInfo;
use crate::pick::ProduceError;
use crate::sim::SupportLoadout;
use gk_rules::{Effect, Resource};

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
                let lo = crate::loadout::build_loadout(self.cats, &self.spec(&next), &self.plan)?;
                let v = priority(&lo, share, 100.0 * (1.0 - self.base.base_sp_rate));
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
            let lo = crate::loadout::build_loadout(self.cats, &spec, &self.plan)?;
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
                        points += match effect {
                            Effect::ExtraPlay { .. } => 140.0,
                            Effect::Gain {
                                res: Resource::Good | Resource::Focus,
                                ..
                            } => 80.0,
                            Effect::Gain {
                                res: Resource::Perfect,
                                ..
                            } => 110.0,
                            Effect::Draw { .. } => 45.0,
                            _ => 0.0,
                        };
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
