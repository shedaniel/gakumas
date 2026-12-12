//! Check schedule reachability separately from any lucky set of simulated draws.
use gk_produce::shop_forecast::{ShopAction, ShopForecast, forecast};
use gk_produce::{
    ChallengeLoadout, ChallengeTriggers, ProduceMaster, ProduceStageSpec, RolloutOptions,
};
use std::path::PathBuf;

fn action(kind: &str, target: &str, price: i32) -> ShopAction {
    ShopAction {
        kind: kind.into(),
        target: target.into(),
        price,
    }
}

fn check(
    week: u32,
    count: usize,
    item: &str,
    budget: i32,
    actions: &[ShopAction],
) -> Option<ShopForecast> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let rules = root.join("server/gk/exam/rules");
    let cards = gk_rules::load_cards(&rules).unwrap();
    let drinks = gk_rules::load_drinks(&rules).unwrap();
    let items = gk_rules::load_item_db(&rules).unwrap();
    let data = std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or(root.join("data"));
    let master = ProduceMaster::from_json(
        &std::fs::read_to_string(data.join("master/produce_hajime_legend.json")).unwrap(),
    )
    .unwrap();
    let mut deck = vec!["楽観的".into(); count - 1];
    deck.extend(["バズワード", "眠気", "タイミングの基本", "ステップの基本+"].map(String::from));
    let spec = ProduceStageSpec {
        week: Some(week),
        plan: Some("センス".into()),
        exam_kind: Some("final".into()),
        deck,
        stamina: 36,
        max_stamina: Some(36),
        challenge: Some(ChallengeLoadout::from_items(
            vec!["はつぼし手鏡（紫）".into(), "初星名刺ケース（橙）".into()],
            &Default::default(),
        )),
        challenge_triggers: ChallengeTriggers {
            school_end: 3,
            cards_acquired: 14,
            every3: 4,
            ..Default::default()
        },
        items: if item.is_empty() {
            Vec::new()
        } else {
            vec![items[item].rules.clone()]
        },
        ..Default::default()
    };
    forecast(
        &spec,
        budget,
        actions,
        &cards,
        &drinks,
        &master,
        RolloutOptions {
            deals: 4,
            seed0: 7919,
            workers: 1,
        },
        None,
    )
    .unwrap()
}

#[test]
fn w13_scheduled_pages_need_two_more_real_purchases() {
    let offers = [
        action("buy_card", "静かな意志", 110),
        action("buy_card", "覚醒+", 130),
        action("buy_card", "バズワード", 20),
        action("delete", "タイミングの基本", 100),
    ];
    let no = check(13, 16, "はつぼしメダル（橙）", 100, &offers).unwrap();
    assert_eq!(no.reward_weeks, vec![14, 15, 16]);
    assert_eq!(
        (no.rare, no.scheduled_ceiling, no.affordable_ceiling),
        (16, 19, 19)
    );
    assert!(no.plans.is_empty() && no.recommended.is_none());
    let near = check(13, 16, "はつぼしメダル（橙）", 239, &offers).unwrap();
    assert_eq!(near.affordable_ceiling, 20);
    let yes = check(13, 16, "はつぼしメダル（橙）", 240, &offers).unwrap();
    assert_eq!(yes.affordable_ceiling, 21);
    let combo = yes.plans.iter().find(|p| p.actions.len() == 2).unwrap();
    assert_eq!(combo.price, 240);
    assert_eq!(
        combo.paths.iter().map(|p| p.active).collect::<Vec<_>>(),
        vec![false, false, false, true]
    );
    assert!(
        yes.plans
            .iter()
            .flat_map(|p| &p.actions)
            .all(|a| a.target != "バズワード")
    );
}

#[test]
fn actual_threshold_follows_the_equipped_item_and_each_copy() {
    let offers = [
        action("delete", "楽観的", 100),
        action("delete", "タイミングの基本", 100),
        action("buy_card", "静かな意志", 110),
        action("buy_card", "バズワード", 70),
    ];
    assert!(check(17, 20, "", 300, &offers).is_none());
    for item in ["はつぼしメダル（橙）", "ガラスはつみ（橙）", "はつぼし記章"]
    {
        let one = check(17, 20, item, 300, &offers).unwrap();
        assert_eq!(one.threshold, 21);
        assert!(one.reward_weeks.is_empty());
        for plan in one.plans {
            assert_eq!(
                plan.paths[0].active,
                plan.actions
                    .first()
                    .is_some_and(|a| a.target == "静かな意志")
            );
            assert!(plan.price <= 300);
        }
        let active = check(17, 21, item, 300, &offers).unwrap();
        for plan in active.plans {
            assert_eq!(
                plan.paths[0].active,
                !plan.actions.first().is_some_and(|a| a.target == "楽観的")
            );
        }
    }
}

#[test]
fn unaffordable_duplicate_noop_or_invalid_price_never_authorizes_spending() {
    let offers = [
        action("buy_card", "バズワード", 70),
        action("buy_card", "静かな意志", 110),
        action("delete", "眠気", -1),
        action("delete", "タイミングの基本", 0),
    ];
    let result = check(17, 21, "ガラスはつみ（橙）", 100, &offers).unwrap();
    assert_eq!(result.plans.len(), 1);
    assert!(result.recommended.is_none());
    assert_eq!(result.advantage_over_hold, 0.);
}
