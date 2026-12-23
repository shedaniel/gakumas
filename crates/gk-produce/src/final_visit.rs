//! Desktop W17 forecast. Only services with public prices are visible here.
use super::*;
use crate::pick::paired_stats;

#[derive(Deserialize)]
pub struct Observation {
    idol: String,
    stats: StatInts,
    stamina: i32,
    max_stamina: i32,
    p_points: i32,
    deck: Vec<String>,
    drinks: Vec<String>,
    items: Vec<String>,
    challenge_items: Vec<String>,
    challenge_triggers: ChallengeTriggers,
    #[serde(default)]
    custom_slots: BTreeMap<usize, Vec<usize>>,
    #[serde(default)]
    custom_picks: BTreeMap<String, Vec<usize>>,
    upgrade_count: i32,
    delete_count: i32,
    rest_available: bool,
}

#[derive(Serialize)]
pub struct Estimate {
    kind: &'static str,
    receipt: String,
    spent: i32,
    score: f64,
    gain: f64,
    se: f64,
    #[serde(skip)]
    samples: Vec<f64>,
}

#[derive(Serialize)]
pub struct Forecast {
    ranked: Vec<Estimate>,
    winner: Option<&'static str>,
    margin: f64,
    margin_se: f64,
    deals: usize,
    seed: u64,
}

fn rank(mut ranked: Vec<Estimate>, seed: u64) -> Forecast {
    ranked.sort_by(|a, b| b.score.total_cmp(&a.score));
    let best = &ranked[0];
    let (_, margin, _, margin_se) = paired_stats(&best.samples, &ranked[1].samples);
    // A noisy lead or two identical exits cannot authorize an irreversible choice.
    // POLICY[SHOP-04] Demand a paired lead over exit and each venue.
    let clear = best.gain > 1.96 * best.se
        && ranked[1..].iter().all(|other| {
            let (_, delta, _, se) = paired_stats(&best.samples, &other.samples);
            delta > 1.96 * se
        });
    Forecast {
        winner: clear.then_some(best.kind),
        margin,
        margin_se,
        deals: best.samples.len(),
        ranked,
        seed,
    }
}

pub fn forecast(
    env: &ProduceSimEnv,
    obs: Observation,
    model: Option<&DistillModel>,
    deals: usize,
    seed: u64,
) -> Result<Forecast, ProduceError> {
    let invalid = |msg: &str| ProduceError::InvalidConfig(msg.into());
    let info = env
        .master
        .idol_plan(&obs.idol)
        .ok_or_else(|| invalid("unknown idol"))?;
    let stats = [obs.stats.vo, obs.stats.da, obs.stats.vi];
    if !(obs.idol == info.full_name || obs.idol == info.id)
        || !stats
            .iter()
            .all(|v| (1..=env.master.stat_cap()).contains(v))
        || obs.max_stamina < 15
        || !(0..=obs.max_stamina).contains(&obs.stamina)
        || obs.p_points < 0
        || obs.deck.is_empty()
        || obs
            .items
            .iter()
            .chain(&obs.challenge_items)
            .any(|i| !env.items.contains_key(i))
        || obs.drinks.len() > DEFAULT_MAX_DRINK_SLOTS
        || obs.drinks.iter().any(|d| !env.drinks.contains_key(d))
        || obs.deck.iter().any(|c| !env.cards.contains_key(c))
        || deals == 0
    {
        return Err(invalid("incomplete final visit observation"));
    }
    for (kind, count) in [("upgrade", obs.upgrade_count), ("delete", obs.delete_count)] {
        if !(0..=17).contains(&count)
            || !env
                .master
                .consult_cost(kind, count, None)
                .is_some_and(|p| p > 0)
        {
            return Err(invalid("unknown service price"));
        }
    }
    let customs = env
        .customs
        .as_ref()
        .filter(|c| !c.entries.is_empty())
        .ok_or_else(|| invalid("missing customization catalog"))?;
    let config = ProduceSimConfig {
        idol: obs.idol,
        start_choice: StartChoice::ProducePoints80,
        challenge: Some(ChallengeLoadout::from_items(obs.challenge_items, info)),
        support: Some(SupportLoadout::default()),
        deals,
        inner_workers: 1,
        ..Default::default()
    };
    let mut state = initial_state(env, &config, model, seed)?;
    state.begin_week(17);
    state.stats = stats;
    state.stamina = obs.stamina;
    state.max_stamina = obs.max_stamina;
    state.p_points = obs.p_points;
    state.deck = obs.deck;
    state.drinks = obs.drinks;
    state.signature_item_upgraded = obs.items.contains(&info.signature_item_upgraded_name);
    state.held_items = obs
        .items
        .into_iter()
        .filter(|n| n != &info.signature_item_name && n != &info.signature_item_upgraded_name)
        .collect();
    state.triggers = obs.challenge_triggers;
    state.upgrade_count = obs.upgrade_count;
    state.delete_count = obs.delete_count;
    let mut slots = obs.custom_slots;
    if slots.is_empty() {
        for (name, picks) in obs.custom_picks {
            let mut matches = state.deck.iter().enumerate().filter(|(_, n)| **n == name);
            let Some((index, _)) = matches.next() else {
                return Err(invalid("missing customized card"));
            };
            if matches.next().is_some() {
                return Err(invalid("ambiguous customized card"));
            }
            slots.insert(index, picks);
        }
    }
    for (index, picks) in slots {
        let name = state
            .deck
            .get(index)
            .ok_or_else(|| invalid("missing trained copy"))?;
        let rule = env
            .card_rules
            .get(name)
            .and_then(|base| customs.rule_for_picks(name, base, &picks))
            .ok_or_else(|| invalid("unknown customization level"))?;
        state.trained.insert(index, (picks, rule));
    }

    // Choose purchases on a different stream from the final evaluation.
    let opts = RolloutOptions {
        // POLICY[SHOP-04] Floor the independent final comparison budget.
        deals: deals.max(64),
        seed0: mix_seed(seed, 17, 111),
        workers: 1,
    };
    let base = state.visit_samples(17, opts)?;
    let mut ranked = Vec::new();
    // POLICY[SHOP-04] Compare Monte-Carlo hidden-shelf consult against legacy guidance and available rest.
    let k = FINAL_VISIT_SHELF_SAMPLES;
    let mut avg_samples = vec![0.0; base.len()];
    let mut total_spent = 0i64;
    let mut receipts = Vec::with_capacity(k);
    for i in 0..k {
        let mut shop = state.clone();
        shop.proc_rng = Rng::seed_from_u64(mix_seed(seed, 17, 120 + i as u64));
        shop.world_rng = Rng::seed_from_u64(mix_seed(seed, 17, 140 + i as u64));
        let (_, receipt) = shop.shop_visit(17, true, None)?;
        let samples = shop.visit_samples(17, opts)?;
        for (acc, s) in avg_samples.iter_mut().zip(&samples) {
            *acc += *s / k as f64;
        }
        total_spent += (obs.p_points - shop.p_points) as i64;
        receipts.push(receipt);
    }
    let (score, gain, _, se) = paired_stats(&avg_samples, &base);
    ranked.push(Estimate {
        kind: "consult",
        receipt: format!("MC({k} shelves): {}", receipts.join(" | ")),
        spent: (total_spent as f64 / k as f64).round() as i32,
        score,
        gain,
        se,
        samples: avg_samples,
    });
    let mut price = |kind, branch: &SimState, receipt| -> Result<(), ProduceError> {
        let samples = branch.visit_samples(17, opts)?;
        let (score, gain, _, se) = paired_stats(&samples, &base);
        ranked.push(Estimate {
            kind,
            receipt,
            spent: obs.p_points - branch.p_points,
            score,
            gain,
            se,
            samples,
        });
        Ok(())
    };
    let mut training = state.clone();
    let (_, receipt) = if training.trained.is_empty() {
        training.legacy_guidance(17)
    } else {
        // Name-based ranking cannot continue a specific trained copy.
        training.train_copies(17)
    };
    price("special_guidance", &training, receipt)?;
    if obs.rest_available && state.stamina < state.max_stamina {
        let recovery = env.master.scenario.settings.refresh_stamina_recovery_permil;
        if recovery <= 0 {
            return Err(invalid("unknown rest recovery"));
        }
        state.recover_pct(recovery as f64 / 10.0);
        price("rest", &state, format!("HP -> {}", state.stamina))?;
    }
    Ok(rank(ranked, seed))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn duplicate_customizations_require_copy_indices() {
        let Some(env) = super::super::offer_tests::load_env() else {
            return;
        };
        let mut obs = serde_json::json!({
            "idol":"葛城リーリヤ【Agitato】", "stats":{"vo":1500,"da":1300,"vi":1400},
            "stamina":25, "max_stamina":36, "p_points":40,
            "deck":["エキサイト+","エキサイト+","トークタイム","思考の基本","視線の基本","ステップの基本"],
            "items":[], "drinks":[], "challenge_items":[], "challenge_triggers":{},
            "upgrade_count":0, "delete_count":0, "rest_available":false,
            "custom_picks":{"エキサイト+":[0,0,1]}
        });
        let run = |v: &serde_json::Value| {
            forecast(
                &env,
                serde_json::from_value(v.clone()).unwrap(),
                None,
                2,
                17,
            )
        };
        assert!(run(&obs).is_err());
        obs["custom_slots"] = serde_json::json!({"1":[1,0,1]});
        run(&obs).unwrap();
        obs["custom_slots"] = serde_json::json!({"6":[1,0,1]});
        assert!(run(&obs).is_err());
    }

    #[test]
    fn final_visit_requires_a_paired_lead_over_every_alternative_and_exit() {
        let row = |kind, samples: [f64; 4]| {
            let (score, gain, _, se) = paired_stats(&samples, &[0.; 4]);
            Estimate {
                kind,
                score,
                gain,
                se,
                receipt: String::new(),
                spent: 0,
                samples: samples.to_vec(),
            }
        };
        for (first, second) in [
            ("consult", "special_guidance"),
            ("special_guidance", "consult"),
        ] {
            let choose = |x, y| rank(vec![row(first, x), row(second, y)], 1).winner;
            assert_eq!(choose([2.; 4], [1.; 4]), Some(first));
            assert_eq!(choose([1.; 4], [2.; 4]), Some(second));
            assert_eq!(choose([1.; 4], [1.; 4]), None);
            assert_eq!(choose([1., 1., 1., 9.], [2.; 4]), None);
            assert_eq!(choose([-1.; 4], [-2.; 4]), None);
        }
    }
}
