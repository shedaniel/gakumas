//! Campaign mechanics shared by simulation and the receipt-conditioned audit.
use super::*;
use crate::pick::{normalize_stage_spec, rollout_resolved_decks_coupled};

pub(super) fn env_reward_required(master: &ProduceMaster, week: u32) -> bool {
    master.week_schedule(week).is_some_and(|s| {
        s.steps
            .iter()
            .any(|k| matches!(k.as_str(), "school" | "legend_lesson"))
    })
}

impl SimState<'_> {
    /// Divide the overflow *before* growth. The trained subject keeps the odd
    /// points. Use integral permille to avoid flooring an exact integer below it.
    pub(super) fn lesson_gains(
        &self,
        trained: usize,
        score: i32,
        clear: i32,
        split: bool,
    ) -> [i32; 3] {
        let overflow = if split { (score - clear).max(0) } else { 0 };
        let share = overflow / 3;
        std::array::from_fn(|i| {
            let key = ["vo", "da", "vi"][i];
            let base = if i == trained {
                score - overflow + share
            } else {
                share
            };
            let idol = self.info.growth_rate_permil.get(key);
            let bonus = self.support.para_bonus_pct.get(key);
            if self.legacy_mechanics {
                return (base as f64 * (1.0 + (idol as f64 / 10.0 + bonus) / 100.0)).round() as i32;
            }
            let raw = if i == trained {
                base + overflow % 3
            } else {
                base
            };
            raw * (1000 + idol + (bonus * 10.0).round() as i32) / 1000
        })
    }

    pub(super) fn install_memory_edit(&mut self, index: usize) {
        let name = &self.deck[index];
        let Some(picks) = self.support.memory_customs.get(name) else {
            return;
        };
        let Some(catalog) = self.env.customs.as_ref() else {
            return;
        };
        let Some(base) = self.env.card_rules.get(name) else {
            return;
        };
        let Some(entry) = catalog.get(name) else {
            return;
        };
        let rule = entry
            .variants
            .iter()
            .find(|v| v.picks == *picks)
            .and_then(|v| training::compile(base, entry, v))
            .or_else(|| catalog.rule_for_picks(name, base, picks));
        if let Some(rule) = rule {
            self.trained.insert(index, (picks.clone(), rule));
        }
    }

    pub(super) fn remove_copy(&mut self, index: usize) -> String {
        self.trained.remove(&index);
        for (i, edit) in self.trained.split_off(&index) {
            self.trained.insert(i - 1, edit);
        }
        self.deck.remove(index)
    }

    /// Price every reachable final level of one upgraded copy. Unsupported
    /// commands are unavailable, never paid for with a partial effect.
    pub(super) fn priced_edits(&self, index: usize) -> Vec<(training::Edit, CardRule)> {
        let name = &self.deck[index];
        let Some(entry) = self.env.customs.as_ref().and_then(|db| db.get(name)) else {
            return vec![];
        };
        let Some(base) = self.env.card_rules.get(name) else {
            return vec![];
        };
        if entry.upgrade != 1 || self.custom_rules.contains_key(name) {
            return vec![];
        }
        let picks = self
            .trained
            .get(&index)
            .map(|(p, _)| p.clone())
            .unwrap_or_else(|| vec![0; entry.options.len()]);
        let prices = entry
            .options
            .iter()
            .zip(&picks)
            .map(|(o, &n)| o.points.get(n..).unwrap_or_default().to_vec())
            .collect();
        let menu = training::Menu {
            index,
            name: name.clone(),
            prices,
            remaining: entry.max.saturating_sub(picks.iter().sum()),
            picks,
        };
        training::alternatives(&menu, entry, self.p_points)
            .unwrap_or_default()
            .into_iter()
            .filter_map(|edit| {
                let v = entry.variants.iter().find(|v| v.picks == edit.picks)?;
                Some((edit, training::compile(base, entry, v)?))
            })
            .collect()
    }

    pub(super) fn apply_edit(&mut self, edit: training::Edit, rule: CardRule) -> String {
        self.p_points -= edit.cost;
        self.trained.insert(edit.index, (edit.picks.clone(), rule));
        self.custom_count += edit.steps;
        for _ in 0..edit.steps {
            self.fire(MapEvent::Customize);
        }
        format!(
            "{}#{}{:?}(-{}P)",
            edit.name, edit.index, edit.picks, edit.cost
        )
    }

    pub(super) fn train_copies(&mut self, week: u32) -> (String, String) {
        self.fire(MapEvent::CustomizeStart);
        self.finish_training(week, HashSet::new())
    }

    pub(super) fn finish_training(&mut self, week: u32, mut used: HashSet<usize>) -> (String, String) {
        let label = "特別指導".to_string();
        let Some(limit) = self
            .env
            .master
            .consult
            .customize
            .as_ref()
            .map(|m| m.max_per_visit)
        else {
            return (label, "missing training limit".into());
        };
        const SCREEN_TRAINING_MAX_VARIANTS: usize = 12;
        const SCREEN_TRAINING_PRESCREEN_KEEP: usize = 8;
        let is_final_visit = week + 1 == self.env.master.final_week();

        let mut receipt = Vec::new();
        for _ in used.len()..limit as usize {
            let mut seen_copies: HashSet<(&str, Option<&[usize]>)> = HashSet::new();
            let mut candidates: Vec<_> = (0..self.deck.len())
                .filter(|i| !used.contains(i))
                .filter(|&i| {
                    if self.inner_policy == InnerPolicy::Full {
                        true
                    } else {
                        let slots = self.trained.get(&i).map(|(p, _)| p.as_slice());
                        seen_copies.insert((self.deck[i].as_str(), slots))
                    }
                })
                .flat_map(|i| self.priced_edits(i))
                .collect();
            if candidates.is_empty() {
                break;
            }
            if self.inner_policy == InnerPolicy::Screen
                && candidates.len() > SCREEN_TRAINING_MAX_VARIANTS
            {
                let maximal: Vec<_> = candidates
                    .iter()
                    .enumerate()
                    .filter(|(idx, (e, _))| {
                        !candidates.iter().enumerate().any(|(other_idx, (o, _))| {
                            other_idx != *idx
                                && o.index == e.index
                                && o.steps > e.steps
                                && o.picks.len() == e.picks.len()
                                && o.picks.iter().zip(&e.picks).all(|(a, b)| a >= b)
                        })
                    })
                    .map(|(idx, _)| idx)
                    .collect();
                if !maximal.is_empty() && maximal.len() < candidates.len() {
                    let mut keep = vec![false; candidates.len()];
                    for idx in maximal {
                        keep[idx] = true;
                    }
                    let mut i = 0usize;
                    candidates.retain(|_| {
                        let k = keep[i];
                        i += 1;
                        k
                    });
                }
            }
            let opts = self.shop_training_opts(week);
            let spec = self.eval_stage_spec(week);
            let Ok(mut norm) = normalize_stage_spec(&spec, Some(&self.env.master)) else {
                break;
            };
            let Ok(projection) = crate::pick::forecast::Projection::prepare(
                &spec,
                Some(&self.env.master),
                &mut norm,
                opts.seed0,
            ) else {
                break;
            };
            let Ok(base) = norm.resolve_deck(&norm.deck, &self.env.cards) else {
                break;
            };
            // Only run a 1-deal pre-screen when it strictly reduces total deck-deal rollouts
            // even without memo hits: (N + 1) * 1 + (K + 1) * deals < (N + 1) * deals.
            if self.inner_policy == InnerPolicy::Screen
                && opts.deals > 1
                && (candidates.len() + 1) * (opts.deals - 1)
                    > (SCREEN_TRAINING_PRESCREEN_KEEP + 1) * opts.deals
            {
                let mut pre_decks = Vec::with_capacity(candidates.len() + 1);
                pre_decks.push(base.clone());
                for (edit, rule) in &candidates {
                    let mut deck = base.clone();
                    deck[edit.index] = rule.to_card(edit.name.clone());
                    pre_decks.push(deck);
                }
                let pre_opts = RolloutOptions { deals: 1, ..opts };
                if let Ok(mut pre_scores) = rollout_resolved_decks_coupled(
                    &norm,
                    &pre_decks,
                    &self.env.cards,
                    &self.env.drinks,
                    pre_opts,
                    self.model,
                ) {
                    if crate::pick::forecast::grade_rows(
                        projection.as_ref(),
                        &mut pre_scores,
                        |_| false,
                    )
                    .is_ok()
                    {
                        let mut order: Vec<usize> = (0..candidates.len()).collect();
                        order.sort_by(|&a, &b| {
                            pre_scores[b + 1]
                                .mean
                                .total_cmp(&pre_scores[a + 1].mean)
                                .then_with(|| a.cmp(&b))
                        });
                        order.truncate(SCREEN_TRAINING_PRESCREEN_KEEP);
                        order.sort_unstable();
                        let mut keep = vec![false; candidates.len()];
                        for idx in order {
                            keep[idx] = true;
                        }
                        let mut i = 0usize;
                        candidates.retain(|_| {
                            let k = keep[i];
                            i += 1;
                            k
                        });
                    }
                }
            }
            let mut decks = vec![base.clone()];
            for (edit, rule) in &candidates {
                let mut deck = base.clone();
                deck[edit.index] = rule.to_card(edit.name.clone());
                decks.push(deck);
            }
            let Ok(mut scores) = rollout_resolved_decks_coupled(
                &norm,
                &decks,
                &self.env.cards,
                &self.env.drinks,
                opts,
                self.model,
            ) else {
                break;
            };
            // No edits, including the unchanged baseline, grow the deck.
            if crate::pick::forecast::grade_rows(projection.as_ref(), &mut scores, |_| false)
                .is_err()
            {
                break;
            }
            // POLICY[SHOP-05] Take the highest positive LCB-gated edit before pricing another copy;
            // at W17 (`is_final_visit`), unspent P-points have zero continuation value, so never
            // reject all strictly-dominating edits due to MC noise or strand zero-opportunity-cost
            // strictly-dominating extensions on the chosen copy.
            let base_scores = &scores[0].scores;
            let evals: Vec<(f64, f64, bool)> = candidates
                .iter()
                .zip(&scores[1..])
                .map(|((edit, rule), r)| {
                    let (_, delta, _, se) = crate::pick::paired_stats(&r.scores, base_scores);
                    let lcb = Self::shop_training_lcb_score(delta, se, opts.deals);
                    let dom = self
                        .trained
                        .get(&edit.index)
                        .map(|(_, cur)| cur)
                        .or_else(|| self.env.card_rules.get(&edit.name))
                        .is_some_and(|cur| training::rule_strictly_dominates(cur, rule));
                    (delta, lcb, dom)
                })
                .collect();
            let chosen_idx = evals
                .iter()
                .enumerate()
                .filter(|(_, (_, lcb, _))| *lcb > 0.0)
                .max_by(|(ia, (_, la, _)), (ib, (_, lb, _))| {
                    la.total_cmp(lb).then_with(|| ia.cmp(ib))
                })
                .map(|(i, _)| i)
                .or_else(|| {
                    if !is_final_visit {
                        return None;
                    }
                    evals
                        .iter()
                        .enumerate()
                        .filter(|(_, (_, _, dom))| *dom)
                        .max_by(|(ia, (da, la, _)), (ib, (db, lb, _))| {
                            da.total_cmp(db)
                                .then_with(|| la.total_cmp(lb))
                                .then_with(|| candidates[*ib].0.cost.cmp(&candidates[*ia].0.cost))
                                .then_with(|| ia.cmp(ib))
                        })
                        .map(|(i, _)| i)
                });
            let Some(mut best_idx) = chosen_idx else {
                break;
            };
            if is_final_visit {
                let best_copy = candidates[best_idx].0.index;
                let rem_slots_after = (limit as usize).saturating_sub(used.len() + 1);
                let max_reserve: i32 = if rem_slots_after == 0 {
                    0
                } else {
                    let mut per_other: BTreeMap<usize, i32> = BTreeMap::new();
                    for (e, _) in &candidates {
                        if e.index != best_copy {
                            per_other
                                .entry(e.index)
                                .and_modify(|m| *m = (*m).max(e.cost))
                                .or_insert(e.cost);
                        }
                    }
                    let mut costs: Vec<i32> = per_other.into_values().collect();
                    costs.sort_unstable_by(|a, b| b.cmp(a));
                    costs.into_iter().take(rem_slots_after).sum()
                };
                let zero_opp_exts: Vec<usize> = candidates
                    .iter()
                    .enumerate()
                    .filter(|&(j, (e, r))| {
                        j != best_idx
                            && e.index == best_copy
                            && self.p_points - e.cost >= max_reserve
                            && training::rule_strictly_dominates(&candidates[best_idx].1, r)
                    })
                    .map(|(j, _)| j)
                    .collect();
                if let Some(&upgraded_idx) = zero_opp_exts
                    .iter()
                    .filter(|&&j| {
                        !zero_opp_exts.iter().any(|&k| {
                            k != j
                                && training::rule_strictly_dominates(
                                    &candidates[j].1,
                                    &candidates[k].1,
                                )
                        })
                    })
                    .max_by(|&&a, &&b| {
                        evals[a]
                            .0
                            .total_cmp(&evals[b].0)
                            .then_with(|| evals[a].1.total_cmp(&evals[b].1))
                            .then_with(|| candidates[a].0.steps.cmp(&candidates[b].0.steps))
                            .then_with(|| a.cmp(&b))
                    })
                {
                    best_idx = upgraded_idx;
                }
            }
            let (edit, rule) = candidates.swap_remove(best_idx);
            used.insert(edit.index);
            receipt.push(self.apply_edit(edit, rule));
        }
        // W17 post-loop top-off: if already-customized copies still have affordable
        // strictly-dominating levels and unspent P-points have zero continuation value,
        // never strand those free upgrades.
        if is_final_visit && self.p_points > 0 && !used.is_empty() {
            let mut used_sorted: Vec<usize> = used.iter().copied().collect();
            used_sorted.sort_unstable();
            loop {
                let mut dom_cands: Vec<(training::Edit, CardRule)> = used_sorted
                    .iter()
                    .flat_map(|&idx| {
                        let cur = self
                            .trained
                            .get(&idx)
                            .map(|(_, r)| r)
                            .or_else(|| self.env.card_rules.get(&self.deck[idx]));
                        self.priced_edits(idx)
                            .into_iter()
                            .filter(move |(_, r)| {
                                cur.is_some_and(|c| training::rule_strictly_dominates(c, r))
                            })
                    })
                    .collect();
                if dom_cands.is_empty() {
                    break;
                }
                let chosen = if dom_cands.len() == 1 {
                    0
                } else {
                    let opts = self.shop_training_opts(week);
                    let spec = self.eval_stage_spec(week);
                    let picked = normalize_stage_spec(&spec, Some(&self.env.master))
                        .ok()
                        .and_then(|mut norm| {
                            let projection = crate::pick::forecast::Projection::prepare(
                                &spec,
                                Some(&self.env.master),
                                &mut norm,
                                opts.seed0,
                            )
                            .ok()?;
                            let base = norm.resolve_deck(&norm.deck, &self.env.cards).ok()?;
                            let mut decks = Vec::with_capacity(dom_cands.len() + 1);
                            decks.push(base.clone());
                            for (edit, rule) in &dom_cands {
                                let mut deck = base.clone();
                                deck[edit.index] = rule.to_card(edit.name.clone());
                                decks.push(deck);
                            }
                            let mut scores = rollout_resolved_decks_coupled(
                                &norm,
                                &decks,
                                &self.env.cards,
                                &self.env.drinks,
                                opts,
                                self.model,
                            )
                            .ok()?;
                            crate::pick::forecast::grade_rows(
                                projection.as_ref(),
                                &mut scores,
                                |_| false,
                            )
                            .ok()?;
                            let base_scores = &scores[0].scores;
                            let deltas: Vec<f64> = scores[1..]
                                .iter()
                                .map(|r| crate::pick::paired_stats(&r.scores, base_scores).1)
                                .collect();
                            (0..dom_cands.len())
                                .filter(|&j| {
                                    // Prefer maximal zero-opportunity-cost extensions when affordable.
                                    let max_other: i32 = dom_cands
                                        .iter()
                                        .filter(|(e, _)| e.index != dom_cands[j].0.index)
                                        .map(|(e, _)| e.cost)
                                        .max()
                                        .unwrap_or(0);
                                    !dom_cands.iter().enumerate().any(|(k, (ek, rk))| {
                                        k != j
                                            && ek.index == dom_cands[j].0.index
                                            && self.p_points - ek.cost >= max_other
                                            && training::rule_strictly_dominates(
                                                &dom_cands[j].1,
                                                rk,
                                            )
                                    })
                                })
                                .max_by(|&a, &b| {
                                    deltas[a]
                                        .total_cmp(&deltas[b])
                                        .then_with(|| dom_cands[a].0.steps.cmp(&dom_cands[b].0.steps))
                                        .then_with(|| dom_cands[b].0.cost.cmp(&dom_cands[a].0.cost))
                                        .then_with(|| a.cmp(&b))
                                })
                        });
                    picked.unwrap_or(0)
                };
                let (edit, rule) = dom_cands.swap_remove(chosen);
                receipt.push(self.apply_edit(edit, rule));
            }
        }
        (
            label,
            if receipt.is_empty() {
                format!("none (P={})", self.p_points)
            } else {
                receipt.join(", ")
            },
        )
    }
}

#[cfg(test)]
#[path = "../../../tools/exam/agitato_differential.rs"]
mod differential;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sim::offer_tests::load_env;

    #[test]
    fn lesson_remainder_belongs_to_trained_stat_before_floor() {
        let Some(env) = load_env() else { return };
        let cfg = crate::formation::second(&env).unwrap();
        let mut s = initial_state(&env, &cfg, None, 0).unwrap();
        // 248 - 90 leaves two after splitting the 158 excess into thirds.
        assert_eq!(s.lesson_gains(1, 248, 90, true), [61, 174, 61]);
        assert_eq!(s.lesson_gains(1, 248, 90, false), [0, 301, 0]);
        s.legacy_mechanics = true;
        assert_eq!(s.lesson_gains(1, 248, 90, true), [61, 172, 61]);
    }

    #[test]
    fn memory_edits_arrive_with_the_granted_copy() {
        let Some(env) = load_env() else { return };
        let mut cfg = crate::formation::second(&env).unwrap();
        let support = cfg.support.as_mut().unwrap();
        support.memory_cards_after_midterm = vec!["楽観的+".into()];
        support
            .memory_customs
            .insert("楽観的+".into(), vec![0, 2, 1]);
        let mut s = initial_state(&env, &cfg, None, 0).unwrap();
        s.acquire_card("楽観的+");
        assert!(s.eval_stage_spec(9).custom_instances.is_empty());
        s.grant_midterm_memories();
        let idx = s.deck.len() - 1;
        assert_eq!(s.deck[idx], s.deck[idx - 1]);
        assert_eq!(s.trained.keys().copied().collect::<Vec<_>>(), vec![idx]);
        assert_eq!(s.custom_count, 0);
    }

    #[test]
    fn observed_pages_and_legacy_control() {
        let Some(env) = load_env() else { return };
        for w in [1, 2, 4, 6, 7, 12, 14, 15, 16] {
            assert!(env_reward_required(&env.master, w));
            let mut cfg = ProduceSimConfig {
                deals: 1,
                ..Default::default()
            };
            cfg.reward_policy = RewardPolicy::Observed;
            let mut s = initial_state(&env, &cfg, None, 10).unwrap();
            s.begin_week(w);
            let n = s.deck.len();
            s.pick_card_from_3(w, &["楽観的".into()], true, None);
            assert_eq!(s.deck.len(), n + 1, "W{w}");
        }
        assert!(!env_reward_required(&env.master, 11));
        assert!(RewardPolicy::Legacy.can_skip(true));
    }

    #[test]
    fn no_grade_input_before_midterm_and_no_implicit_opt_in() {
        let Some(env) = load_env() else { return };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 0).unwrap();
        s.exam_log.push(ExamTrace {
            kind: "midterm".into(),
            score: 36833,
            rank: 1,
            ..Default::default()
        });
        s.week = 11;
        assert!(s.eval_stage_spec(11).forecast.is_none());
        s.rank_by_evaluation = true;
        s.week = 10;
        assert!(s.eval_stage_spec(11).forecast.is_none());
        s.week = 11;
        let f = s.eval_stage_spec(11).forecast.unwrap();
        assert!(f.rank_by_evaluation);
        assert_eq!((f.midterm_score, f.midterm_rank), (36833, 1));
    }

    #[test]
    fn two_training_slots_four_edits_one_ordinary_twin() {
        let Some(env) = load_env() else { return };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 0).unwrap();
        s.deck = ["眠気", "楽観的+", "楽観的+", "存在感+"]
            .map(String::from)
            .to_vec();
        s.p_points = 270;
        for (index, picks, cost) in [(2, vec![0, 2, 1], 150), (3, vec![1, 0], 40)] {
            let (edit, rule) = s
                .priced_edits(index)
                .into_iter()
                .find(|(e, _)| e.picks == picks)
                .unwrap();
            assert_eq!(edit.cost, cost);
            s.apply_edit(edit, rule);
        }
        assert_eq!((s.p_points, s.custom_count, s.trained.len()), (80, 4, 2));
        assert!(s.priced_edits(2).is_empty());
        s.remove_copy(0);
        let norm = normalize_stage_spec(&s.eval_stage_spec(17), Some(&env.master)).unwrap();
        let cards = norm.resolve_deck(&norm.deck, &env.cards).unwrap();
        assert_eq!(cards[0], env.cards["楽観的+"]);
        assert_ne!(cards[1], cards[0]);
        assert_ne!(cards[2], env.cards["存在感+"]);
        s.change_card(1, "楽観的");
        assert!(!s.trained.contains_key(&1));
        s.remove_copy(2);
        assert!(s.trained.is_empty());
    }

    #[test]
    fn w17_finish_training_accepts_strictly_dominating_followup_and_spends_stranded_p() {
        let Some(env) = load_env() else { return };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 0).unwrap();
        s.week = 17;
        s.deck = vec![
            "距離感の基本+".into(),
            "距離感の基本".into(),
            "意識の基本".into(),
            "セルフケアの基本".into(),
            "ワクワクが止まらない+".into(),
        ];
        s.p_points = 320;
        // Pre-apply [1, 0, 0] (開始時手札に入る) to ワクワクが止まらない+ at slot 4,
        // mirroring Kotone Garakuta's live W17 hist[314] state.
        let (init_edit, init_rule) = s
            .priced_edits(4)
            .into_iter()
            .find(|(e, _)| e.picks == [1, 0, 0])
            .unwrap();
        s.apply_edit(init_edit, init_rule.clone());
        let p_before = s.p_points;
        // Slot 0 already used (1 of 2 cards); slot 4 is the 2nd card already in `used`.
        let mut used = HashSet::new();
        used.insert(0usize);
        used.insert(4usize);
        let (_label, receipt) = s.finish_training(17, used);
        assert!(
            s.p_points < p_before,
            "W17 post-loop top-off must take a strictly-dominating level instead of stranding P: receipt={receipt}"
        );
        let (picks, final_rule) = s.trained.get(&4).expect("slot 4 remains trained");
        assert!(
            picks[1] + picks[2] >= 1 && training::rule_strictly_dominates(&init_rule, final_rule),
            "expected a strictly-dominating level applied on ワクワクが止まらない+, got picks={picks:?}"
        );
    }
}
