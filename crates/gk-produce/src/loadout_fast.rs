//! Propose a bounded number of full formations, then use the emulator to choose among them.
//! The estimates below are shortlist priorities in approximate stat points, never reported scores.

use super::{Combo, Search, StepLog};
use crate::loadout::{EventEffect, TriggerKind, MEMORY_SLOTS, OWN_SUPPORT_SLOTS, STAT_KEYS};
use crate::master::IdolPlanInfo;
use crate::pick::{LogicSpecialty, ProduceError, infer_logic_specialty_from_deck};
use crate::sim::SupportLoadout;
use gk_rules::{Effect, Resource, ValueSource};

/// Maximum number of distinct-card memories shortlisted for simulation-backed coordinate refinement.
const MEMORY_SHORTLIST_LEN: usize = 12;

/// Mild discount for `after_midterm` memories in the static shortlist: they miss W1–W9 lessons and
/// Midterm, but participate in W10–W18 and the Final Exam (which dominates 評価値 and placement
/// cliffs). Keep this close to 1.0 so high-impact Final Exam engine cards are never buried beneath
/// weak `ProduceStart` fillers.
const AFTER_MIDTERM_WEIGHT: f64 = 0.90;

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

    /// Infer the idol's Logic sub-specialty (`Impression` vs `Motivation` vs `Mixed`), reading
    /// `IdolPlanInfo.specialty` / `family` first and falling back to its signature card's AST
    /// effects only when masterdata specialty/family is missing or unrecognized.
    fn idol_logic_specialty(&self, info: &IdolPlanInfo) -> Option<LogicSpecialty> {
        if self.plan != "ロジック" {
            return None;
        }
        if let Some(spec) = crate::pick::logic_specialty_from_idol_info(info) {
            return Some(spec);
        }
        if info.signature_card_name.is_empty() {
            return None;
        }
        let deck = [info.signature_card_name.clone()];
        let empty = std::collections::BTreeMap::new();
        Some(infer_logic_specialty_from_deck(
            &deck,
            &self.env.cards,
            &empty,
        ))
    }

    /// Rank distinct-card memories by ability value + AST card value and return the top
    /// `MEMORY_SHORTLIST_LEN` candidate indices (highest priority first).
    fn memory_shortlist(
        &self,
        share: [f64; 3],
        specialty: Option<LogicSpecialty>,
    ) -> Result<Vec<usize>, ProduceError> {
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
                    // POLICY[LOADOUT-06] Price card traits and apply a mild discount for arrivals after midterm.
                    let mut points = 40.0;
                    if card.upgraded {
                        points += 35.0;
                    }
                    if !c.custom_picks.is_empty() {
                        points += 20.0;
                    }
                    if card.rarity.eq_ignore_ascii_case("SSR") {
                        points += 25.0;
                    }
                    for effect in &card.effects {
                        points += effect_priority_for_specialty(effect, specialty);
                    }
                    v += points.max(0.0) * if c.after_midterm { AFTER_MIDTERM_WEIGHT } else { 1.0 };
                }
            }
            ranked.push((i, v));
        }
        ranked.sort_by(|a, b| b.1.total_cmp(&a.1));
        // POLICY[LOADOUT-06] Prefer distinct produce cards and cap the shortlist for coordinate refinement.
        let mut names = std::collections::BTreeSet::new();
        ranked.retain(|&(i, _)| {
            self.cands.memories[i]
                .card
                .as_ref()
                .is_none_or(|c| names.insert(c.name.trim_end_matches('+')))
        });
        Ok(ranked
            .into_iter()
            .take(MEMORY_SHORTLIST_LEN)
            .map(|(i, _)| i)
            .collect())
    }

    pub(super) fn fast_race(
        &mut self,
        info: &IdolPlanInfo,
    ) -> Result<(Combo, Vec<StepLog>), ProduceError> {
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
        let specialty = self.idol_logic_specialty(info);
        let shortlist = self.memory_shortlist(main, specialty)?;
        let initial_mem: Vec<usize> = shortlist.iter().copied().take(MEMORY_SLOTS).collect();

        // Step 1: Race the proposed support formations paired with the top-ranked memory quartet.
        let mut pool = Vec::new();
        for share in [main, split([0.45, 0.40, 0.15])] {
            let mut c = self.support_set(share)?;
            c.mem = initial_mem.clone();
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
        let (order, _, top) = self
            .race(&pool[0].0, &pool)?
            .expect("at least the initial formation");
        let (mut cur, label) = pool[order[0]].clone();
        let mut steps = vec![StepLog {
            step: format!("formation race vs {}", pool[0].1),
            candidates: pool.len(),
            top,
            chosen: Some(label),
            confirm: None,
            confirms: vec![],
        }];

        // Step 2: Simulation-backed coordinate refinement over the memory shortlist.
        // Optimize slots from weakest static rank to strongest so each memory is evaluated
        // for actual Midterm/Final Exam + 評価値 impact in the context of a full 4-memory deck.
        if shortlist.len() > MEMORY_SLOTS {
            for &old_mem in initial_mem.iter().rev() {
                let Some(slot) = cur.mem.iter().position(|&m| m == old_mem) else {
                    continue;
                };
                let mut mpool = vec![(cur.clone(), format!("keep {}", self.label(&cur, Some((false, old_mem)))))];
                for &cand_mem in &shortlist {
                    if cur.mem.contains(&cand_mem) {
                        continue;
                    }
                    let mut next = cur.clone();
                    next.mem[slot] = cand_mem;
                    next.mem.sort_unstable();
                    let swap_label = format!(
                        "{} → {}",
                        self.label(&cur, Some((false, old_mem))),
                        self.label(&cur, Some((false, cand_mem)))
                    );
                    mpool.push((next, swap_label));
                }
                if mpool.len() <= 1 {
                    continue;
                }
                let Some((morder, best_delta, mtop)) = self.race(&cur, &mpool)? else {
                    continue;
                };
                let best_idx = morder[0];
                // Guard against multi-candidate winner's curse on small fast-race seed counts:
                // require a positive 1-SE lower confidence bound (mean > se) to displace an incumbent slot.
                let improved = best_idx != 0 && best_delta.mean > best_delta.se && best_delta.mean > 0.0;
                let chosen_label = if improved {
                    cur = mpool[best_idx].0.clone();
                    mpool[best_idx].1.clone()
                } else {
                    mpool[0].1.clone()
                };
                steps.push(StepLog {
                    step: format!("memory refine {}", self.label(&cur, Some((false, old_mem)))),
                    candidates: mpool.len(),
                    top: mtop,
                    chosen: Some(chosen_label),
                    confirm: None,
                    confirms: vec![],
                });
            }
        }

        Ok((cur, steps))
    }
}

/// Shortlist priority points contributed by a single card effect (plan-symmetric default).
///
/// Mirrors Sense (`Good`/`Focus` +80, `Perfect` +110) with symmetric pricing for Logic
/// (`Impression`/`Motivation` +80, `Genki` +40, `boost_impression`/`MulRes` +110,
/// `gain_impression`/`gain_motivation`/`ScorePct` +80) and Anomaly (`Fullpower`/`Enthusiasm` +80,
/// `Stance` +60), plus universal high-impact AST effects (`ExtraTurn` +160, `ExtraPlay` +140,
/// `RepeatNext` +140, persistent `Trigger` engines, `Delayed`/`If`/`StageStart` recursion,
/// `Zone` trouble penalty / hand-upgrade bonus).
#[cfg(test)]
fn effect_priority(effect: &Effect) -> f64 {
    effect_priority_for_specialty(effect, None)
}

fn effect_priority_for_specialty(effect: &Effect, specialty: Option<LogicSpecialty>) -> f64 {
    let imp_scale = if specialty == Some(LogicSpecialty::Motivation) {
        0.4
    } else {
        1.0
    };
    let mot_scale = if specialty == Some(LogicSpecialty::Impression) {
        0.4
    } else {
        1.0
    };
    match effect {
        Effect::ExtraTurn { n } => 160.0 * (*n).max(1) as f64,
        Effect::ExtraPlay { n } => 140.0 * (*n).max(1) as f64,
        Effect::RepeatNext { n, .. } => 140.0 * (*n).max(1) as f64,
        Effect::Trigger(t) => {
            let inner: f64 = t
                .then
                .iter()
                .map(|e| effect_priority_for_specialty(e, specialty))
                .sum();
            let has_score = t.then.iter().any(|e| matches!(e, Effect::Score { .. }));
            let base = inner.max(if has_score { 60.0 } else { 0.0 });
            if base > 0.0 {
                80.0 + 1.5 * base
            } else {
                0.0
            }
        }
        Effect::Delayed { then, .. } => {
            0.8 * then
                .iter()
                .map(|e| effect_priority_for_specialty(e, specialty))
                .sum::<f64>()
        }
        Effect::If { then, .. } => {
            0.5 * then
                .iter()
                .map(|e| effect_priority_for_specialty(e, specialty))
                .sum::<f64>()
        }
        Effect::StageStart { then } => then
            .iter()
            .map(|e| effect_priority_for_specialty(e, specialty))
            .sum(),
        Effect::Zone { op, .. } => {
            if op == "gen_sleepy" || op.starts_with("gen_trouble") {
                -90.0
            } else if op == "upgrade_hand" || op == "upgrade_deck" {
                60.0
            } else {
                0.0
            }
        }
        Effect::Gain {
            res:
                Resource::Good
                | Resource::Focus
                | Resource::Fullpower
                | Resource::Enthusiasm,
            ..
        } => 80.0,
        Effect::Gain {
            res: Resource::Impression,
            ..
        } => 80.0 * imp_scale,
        Effect::Gain {
            res: Resource::Motivation,
            ..
        } => 80.0 * mot_scale,
        Effect::Gain {
            res: Resource::Perfect,
            ..
        } => 110.0,
        Effect::Gain {
            res: Resource::Genki,
            ..
        } => 40.0 * mot_scale,
        Effect::Buff { kind, .. } if kind == "boost_impression" => 110.0 * imp_scale,
        Effect::Buff { kind, .. } if kind == "gain_impression" => 80.0 * imp_scale,
        Effect::Buff { kind, .. } if kind == "gain_motivation" => 80.0 * mot_scale,
        Effect::MulRes {
            res: Resource::Impression,
            ..
        } => 110.0 * imp_scale,
        Effect::MulRes {
            res: Resource::Motivation,
            ..
        } => 110.0 * mot_scale,
        Effect::ScorePct {
            res: ValueSource::Impression,
            ..
        } => 80.0 * imp_scale,
        Effect::ScorePct {
            res: ValueSource::Motivation | ValueSource::Genki,
            ..
        } => 80.0 * mot_scale,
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

        // High-impact AST effects: ExtraTurn, RepeatNext, persistent Trigger engines,
        // Delayed/If/StageStart recursion, and Zone trouble penalty / hand upgrade bonus.
        assert_eq!(effect_priority(&Effect::ExtraTurn { n: 1 }), 160.0);
        assert_eq!(
            effect_priority(&Effect::RepeatNext {
                n: 1,
                active_only: false,
                uses: 1,
                turns: None,
                filter: String::new(),
            }),
            140.0
        );
        let imp_trigger = Effect::Trigger(gk_rules::TriggerData {
            event: gk_rules::TriggerEvent::Use,
            then: vec![Effect::ScorePct {
                res: ValueSource::Impression,
                pct: 50.0,
                per: String::new(),
            }],
            filter: String::new(),
            n: 0,
            limit: None,
            turns: None,
            cond: None,
            until: None,
            direct: false,
        });
        assert_eq!(effect_priority(&imp_trigger), 200.0);
        assert!(
            effect_priority(&Effect::Zone {
                op: "gen_sleepy".to_string(),
                n: 1,
                src: String::new(),
                where_: "random".to_string(),
                name: String::new(),
            }) < 0.0
        );
        assert_eq!(
            effect_priority(&Effect::Zone {
                op: "upgrade_hand".to_string(),
                n: 1,
                src: String::new(),
                where_: String::new(),
                name: String::new(),
            }),
            60.0
        );
    }

    #[test]
    fn specialty_weights_and_after_midterm_do_not_bury_final_engines() {
        // Impression-specialty idol weights Impression triggers/effects above off-specialty Motivation.
        let imp_gain = gain(Resource::Impression, 5.0);
        let mot_gain = gain(Resource::Motivation, 5.0);
        assert!(
            effect_priority_for_specialty(&imp_gain, Some(LogicSpecialty::Impression))
                > effect_priority_for_specialty(&mot_gain, Some(LogicSpecialty::Impression))
        );
        assert!(
            effect_priority_for_specialty(&mot_gain, Some(LogicSpecialty::Motivation))
                > effect_priority_for_specialty(&imp_gain, Some(LogicSpecialty::Motivation))
        );

        // An after_midterm SSR ExtraTurn + ExtraPlay card (e.g. 私がスター) must outrank an
        // early ProduceStart R off-specialty card (e.g. がむしゃら+) after AFTER_MIDTERM_WEIGHT.
        let late_ssr_engine = (40.0
            + 25.0
            + effect_priority_for_specialty(&Effect::ExtraTurn { n: 1 }, Some(LogicSpecialty::Impression))
            + effect_priority_for_specialty(&Effect::ExtraPlay { n: 1 }, Some(LogicSpecialty::Impression)))
            * AFTER_MIDTERM_WEIGHT;
        let early_r_offspec = 40.0
            + 35.0
            + effect_priority_for_specialty(&gain(Resource::Genki, 2.0), Some(LogicSpecialty::Impression))
            + effect_priority_for_specialty(&gain(Resource::Motivation, 3.0), Some(LogicSpecialty::Impression));
        assert!(
            late_ssr_engine > early_r_offspec,
            "expected after_midterm SSR engine ({late_ssr_engine}) > early off-specialty R ({early_r_offspec})"
        );
    }
}
