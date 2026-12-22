use super::*;
use gk_exam::CardId;

// Ordinary library cards already have IDs in BTreeMap order. Only per-copy
// exceptions can append IDs, and their relative order must be preserved.
pub(super) struct Prepared {
    exceptions: Vec<Card>,
    exception_ids: Vec<CardId>,
    pool: Arc<CardPool>,
}

impl Prepared {
    pub(super) fn new(
        exceptions: Vec<Card>,
        exception_ids: Vec<CardId>,
        pool: Arc<CardPool>,
    ) -> Self {
        Self {
            exceptions,
            exception_ids,
            pool,
        }
    }

    pub(super) fn pool(&self) -> Arc<CardPool> {
        Arc::clone(&self.pool)
    }

    pub(super) fn exception_ids(&self) -> &[CardId] {
        &self.exception_ids
    }
}

impl SimState<'_> {
    fn rebuild_battle_pool(&self) -> (Arc<CardPool>, Vec<CardId>) {
        let mut deck_cards: Vec<Card> = Vec::with_capacity(self.deck.len());
        let merged_owned;
        let effective_lib = if self.custom_rules.is_empty() {
            &self.env.cards
        } else {
            merged_owned = {
                let mut merged = self.env.cards.clone();
                for (name, rule) in &self.custom_rules {
                    merged.insert(name.clone(), rule.to_card(name.clone()));
                }
                merged
            };
            &merged_owned
        };
        for (index, name) in self.deck.iter().enumerate() {
            if let Some((_, rule)) = self.trained.get(&index) {
                deck_cards.push(rule.to_card(name.clone()));
            } else if let Some(c) = effective_lib.get(name) {
                deck_cards.push(c.clone());
            }
        }
        let (pool, deck_ids) = CardPool::build(&deck_cards, effective_lib);
        (Arc::new(pool), deck_ids)
    }

    pub(super) fn prepare_battle_pool(&mut self) -> (Arc<CardPool>, Vec<CardId>) {
        #[cfg(test)]
        if self.rebuild_pool {
            return self.rebuild_battle_pool();
        }
        // Legacy customizations replace library entries globally.
        if !self.custom_rules.is_empty() {
            return self.rebuild_battle_pool();
        }
        let mut exceptions = Vec::new();
        for (index, name) in self.deck.iter().enumerate() {
            if let Some((_, rule)) = self.trained.get(&index) {
                exceptions.push(rule.to_card(name.clone()));
            } else if let Some(card) = self.env.cards.get(name) {
                // Slot zero has a special definition. Also avoid assuming
                // externally supplied libraries always use canonical keys.
                if name == "眠気" {
                    exceptions.push(card.clone());
                } else if card.name != *name {
                    return self.rebuild_battle_pool();
                }
            }
        }
        if self
            .battle_pool
            .as_ref()
            .is_none_or(|p| p.exceptions != exceptions)
        {
            let slot =
                memo::active().map(|m| m.prepared_slot(memo::PreparedKey(exceptions.clone())));
            let build = || {
                let (pool, exception_ids) = CardPool::build(&exceptions, &self.env.cards);
                Arc::new(Prepared::new(exceptions, exception_ids, Arc::new(pool)))
            };
            self.battle_pool = Some(match slot {
                Some(slot) => slot.get_or_init(build).clone(),
                None => build(),
            });
        }
        let prepared = self.battle_pool.as_ref().unwrap();
        let mut exceptional = prepared.exception_ids.iter();
        let mut ids = Vec::with_capacity(self.deck.len());
        for (index, name) in self.deck.iter().enumerate() {
            if self.trained.contains_key(&index)
                || (name == "眠気" && self.env.cards.contains_key(name))
            {
                if let Some(&id) = exceptional.next() {
                    ids.push(id);
                }
            } else if self.env.cards.contains_key(name) {
                if let Some(id) = prepared.pool.id_by_name(name) {
                    ids.push(id);
                }
            }
        }
        (Arc::clone(&prepared.pool), ids)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn changed_and_reordered_instances() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut sim = initial_state(&env, &ProduceSimConfig::default(), None, 42).unwrap();
        let (opening, _) = sim.prepare_battle_pool();
        assert!(Arc::ptr_eq(&opening, &sim.prepare_battle_pool().0));
        let name = sim.deck[0].clone();
        sim.deck.push(name.clone());
        let mut rule = env.card_rules[&name].clone();
        rule.rules.clear();
        for i in 0..5 {
            match i {
                1 => {
                    sim.trained.insert(0, (vec![], rule.clone()));
                }
                2 => {
                    sim.deck.insert(1, "unknown".into());
                }
                3 => {
                    sim.trained.clear();
                }
                4 => {
                    sim.custom_rules.insert(name.clone(), rule.clone());
                }
                _ => {}
            }
            let (expected, ids) = sim.rebuild_battle_pool();
            let (actual, cached) = sim.prepare_battle_pool();
            assert_eq!(ids, cached);
            for id in ids {
                assert_eq!(expected.get(id), actual.get(id));
            }
        }
    }

    #[test]
    #[ignore = "requires local master data and release build"]
    fn paired_pool_campaigns() {
        let env = offer_tests::load_env().expect("local master data");
        let config = ProduceSimConfig {
            record_trace: true,
            support: Some(SupportLoadout::agitato_live_preset()),
            ..Default::default()
        };
        let mut probe = initial_state(&env, &config, None, 42).unwrap();
        for rebuild in [true, false] {
            probe.rebuild_pool = rebuild;
            let start = Instant::now();
            for _ in 0..256 {
                std::hint::black_box(probe.prepare_battle_pool());
            }
            eprintln!(
                "256 pool preparations rebuild={rebuild} {:?}",
                start.elapsed()
            );
        }
        let mut elapsed = [0.0; 2];
        for seed in 42..46 {
            let mut results = Vec::new();
            for rebuild in [seed % 2 == 0, seed % 2 != 0] {
                let mut sim = initial_state(&env, &config, None, seed).unwrap();
                sim.rebuild_pool = rebuild;
                let reward = midterm_reward(&env.items, &sim.info.plan, None, seed)
                    .unwrap()
                    .filter(|_| {
                        !sim.support
                            .support_items
                            .iter()
                            .any(|name| env.items.get(name).is_some_and(removes_basics))
                    });
                let start = Instant::now();
                let run = finish_run(sim, config.effective_base_sp_rate(), true, reward, None).unwrap();
                elapsed[rebuild as usize] += start.elapsed().as_secs_f64();
                results.push(serde_json::to_value(run).unwrap());
            }
            assert_eq!(results[0], results[1], "seed {seed}");
            eprintln!(
                "seed {seed} matched, cumulative rebuild {:.4}s cached {:.4}s",
                elapsed[1], elapsed[0]
            );
        }
        eprintln!(
            "4 matched campaigns, rebuild {:.4}s cached {:.4}s",
            elapsed[1], elapsed[0]
        );
    }
}
