//! One observed 相談 shelf. No random stock, re-roll, or implicit disposal.
//! The ordinary simulator and pre-entry W17 forecast never receive this shelf.
use super::*;
use crate::loadout::{
    InvSupport, LoadoutSpec, TriggerKind, build_loadout, plan_allows, resolve_support,
};
use crate::pick::{normalize_stage_spec, paired_stats, resolve_drink_slots};
use gk_exam::{
    DeckEvalRow, RolloutPolicy, build_keyed_state, playout_with_policy, resolve_use_heuristic,
    weights_for, weights_for_with_base,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Pricing {
    /// Control: apply both effects on settlement but ignore them when ranking.
    InventoryOnly,
    /// Lower bound when only the explicit purchase effect is eligible.
    ExchangeOnly,
    /// Sensitivity: a purchase is also a drink acquisition.
    ExchangeAndAcquisition,
}

impl Pricing {
    pub(super) fn acquisition(self) -> bool {
        self != Self::ExchangeOnly
    }
}

pub(super) struct Shelf {
    pub cards: BTreeMap<String, i32>,
    pub drinks: BTreeMap<String, i32>,
    pub upgrade: i32,
    pub delete: i32,
    pub mode: Pricing,
}

#[derive(Deserialize)]
struct Stock {
    hp: i32,
    max_hp: i32,
    points: i32,
    cards: Vec<(String, i32)>,
    drinks: Vec<(String, i32)>,
    upgrade: i32,
    delete: i32,
}

#[derive(Deserialize)]
struct ObservedState {
    idol: String,
    week: u32,
    stamina: i32,
    max_stamina: i32,
    p_points: i32,
    stats: StatInts,
    deck: Vec<String>,
    drinks: Vec<String>,
    items: Vec<String>,
    challenge_triggers: ChallengeTriggers,
}

#[derive(Deserialize)]
pub struct Checkpoint {
    offline_only: bool,
    state: ObservedState,
    shop: Stock,
}

fn invalid(msg: &str) -> ProduceError {
    ProduceError::InvalidConfig(msg.into())
}

impl Checkpoint {
    fn shelf(&self, env: &ProduceSimEnv, plan: &str, mode: Pricing) -> Result<Shelf, ProduceError> {
        let s = &self.shop;
        let st = &self.state;
        if !self.offline_only
            || st.week != 5
            || st.drinks.len() > DEFAULT_MAX_DRINK_SLOTS
            || (st.stamina, st.max_stamina, st.p_points) != (s.hp, s.max_hp, s.points)
            || s.points < 0
            || s.hp < 0
            || s.hp > s.max_hp
            || s.max_hp <= 0
            || s.upgrade <= 0
            || s.delete <= 0
        {
            return Err(invalid(
                "expected W5 offline snapshot with matching HP, P and positive service prices",
            ));
        }
        let cards: BTreeMap<_, _> = s.cards.iter().cloned().collect();
        let drinks: BTreeMap<_, _> = s.drinks.iter().cloned().collect();
        if [s.cards.len(), s.drinks.len(), cards.len(), drinks.len()] != [4; 4]
            || cards
                .values()
                .chain(drinks.values())
                .any(|&price| price <= 0)
            || cards
                .keys()
                .any(|n| !env.cards.get(n).is_some_and(|c| plan_allows(plan, &c.plan)))
            || drinks.keys().any(|n| {
                !env.drinks
                    .get(n)
                    .is_some_and(|d| plan_allows(plan, &d.plan))
            })
        {
            return Err(invalid(
                "expected four distinct compatible cards and drinks with observed prices",
            ));
        }
        Ok(Shelf {
            cards,
            drinks,
            upgrade: s.upgrade,
            delete: s.delete,
            mode,
        })
    }
}

#[derive(Debug, Serialize)]
pub struct Quote {
    pub name: String,
    pub replace_slot: Option<usize>,
    pub delta: f64,
    pub se: f64,
    pub passive_lift: f64,
    pub passive_lift_se: f64,
    pub stats_gained: [i32; 3],
}

fn summarize_scores(scores: Vec<f64>) -> DeckEvalRow {
    let n = scores.len();
    let mean = if n > 0 {
        scores.iter().sum::<f64>() / n as f64
    } else {
        0.0
    };
    let mut sorted = scores.clone();
    sorted.sort_by(|a, b| a.total_cmp(b));
    let sd = if n > 1 {
        (scores
            .iter()
            .map(|&x| (x - mean) * (x - mean))
            .sum::<f64>()
            / (n - 1) as f64)
            .sqrt()
    } else {
        0.0
    };
    let (p10, p50, p90) = if sorted.is_empty() {
        (0.0, 0.0, 0.0)
    } else {
        (
            quantile_sorted(&sorted, 0.1),
            quantile_sorted(&sorted, 0.5),
            quantile_sorted(&sorted, 0.9),
        )
    };
    DeckEvalRow {
        mean,
        p10,
        p50,
        p90,
        sd,
        scores,
    }
}

/// Evaluate multiple drink loadouts on one `SimState` in a single coupled batch
/// (mirroring `pick::rollout_drinks_coupled` bit-for-bit, sharing one `NormalizedStage`,
/// one `CardPool` compilation, and `memo.rows` cache slots).
fn eval_drink_loadouts(
    state: &SimState<'_>,
    drink_lists: &[Vec<String>],
    opts: RolloutOptions,
) -> Result<Vec<DeckEvalRow>, ProduceError> {
    if drink_lists.is_empty() {
        return Ok(Vec::new());
    }
    let spec = state.eval_stage_spec(state.week);
    let norm = normalize_stage_spec(&spec, Some(&state.env.master))?;
    let deck_cards = norm.resolve_deck(&norm.deck, &state.env.cards)?;

    let merged_lib;
    let effective_lib = if norm.custom_cards.is_empty() {
        &state.env.cards
    } else {
        merged_lib = {
            let mut m = state.env.cards.clone();
            for (k, v) in &norm.custom_cards {
                m.insert(k.clone(), v.clone());
            }
            m
        };
        &merged_lib
    };

    let mut resolved_slots: Vec<Vec<Option<Arc<Drink>>>> = Vec::with_capacity(drink_lists.len());
    for dl in drink_lists {
        resolved_slots.push(resolve_drink_slots(dl, &state.env.drinks)?);
    }

    let deals = opts.deals.max(1);
    let workers = gk_exam::clamp_workers(opts.workers);
    let default_heur = crate::pick::should_use_heuristic_for_deck(
        Some(state.info.plan.as_str()),
        &norm.deck,
        &state.env.cards,
        &norm.custom_cards,
    );
    let model = if resolve_use_heuristic(norm.battle_policy.unwrap_or_default(), default_heur) {
        None
    } else {
        state.model
    };
    let cache = memo::active();
    let (compiled, deck_ids) = memo::prepare(
        cache.as_deref(),
        std::slice::from_ref(&deck_cards),
        effective_lib,
        &norm.custom_cards,
        model,
    );
    let pool = compiled.pool.clone();
    let pool_map = compiled.map.as_ref();

    let is_lesson = norm.is_lesson;
    let clear_score = norm.clear_score;
    let perfect_score = norm.perfect_score;
    let setup = &norm.setup;
    let seed0 = opts.seed0;
    let deck_ids_ref = deck_ids.as_slice();

    let eval_loadout = |slots: &[Option<Arc<Drink>>]| -> DeckEvalRow {
        let compute = || {
            let mut scratch = model.map(DistillScratch::new);
            let mut scores = Vec::with_capacity(deals);
            for k in 0..deals {
                let (mut s, mut rng) = build_keyed_state(
                    Arc::clone(&pool),
                    deck_ids_ref,
                    setup,
                    seed0 + k as u64,
                    true,
                );
                if !slots.is_empty() {
                    s.set_drink_slots(slots.to_vec());
                }
                if is_lesson {
                    s.set_lesson(clear_score, perfect_score);
                }
                let policy = match (model, pool_map) {
                    (Some(m), Some(map)) => RolloutPolicy::Distilled {
                        model: m,
                        map,
                        eps: 0.0,
                        horizon: 0,
                    },
                    _ => RolloutPolicy::Heuristic {
                        weights: norm
                            .plan_weights
                            .map(|b| weights_for_with_base(&s, b))
                            .unwrap_or_else(|| weights_for(&s)),
                        eps: 0.0,
                        depth: 1,
                    },
                };
                let v = playout_with_policy(&mut s, &mut rng, policy, scratch.as_mut(), None);
                scores.push(v);
            }
            summarize_scores(scores)
        };
        if let Some(cache) = &cache {
            cache.row(
                &compiled,
                deck_ids_ref,
                setup,
                slots,
                (is_lesson, clear_score, perfect_score),
                seed0,
                deals,
                compute,
            )
        } else {
            compute()
        }
    };

    let eff_workers = workers.min(resolved_slots.len());
    if eff_workers <= 1 {
        return Ok(resolved_slots.iter().map(|sl| eval_loadout(sl)).collect());
    }

    let chunk = resolved_slots.len().div_ceil(eff_workers);
    Ok(std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(eff_workers);
        for slot_chunk in resolved_slots.chunks(chunk) {
            let eval_ref = &eval_loadout;
            handles.push(scope.spawn(move || {
                slot_chunk.iter().map(|sl| eval_ref(sl)).collect::<Vec<_>>()
            }));
        }
        handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
    }))
}

/// Compare the same exam seeds with the current inventory and with each
/// retained drink. This models the effect of immediate stats on multipliers.
/// There is no invented exchange rate between P and exam points.
pub(super) fn price_drinks(
    st: &SimState<'_>,
    names: &[String],
    opts: RolloutOptions,
    mode: Pricing,
) -> Result<Vec<Quote>, ProduceError> {
    price_drinks_with_options(st, names, opts, mode, true)
}

/// Same as [`price_drinks`], with `compute_passive_lift = false` skipping the
/// pre-trigger `inventory_scores` rollout whenever a guaranteed stat trigger fires
/// (preserving `delta`, `se`, `replace_slot`, `stats_gained`, and rankings bit-for-bit).
#[allow(dead_code)]
pub(super) fn price_drinks_with_options(
    st: &SimState<'_>,
    names: &[String],
    opts: RolloutOptions,
    mode: Pricing,
    compute_passive_lift: bool,
) -> Result<Vec<Quote>, ProduceError> {
    if names.is_empty() {
        return Ok(vec![]);
    }

    let full_inventory = st.drinks.len() >= DEFAULT_MAX_DRINK_SLOTS;
    let mut candidates: Vec<(usize, Option<usize>, Vec<String>)> = Vec::new();
    for (name_idx, name) in names.iter().enumerate() {
        if !full_inventory {
            let mut next_drinks = st.drinks.clone();
            next_drinks.push(name.clone());
            candidates.push((name_idx, None, next_drinks));
            continue;
        }
        // Like rank_drinks, skip unchanged and duplicate resulting inventories.
        for i in 0..DEFAULT_MAX_DRINK_SLOTS {
            let old = &st.drinks[i];
            if old == name || st.drinks[..i].contains(old) {
                continue;
            }
            let mut next_drinks = st.drinks.clone();
            next_drinks[i] = name.clone();
            candidates.push((name_idx, Some(i), next_drinks));
        }
    }

    if candidates.is_empty() {
        // Validate state even when every candidate drink duplicates current slots.
        let spec = st.eval_stage_spec(st.week);
        let norm = normalize_stage_spec(&spec, Some(&st.env.master))?;
        let _ = norm.resolve_deck(&norm.deck, &st.env.cards)?;
        let _ = resolve_drink_slots(&st.drinks, &st.env.drinks)?;
        return Ok(vec![]);
    }

    // POLICY[SHOP-03] Restrict passive credit to guaranteed, non-random effects.
    // Guaranteed drink-purchase triggers never inspect `drinks`, so probe them once.
    let triggered = if mode != Pricing::InventoryOnly {
        let mut probe = st.clone();
        // Never reveal a random trigger to the picker. Only score guaranteed effects.
        for trigger in probe
            .support
            .triggers
            .iter_mut()
            .chain(probe.item_triggers.iter_mut())
        {
            if trigger.rate < 1.0 || trigger.drink_sr_plus {
                trigger.rate = 0.0;
            }
        }
        if mode.acquisition() {
            probe.fire(MapEvent::DrinkGet);
        }
        probe.fire(MapEvent::ShopBuyDrink);
        (probe.stats != st.stats).then_some(probe)
    } else {
        None
    };

    let stats_gained = triggered
        .as_ref()
        .map_or([0; 3], |t| std::array::from_fn(|i| t.stats[i] - st.stats[i]));

    let cand_loadouts: Vec<Vec<String>> = candidates.iter().map(|(_, _, d)| d.clone()).collect();
    let (baseline_scores, scored_rows, inv_rows) = match triggered.as_ref() {
        None => {
            // Trigger-free path: batch baseline + all candidate drink loadouts together.
            let mut all_loadouts = Vec::with_capacity(1 + cand_loadouts.len());
            all_loadouts.push(st.drinks.clone());
            all_loadouts.extend(cand_loadouts);
            let mut evals = eval_drink_loadouts(st, &all_loadouts, opts)?;
            let base = evals.remove(0).scores;
            (base, evals, None)
        }
        Some(trig) if !compute_passive_lift => {
            // Skip duplicate pre-trigger inventory evaluations when passive_lift is unused.
            let base = eval_drink_loadouts(st, std::slice::from_ref(&st.drinks), opts)?
                .remove(0)
                .scores;
            let trig_evals = eval_drink_loadouts(trig, &cand_loadouts, opts)?;
            (base, trig_evals, None)
        }
        Some(trig) => {
            let mut all_base_loadouts = Vec::with_capacity(1 + cand_loadouts.len());
            all_base_loadouts.push(st.drinks.clone());
            all_base_loadouts.extend(cand_loadouts.iter().cloned());
            let mut base_and_inv = eval_drink_loadouts(st, &all_base_loadouts, opts)?;
            let base = base_and_inv.remove(0).scores;
            let trig_evals = eval_drink_loadouts(trig, &cand_loadouts, opts)?;
            (base, trig_evals, Some(base_and_inv))
        }
    };

    let build_quote = |idx: usize, name_idx: usize, replace_slot: Option<usize>| -> Quote {
        let scored = &scored_rows[idx].scores;
        let (_, delta, _, se) = paired_stats(scored, &baseline_scores);
        let (passive_lift, passive_lift_se) = match inv_rows.as_ref() {
            Some(inv) => {
                let (_, lift, _, lift_se) = paired_stats(scored, &inv[idx].scores);
                (lift, lift_se)
            }
            None => (0.0, 0.0),
        };
        Quote {
            replace_slot,
            name: names[name_idx].clone(),
            delta,
            se,
            passive_lift,
            passive_lift_se,
            stats_gained,
        }
    };

    let mut rows = Vec::new();
    if !full_inventory {
        for (idx, &(name_idx, replace_slot, _)) in candidates.iter().enumerate() {
            rows.push(build_quote(idx, name_idx, replace_slot));
        }
        return Ok(rows);
    }

    let mut cursor = 0usize;
    for name_idx in 0..names.len() {
        let mut best: Option<Quote> = None;
        while cursor < candidates.len() && candidates[cursor].0 == name_idx {
            let (_, replace_slot, _) = candidates[cursor];
            let candidate = build_quote(cursor, name_idx, replace_slot);
            if candidate.delta > 0.0 && best.as_ref().is_none_or(|q| candidate.delta > q.delta) {
                best = Some(candidate);
            }
            cursor += 1;
        }
        rows.extend(best);
    }
    Ok(rows)
}

#[derive(Debug, Serialize)]
pub struct Receipt {
    pub mode: Pricing,
    pub first_drink_quotes: Vec<Quote>,
    pub actions: String,
    pub remaining_p: i32,
    pub inventory: Vec<String>,
    pub stats_gained: [i32; 3],
}

/// Isolated W5 comparison. Only drink-related passives are varied. Historical
/// supports do not change the idol, opening stats, cards, inventory or prior events.
pub fn replay(
    env: &ProduceSimEnv,
    capture: &Checkpoint,
    drink_supports: &[InvSupport],
    mode: Pricing,
    deals: usize,
    seed: u64,
    model: Option<&DistillModel>,
) -> Result<Receipt, ProduceError> {
    let saved = &capture.state;
    if deals == 0
        || saved.deck.is_empty()
        || saved
            .drinks
            .iter()
            .any(|name| !env.drinks.contains_key(name))
    {
        return Err(invalid(
            "expected a non-empty deck, recognized drinks and positive deal count",
        ));
    }
    let info = env
        .master
        .idol_plan(&saved.idol)
        .ok_or_else(|| invalid("unknown idol"))?;
    if saved.idol != info.full_name && saved.idol != info.id {
        return Err(invalid("need exact idol card identity"));
    }
    let shelf = capture.shelf(env, &info.plan, mode)?;
    let cats = env
        .catalogs
        .as_ref()
        .ok_or_else(|| invalid("missing support catalog"))?;
    let mut spec = LoadoutSpec::default();
    for row in drink_supports {
        let resolved = resolve_support(cats, row).ok_or_else(|| invalid("unknown support"))?;
        if Some(resolved.level) != row.level {
            return Err(invalid("missing or inconsistent support level"));
        }
        spec.supports.push(resolved);
    }
    let mut support = build_loadout(cats, &spec, &info.plan)?;
    support.events.clear();
    support
        .triggers
        .retain(|t| matches!(t.on, TriggerKind::DrinkGet | TriggerKind::ShopBuyDrink));
    if support
        .triggers
        .iter()
        .any(|t| t.max_count != 0 || t.rate != 1.0)
    {
        return Err(invalid(
            "cannot infer previous capped or random trigger uses",
        ));
    }
    let config = ProduceSimConfig {
        start_choice: StartChoice::ProducePoints80,
        idol: saved.idol.clone(),
        support: Some(support),
        deals,
        challenge: Some(ChallengeLoadout::from_items(saved.items.clone(), info)),
        ..Default::default()
    };
    let mut state = initial_state(env, &config, model, seed)?;
    state.begin_week(saved.week);
    state.stats = [saved.stats.vo, saved.stats.da, saved.stats.vi];
    state.stamina = saved.stamina;
    state.max_stamina = saved.max_stamina;
    state.deck = saved.deck.clone();
    state.drinks = saved.drinks.clone();
    state.p_points = saved.p_points;
    state.triggers = saved.challenge_triggers;
    state.held_items = saved
        .items
        .iter()
        .filter(|n| n.as_str() != info.signature_item_name)
        .cloned()
        .collect();
    let names: Vec<_> = shelf
        .drinks
        .iter()
        .filter(|(_, p)| **p <= state.p_points)
        .map(|(n, _)| n.clone())
        .collect();
    let opts = state.clone().rollout_opts();
    let first_drink_quotes = price_drinks(&state, &names, opts, mode)?;
    let before = state.stats;
    let (_, actions) = state.shop_visit(saved.week, true, Some(&shelf))?;
    Ok(Receipt {
        mode,
        first_drink_quotes,
        actions,
        remaining_p: state.p_points,
        inventory: state.drinks,
        stats_gained: std::array::from_fn(|i| state.stats[i] - before[i]),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn data() -> Option<ProduceSimEnv> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        if !data.join("master/supports.json").is_file() {
            return None;
        }
        Some(ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap())
    }

    fn fixture() -> Checkpoint {
        serde_json::from_value(serde_json::json!({
            "offline_only": true,
            "state": {
                "idol": "葛城リーリヤ【Agitato】", "week": 5, "stamina": 23, "max_stamina": 36,
                "p_points": 35, "stats":{"vo":533,"da":260,"vi":589},
                "deck": ["ステップの基本","思考の基本","視線の基本","エキサイト","トークタイム","無自覚チャーム"],
                "drinks": [], "items": [], "challenge_triggers": {}
            },
            "shop": {
                "hp":23,"max_hp":36,"points":35,"upgrade":100,"delete":100,
                "cards":[["軽い足取り+",70],["ひと呼吸+",100],["トークタイム+",100],["情熱ターン",50]],
                "drinks":[["初星水",35],["アイスコーヒー",50],["ブーストエキス",75],["フレッシュビネガー",75]]
            }
        })).unwrap()
    }

    fn support(id: u32, level: u32) -> InvSupport {
        InvSupport {
            id: Some(format!("s_card-3-{id:04}")),
            level: Some(level),
            ..Default::default()
        }
    }

    #[test]
    fn stock_preserves_visible_quotes_and_requires_exact_evidence() {
        let Some(env) = data() else { return };
        let mut c = fixture();
        let mode = Pricing::InventoryOnly;
        let shelf = c.shelf(&env, "センス", mode).unwrap();
        assert_eq!(shelf.cards["トークタイム+"], 100);
        assert_eq!(shelf.cards["軽い足取り+"], 70);
        assert_eq!(shelf.drinks["初星水"], 35);
        c.shop.drinks[0].1 = 0;
        assert!(c.shelf(&env, "センス", mode).is_err());
        c.shop.drinks[0] = c.shop.drinks[1].clone();
        assert!(c.shelf(&env, "センス", mode).is_err());
        c.shop.drinks.pop();
        assert!(c.shelf(&env, "センス", mode).is_err());
        let mut c = fixture();
        c.state.p_points += 1;
        assert!(c.shelf(&env, "センス", mode).is_err());
    }

    #[test]
    fn observed_shops_replace_only_improving_slots_within_budget() {
        let Some(env) = data() else { return };
        let mut c = fixture();
        let owned = [support(70, 40)];
        let run = |c: &Checkpoint| {
            replay(
                &env,
                c,
                &owned,
                Pricing::ExchangeAndAcquisition,
                8,
                1700,
                None,
            )
            .unwrap()
        };
        c.state.drinks = vec!["初星水".into(); 3];
        let r = run(&c);
        assert_eq!(r.remaining_p, 35);
        assert!(r.first_drink_quotes.is_empty());
        assert_eq!(r.inventory, c.state.drinks);
        assert_eq!(r.stats_gained, [0; 3]);
        c.shop.drinks[0].1 = 50;
        c.shop.drinks[2].1 = 35;
        let r = run(&c);
        let q = &r.first_drink_quotes[0];
        assert!(q.delta > 0.0);
        assert_eq!(q.replace_slot, Some(0));
        assert_eq!(r.remaining_p, 0);
        assert_eq!(r.inventory, ["ブーストエキス", "初星水", "初星水"]);
        assert_eq!(r.stats_gained, [0, 4, 0]);
        c.state.drinks = vec!["初星水".into(), "フレッシュビネガー".into(), "アイスコーヒー".into()];
        let r = run(&c);
        assert_eq!(r.first_drink_quotes[0].replace_slot, Some(2));
        assert_eq!(r.inventory, ["初星水", "フレッシュビネガー", "ブーストエキス"]);
        c.state.drinks.clear();
        c.shop.points = 34;
        c.state.p_points = 34;
        let r = run(&c);
        assert_eq!(r.remaining_p, 34);
        assert!(r.inventory.is_empty() && r.first_drink_quotes.is_empty());
    }

    #[test]
    fn price_and_commit_each_purchase_once_at_the_shown_discount() {
        let Some(env) = data() else { return };
        let c = fixture();
        for (supports, mode, expected) in [
            (
                vec![support(70, 40)],
                Pricing::ExchangeAndAcquisition,
                [0, 4, 0],
            ),
            (
                vec![support(27, 60), support(69, 45), support(64, 60)],
                Pricing::ExchangeOnly,
                [11, 0, 0],
            ),
            (
                vec![support(27, 60), support(69, 45), support(64, 60)],
                Pricing::ExchangeAndAcquisition,
                [11, 4, 5],
            ),
        ] {
            let r = replay(&env, &c, &supports, mode, 16, 1700, None).unwrap();
            assert_eq!(r.first_drink_quotes.len(), 1);
            let quote = &r.first_drink_quotes[0];
            assert_eq!(quote.stats_gained, expected);
            assert!(quote.delta > 0.0, "{quote:?}");
            assert_eq!(r.stats_gained, expected);
            assert_eq!(r.remaining_p, 0);
            assert_eq!(r.inventory, ["初星水"]);
            assert_eq!(r.actions, "buy_drink:初星水(-35P)");
        }
    }

    #[test]
    fn pricing_discards_stat_overflow_even_with_other_stats_uncapped() {
        let Some(env) = data() else { return };
        let mut c = fixture();
        c.state.stats.da = env.master.stat_cap();
        let r = replay(
            &env,
            &c,
            &[support(70, 40)],
            Pricing::ExchangeAndAcquisition,
            4,
            1700,
            None,
        )
        .unwrap();
        assert_eq!(r.first_drink_quotes[0].stats_gained, [0; 3]);
        assert_eq!(r.first_drink_quotes[0].passive_lift, 0.0);
        c.state.stats.vo = env.master.stat_cap();
        c.state.stats.vi = env.master.stat_cap();
        let r = replay(
            &env,
            &c,
            &[support(70, 40)],
            Pricing::ExchangeAndAcquisition,
            4,
            1700,
            None,
        )
        .unwrap();
        assert_eq!(r.first_drink_quotes[0].stats_gained, [0; 3]);
        assert_eq!(r.first_drink_quotes[0].passive_lift, 0.0);
    }

    #[test]
    fn price_drinks_fast_matches_full_scores_and_skips_duplicate_evals() {
        let Some(env) = data() else { return };
        let c = fixture();
        let cats = env.catalogs.as_ref().expect("support catalogs");
        let info = env.master.idol_plan(&c.state.idol).unwrap();
        let mut spec = LoadoutSpec::default();
        for row in [support(27, 60), support(69, 45), support(64, 60)] {
            spec.supports.push(resolve_support(cats, &row).unwrap());
        }
        let mut sup = build_loadout(cats, &spec, &info.plan).unwrap();
        sup.events.clear();
        sup.triggers
            .retain(|t| matches!(t.on, TriggerKind::DrinkGet | TriggerKind::ShopBuyDrink));
        let config = ProduceSimConfig {
            start_choice: StartChoice::ProducePoints80,
            idol: c.state.idol.clone(),
            support: Some(sup),
            deals: 8,
            ..Default::default()
        };
        let mut state = initial_state(&env, &config, None, 1700).unwrap();
        state.begin_week(c.state.week);
        state.stats = [c.state.stats.vo, c.state.stats.da, c.state.stats.vi];
        state.stamina = c.state.stamina;
        state.max_stamina = c.state.max_stamina;
        state.deck = c.state.deck.clone();
        let names: Vec<String> = c.shop.drinks.iter().map(|(n, _)| n.clone()).collect();
        let opts = RolloutOptions {
            deals: 8,
            seed0: 9001,
            workers: 2,
        };

        for drinks in [
            vec![],
            vec![
                "初星水".to_string(),
                "フレッシュビネガー".to_string(),
                "アイスコーヒー".to_string(),
            ],
        ] {
            state.drinks = drinks;
            for mode in [
                Pricing::InventoryOnly,
                Pricing::ExchangeOnly,
                Pricing::ExchangeAndAcquisition,
            ] {
                let memo_full = Arc::new(memo::Memo::default());
                let full = memo::enter(memo_full.clone(), || {
                    price_drinks(&state, &names, opts, mode).unwrap()
                });
                let memo_fast = Arc::new(memo::Memo::default());
                let fast = memo::enter(memo_fast.clone(), || {
                    price_drinks_with_options(&state, &names, opts, mode, false).unwrap()
                });

                // Also verify bit-exact parity against unbatched per-candidate `eval_deck`.
                let ref_base = crate::pick::eval_deck(
                    &state.eval_stage_spec(state.week),
                    &env.cards,
                    &env.drinks,
                    Some(&env.master),
                    opts,
                    None,
                )
                .unwrap()
                .scores;
                for q in &full {
                    let mut next = state.clone();
                    if let Some(i) = q.replace_slot {
                        next.drinks[i] = q.name.clone();
                    } else {
                        next.drinks.push(q.name.clone());
                    }
                    let inv_scores = crate::pick::eval_deck(
                        &next.eval_stage_spec(next.week),
                        &env.cards,
                        &env.drinks,
                        Some(&env.master),
                        opts,
                        None,
                    )
                    .unwrap()
                    .scores;
                    if mode != Pricing::InventoryOnly {
                        for trigger in next
                            .support
                            .triggers
                            .iter_mut()
                            .chain(next.item_triggers.iter_mut())
                        {
                            if trigger.rate < 1.0 || trigger.drink_sr_plus {
                                trigger.rate = 0.0;
                            }
                        }
                        if mode.acquisition() {
                            next.fire(MapEvent::DrinkGet);
                        }
                        next.fire(MapEvent::ShopBuyDrink);
                    }
                    let scored = if next.stats == state.stats {
                        inv_scores.clone()
                    } else {
                        crate::pick::eval_deck(
                            &next.eval_stage_spec(next.week),
                            &env.cards,
                            &env.drinks,
                            Some(&env.master),
                            opts,
                            None,
                        )
                        .unwrap()
                        .scores
                    };
                    let (_, exp_delta, _, exp_se) = paired_stats(&scored, &ref_base);
                    let (_, exp_lift, _, exp_lift_se) = paired_stats(&scored, &inv_scores);
                    assert_eq!(q.delta.to_bits(), exp_delta.to_bits());
                    assert_eq!(q.se.to_bits(), exp_se.to_bits());
                    assert_eq!(q.passive_lift.to_bits(), exp_lift.to_bits());
                    assert_eq!(q.passive_lift_se.to_bits(), exp_lift_se.to_bits());
                }

                assert_eq!(full.len(), fast.len(), "mode={mode:?}");
                for (a, b) in full.iter().zip(&fast) {
                    assert_eq!(a.name, b.name);
                    assert_eq!(a.replace_slot, b.replace_slot);
                    assert_eq!(a.delta.to_bits(), b.delta.to_bits());
                    assert_eq!(a.se.to_bits(), b.se.to_bits());
                    assert_eq!(a.stats_gained, b.stats_gained);
                    assert_eq!(b.passive_lift, 0.0);
                    assert_eq!(b.passive_lift_se, 0.0);
                }
                if mode != Pricing::InventoryOnly && !full.is_empty() {
                    // Skipping inventory_scores avoids evaluating pre-trigger candidate rows.
                    assert!(
                        memo_fast.rows_len() < memo_full.rows_len(),
                        "expected fewer row evals when passive_lift is disabled: fast={} full={} mode={mode:?}",
                        memo_fast.rows_len(),
                        memo_full.rows_len()
                    );
                }
            }
        }
    }
}
