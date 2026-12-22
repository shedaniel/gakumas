//! Simulator bridge from a pinned three-answer menu to the shared event ranker.
use super::*;
use crate::master::EventSuggestionRecord;
use std::sync::OnceLock;

type Menu = [String; 3];

fn menus(kind: &str, phase: &str, plan: &str) -> Option<&'static [Menu]> {
    static DATA: OnceLock<BTreeMap<String, Vec<Menu>>> = OnceLock::new();
    let db = DATA.get_or_init(|| {
        serde_json::from_str(include_str!("../fixtures/event_menus.json"))
            .expect("invalid pinned event menus")
    });
    db.get(&format!("{kind}|{phase}|{plan}")).map(Vec::as_slice)
}

#[derive(Debug)]
struct Choice<'a> {
    row: &'a EventSuggestionRecord,
    family: &'a str,
    change: bool,
    stat: Option<(&'a str, i32)>,
    recovery: Option<f64>,
}

impl<'a> Choice<'a> {
    fn parse(row: &'a EventSuggestionRecord, kind: &str, phase: &str, plan: &str) -> Option<Self> {
        if row.kind.as_deref() != Some(kind)
            || row.phase.as_deref() != Some(phase)
            || row.plan.as_deref() != Some(plan)
            || row.stamina_cost < 0
            || row.p_point_cost < 0
            || !row.always_successful
            || row.success_rate != 1.0
        {
            return None;
        }
        let (verb, family) = row.action.as_deref()?.split_once('_')?;
        let change = match verb {
            "change" => true,
            "get" => false,
            _ => return None,
        };
        // The catalog extractor checks this literal grant on every row.
        // Older snapshots omitted the field. Never override an explicit mismatch.
        let grant = if change { "p_card-00-acc-0_002" } else { "" };
        if row.granted_card_id.as_deref().is_some_and(|id| id != grant) {
            return None;
        }
        let (mut stat, mut recovery, mut drink, mut card) = (None, None, false, false);
        for effect in &row.effects {
            match effect["type"].as_str()? {
                "stat_gain" if kind == "school" && stat.is_none() => {
                    let axis = effect["stat"].as_str()?;
                    let gain = i32::try_from(effect["min"].as_i64()?).ok()?;
                    if !matches!(axis, "vo" | "da" | "vi")
                        || row.stat.as_deref() != Some(axis)
                        || gain <= 0
                        || effect["max"] != effect["min"]
                    {
                        return None;
                    }
                    stat = Some((axis, gain));
                }
                "stamina_recover_pct" if kind == "activity" && recovery.is_none() => {
                    let pct = effect["pct"].as_f64()?;
                    if !(0.0 < pct && pct <= 100.0) {
                        return None;
                    }
                    recovery = Some(pct);
                }
                "drink_select" if kind == "activity" && !drink && effect["min_rarity"] == "SR" => {
                    drink = true
                }
                "card_change"
                    if change
                        && !card
                        && effect["count"] == 1
                        && effect["upgraded"] == false
                        && effect["family"] == family =>
                {
                    card = true
                }
                "card_select" if !change && !card && effect["family"] == family => card = true,
                _ => return None,
            }
        }
        if !card || !(stat.is_some() || (recovery.is_some() && drink)) {
            return None;
        }
        Some(Self {
            row,
            family,
            change,
            stat,
            recovery,
        })
    }
}

impl<'a> SimState<'a> {
    fn evaluate_menu(&self, week: u32, kind: &str, ids: &Menu) -> Option<Choice<'a>> {
        let master = &self.env.master;
        let slot = master.week_schedule(week)?;
        let phase = slot.event_phase.as_deref()?;
        if !slot.steps.iter().any(|s| s == kind)
            || !menus(kind, phase, &self.info.plan)?.contains(ids)
        {
            return None;
        }
        let mut rows = Vec::new();
        for id in ids {
            let mut matched = master.events.suggestions.iter().filter(|s| &s.id == id);
            let row = Choice::parse(matched.next()?, kind, phase, &self.info.plan)?;
            if matched.next().is_some() {
                return None;
            }
            rows.push(row);
        }
        let choices = rows
            .iter()
            .map(|c| EventChoiceInput {
                text: c.row.text.clone(),
                tooltip: None,
            })
            .collect::<Vec<_>>();
        let info = self.info;
        let family = specialty_to_family(if info.family.is_empty() {
            &info.specialty
        } else {
            &info.family
        });
        let state = EventEvalState {
            stamina: self.stamina,
            max_stamina: self.max_stamina,
            p_points: self.p_points,
            drinks_count: self.drinks.len(),
            max_drinks: master.scenario.settings.drink_limit.max(1) as usize,
            stats: self.stats_map(),
            stat_weights: self.stat_weights,
            stat_cap: self.stat_cap as f64,
            week,
            plan: Some(info.plan.clone()),
            family: Some(family.into()),
            event_phase: Some(phase.into()),
        };
        // POLICY[EVENT-01] Inner rollout event menu proxy (live `event_choice` uses `produce_terminal`).
        let ranked = rank_event_choices(&choices, &state, Some(master));
        if ranked.len() != 3
            || ranked.iter().any(|r| {
                r.score.is_none()
                    || r.matched_effect_id.as_ref() != Some(&rows[r.choice_index].row.id)
            })
        {
            return None;
        }
        let index = ranked
            .iter()
            .find(|r| {
                let c = &rows[r.choice_index];
                c.row.p_point_cost <= self.p_points
                    && c.row.stamina_cost <= self.stamina
                    && (!c.change
                        || self.deck.iter().any(|n| {
                            self.env
                                .cards
                                .get(n)
                                .is_some_and(|c| c.card_type != CardType::Trouble)
                        }))
            })?
            .choice_index;
        Some(rows.remove(index))
    }

    /// Sample legal replacements and rank post-change decks directly via coupled rollouts
    /// (used by `terminal::Choice::Event { card_change: true, .. }`).
    pub(super) fn event_change_replacement(
        &mut self,
        week: u32,
        family: Option<&str>,
        preserve_upgrade: bool,
    ) -> Option<(usize, String)> {
        let source = family.map_or(OfferSource::Plan, OfferSource::Family);
        let offerings =
            self.card_pools
                .sample_3(&mut self.world_rng, source, &self.deck, &self.env.cards);
        let mut seen = std::collections::HashSet::new();
        let mut candidates: Vec<(usize, String)> = Vec::new();
        for (idx, name) in self.deck.iter().enumerate() {
            if !self
                .env
                .cards
                .get(name.as_str())
                .is_some_and(|c| c.card_type != CardType::Trouble)
            {
                continue;
            }
            let dedup_key = (name.as_str(), self.trained.contains_key(&idx));
            if !seen.insert(dedup_key) {
                continue;
            }
            let old_base = base_name(name);
            let Some(picked_base) = offerings
                .iter()
                .map(|s| base_name(s))
                .find(|n| *n != old_base && self.env.cards.contains_key(*n))
            else {
                continue;
            };
            let replacement = if preserve_upgrade && name.ends_with('+') {
                let plus = format!("{picked_base}+");
                if self.env.cards.contains_key(&plus) {
                    plus
                } else {
                    picked_base.to_string()
                }
            } else {
                picked_base.to_string()
            };
            candidates.push((idx, replacement));
        }
        if candidates.is_empty() {
            return None;
        }
        if candidates.len() == 1 {
            return Some(candidates.remove(0));
        }
        let spec = self.eval_stage_spec(week);
        let opts = self.rollout_opts();
        let mut norm = crate::pick::normalize_stage_spec(&spec, Some(&self.env.master)).ok()?;
        let projection = crate::pick::forecast::Projection::prepare(
            &spec,
            Some(&self.env.master),
            &mut norm,
            opts.seed0,
        )
        .ok()?;
        let mut resolved_decks: Vec<Vec<Card>> = Vec::with_capacity(candidates.len());
        for (idx, rep) in &candidates {
            let mut deck = Vec::with_capacity(self.deck.len());
            for (pos, name) in self.deck.iter().enumerate() {
                if pos == *idx {
                    deck.push(self.env.cards.get(rep.as_str())?.clone());
                } else if let Some(custom_card) = norm.custom_instances.get(&pos) {
                    deck.push(custom_card.clone());
                } else if let Some(custom_card) = norm.custom_cards.get(name) {
                    deck.push(custom_card.clone());
                } else {
                    deck.push(self.env.cards.get(name.as_str())?.clone());
                }
            }
            resolved_decks.push(deck);
        }
        let mut rows = crate::pick::rollout_resolved_decks_coupled(
            &norm,
            &resolved_decks,
            &self.env.cards,
            &self.env.drinks,
            opts,
            self.model,
        )
        .ok()?;
        crate::pick::forecast::grade_rows(projection.as_ref(), &mut rows, |_| false).ok()?;
        let best_pos = rows
            .iter()
            .enumerate()
            .max_by(|(i, a), (j, b)| a.mean.total_cmp(&b.mean).then_with(|| j.cmp(i)))
            .map(|(i, _)| i)?;
        Some(candidates.remove(best_pos))
    }

    fn replacement(&mut self, week: u32, family: &str) -> Option<(usize, String)> {
        let candidates = self
            .deck
            .iter()
            .filter(|n| {
                self.env
                    .cards
                    .get(*n)
                    .is_some_and(|c| c.card_type != CardType::Trouble)
            })
            .cloned()
            .collect::<Vec<_>>();
        // POLICY[EVENT-02] Inner rollout change target proxy (live `change_pick` uses `produce_terminal`).
        let target = if candidates.len() == 1 {
            candidates.first()?.clone()
        } else {
            let spec = self.eval_stage_spec(week);
            let opts = self.rollout_opts();
            rank_deletes(
                &spec,
                Some(&candidates),
                false,
                &self.env.cards,
                &self.env.drinks,
                Some(&self.env.master),
                opts,
                self.model,
            )
            .ok()?
            .into_iter()
            .find_map(|r| r.candidate)?
        };
        let index = self.deck.iter().position(|n| n == &target)?;
        let source = OfferSource::Family(family);
        let offerings =
            self.card_pools
                .sample_3(&mut self.world_rng, source, &self.deck, &self.env.cards);
        let card = offerings
            .iter()
            .map(|s| base_name(s))
            .find(|n| *n != base_name(&target) && self.env.cards.contains_key(*n))?;
        Some((index, card.into()))
    }

    fn apply_menu(&mut self, week: u32, kind: &str, ids: &Menu) -> Option<String> {
        let choice = self.evaluate_menu(week, kind, ids)?;
        let c = choice.row;
        if !self
            .card_pools
            .by_family
            .get(choice.family)
            .is_some_and(|p| p.iter().any(|r| !r.is_empty()))
        {
            return None;
        }
        let change = if choice.change {
            if !self
                .env
                .cards
                .get("眠気")
                .is_some_and(|card| card.card_type == CardType::Trouble)
            {
                return None;
            }
            Some(self.replacement(week, choice.family)?)
        } else {
            None
        };
        // Resolve the reward page before paying or granting anything. An empty
        // pool is missing evidence, not a way to get a free heal or stat gain.
        let drink_page = if choice.recovery.is_some() {
            let page = self.drink_pools.sample_3(&mut self.world_rng, true, false);
            if page.is_empty() {
                return None;
            }
            Some(page)
        } else {
            None
        };
        let origin = if kind == "school" {
            OfferOrigin::School
        } else {
            OfferOrigin::Activity
        };
        let source = OfferSource::Family(choice.family);
        let card_page = if change.is_none() {
            let page = self.card_pools.sample_3_with_upgrade_p(
                &mut self.world_rng,
                source,
                &self.deck,
                &self.env.cards,
                origin.upgraded_p(self.legacy_mechanics),
            );
            if page.is_empty() {
                return None;
            }
            page
        } else {
            Vec::new()
        };
        self.p_points -= c.p_point_cost;
        self.apply_stamina_delta(-c.stamina_cost);
        if let Some((k, amt)) = choice.stat {
            self.add_stat(k, amt);
        }
        if change.is_some() {
            self.acquire_card_from("眠気", "event");
        }
        if let (Some(pct), Some(drinks)) = (choice.recovery, drink_page) {
            self.recover_pct(pct);
            self.pick_drink_from_3(week, &drinks);
        }
        let action = if let Some((pos, new)) = change {
            let old = self.deck.get(pos)?.clone();
            self.change_card(pos, &new);
            format!("change+眠気 {old}→{new}")
        } else {
            self.log_offers(&card_page);
            self.pick_card_from_3_with_origin(week, &card_page, true, Some(source), origin);
            "card_pick".into()
        };
        Some(match choice.stat {
            Some((stat, gain)) => format!(
                "{} +{gain}, HP -{}, {action} [{}]",
                stat.to_uppercase(),
                c.stamina_cost,
                c.id
            ),
            None => format!(
                "+{:.0}% HP, drink, {}P {action} [{}]",
                choice.recovery?, -c.p_point_cost, c.id
            ),
        })
    }

    pub(super) fn event_menu(&mut self, week: u32, kind: &str) -> Option<String> {
        let phase = self
            .env
            .master
            .week_schedule(week)?
            .event_phase
            .as_deref()?;
        let variants = menus(kind, phase, &self.info.plan)?;
        // POLICY[EVENT-03] Sample distinct verified triples, not story frequencies.
        // Keep menu randomness separate from later rewards and competing branches.
        let mut rng = Rng::seed_from_u64(mix_seed(self.seed, week as u64, fnv1a(kind)));
        let ids = variants.get(rng.gen_range(variants.len()))?;
        self.apply_menu(week, kind, ids)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sim::offer_tests::load_env;

    fn state<'a>(env: &'a ProduceSimEnv, plan: &str, week: u32) -> SimState<'a> {
        let idol = env.master.idols.values().find(|i| i.plan == plan).unwrap();
        let cfg = ProduceSimConfig {
            idol: idol.id.clone(),
            deals: 1,
            challenge: Some(ChallengeLoadout::disabled()),
            ..Default::default()
        };
        let mut s = initial_state(env, &cfg, None, 1234).unwrap();
        s.week = week;
        s.support.triggers.clear();
        s.item_triggers.clear();
        s.max_stamina = 45;
        s.stamina = 30;
        s.p_points = 80;
        s.drinks.clear();
        s.acquisitions.clear();
        s
    }

    #[test]
    fn all_plans_phases_and_triples_resolve_without_fabricated_choices() {
        let Some(env) = load_env() else { return };
        let mut ids = std::collections::BTreeSet::new();
        for plan in ["センス", "ロジック", "アノマリー"] {
            for (kind, weeks, count) in [
                ("school", [1, 2, 6, 15], 12),
                ("activity", [3, 5, 11, 13], 2),
            ] {
                for w in weeks {
                    let s = state(&env, plan, w);
                    let phase = env
                        .master
                        .week_schedule(w)
                        .unwrap()
                        .event_phase
                        .as_deref()
                        .unwrap();
                    let list = menus(kind, phase, plan).unwrap();
                    assert_eq!(list.len(), count);
                    for menu in list {
                        let choice = s
                            .evaluate_menu(w, kind, menu)
                            .unwrap_or_else(|| panic!("W{w} {menu:?}"));
                        assert!(menu.contains(&choice.row.id));
                        assert_eq!(menu.iter().filter(|id| id.contains("-change_")).count(), 1);
                        ids.extend(menu);
                    }
                }
            }
        }
        assert_eq!(ids.len(), 132);
    }

    #[test]
    fn w11_25p_changes_nontrouble_adds_one_sleep_and_capped_heal() {
        let Some(env) = load_env() else { return };
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../data/produce/runs/20261212-091931-初-legend-葛城リーリヤ_Agitato_.json");
        // Optional private evidence. The same public assertions run without it.
        if path.is_file() {
            let rec: serde_json::Value =
                serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
            let audit = &rec["guard_audit"];
            for (n, text) in [
                (0usize, "30/45 25"),
                (2, "眠気"),
                (5, "45/45 | 25"),
                (8, "チェンジ"),
            ] {
                assert!(audit[n]["screen_summary"].as_str().unwrap().contains(text));
            }
        }
        for menu in menus("activity", "final", "センス").unwrap() {
            let mut s = state(&env, "センス", 11);
            s.deck = vec!["ステップの基本".into(), "眠気".into()];
            s.p_points = 25;
            let before = s.stats;
            let trace = s.apply_menu(11, "activity", menu).unwrap();
            assert!(trace.contains("0P change+眠気"));
            assert_eq!((s.stamina, s.p_points, s.stats), (45, 25, before));
            assert_eq!(s.deck.len(), 3);
            assert_eq!(&s.deck[1..], ["眠気", "眠気"]);
            assert_ne!(s.deck[0], "ステップの基本");
            assert!(!s.deck[0].ends_with('+'));
            assert_eq!(
                s.acquisitions
                    .iter()
                    .map(|a| a.source.as_str())
                    .collect::<Vec<_>>(),
                ["event", "change"]
            );
            assert!(s.drinks.len() <= 1);
        }
    }

    #[test]
    fn paid_outing_and_school_receipts_across_plans() {
        let Some(env) = load_env() else { return };
        for plan in ["センス", "ロジック", "アノマリー"] {
            for (week, hp) in [(3, 19), (11, 28)] {
                let mut s = state(&env, plan, week);
                s.stamina = 1;
                let before = s.stats;
                let (_, trace) = s.execute_outing(week);
                assert!(trace.contains("-80P card_pick"), "{plan} {trace}");
                assert_eq!((s.stamina, s.p_points, s.stats), (hp, 0, before));
                assert!(s.acquisitions.iter().all(|a| a.source == "pick"));
            }
            for (week, cost, gain) in [(1, 5, 100), (6, 6, 150), (15, 8, 200)] {
                for start in [30, 1] {
                    let mut s = state(&env, plan, week);
                    s.stamina = start;
                    let before = s.stats;
                    let (_, trace) = s.execute_school_week(week);
                    let delta = s.stats.iter().zip(before).map(|(a, b)| a - b).sum::<i32>();
                    assert_eq!(delta, gain, "{plan} {trace}");
                    assert_eq!(s.p_points, 80);
                    assert!(s.drinks.is_empty());
                    if start == 1 {
                        assert_eq!(s.stamina, 1);
                        assert!(trace.contains("change+眠気"), "{trace}");
                    } else {
                        assert_eq!(s.stamina, start - cost, "{trace}");
                    }
                }
            }
        }
    }

    #[test]
    fn malformed_or_unpayable_menu_applies_nothing() {
        let Some(env) = load_env() else { return };
        let mut s = state(&env, "センス", 11);
        s.deck = vec!["眠気".into()];
        s.p_points = 25;
        let mut bad = menus("activity", "final", "センス").unwrap()[0].clone();
        bad[1] = bad[0].clone();
        assert!(s.apply_menu(11, "activity", &bad).is_none());
        assert!(s.event_menu(11, "activity").is_none());
        assert!(s.event_menu(5, "school").is_none());
        s.p_points = 80;
        s.drink_pools.by_rarity.iter_mut().for_each(Vec::clear);
        assert!(s.event_menu(11, "activity").is_none());
        assert_eq!(s.p_points, 80);
        s.p_points = 25;
        assert_eq!((s.p_points, s.stamina, s.drinks.len()), (25, 30, 0));
        assert_eq!(s.deck, ["眠気"]);
        assert!(s.acquisitions.is_empty());
    }
}
