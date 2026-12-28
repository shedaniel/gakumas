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
            // POLICY[SHOP-05] Take the highest positive LCB-gated edit before pricing another copy.
            let base_scores = &scores[0].scores;
            let Some(((edit, rule), _)) = candidates
                .into_iter()
                .zip(&scores[1..])
                .filter_map(|(cand, r)| {
                    let (_, delta, _, se) = crate::pick::paired_stats(&r.scores, base_scores);
                    let sc = Self::shop_training_lcb_score(delta, se, opts.deals);
                    (sc > 0.0).then_some((cand, sc))
                })
                .max_by(|a, b| a.1.total_cmp(&b.1))
            else {
                break;
            };
            used.insert(edit.index);
            receipt.push(self.apply_edit(edit, rule));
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
}
