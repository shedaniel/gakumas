//! Experimental first pre-midterm shop. No desktop binding or default policy switch.
use super::*;

#[path = "future_deck.rs"]
pub mod future_deck;
use crate::shop_forecast::{rare, removal_threshold};

#[derive(Clone, Copy, Debug, Serialize, PartialEq)]
pub enum Policy {
    Current,
    Cheapest,
    Forecast,
    Projected,
}

#[derive(Debug, Serialize, PartialEq, Clone)]
enum Plan {
    Current,
    Save,
    Buy { card: String, price: i32 },
    Edit(future_deck::Action),
}

#[derive(Debug, Serialize, PartialEq)]
struct Outcome {
    item: Option<String>,
    threshold: Option<usize>,
    final_rare: Option<usize>,
    visit_balance: Option<i32>,
    visit: Option<String>,
    passed: bool,
    grade: i32,
}

#[derive(Debug, Serialize, PartialEq)]
struct Quote {
    plan: Plan,
    outcomes: Vec<Outcome>,
}

#[derive(Debug, Serialize, PartialEq)]
pub(super) struct Trial {
    policy: Policy,
    base_sp_rate: f64,
    week: Option<u32>,
    rare: usize,
    points: i32,
    cards: Vec<String>,
    quotes: Vec<Quote>,
    chosen: Option<Plan>,
    #[serde(skip_serializing_if = "Option::is_none")]
    projection: Option<future_deck::Comparison>,
}

#[derive(Serialize)]
pub struct Report {
    trial: Trial,
    pub run: ProduceRunResult,
    pub reward: Option<String>,
    pub final_rare: Option<usize>,
    pub threshold: Option<usize>,
    pub seconds: f64,
}

fn count(env: &ProduceSimEnv, deck: &[String]) -> usize {
    deck.iter()
        .filter(|name| env.cards.get(*name).is_some_and(rare))
        .count()
}

pub(super) fn rewards<'a>(sim: &SimState<'a>) -> Vec<Option<&'a str>> {
    let mut scenarios = vec![None];
    if !sim
        .support
        .support_items
        .iter()
        .chain(&sim.held_items)
        .any(|n| sim.env.items.get(n).is_some_and(removes_basics))
    {
        scenarios.extend(
            removal_rewards(&sim.env.items, &sim.info.plan)
                .into_iter()
                .map(Some),
        );
    }
    scenarios
}

fn threshold(env: &ProduceSimEnv, item: Option<&str>) -> Option<usize> {
    removal_threshold(std::slice::from_ref(&env.items.get(item?)?.rules))
}

fn final_rare(env: &ProduceSimEnv, run: &ProduceRunResult) -> Option<usize> {
    run.exams
        .iter()
        .find(|e| e.kind == "final")
        .map(|e| count(env, &e.deck))
}

/// The realized reward is supplied only to the weekly dispatcher. The planner
/// receives the observed shelf and independently samples every continuation.
pub fn run(
    env: &ProduceSimEnv,
    cfg: &ProduceSimConfig,
    model: Option<&DistillModel>,
    seed: u64,
    policy: Policy,
    unavailable: bool,
) -> Result<Report, ProduceError> {
    let start = Instant::now();
    let sim = initial_state(env, cfg, model, seed)?;
    let reward = if unavailable || rewards(&sim).len() == 1 {
        None
    } else {
        midterm_reward(
            &env.items,
            &sim.info.plan,
            cfg.midterm_item.as_deref(),
            seed,
        )?
    };
    let base_sp_rate = cfg.effective_base_sp_rate();
    let mut trial = Trial {
        policy,
        base_sp_rate,
        week: None,
        rare: 0,
        points: 0,
        cards: Vec::new(),
        quotes: Vec::new(),
        chosen: None,
        projection: None,
    };
    let run = finish_run(sim, base_sp_rate, true, reward, Some(&mut trial))?;
    let final_rare = final_rare(env, &run);
    let reward = reward.filter(|_| final_rare.is_some());
    Ok(Report {
        trial,
        threshold: threshold(env, reward),
        reward: reward.map(str::to_owned),
        final_rare,
        run,
        seconds: start.elapsed().as_secs_f64(),
    })
}

// POLICY[PILOT-01] Restrict pilot challengers to individual deck-growing purchases.
fn purchases(sim: &SimState, cards: &[String]) -> Vec<Plan> {
    let mut buys = vec![];
    for name in cards {
        let Some(card) = sim.env.cards.get(name) else {
            continue;
        };
        let Some(price) = sim.env.master.consult_cost("card", 0, Some(&card.rarity)) else {
            continue;
        };
        if price > 0
            && price <= sim.p_points
            && rare(card)
            && add_card_to_deck(&sim.deck, name, &sim.env.cards, &BTreeMap::new()).len()
                > sim.deck.len()
        {
            buys.push(Plan::Buy {
                card: name.clone(),
                price,
            });
        }
    }
    buys.sort_by_key(|p| match p {
        Plan::Buy { price, .. } => *price,
        _ => unreachable!(),
    });
    buys
}

fn apply(
    sim: &mut SimState,
    plan: &Plan,
    cards: &[String],
    drinks: &[String],
) -> Result<(String, String), ProduceError> {
    let detail = match plan {
        Plan::Current => return sim.shop_stock(sim.week, None, cards.to_vec(), drinks.to_vec()),
        Plan::Edit(action) => action.apply(sim)?,
        Plan::Save => format!("skip (P={})", sim.p_points),
        Plan::Buy { card, price } => {
            sim.p_points -= price;
            sim.acquire_card_from(card, "shop");
            sim.fire(MapEvent::ShopBuyCard);
            format!("buy_card:{card}(-{price}P)")
        }
    };
    Ok(("相談".into(), detail))
}

pub(super) fn future<'a>(observed: &SimState<'a>, seed: u64) -> SimState<'a> {
    let mut sim = observed.clone();
    sim.seed = seed;
    sim.deck_sp = None;
    sim.activity_sp = None;
    let week = sim.week as u64;
    sim.rng = Rng::seed_from_u64(mix_seed(seed, week, 0));
    sim.world_rng = Rng::seed_from_u64(mix_seed(seed, week, 1));
    sim.proc_rng = Rng::seed_from_u64(mix_seed(seed, week, 4));
    sim.event_weeks.clear();
    sim.schedule_support_events();
    sim.inner_workers = 1;
    // POLICY[PILOT-01] Reduce picker, exam and lesson effort inside forecast branches.
    sim.deals = 1;
    sim.exam_rollouts = Some(16);
    sim.lesson_rollouts = Some(2);
    sim
}

impl Quote {
    // POLICY[PILOT-01] Prioritize SS+ and SSS+ counts over mean grade.
    fn key(&self) -> (usize, usize, usize, i32, i64) {
        let wins = |grade| {
            self.outcomes
                .iter()
                .filter(|o| o.passed && o.grade >= grade)
                .count()
        };
        (
            wins(18_000),
            wins(23_000),
            wins(0),
            self.outcomes.iter().map(|o| o.grade).min().unwrap(),
            self.outcomes.iter().map(|o| o.grade as i64).sum(),
        )
    }
}

fn price(
    sim: &SimState,
    base_sp_rate: f64,
    cards: &[String],
    drinks: &[String],
    plans: Vec<Plan>,
) -> Result<Vec<Quote>, ProduceError> {
    let mut quotes: Vec<_> = plans
        .into_iter()
        .map(|plan| Quote {
            plan,
            outcomes: vec![],
        })
        .collect();
    // Fixed design independent of the evaluation seed, item and world streams.
    for (i, item) in rewards(sim).into_iter().enumerate() {
        let world = future(sim, mix_seed(0x5348_4f50, sim.week as u64, i as u64));
        for quote in &mut quotes {
            let mut branch = world.clone();
            apply(&mut branch, &quote.plan, cards, drinks)?;
            let run = finish_run(branch, base_sp_rate, true, item, None)?;
            let visit_week = sim.env.master.final_week() - 1;
            quote.outcomes.push(Outcome {
                item: item.map(str::to_owned),
                threshold: threshold(sim.env, item),
                final_rare: final_rare(sim.env, &run),
                visit_balance: run
                    .trace
                    .iter()
                    .find(|t| t.week + 1 == visit_week)
                    .map(|t| t.p_points),
                visit: run
                    .trace
                    .iter()
                    .find(|t| t.week == visit_week)
                    .map(|t| t.detail.clone()),
                passed: run.failed_week.is_none(),
                grade: run.eval_score,
            });
        }
    }
    Ok(quotes)
}

pub(super) fn visit(
    sim: &mut SimState,
    trial: Option<&mut Trial>,
) -> Result<(String, String), ProduceError> {
    let Some(trial) =
        trial.filter(|t| t.week.is_none() && sim.week < sim.env.master.midterm_week())
    else {
        return Ok(sim.execute_consult(sim.week));
    };
    sim.fire(MapEvent::ShopStart);
    let cards = sim.offer_cards(OfferSource::Plan);
    let drinks = sim.drink_pools.sample_3(&mut sim.world_rng, false, false);
    let buys = purchases(sim, &cards);
    let chosen = match trial.policy {
        Policy::Current => Plan::Current,
        // POLICY[PILOT-01] Cheap control buys the least expensive qualifying card.
        Policy::Cheapest => buys.first().cloned().unwrap_or(Plan::Current),
        Policy::Projected => {
            // Match the cheap control's one purchase or exit. Services and
            // exchanges remain available in observed-menu comparisons.
            let mut actions = future_deck::shelf(sim, &cards);
            actions.retain(|a| {
                matches!(
                    a,
                    future_deck::Action::Skip | future_deck::Action::Buy { .. }
                )
            });
            let projection = future_deck::compare(
                sim,
                &actions,
                trial.base_sp_rate,
                None,
                future_deck::Design::default(),
            )?;
            let chosen = match projection.ranked[0].action.clone() {
                future_deck::Action::Skip => Plan::Save,
                future_deck::Action::Buy { card, price } => Plan::Buy { card, price },
                edit => Plan::Edit(edit),
            };
            trial.projection = Some(projection);
            chosen
        }
        Policy::Forecast => {
            let mut plans = vec![Plan::Current, Plan::Save];
            plans.extend(buys);
            trial.quotes = price(sim, trial.base_sp_rate, &cards, &drinks, plans)?;
            trial
                .quotes
                .iter()
                .rev()
                .max_by_key(|q| q.key())
                .unwrap()
                .plan
                .clone()
        }
    };
    trial.rare = count(sim.env, &sim.deck);
    trial.points = sim.p_points;
    trial.week = Some(sim.week);
    let result = apply(sim, &chosen, &cards, &drinks)?;
    trial.cards = cards;
    trial.chosen = Some(chosen);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::super::offer_tests::load_env;
    use super::*;

    #[test]
    fn qualification_needs_a_new_slot_and_an_equipped_item() {
        let Some(env) = load_env() else { return };
        let mut sim = initial_state(&env, &ProduceSimConfig::default(), None, 12).unwrap();
        let scenarios = rewards(&sim);
        assert_eq!(scenarios.len(), 4);
        assert_eq!(threshold(&env, scenarios[0]), None);
        for &item in &scenarios[1..] {
            assert_eq!(threshold(&env, item), Some(21));
        }
        let card = env
            .cards
            .values()
            .find(|c| {
                c.plan == sim.info.plan
                    && c.rarity.eq_ignore_ascii_case("R")
                    && !c.upgraded
                    && !c.unique
                    && !c.name.contains("基本")
            })
            .unwrap();
        let unique = env
            .cards
            .values()
            .find(|c| {
                c.plan == sim.info.plan
                    && rare(c)
                    && c.unique
                    && !c.upgraded
                    && env.cards.contains_key(&format!("{}+", c.name))
            })
            .unwrap();
        let basic = sim
            .deck
            .iter()
            .find(|n| n.contains("基本"))
            .unwrap()
            .clone();
        sim.deck = vec![card.name.clone(); 19];
        sim.deck.extend([basic, unique.name.clone()]);
        assert_eq!(count(&env, &sim.deck), 20);
        let price = env
            .master
            .consult_cost("card", 0, Some(&card.rarity))
            .unwrap();
        sim.p_points = price - 1;
        let shelf = vec![
            card.name.clone(),
            unique.name.clone(),
            format!("{}+", unique.name),
        ];
        assert!(purchases(&sim, &shelf).is_empty());
        sim.p_points = 1000;
        let plans = purchases(&sim, &shelf);
        assert_eq!(plans.len(), 1);
        let removed = |deck: &[String], item: Option<&str>| {
            let cards: Vec<_> = deck.iter().map(|n| env.cards[n].clone()).collect();
            let (pool, ids) = CardPool::build(&cards, &env.cards);
            let stage = StageSetup {
                items: item
                    .into_iter()
                    .map(|name| env.items[name].rules.clone())
                    .collect(),
                mults: vec![1.; 12],
                turn_types: vec![TurnType::Vo; 12],
                stamina: 36,
                max_stamina: None,
                extra_draw: 0,
                events: BTreeMap::new(),
                type_counts: None,
                mult_by_type: [1.; 3],
            };
            let (state, _) = build_keyed_state_with(Arc::new(pool), &ids, &stage, 22, true, |_| {});
            state
                .removed
                .iter()
                .filter(|&&i| state.card(i).name.contains("基本"))
                .count()
        };
        assert_eq!(removed(&sim.deck, scenarios[1]), 0);
        sim.p_points = price;
        apply(&mut sim, &plans[0], &shelf, &[]).unwrap();
        assert_eq!(sim.p_points, 0);
        assert_eq!(count(&env, &sim.deck), 21);
        assert_eq!(removed(&sim.deck, None), 0);
        for &item in &scenarios[1..] {
            assert_eq!(removed(&sim.deck, item), 1);
        }
    }

    #[test]
    fn hidden_schedule_and_world_streams_cannot_change_forecast() {
        let Some(env) = load_env() else { return };
        let mut sim = initial_state(&env, &ProduceSimConfig::default(), None, 12).unwrap();
        sim.begin_week(5);
        let mut altered = sim.clone();
        altered.seed = 999;
        altered.event_weeks.insert(8, vec![usize::MAX]);
        altered.rng.next_u64();
        altered.world_rng.next_u64();
        altered.proc_rng.next_u64();
        let mut left = future(&sim, 27);
        let mut right = future(&altered, 27);
        assert_eq!(left.event_weeks, right.event_weeks);
        assert_eq!(left.rng.next_u64(), right.rng.next_u64());
        assert_eq!(left.world_rng.next_u64(), right.world_rng.next_u64());
        assert_eq!(left.proc_rng.next_u64(), right.proc_rng.next_u64());
        assert_eq!(left.rollout_opts().seed0, right.rollout_opts().seed0);
    }

    #[test]
    fn current_arm_matches_ordinary_run() {
        let Some(env) = load_env() else { return };
        let cfg = ProduceSimConfig {
            deals: 1,
            exam_rollouts: Some(2),
            lesson_rollouts: Some(2),
            record_trace: true,
            ..ProduceSimConfig::default()
        };
        let ordinary = simulate_produce_run(&env, &cfg, None, 87).unwrap();
        let control = run(&env, &cfg, None, 87, Policy::Current, false).unwrap();
        assert!(control.trial.week.is_some());
        assert_eq!(
            serde_json::to_value(ordinary).unwrap(),
            serde_json::to_value(control.run).unwrap()
        );
    }
}
