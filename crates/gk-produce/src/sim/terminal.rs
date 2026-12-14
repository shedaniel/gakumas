//! Compare observed, mutually exclusive choices using the ordinary Produce runner.
use super::*;
use early_shop::future_deck::Action;

#[derive(Deserialize)]
pub struct Request {
    pub config: ProduceSimConfig,
    week: u32,
    stats: [i32; 3],
    growth_pct: Option<[f64; 3]>,
    stamina: i32,
    max_stamina: i32,
    p_points: i32,
    deck: Vec<String>,
    drinks: Vec<String>,
    items: Vec<String>,
    #[serde(default)]
    custom_slots: BTreeMap<usize, Vec<usize>>,
    #[serde(default)]
    rests_used: u32,
    #[serde(default)]
    upgrade_count: i32,
    #[serde(default)]
    delete_count: i32,
    #[serde(default)]
    custom_count: usize,
    #[serde(default)]
    rerolls_left: u32,
    #[serde(default)]
    triggers: ChallengeTriggers,
    #[serde(default)]
    support_events: Vec<SupportEventFired>,
    support_counts: Option<Vec<u32>>,
    item_counts: Option<Vec<u32>>,
    midterm_score: Option<i64>,
    midterm_rank: Option<u8>,
    seeds: Vec<u64>,
    choices: Vec<Choice>,
    workers: Option<usize>,
    #[serde(default)]
    training_used: HashSet<usize>,
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum Choice {
    Save,
    Reroll {
        allow_skip: bool,
        family: Option<String>,
    },
    Card {
        name: String,
        #[serde(default)]
        price: i32,
    },
    Change {
        index: usize,
        name: String,
    },
    Upgrade {
        index: usize,
        #[serde(default)]
        price: i32,
    },
    Delete {
        index: usize,
        #[serde(default)]
        price: i32,
    },
    Activity {
        name: String,
    },
    Training {
        index: usize,
        picks: Vec<usize>,
        price: i32,
    },
    Item {
        name: String,
        #[serde(default)]
        price: i32,
    },
    Drink {
        name: String,
        index: Option<usize>,
        #[serde(default)]
        price: i32,
    },
    Event {
        #[serde(default)]
        stats: [i32; 3],
        #[serde(default)]
        hp: i32,
        #[serde(default)]
        points: i32,
    },
}

#[derive(Serialize)]
pub struct Report {
    pub best_index: usize,
    pub ranked: Vec<Estimate>,
}
#[derive(Serialize)]
pub struct Estimate {
    pub index: usize,
    pub mean_grade: f64,
    pub delta_vs_base: f64,
    pub paired_se_vs_base: f64,
    pub win_rate_vs_base: f64,
    pub grades: Vec<i32>,
    pub passes: usize,
}

fn invalid(reason: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("terminal: {reason}"))
}

impl Choice {
    fn apply(&self, s: &mut SimState) -> Result<(), ProduceError> {
        let week = s.week;
        match self {
            Self::Save => {}
            Self::Reroll { family, allow_skip } if s.rerolls_left > 0 => {
                let source = family
                    .as_deref()
                    .map_or(OfferSource::Plan, OfferSource::Family);
                let offers = s.offer_cards(source);
                if offers.len() != 3 {
                    return Err(invalid("unavailable redraw pool"));
                }
                s.rerolls_left -= 1;
                s.pick_card_from_3(week, &offers, *allow_skip, None);
            }
            Self::Card { name, price } => {
                let action = if *price == 0 {
                    Action::Take { card: name.clone() }
                } else {
                    Action::Buy {
                        card: name.clone(),
                        price: *price,
                    }
                };
                action.apply(s)?;
            }
            Self::Change { index, name } => {
                Action::Change {
                    index: *index,
                    card: name.clone(),
                }
                .apply(s)?;
            }
            Self::Upgrade { index, price } => {
                Action::Upgrade {
                    index: *index,
                    price: *price,
                }
                .apply(s)?;
            }
            Self::Delete { index, price } => {
                Action::Remove {
                    index: *index,
                    price: *price,
                }
                .apply(s)?;
            }
            Self::Activity { name } => {
                let steps = &s
                    .env
                    .master
                    .week_schedule(week)
                    .ok_or_else(|| invalid("missing schedule"))?
                    .steps;
                if steps.iter().any(|x| x == "special_guidance") {
                    match name.as_str() {
                        "training" => {
                            s.execute_special_guidance(week);
                        }
                        "consult" if steps.iter().any(|x| x == "consult") => {
                            s.execute_consult(week);
                        }
                        _ => return Err(invalid("unavailable final venue")),
                    }
                } else {
                    let venue = activity::menu(s, steps, false)?
                        .into_iter()
                        .find(|v| v.kind() == name)
                        .ok_or_else(|| invalid("unavailable venue"))?;
                    s.execute_activity(week, venue, None)?;
                }
            }
            Self::Training {
                index,
                picks,
                price,
            } if *index < s.deck.len() => {
                let (edit, rule) = s
                    .priced_edits(*index)
                    .into_iter()
                    .find(|(e, _)| e.picks == *picks && e.cost == *price)
                    .ok_or_else(|| invalid("unsupported edit or price"))?;
                s.apply_edit(edit, rule);
            }
            Self::Item { name, price }
                if (0..=s.p_points).contains(price) && s.env.items.contains_key(name) =>
            {
                s.p_points -= price;
                s.gain_item(name);
            }
            Self::Drink { name, index, price }
                if (0..=s.p_points).contains(price) && s.env.drinks.contains_key(name) =>
            {
                s.p_points -= price;
                if let Some(i) = index {
                    *s.drinks
                        .get_mut(*i)
                        .ok_or_else(|| invalid("missing drink"))? = name.clone();
                } else if s.drinks.len() < DEFAULT_MAX_DRINK_SLOTS {
                    s.drinks.push(name.clone());
                } else {
                    return Err(invalid("full inventory"));
                }
                s.fire(MapEvent::DrinkGet);
                if *price > 0 {
                    s.fire(MapEvent::ShopBuyDrink);
                }
            }
            Self::Event { stats, hp, points } if *points >= -s.p_points && *hp >= -s.stamina => {
                for (key, n) in ["vo", "da", "vi"].into_iter().zip(stats) {
                    s.add_stat(key, *n);
                }
                s.apply_stamina_delta(*hp);
                s.p_points += points;
            }
            _ => return Err(invalid("invalid choice or insufficient resources")),
        }
        Ok(())
    }
}

impl Request {
    fn apply_root(&self, index: usize, s: &mut SimState) -> Result<(), ProduceError> {
        let root = &self.choices[index];
        root.apply(s)?;
        match root {
            Choice::Training { index, .. } => {
                let mut used = self.training_used.clone();
                let limit = s
                    .env
                    .master
                    .consult
                    .customize
                    .as_ref()
                    .ok_or_else(|| invalid("missing training limit"))?
                    .max_per_visit;
                if !used.insert(*index) || used.len() > limit as usize {
                    return Err(invalid("training limit"));
                }
                s.finish_training(s.week, used);
            }
            Choice::Card { price, .. }
            | Choice::Drink { price, .. }
            | Choice::Upgrade { price, .. }
            | Choice::Delete { price, .. }
                if *price > 0 =>
            {
                // Continue on the observed shelf only. Never redraw or fire ShopStart twice.
                let mut shelf = shop_replay::Shelf {
                    cards: BTreeMap::new(),
                    drinks: BTreeMap::new(),
                    delete: i32::MAX,
                    upgrade: i32::MAX,
                    mode: shop_replay::Pricing::ExchangeAndAcquisition,
                };
                for c in &self.choices {
                    match c {
                        Choice::Card { name, price }
                            if *price > 0 && !matches!(root,Choice::Card{name:n,..} if n==name) =>
                        {
                            shelf.cards.insert(name.clone(), *price);
                        }
                        Choice::Drink { name, price, .. }
                            if *price > 0
                                && !matches!(root,Choice::Drink{name:n,..} if n==name) =>
                        {
                            shelf.drinks.insert(name.clone(), *price);
                        }
                        Choice::Delete { price, .. }
                            if *price > 0 && !matches!(root, Choice::Delete { .. }) =>
                        {
                            shelf.delete = *price
                        }
                        Choice::Upgrade { price, .. }
                            if *price > 0 && !matches!(root, Choice::Upgrade { .. }) =>
                        {
                            shelf.upgrade = *price
                        }
                        _ => {}
                    }
                }
                s.shop_stock(
                    s.week,
                    Some(&shelf),
                    shelf.cards.keys().cloned().collect(),
                    shelf.drinks.keys().cloned().collect(),
                )?;
            }
            _ => {}
        }
        Ok(())
    }

    fn observed<'a>(
        &self,
        env: &'a ProduceSimEnv,
        model: Option<&'a DistillModel>,
    ) -> Result<SimState<'a>, ProduceError> {
        let mut s = initial_state(env, &self.config, model, self.seeds[0])?;
        if self.config.legacy_mechanics
            || self.week >= env.master.final_week()
            || self.deck.is_empty()
            || self.deck.iter().any(|n| !env.cards.contains_key(n))
            || self.drinks.len() > DEFAULT_MAX_DRINK_SLOTS
            || self.drinks.iter().any(|n| !env.drinks.contains_key(n))
            || self.items.iter().any(|n| !env.items.contains_key(n))
            || self.max_stamina <= 0
            || !(0..=self.max_stamina).contains(&self.stamina)
            || self.p_points < 0
            || self.stats.iter().any(|v| !(0..=s.stat_cap).contains(v))
            || self.upgrade_count < 0
            || self.delete_count < 0
        {
            return Err(invalid("inconsistent snapshot"));
        }
        s.week = self.week;
        s.stats = self.stats;
        if let Some(growth) = self.growth_pct {
            for (key, value) in ["vo", "da", "vi"].into_iter().zip(growth) {
                s.support
                    .para_bonus_pct
                    .set(key, value - s.info.growth_rate_permil.get(key) as f64 / 10.);
            }
        }
        s.stamina = self.stamina;
        s.min_hp_reached = self.stamina;
        s.max_stamina = self.max_stamina;
        s.p_points = self.p_points;
        s.rests_used = self.rests_used;
        s.rerolls_left = self.rerolls_left;
        s.upgrade_count = self.upgrade_count;
        s.delete_count = self.delete_count;
        s.custom_count = self.custom_count;
        s.triggers = self.triggers;
        s.deck.clone_from(&self.deck);
        s.drinks.clone_from(&self.drinks);
        s.trained.clear();
        for (&i, levels) in &self.custom_slots {
            let name = self
                .deck
                .get(i)
                .ok_or_else(|| invalid("missing trained copy"))?;
            let rule = env
                .customs
                .as_ref()
                .and_then(|db| db.rule_for_picks(name, env.card_rules.get(name)?, levels))
                .ok_or_else(|| invalid("unknown training"))?;
            s.trained.insert(i, (levels.clone(), rule));
        }
        s.signature_item_upgraded = self.items.contains(&s.info.signature_item_upgraded_name);
        s.support.support_items.clear();
        s.held_items.clear();
        s.item_triggers.clear();
        s.item_counts.clear();
        for name in &self.items {
            if name != &s.info.signature_item_name
                && name != &s.info.signature_item_upgraded_name
                && !s.challenge.items.contains(name)
            {
                s.held_items.push(name.clone());
                s.install_map_item(name);
            }
        }
        s.support_events.clone_from(&self.support_events);
        for (counts, observed) in [
            (&mut s.trig_counts, &self.support_counts),
            (&mut s.item_counts, &self.item_counts),
        ] {
            if let Some(v) = observed {
                if v.len() != counts.len() {
                    return Err(invalid("trigger count mismatch"));
                }
                counts.clone_from(v);
            } else {
                counts.fill(0);
            }
        }
        let mid = env.master.midterm_week();
        match (self.midterm_rank, self.midterm_score) {
            (Some(rank @ 1..=3), Some(score)) if self.week >= mid && score >= 0 => {
                s.exam_log.push(ExamTrace {
                    kind: "midterm".into(),
                    rank,
                    score,
                    ..Default::default()
                })
            }
            (None, None) if self.week < mid => {}
            _ => return Err(invalid("missing or incompatible midterm result")),
        }
        Ok(s)
    }
}

// Seed, reward, environment, model and immutable configuration are scoped by
// the cache. Shelf and training exclusions expire inside apply_root. Include
// the remaining mutable state, excluding derived pool and write-only traces.
fn continuation_key(s: &SimState<'_>) -> String {
    format!(
        "{:?}",
        (
            (
                s.seed,
                s.week,
                s.rng,
                s.world_rng,
                s.proc_rng,
                s.decision_counter,
                &s.event_weeks
            ),
            (
                s.stats,
                &s.support,
                s.stamina,
                s.max_stamina,
                s.min_hp_reached,
                s.p_points
            ),
            (
                &s.deck,
                &s.trained,
                &s.custom_rules,
                &s.custom_picks,
                &s.drinks,
                &s.held_items,
                s.signature_item_upgraded
            ),
            (
                s.rests_used,
                s.upgrade_count,
                s.delete_count,
                s.custom_count,
                s.rerolls_left,
                s.triggers
            ),
            (
                &s.support_events,
                &s.trig_counts,
                &s.item_triggers,
                &s.item_counts,
                &s.exam_log
            ),
            (
                s.lesson_pp_base,
                s.lesson_stat,
                s.projecting,
                s.activity_sp,
                s.deck_sp,
                s.activity_validation,
                &s.activity_decision
            ),
            (
                s.deck_decisions,
                s.deck_overrides,
                s.deck_failures,
                &s.challenge,
                &s.textbook_lesson_effects
            ),
        )
    )
}

pub fn evaluate(env: &ProduceSimEnv, r: Request) -> Result<Report, ProduceError> {
    evaluate_with_model(env, r, None)
}

pub fn evaluate_with_model(
    env: &ProduceSimEnv,
    r: Request,
    model: Option<&DistillModel>,
) -> Result<Report, ProduceError> {
    if r.seeds.is_empty() || r.choices.is_empty() {
        return Err(invalid("empty comparison"));
    }
    let mut observed = r.observed(env, model)?;
    observed.prepare_battle_pool();
    let mut worlds = Vec::new();
    for &seed in &r.seeds {
        let mut s = observed.clone();
        s.seed = seed;
        s.event_weeks.clear();
        // Reset randomness without replaying this week's entry effects.
        s.begin_week(r.week);
        s.schedule_support_events();
        let reward = if r.week < env.master.midterm_week()
            && !r
                .items
                .iter()
                .any(|n| env.items.get(n).is_some_and(removes_basics))
        {
            midterm_reward(
                &env.items,
                &s.info.plan,
                r.config.midterm_item.as_deref(),
                seed,
            )?
        } else {
            None
        };
        worlds.push((s, reward));
    }
    let n = r.choices.len();
    let jobs = worlds.len() * n;
    let workers = r
        .workers
        .unwrap_or_else(|| std::thread::available_parallelism().map_or(1, usize::from))
        .clamp(1, jobs);
    use std::sync::{
        Mutex, OnceLock,
        atomic::{AtomicUsize, Ordering},
    };
    // Drop each seed's memo as soon as all its jobs have claimed a reference.
    let caches: Vec<_> = worlds
        .iter()
        .map(|_| Mutex::new((n, Some(Arc::new(memo::Memo::default())))))
        .collect();
    let run = |job: usize| {
        let (s, reward) = &worlds[job / n];
        let cache = {
            let mut c = caches[job / n].lock().unwrap();
            c.0 -= 1;
            if c.0 == 0 {
                c.1.take().unwrap()
            } else {
                c.1.as_ref().unwrap().clone()
            }
        };
        memo::enter(cache.clone(), || {
            let mut branch = s.clone();
            r.apply_root(job % n, &mut branch)?;
            let slot = cache.roots.slot(continuation_key(&branch));
            slot.get_or_init(|| {
                finish_run(branch, r.config.base_sp_rate, false, *reward, None)
                    .map(|result| (result.eval_score, result.failed_week.is_none()))
            })
            .clone()
        })
    };
    let mut ranked: Vec<_> = (0..n)
        .map(|index| Estimate {
            index,
            mean_grade: 0.,
            delta_vs_base: 0.,
            paired_se_vs_base: 0.,
            win_rate_vs_base: 0.,
            grades: vec![0; worlds.len()],
            passes: 0,
        })
        .collect();
    let next = AtomicUsize::new(0);
    let slots: Vec<_> = (0..jobs).map(|_| OnceLock::new()).collect();
    std::thread::scope(|scope| {
        let handles: Vec<_> = (0..workers)
            .map(|_| {
                scope.spawn(|| {
                    loop {
                        let j = next.fetch_add(1, Ordering::Relaxed);
                        if j >= jobs {
                            break;
                        }
                        slots[j].set(run(j)).unwrap();
                    }
                })
            })
            .collect();
        for handle in handles {
            handle.join().map_err(|_| invalid("worker panicked"))?;
        }
        Ok::<_, ProduceError>(())
    })?;
    for (job, slot) in slots.into_iter().enumerate() {
        let (grade, passed) = slot.into_inner().unwrap()?;
        let e = &mut ranked[job % n];
        e.grades[job / n] = grade;
        e.passes += usize::from(passed);
    }
    let grades = |e: &Estimate| e.grades.iter().map(|&g| f64::from(g)).collect::<Vec<_>>();
    let baseline = grades(&ranked[0]);
    for e in &mut ranked {
        (
            e.mean_grade,
            e.delta_vs_base,
            e.win_rate_vs_base,
            e.paired_se_vs_base,
        ) = crate::pick::paired_stats(&grades(e), &baseline);
    }
    ranked.sort_by(|a, b| b.mean_grade.total_cmp(&a.mean_grade));
    Ok(Report {
        best_index: ranked[0].index,
        ranked,
    })
}

pub fn can_upgrade(env: &ProduceSimEnv, name: &str) -> bool {
    !name.ends_with('+')
        && env
            .cards
            .get(name)
            .is_some_and(|c| c.card_type != CardType::Trouble)
        && env.cards.contains_key(&format!("{name}+"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn w8() -> Request {
        serde_json::from_value(json!({
          "config":{"midterm_item":"はつぼしメダル（橙）","exam_rollouts":128},
          "week":8,"stats":[710,590,410],"max_stamina":40,"stamina":32,
          "p_points":100,"deck":["視線の基本","ステップの基本","ステージングの基本","思考の基本","タイミングの基本","眠気","楽観的+"],
          "items":[],"drinks":[],"seeds":[15],
          "choices":[{"kind":"save"},{"kind":"card","name":"情熱ターン","price":50},{"kind":"delete","index":0,"price":100}]
        })).unwrap()
    }

    #[test]
    fn continuation_requires_identical_streams_order_and_growth() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let base = w8().observed(&env, None).unwrap();
        let key = continuation_key(&base);
        let mut same = base.clone();
        Choice::Save.apply(&mut same).unwrap();
        assert_eq!(key, continuation_key(&same));
        for change in [
            (|s: &mut SimState| {
                s.rng.next_u64();
            }) as fn(&mut SimState),
            |s| {
                s.world_rng.next_u64();
            },
            |s| {
                s.proc_rng.next_u64();
            },
            |s| s.deck.swap(0, 1),
            |s| s.decision_counter += 1,
            |s| s.support.para_bonus_pct.vo += 0.01,
            |s| s.min_hp_reached -= 1,
            |s| s.item_counts.push(1),
        ] {
            let mut changed = base.clone();
            change(&mut changed);
            assert_ne!(key, continuation_key(&changed));
        }
    }

    #[test]
    fn w8_saving_and_purchases_preserve_budgets_and_future_medal() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let r = w8();
        let base = r.observed(&env, None).unwrap();
        for (i, (points, size)) in [(100, 7), (50, 8), (0, 6)].into_iter().enumerate() {
            let mut s = base.clone();
            r.apply_root(i, &mut s).unwrap();
            assert_eq!((s.p_points, s.deck.len()), (points, size));
            assert_eq!(
                (s.deals, s.exam_rollouts, s.lesson_rollouts),
                (8, Some(128), None)
            );
            assert!(!s.projecting);
            assert!(s.held_items.is_empty());
            assert_eq!(
                midterm_reward(
                    &env.items,
                    &s.info.plan,
                    r.config.midterm_item.as_deref(),
                    s.seed
                )
                .unwrap(),
                Some("はつぼしメダル（橙）")
            );
        }
    }

    #[test]
    fn w8_full_length() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let r = w8();
        let expected = finish_run(
            r.observed(&env, None).unwrap(),
            r.config.base_sp_rate,
            false,
            r.config.midterm_item.as_deref(),
            None,
        )
        .unwrap();
        let report = evaluate(&env, r).unwrap();
        let save = report.ranked.iter().find(|e| e.index == 0).unwrap();
        assert_eq!(save.grades, [expected.eval_score]);
        assert_eq!(save.passes, usize::from(expected.failed_week.is_none()));
        assert!(
            report
                .ranked
                .windows(2)
                .all(|w| w[0].mean_grade >= w[1].mean_grade)
        );
    }
}
