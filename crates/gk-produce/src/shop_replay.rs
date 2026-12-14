//! One observed 相談 shelf. No random stock, re-roll, or implicit disposal.
//! The ordinary simulator and pre-entry W17 forecast never receive this shelf.
use super::*;
use crate::loadout::{
    InvSupport, LoadoutSpec, TriggerKind, build_loadout, plan_allows, resolve_support,
};
use crate::pick::{eval_deck, paired_stats};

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

/// Compare the same exam seeds with the current inventory and with each
/// retained drink. This models the effect of immediate stats on multipliers.
/// There is no invented exchange rate between P and exam points.
pub(super) fn price_drinks(
    st: &SimState<'_>,
    names: &[String],
    opts: RolloutOptions,
    mode: Pricing,
) -> Result<Vec<Quote>, ProduceError> {
    if names.is_empty() {
        return Ok(vec![]);
    }
    let scores = |state: &SimState<'_>| {
        eval_deck(
            &state.eval_stage_spec(state.week),
            &st.env.cards,
            &st.env.drinks,
            Some(&st.env.master),
            opts,
            st.model,
        )
        .map(|row| row.scores)
    };
    let baseline = scores(st)?;
    let mut rows = Vec::new();
    for name in names {
        let quote = |replace_slot: Option<usize>| -> Result<Quote, ProduceError> {
            let mut next = st.clone();
            if let Some(i) = replace_slot {
                next.drinks[i] = name.clone();
            } else {
                next.drinks.push(name.clone());
            }
            let inventory_scores = scores(&next)?;
            // POLICY[SHOP-03] Restrict passive credit to guaranteed, non-random effects.
            if mode != Pricing::InventoryOnly {
                // Never reveal a random trigger to the picker. Only score guaranteed effects.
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
            let scored = if next.stats == st.stats {
                &inventory_scores
            } else {
                &scores(&next)?
            };
            let (_, delta, _, se) = paired_stats(scored, &baseline);
            let (_, passive_lift, _, passive_lift_se) = paired_stats(scored, &inventory_scores);
            Ok(Quote {
                replace_slot,
                name: name.clone(),
                delta,
                se,
                passive_lift,
                passive_lift_se,
                stats_gained: std::array::from_fn(|i| next.stats[i] - st.stats[i]),
            })
        };
        if st.drinks.len() < DEFAULT_MAX_DRINK_SLOTS {
            rows.push(quote(None)?);
            continue;
        }
        // Like rank_drinks, skip unchanged and duplicate resulting inventories.
        let mut best: Option<Quote> = None;
        for i in 0..DEFAULT_MAX_DRINK_SLOTS {
            let old = &st.drinks[i];
            if old == name || st.drinks[..i].contains(old) {
                continue;
            }
            let candidate = quote(Some(i))?;
            if candidate.delta > 0.0 && best.as_ref().is_none_or(|q| candidate.delta > q.delta) {
                best = Some(candidate);
            }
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
}
