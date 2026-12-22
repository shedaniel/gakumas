//! P-item projections against the December inventory and installed master extract.
use super::*;
use crate::{loadout::Inventory, loadout_search::candidates};
use std::path::Path;

#[test]
fn owned_sp_items_upgrade_once_per_qualifying_lesson() {
    let Some(env) = offer_tests::load_env() else {
        return;
    };
    let inv =
        Inventory::load(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/agitato_items"))
            .unwrap();
    let cats = env.catalogs.as_ref().unwrap();
    let pool = candidates(&env, cats, &inv, "センス");
    let ids = ["s_card-2-0001", "s_card-2-0013", "s_card-3-0003"].map(String::from);
    let support = pool
        .comparison_loadout_with_account(
            cats,
            "センス",
            &ids,
            &[172],
            None,
            crate::loadout::AccountBonus::none(),
        )
        .unwrap();
    assert!(support.support_items.is_empty());
    let cfg = ProduceSimConfig {
        support: Some(support),
        ..Default::default()
    };
    let mut state = initial_state(&env, &cfg, None, 172).unwrap();
    // Saved 20261211-043633 opening. Hold the observed deck and stats fixed
    // through a hypothetical W4 Vocal SP clear with this owned formation.
    state.week = 4;
    state.stats = [301, 226, 214];
    state.deck = [
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
        "国民的アイドル",
        "深呼吸",
    ]
    .map(String::from)
    .to_vec();
    let before = state.battle_item_effects(true);
    for id in &ids[..2] {
        let index = state
            .support
            .events
            .iter()
            .position(|e| e.source == format!("support:{id}") && e.number == 1)
            .unwrap();
        state.apply_support_event(index);
    }
    state.gain_item("美鈴からの贈り物");
    assert_eq!(state.battle_item_effects(true), before);
    assert_eq!(state.item_counts, [0, 0]);
    let lesson = env
        .master
        .lesson_spec(Some(4), true, Some("parameter_buff"), None)
        .unwrap();
    let mut control = state.clone();
    control.item_triggers.clear();
    control.item_counts.clear();
    let mut projected = state.clone();
    for run in [&mut control, &mut projected] {
        run.settle_lesson(&lesson, 0, true, lesson.clear_score);
    }
    assert_eq!(control.stats, [409, 226, 214]);
    assert_eq!(projected.stats, [409, 226, 217]);
    assert_eq!(projected.item_counts, [1, 0]);
    assert_eq!(projected.acquisitions.len(), control.acquisitions.len() + 1);
    assert_eq!(
        projected.deck.iter().filter(|c| c.ends_with('+')).count(),
        1
    );
    assert_eq!(
        projected.trig_counts.iter().sum::<u32>(),
        control.trig_counts.iter().sum::<u32>() + 1
    );
    assert_eq!(projected.p_points, control.p_points);
    assert_eq!(
        projected.triggers.cards_acquired,
        control.triggers.cards_acquired
    );

    state.deck = ["眠気", "準備運動+", "トークタイム"]
        .map(String::from)
        .to_vec();
    let n = state.acquisitions.len();
    let vocal = MapEvent::LessonEnd { stat: 0, sp: true };
    // Lv40 adds 7 Vo before item checks. A normal or different SP lesson cannot fire it.
    state.stats = [392, 999, 999];
    state.fire(vocal);
    assert_eq!(state.stats, [399, 999, 999]);
    state.stats[0] = 400;
    state.fire(MapEvent::LessonEnd { stat: 0, sp: false });
    state.fire(MapEvent::LessonEnd { stat: 1, sp: true });
    assert_eq!(state.item_counts, [0, 0]);
    assert_eq!(state.acquisitions.len(), n);

    state.stats[0] = 393;
    state.fire(vocal);
    assert_eq!(state.item_counts, [1, 0]);
    assert_eq!(state.deck, ["眠気", "準備運動+", "トークタイム+"]);
    assert_eq!(state.stats, [400, 999, 1002]); // Lv40 3-0003 gives +3 Vi on upgrade.
    assert_eq!(state.acquisitions.len(), n + 1);
    assert_eq!(state.acquisitions[n].source, "upgrade");
    state.fire(vocal); // No eligible card, so no upgrade receipt or +3.
    assert_eq!(state.stats, [407, 999, 1002]);
    assert_eq!(state.acquisitions.len(), n + 1);
    state.deck.push("準備運動".into());
    state.fire(vocal);
    assert_eq!(state.item_counts, [3, 0]);
    assert_eq!(state.stats[2], 1005);
    state.deck.push("トークタイム".into());
    let vi = MapEvent::LessonEnd { stat: 2, sp: true };
    state.stats[2] = 0;
    state.fire(vi);
    assert_eq!(state.item_counts, [3, 0]);
    let vi_bonus = state.stats[2];
    state.stats[2] = 400 - vi_bonus;
    state.fire(vi);
    assert_eq!(state.stats[2], 403);
    assert_eq!(state.item_counts, [3, 1]);
    assert_eq!(state.acquisitions.len(), n + 3);
    assert_eq!(state.deck.last().unwrap(), "トークタイム+");
}

#[test]
fn random_upgrade_secondary_rewards_and_limits() {
    let Some(env) = offer_tests::load_env() else {
        return;
    };
    let mut state = initial_state(&env, &ProduceSimConfig::default(), None, 734).unwrap();
    state.support.triggers.clear();
    state.deck = vec!["準備運動".to_string(); 4];
    state.gain_item("ほっこりはんぶんこ");
    state.gain_item("おとものミミズク");
    state.gain_item("ギャルめいきんぐ！"); // No inferred upgrade chains.
    state.stats = [900, 699, 699];
    state.stamina = state.max_stamina - 6;
    let points = state.p_points;
    state.fire(MapEvent::ShopStart);
    state.fire(MapEvent::Present);
    assert_eq!(state.item_counts, [0, 0]);
    assert_eq!(state.p_points, points);
    assert_eq!(state.stamina, state.max_stamina - 6);
    state.stats = [900, 700, 700];
    state.fire(MapEvent::Present);
    assert_eq!(state.stamina, state.max_stamina - 2);
    for _ in 0..2 {
        state.fire(MapEvent::ShopStart);
        state.fire(MapEvent::Present);
    }
    assert_eq!(state.stamina, state.max_stamina);
    assert_eq!(state.p_points, points + 50);
    assert_eq!(state.item_counts, [1, 2]);
    assert_eq!(state.deck.iter().filter(|n| *n == "準備運動+").count(), 3);
}
