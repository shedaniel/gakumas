//! Offline, matched continuations of an observed card decision. The planner
//! sees neither a selected midterm reward nor the actual future RNG streams.
use super::*;
use crate::loadout::plan_allows;
use crate::pick::{eval_deck, weekly::Midterm};
use gk_exam::{PlanWeights, RolloutPolicy, playout_with_policy, weights_for, weights_for_with_base};

/// Caller supplies only observed options, including Skip iff actually allowed.
/// Indices always refer to the pre-decision deck. Change is a *known* exchange,
/// not a preview of an unrevealed random replacement.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub enum Action {
    Skip,
    Buy { card: String, price: i32 },
    Take { card: String },
    Remove { index: usize, price: i32 },
    Change { index: usize, card: String },
    Upgrade { index: usize, price: i32 },
}

fn invalid(msg: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("future deck: {msg}"))
}

impl Action {
    fn cost(&self) -> i32 {
        match self {
            Self::Buy { price, .. } | Self::Remove { price, .. } | Self::Upgrade { price, .. } => {
                *price
            }
            _ => 0,
        }
    }

    fn legal(&self, s: &SimState) -> bool {
        let cost = self.cost();
        if cost < 0 || cost > s.p_points {
            return false;
        }
        let available = |name: &str, except: Option<usize>| {
            let Some(card) = s.env.cards.get(name) else {
                return false;
            };
            let held = || {
                s.deck
                    .iter()
                    .enumerate()
                    .filter(|(i, _)| Some(*i) != except)
            };
            plan_allows(&s.info.plan, &card.plan)
                && (!card.unique || !held().any(|(_, n)| base_name(n) == base_name(name)))
                && (!card.rarity.eq_ignore_ascii_case("legend")
                    || held()
                        .filter(|(_, n)| s.env.cards[*n].rarity.eq_ignore_ascii_case("legend"))
                        .count()
                        < s.env.master.scenario.settings.max_legend_card_count.max(0) as usize)
        };
        match self {
            Self::Skip => true,
            Self::Buy { card, .. } => cost > 0 && available(card, None),
            Self::Take { card } => available(card, None),
            Self::Remove { index, .. } => {
                *index < s.deck.len() && s.deck.len() > if cost > 0 { 6 } else { 1 }
            }
            Self::Change { index, card } => s.deck.get(*index).is_some_and(|old| {
                base_name(old) != base_name(card)
                    && s.env.cards[old].card_type != CardType::Trouble
                    && available(card, Some(*index))
            }),
            Self::Upgrade { index, .. } => s.deck.get(*index).is_some_and(|old| {
                super::super::terminal::can_upgrade(s.env, old)
            }),
        }
    }

    pub(in crate::sim) fn apply(&self, s: &mut SimState) -> Result<String, ProduceError> {
        if !self.legal(s) {
            return Err(invalid("illegal or unaffordable option"));
        }
        s.p_points -= self.cost();
        Ok(match self {
            Self::Skip => format!("skip (P={})", s.p_points),
            Self::Buy { card, price } => {
                s.acquire_card_from(card, "shop");
                s.fire(MapEvent::ShopBuyCard);
                format!("buy_card:{card}(-{price}P)")
            }
            Self::Take { card } => {
                s.acquire_card(card);
                format!("take:{card}")
            }
            Self::Remove { index, price } => {
                if *price > 0 {
                    s.delete_count += 1;
                }
                let old = s.remove_copy(*index);
                s.fire(MapEvent::CardDelete(&old));
                format!("delete:{old}(-{price}P)")
            }
            Self::Change { index, card } => {
                s.change_card(*index, card);
                format!("change:{card}")
            }
            Self::Upgrade { index, price } => {
                if *price > 0 {
                    s.upgrade_count += 1;
                }
                s.upgrade_card(*index);
                format!("upgrade:{}(-{price}P)", s.deck[*index])
            }
        })
    }
}

/// One transaction then leave, like the cheap-card control. Keep distinct
/// copies with different training. No rarity filter in the decision.
pub(super) fn shelf(s: &SimState, cards: &[String]) -> Vec<Action> {
    let mut out = vec![Action::Skip];
    for card in cards {
        if let Some(price) = s
            .env
            .cards
            .get(card)
            .and_then(|c| s.env.master.consult_cost("card", 0, Some(&c.rarity)))
        {
            out.push(Action::Buy {
                card: card.clone(),
                price,
            });
        }
    }
    for index in 0..s.deck.len() {
        if (0..index).any(|i| {
            s.deck[i] == s.deck[index]
                && !s.trained.contains_key(&i)
                && !s.trained.contains_key(&index)
        }) {
            continue;
        }
        // Live W5/W8/W13/W17 相談 delete pickers exclude CardType::Trouble (e.g. 眠気);
        // EventEffect::DeleteTrouble handles trouble deletion separately.
        if s.env
            .cards
            .get(s.deck[index].as_str())
            .is_some_and(|c| c.card_type != CardType::Trouble)
        {
            if let Some(price) = s
                .env
                .master
                .consult_cost("delete", s.delete_count, None)
                .filter(|p| *p > 0)
            {
                out.push(Action::Remove { index, price });
            }
        }
        if let Some(price) = s
            .env
            .master
            .consult_cost("upgrade", s.upgrade_count, None)
            .filter(|p| *p > 0)
        {
            out.push(Action::Upgrade { index, price });
        }
    }
    out.retain(|a| a.legal(s));
    out
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Design {
    pub seed: u64,
    pub repeats: usize,
    /// Assumed chance of gaining a compatible removal item conditional on a
    /// pass. Unknown server offer rates are a sensitivity input, never observed.
    pub item_probability: f64,
}

// POLICY[PILOT-02] Use a small prior over compatible midterm items.
impl Default for Design {
    fn default() -> Self {
        // Same four equally weighted strata as the earlier shop pilot.
        Self {
            seed: 0x4644_4543_4b,
            repeats: 1,
            item_probability: 0.75,
        }
    }
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Sample {
    pub seed: u64,
    pub weight: f64,
    pub item_if_passed: Option<String>,
    pub final_rare: Option<usize>,
    pub active: bool,
    pub remaining: i32,
    pub last_visit: Option<String>,
    pub grade: i32,
    pub passed: bool,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Estimate {
    pub action: Action,
    pub rare_after: usize,
    pub expected_grade: f64,
    pub samples: Vec<Sample>,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Comparison {
    pub design: Design,
    pub rare_before: usize,
    pub ranked: Vec<Estimate>,
}

pub(super) fn compare(
    observed: &SimState,
    actions: &[Action],
    sp: f64,
    mid: Option<Midterm>,
    design: Design,
) -> Result<Comparison, ProduceError> {
    let master = &observed.env.master;
    if actions.is_empty()
        || actions.iter().any(|a| !a.legal(observed))
        || design.repeats == 0
        || !(0.0..=1.0).contains(&design.item_probability)
        || observed.week == 0
        || observed.week == master.midterm_week()
        || observed.week >= master.final_week()
        || mid.is_some() != (observed.week > master.midterm_week())
        || mid.is_some_and(|m| m.midterm_score <= 0 || !(1..=3).contains(&m.midterm_rank))
    {
        return Err(invalid("inconsistent or empty comparison"));
    }
    let mut ranked: Vec<_> = actions
        .iter()
        .map(|a| Estimate {
            action: a.clone(),
            rare_after: 0,
            expected_grade: 0.,
            samples: vec![],
        })
        .collect();
    let scenarios = if mid.is_some() {
        vec![None]
    } else {
        rewards(observed)
    };
    for i in 0..design.repeats {
        for (j, &item) in scenarios.iter().enumerate() {
            // Each item stratum gets an independent world, common to all
            // options. The real reward and run seed never enter this design.
            let seed = mix_seed(
                design.seed,
                observed.week as u64,
                (i * scenarios.len() + j) as u64,
            );
            let mut world = future(observed, seed);
            world.projecting = true;
            // POLICY[PILOT-03] Omit speculative redraws inside forecasts.
            world.rerolls_left = 0;
            let weight = if scenarios.len() == 1 {
                1.
            } else if item.is_none() {
                1. - design.item_probability
            } else {
                design.item_probability / (scenarios.len() - 1) as f64
            } / design.repeats as f64;
            if weight == 0. {
                continue;
            }
            for estimate in &mut ranked {
                let mut branch = world.clone();
                estimate.action.apply(&mut branch)?;
                estimate.rare_after = count(branch.env, &branch.deck);
                let run = finish_run(branch, sp, true, item, None)?;
                // finish_run starts at the next week. At a post-midterm checkpoint
                // the stats already contain the award. Restore its score only.
                let grade = mid.map_or(run.eval_score, |m| {
                    eval_legend(
                        run.stats,
                        m.midterm_score,
                        m.midterm_rank,
                        run.final_score,
                        run.final_rank,
                    )
                    .total
                });
                let final_rare = final_rare(observed.env, &run);
                let held = item.or_else(|| {
                    observed
                        .held_items
                        .iter()
                        .chain(&observed.support.support_items)
                        .find(|n| observed.env.items.get(*n).is_some_and(removes_basics))
                        .map(String::as_str)
                });
                estimate.expected_grade += weight * grade as f64;
                estimate.samples.push(Sample {
                    seed,
                    weight,
                    item_if_passed: held.map(String::from),
                    final_rare,
                    active: threshold(observed.env, held)
                        .zip(final_rare)
                        .is_some_and(|(t, n)| n >= t),
                    remaining: run.final_p_points,
                    last_visit: run
                        .trace
                        .iter()
                        .find(|w| w.week + 1 == master.final_week())
                        .map(|w| w.detail.clone()),
                    grade,
                    passed: run.failed_week.is_none(),
                });
            }
        }
    }
    // POLICY[PILOT-02] Prefer lower cost for equal weighted forecast grades.
    ranked.sort_by(|a, b| {
        b.expected_grade
            .total_cmp(&a.expected_grade)
            .then(a.action.cost().cmp(&b.action.cost()))
    });
    Ok(Comparison {
        design,
        rare_before: count(observed.env, &observed.deck),
        ranked,
    })
}

// The actual run still searches. A sampled continuation makes one direct
// policy playout per battle, using the same initialized stage and legal effects.
// POLICY[PILOT-03] Approximate later battles with a direct policy playout.
pub(in crate::sim) fn play(
    mut state: gk_exam::State,
    mut rng: gk_exam::KeyedRng,
    model: Option<&DistillModel>,
    plan_weights: Option<PlanWeights>,
) -> gk_exam::State {
    let map = model.map(|m| m.map_pool(&state.pool));
    let policy = match (model, map.as_ref()) {
        (Some(model), Some(map)) => RolloutPolicy::Distilled {
            model,
            map,
            eps: 0.,
            horizon: 0,
        },
        _ => RolloutPolicy::Heuristic {
            weights: plan_weights
                .map(|b| weights_for_with_base(&state, b))
                .unwrap_or_else(|| weights_for(&state)),
            eps: 0.,
            depth: 1,
        },
    };
    playout_with_policy(&mut state, &mut rng, policy, None, None);
    state
}

// One independent next-exam deal per option *inside* a projection. No proxy
// cards, decline bonus or raw-score comparison across different stages.
// POLICY[PILOT-03] Compare later options on short next-exam forecasts.
fn next_action(
    s: &SimState,
    week: u32,
    actions: &[Action],
    opts: RolloutOptions,
) -> Result<Action, ProduceError> {
    let mut best = None;
    for action in actions {
        let mut preview = s.clone();
        preview.proc_rng = Rng::seed_from_u64(mix_seed(opts.seed0, week as u64, 109));
        preview.world_rng = Rng::seed_from_u64(mix_seed(opts.seed0, week as u64, 110));
        action.apply(&mut preview)?;
        let value = eval_deck(
            &preview.eval_stage_spec(week),
            &s.env.cards,
            &s.env.drinks,
            Some(&s.env.master),
            opts,
            s.model,
        )?
        .mean;
        if best.as_ref().is_none_or(|(v, _)| value > *v) {
            best = Some((value, action));
        }
    }
    best.map(|(_, a)| a.clone())
        .ok_or_else(|| invalid("missing legal continuation"))
}

pub(in crate::sim) fn reward(
    s: &mut SimState,
    week: u32,
    cards: &[String],
    skip: bool,
    opts: RolloutOptions,
) {
    let actions: Vec<_> = skip
        .then_some(Action::Skip)
        .into_iter()
        .chain(cards.iter().cloned().map(|card| Action::Take { card }))
        .filter(|a| a.legal(s))
        .collect();
    if let Ok(Action::Take { card }) = next_action(s, week, &actions, opts) {
        s.acquire_card(&card);
    }
}

pub(in crate::sim) fn shop(
    s: &mut SimState,
    cards: &[String],
) -> Result<(String, String), ProduceError> {
    let options = shelf(s, cards);
    let opts = s.rollout_opts();
    let mut rng = Rng::seed_from_u64(opts.seed0);
    // POLICY[PILOT-03] Sample a single target per service alongside card purchases.
    let mut sample: Vec<_> = options
        .iter()
        .filter(|a| matches!(a, Action::Skip | Action::Buy { .. }))
        .cloned()
        .collect();
    for upgrade in [false, true] {
        let service: Vec<_> = options
            .iter()
            .filter(|a| {
                if upgrade {
                    matches!(a, Action::Upgrade { .. })
                } else {
                    matches!(a, Action::Remove { .. })
                }
            })
            .collect();
        if !service.is_empty() {
            sample.push(service[rng.gen_range(service.len())].clone());
        }
    }
    let chosen = next_action(s, s.week, &sample, opts)?;
    Ok(("相談".into(), chosen.apply(s)?))
}

/// Decision-time snapshot, after any known entry effects. The archived
/// inputs do not identify prior support event dates or limited trigger uses.
#[derive(Deserialize)]
pub struct Observation {
    pub idol: String,
    pub week: u32,
    pub stats: StatInts,
    pub stamina: i32,
    pub max_stamina: i32,
    pub p_points: i32,
    pub deck: Vec<String>,
    pub items: Vec<String>,
    pub drinks: Vec<String>,
    pub challenge_triggers: ChallengeTriggers,
    pub consult_upgrade_count: i32,
    pub consult_delete_count: i32,
    pub midterm_result: Option<Midterm>,
    pub actions: Vec<Action>,
    /// Confirmed indices and master option levels, not title-wide upgrades.
    #[serde(default)]
    pub training: BTreeMap<usize, Vec<usize>>,
}

pub fn evaluate(
    env: &ProduceSimEnv,
    cfg: &ProduceSimConfig,
    model: Option<&DistillModel>,
    obs: &Observation,
    design: Design,
) -> Result<Comparison, ProduceError> {
    let mut s = initial_state(env, cfg, model, design.seed)?;
    let stats = [obs.stats.vo, obs.stats.da, obs.stats.vi];
    if (obs.idol != s.info.full_name && obs.idol != s.info.id)
        || !stats.iter().all(|n| (1..=s.stat_cap).contains(n))
        || obs.max_stamina <= 0
        || !(0..=obs.max_stamina).contains(&obs.stamina)
        || obs.p_points < 0
        || obs.deck.is_empty()
        || obs.deck.iter().any(|n| !env.cards.contains_key(n))
        || obs.drinks.len() > DEFAULT_MAX_DRINK_SLOTS
        || obs.drinks.iter().any(|n| !env.drinks.contains_key(n))
        || obs.items.iter().any(|n| !env.items.contains_key(n))
        || !(0..=17).contains(&obs.consult_upgrade_count)
        || !(0..=17).contains(&obs.consult_delete_count)
        || obs.challenge_triggers.slot1 > ChallengeTriggers::MAX_ON_17
        || obs.challenge_triggers.every3 > ChallengeTriggers::MAX_EVERY_3
        || obs.challenge_triggers.school_end > ChallengeTriggers::MAX_SCHOOL_END
    {
        return Err(invalid("incomplete snapshot or incompatible formation"));
    }
    s.week = obs.week;
    s.stats = stats;
    s.max_stamina = obs.max_stamina;
    s.stamina = obs.stamina;
    s.p_points = obs.p_points;
    s.triggers = obs.challenge_triggers;
    s.upgrade_count = obs.consult_upgrade_count;
    s.delete_count = obs.consult_delete_count;
    s.deck.clone_from(&obs.deck);
    s.drinks.clone_from(&obs.drinks);
    s.trained.clear();
    s.custom_rules.clear();
    s.custom_picks.clear();
    for (&i, levels) in &obs.training {
        let name = s
            .deck
            .get(i)
            .ok_or_else(|| invalid("missing trained copy"))?;
        let rule = env
            .customs
            .as_ref()
            .and_then(|catalog| catalog.rule_for_picks(name, env.card_rules.get(name)?, levels))
            .ok_or_else(|| invalid("unknown customization"))?;
        s.trained.insert(i, (levels.clone(), rule));
    }
    // Do not replay already-fired support events or replenish finite uses.
    s.support.events.clear();
    s.support.triggers.retain(|t| t.max_count == 0);
    s.trig_counts = vec![0; s.support.triggers.len()];
    s.support.support_items.clear();
    s.item_triggers.clear();
    s.item_counts.clear();
    s.signature_item_upgraded = obs.items.contains(&s.info.signature_item_upgraded_name);
    s.held_items.clear();
    for name in &obs.items {
        if name != &s.info.signature_item_name
            && name != &s.info.signature_item_upgraded_name
            && !s.challenge.items.contains(name)
        {
            s.held_items.push(name.clone());
            s.install_map_item(name);
        }
    }
    s.item_triggers.retain(|t| t.max_count == 0);
    s.item_counts = vec![0; s.item_triggers.len()];
    compare(
        &s,
        &obs.actions,
        cfg.effective_base_sp_rate(),
        obs.midterm_result,
        design,
    )
}

/// Bound each simulated training slot to one uniformly sampled feasible
/// edit versus exit. Both are priced on an independent, common next deal.
pub(in crate::sim) fn train(s: &mut SimState, week: u32) -> (String, String) {
    s.fire(MapEvent::CustomizeStart);
    let limit = s
        .env
        .master
        .consult
        .customize
        .as_ref()
        .map_or(0, |m| m.max_per_visit);
    let mut edits = Vec::new();
    let mut used = HashSet::new();
    for _ in 0..limit {
        let opts = s.rollout_opts();
        let mut choices: Vec<_> = (0..s.deck.len())
            .filter(|i| !used.contains(i))
            .flat_map(|i| s.priced_edits(i))
            .collect();
        if choices.is_empty() {
            break;
        }
        let mut rng = Rng::seed_from_u64(mix_seed(opts.seed0, week as u64, 111));
        // POLICY[PILOT-03] Test one sampled edit against stopping.
        let (edit, rule) = choices.swap_remove(rng.gen_range(choices.len()));
        let mut candidate = s.clone();
        candidate.proc_rng = rng;
        candidate.apply_edit(edit.clone(), rule.clone());
        let score = |sim: &SimState| {
            eval_deck(
                &sim.eval_stage_spec(week),
                &s.env.cards,
                &s.env.drinks,
                Some(&s.env.master),
                opts,
                s.model,
            )
            .map(|v| v.mean)
        };
        if !matches!((score(&candidate),score(s)),(Ok(a),Ok(b)) if a>b) {
            break;
        }
        used.insert(edit.index);
        edits.push(s.apply_edit(edit, rule));
    }
    ("特別指導".into(), edits.join(", "))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shelf_excludes_trouble_cards_from_consult_remove() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let mut s = initial_state(&env, &ProduceSimConfig::default(), None, 7).unwrap();
        s.p_points = 300;
        let sleep_idx = s
            .deck
            .iter()
            .position(|c| c == "眠気")
            .expect("starter deck contains 眠気");
        let actions = shelf(&s, &[]);
        assert!(
            actions
                .iter()
                .any(|a| matches!(a, Action::Remove { index, .. } if *index != sleep_idx)),
            "non-trouble cards must remain removable on consult shelf"
        );
        assert!(
            !actions
                .iter()
                .any(|a| matches!(a, Action::Remove { index, .. } if *index == sleep_idx)),
            "CardType::Trouble (眠気) must be excluded from consult shelf Action::Remove"
        );
    }
}
