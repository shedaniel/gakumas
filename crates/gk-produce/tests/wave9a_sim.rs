mod common;

use common::{find_master_dir, load_env};
use gk_produce::sim::early_shop::future_deck::{
    Action as FutureAction, Design as FutureDesign, Observation as FutureObservation,
    evaluate as evaluate_future_deck,
};
use gk_produce::sim::terminal;
use gk_produce::{
    ChallengeTriggers, ProduceMaster, StatInts, StatMap, WeekHeuristicParams, WeekOptionInput,
    WeekStatus, recommend_week_action,
};
use serde_json::json;

#[test]
fn terminal_school_class_and_rest_choices() {
    let Some(env) = load_env() else {
        return;
    };
    let req: terminal::Request = serde_json::from_value(json!({
        "config": {"exam_rollouts": 2, "lesson_rollouts": 2, "deals": 2},
        "week": 15,
        "stats": [738, 1355, 1083],
        "max_stamina": 45,
        "stamina": 18,
        "p_points": 240,
        "deck": [
            "ステップの基本", "視線の基本", "思考の基本+", "タイミングの基本",
            "ステージングの基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"
        ],
        "items": [],
        "drinks": ["センブリソーダ"],
        "rests_used": 2,
        "midterm_score": 14442,
        "midterm_rank": 3,
        "seeds": [1, 2],
        "workers": 2,
        "choices": [
            {"kind": "activity", "name": "class"},
            {"kind": "activity", "name": "rest"}
        ]
    }))
    .unwrap();
    let rep = terminal::evaluate(&env, req).unwrap();
    assert_eq!(rep.ranked.len(), 2);
    assert!(rep.ranked.iter().all(|e| e.grades.len() == 2 && e.grades.iter().all(|&g| g > 0)));

    // Rest on a school week must be rejected at full HP or when rests are exhausted.
    for (stamina, rests_used) in [(45, 2), (18, 4)] {
        let bad: terminal::Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 2, "lesson_rollouts": 2, "deals": 2},
            "week": 15,
            "stats": [738, 1355, 1083],
            "max_stamina": 45,
            "stamina": stamina,
            "p_points": 240,
            "deck": [
                "ステップの基本", "視線の基本", "思考の基本+", "タイミングの基本",
                "ステージングの基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"
            ],
            "items": [],
            "drinks": [],
            "rests_used": rests_used,
            "midterm_score": 14442,
            "midterm_rank": 3,
            "seeds": [1],
            "choices": [{"kind": "activity", "name": "rest"}]
        }))
        .unwrap();
        assert!(
            terminal::evaluate(&env, bad).is_err(),
            "rest must be rejected when stamina={stamina}, rests_used={rests_used}"
        );
    }

    // Class on a non-school week (W16 legend_lesson) must be rejected.
    let wrong_week: terminal::Request = serde_json::from_value(json!({
        "config": {"exam_rollouts": 2, "lesson_rollouts": 2, "deals": 2},
        "week": 16,
        "stats": [738, 1355, 1083],
        "max_stamina": 45,
        "stamina": 30,
        "p_points": 240,
        "deck": [
            "ステップの基本", "視線の基本", "思考の基本+", "タイミングの基本",
            "ステージングの基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"
        ],
        "items": [],
        "drinks": [],
        "midterm_score": 14442,
        "midterm_rank": 3,
        "seeds": [1],
        "choices": [{"kind": "activity", "name": "class"}]
    }))
    .unwrap();
    assert!(terminal::evaluate(&env, wrong_week).is_err());
}

#[test]
fn terminal_lesson_and_rest_choices_on_legend_lesson_week() {
    let Some(env) = load_env() else {
        return;
    };
    let req: terminal::Request = serde_json::from_value(json!({
        "config": {"exam_rollouts": 2, "lesson_rollouts": 2, "deals": 2},
        "week": 16,
        "stats": [738, 1355, 1083],
        "max_stamina": 45,
        "stamina": 25,
        "p_points": 240,
        "deck": [
            "ステップの基本", "視線の基本", "思考の基本+", "タイミングの基本",
            "ステージングの基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"
        ],
        "items": [],
        "drinks": ["センブリソーダ"],
        "rests_used": 2,
        "midterm_score": 14442,
        "midterm_rank": 3,
        "seeds": [1, 2],
        "workers": 2,
        "choices": [
            {"kind": "lesson", "stat": "vo", "sp": false},
            {"kind": "lesson", "stat": "vi", "sp": true},
            {"kind": "activity", "name": "rest"}
        ]
    }))
    .unwrap();
    let rep = terminal::evaluate(&env, req).unwrap();
    assert_eq!(rep.ranked.len(), 3);
    assert!(rep.ranked.iter().all(|e| e.grades.len() == 2 && e.grades.iter().all(|&g| g > 0)));

    // Invalid stat or lesson on non-lesson week (W15 school) must be rejected.
    for (week, choice) in [
        (16, json!({"kind": "lesson", "stat": "invalid", "sp": false})),
        (15, json!({"kind": "lesson", "stat": "vo", "sp": false})),
        (16, json!({"kind": "activity", "name": "outing"})),
    ] {
        let bad: terminal::Request = serde_json::from_value(json!({
            "config": {"exam_rollouts": 2, "lesson_rollouts": 2, "deals": 2},
            "week": week,
            "stats": [738, 1355, 1083],
            "max_stamina": 45,
            "stamina": 25,
            "p_points": 240,
            "deck": [
                "ステップの基本", "視線の基本", "思考の基本+", "タイミングの基本",
                "ステージングの基本", "眠気", "楽観的+", "情熱ターン+", "存在感+"
            ],
            "items": [],
            "drinks": [],
            "midterm_score": 14442,
            "midterm_rank": 3,
            "seeds": [1],
            "choices": [choice]
        }))
        .unwrap();
        assert!(
            terminal::evaluate(&env, bad).is_err(),
            "expected error for week={week}"
        );
    }
}

#[test]
fn recommend_week_action_prices_legend_class_by_phase_not_55() {
    let Some(master_dir) = find_master_dir() else {
        return;
    };
    let master = ProduceMaster::from_file(master_dir.join("produce_hajime_legend.json")).unwrap();

    // Live 20261215-060651 step 8 (W15, stats=[738, 1355, 1083], stamina=18/45, P=240).
    let status = WeekStatus {
        week: 15,
        total_weeks: Some(18),
        midterm_week: Some(10),
        difficulty: Some("legend".into()),
        idol: Some("葛城リーリヤ【Agitato】".into()),
        stamina: Some(18),
        max_stamina: Some(45),
        rests_left: Some(2),
        stats: StatMap::new(738.0, 1355.0, 1083.0),
        p_points: 240,
        drinks_count: 3,
        max_drinks: Some(3),
        deck_size: Some(25),
        weeks_to_exam: Some(3),
        ..Default::default()
    };
    let options = vec![
        WeekOptionInput {
            kind: Some("rest".into()),
            ..Default::default()
        },
        WeekOptionInput {
            kind: Some("class".into()),
            ..Default::default()
        },
    ];
    let rec = recommend_week_action(
        &status,
        &options,
        Some(&master),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    let class_row = rec.ranked.iter().find(|r| r.kind == "class").unwrap();
    assert!(
        class_row.reason.contains("+200"),
        "W15 Legend 授業 must be priced at +200 (final phase), got: {}",
        class_row.reason
    );
    assert_eq!(
        rec.kind, "class",
        "W15 +200 授業 should beat rest at 18/45 HP (ranked={:?})",
        rec.ranked
    );

    // Check early (W1 -> +100) and middle (W6 -> +150), while non-Legend keeps +55 fallback.
    for (week, expected) in [(1u32, "+100"), (6u32, "+150")] {
        let st = WeekStatus {
            week,
            ..status.clone()
        };
        let r = recommend_week_action(&st, &options, Some(&master), WeekHeuristicParams::default())
            .unwrap();
        let row = r.ranked.iter().find(|x| x.kind == "class").unwrap();
        assert!(
            row.reason.contains(expected),
            "W{week} Legend 授業 expected {expected}, got: {}",
            row.reason
        );
    }

    let non_legend = WeekStatus {
        week: 5,
        total_weeks: Some(12),
        midterm_week: Some(6),
        difficulty: Some("master".into()),
        stats: StatMap::new(300.0, 300.0, 300.0),
        stamina: Some(30),
        max_stamina: Some(40),
        ..Default::default()
    };
    let nl = recommend_week_action(
        &non_legend,
        &[WeekOptionInput {
            kind: Some("class".into()),
            ..Default::default()
        }],
        None,
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert!(
        nl.reason.contains("+55"),
        "non-Legend fallback should remain +55, got: {}",
        nl.reason
    );
}

#[test]
fn trouble_card_is_rejected_for_paid_consult_delete_but_allowed_for_free_delete() {
    let Some(env) = load_env() else {
        return;
    };
    // Index 5 is "眠気" (CardType::Trouble); index 0 is "ステップの基本".
    let deck = vec![
        "ステップの基本".to_string(),
        "視線の基本".to_string(),
        "思考の基本+".to_string(),
        "タイミングの基本".to_string(),
        "ステージングの基本".to_string(),
        "眠気".to_string(),
        "楽観的+".to_string(),
        "情熱ターン+".to_string(),
        "存在感+".to_string(),
    ];

    // 1. terminal::Choice::Delete with price > 0 rejects 眠気, allows non-trouble, and allows price == 0.
    let make_term = |index: usize, price: i32| -> terminal::Request {
        serde_json::from_value(json!({
            "config": {"exam_rollouts": 2, "deals": 2},
            "week": 17,
            "stats": [1000, 1500, 1500],
            "max_stamina": 45,
            "stamina": 33,
            "p_points": 200,
            "deck": deck,
            "items": [],
            "drinks": ["センブリソーダ"],
            "midterm_score": 14442,
            "midterm_rank": 3,
            "seeds": [1],
            "choices": [
                {"kind": "save"},
                {"kind": "delete", "index": index, "price": price}
            ]
        }))
        .unwrap()
    };
    assert!(
        terminal::evaluate(&env, make_term(5, 100)).is_err(),
        "paid 相談 deletion of 眠気 (CardType::Trouble) must be rejected"
    );
    assert!(
        terminal::evaluate(&env, make_term(0, 100)).is_ok(),
        "paid 相談 deletion of non-trouble card must succeed"
    );
    assert!(
        terminal::evaluate(&env, make_term(5, 0)).is_ok(),
        "free event deletion (price=0) of 眠気 must remain legal"
    );

    // 2. future_deck::Action::Remove still allows free event delete (price=0) of 眠気
    // while future_deck::shelf / sim shop_stock / terminal paid Delete exclude CardType::Trouble.
    let cfg = gk_produce::sim::ProduceSimConfig {
        idol: "葛城リーリヤ【Agitato】".into(),
        ..Default::default()
    };
    let make_obs = |action: FutureAction| FutureObservation {
        idol: "葛城リーリヤ【Agitato】".into(),
        week: 17,
        stats: StatInts::new(1000, 1500, 1500),
        stamina: 33,
        max_stamina: 45,
        p_points: 200,
        deck: deck.clone(),
        items: vec![],
        drinks: vec!["センブリソーダ".into()],
        challenge_triggers: ChallengeTriggers::default(),
        consult_upgrade_count: 0,
        consult_delete_count: 0,
        midterm_result: Some(gk_produce::pick::weekly::Midterm {
            midterm_score: 14442,
            midterm_rank: 3,
        }),
        actions: vec![action],
        training: Default::default(),
    };
    assert!(
        evaluate_future_deck(
            &env,
            &cfg,
            None,
            &make_obs(FutureAction::Remove {
                index: 5,
                price: 0,
            }),
            FutureDesign::default(),
        )
        .is_ok(),
        "future_deck free Remove (price=0) on 眠気 must remain legal"
    );
}

#[test]
fn recommend_week_action_avoids_low_p_outing_trouble_trap() {
    let Some(master_dir) = find_master_dir() else {
        return;
    };
    let master = ProduceMaster::from_file(master_dir.join("produce_hajime_legend.json")).unwrap();
    let options = vec![
        WeekOptionInput {
            kind: Some("outing".into()),
            ..Default::default()
        },
        WeekOptionInput {
            kind: Some("allowance".into()),
            ..Default::default()
        },
        WeekOptionInput {
            kind: Some("rest".into()),
            ..Default::default()
        },
    ];
    let base = WeekStatus {
        week: 11,
        total_weeks: Some(18),
        midterm_week: Some(10),
        difficulty: Some("legend".into()),
        idol: Some("葛城リーリヤ【Agitato】".into()),
        stamina: Some(24),
        max_stamina: Some(36),
        rests_left: Some(2),
        stats: StatMap::new(600.0, 900.0, 1200.0),
        p_points: 40,
        drinks_count: 1,
        max_drinks: Some(3),
        deck_size: Some(20),
        weeks_to_exam: Some(7),
        ..Default::default()
    };

    // P < 80 with healthy HP where allowance > rest: outing is penalized and flips to allowance.
    let low_p = recommend_week_action(&base, &options, Some(&master), WeekHeuristicParams::legend())
        .unwrap();
    assert_eq!(
        low_p.kind, "allowance",
        "W11 P=40 HP=24/36 should flip from outing+眠気 to allowance (ranked={:?})",
        low_p.ranked
    );
    let outing_row = low_p.ranked.iter().find(|r| r.kind == "outing").unwrap();
    assert!(
        outing_row.reason.contains("眠気"),
        "outing reason should explain trouble-card penalty, got: {}",
        outing_row.reason
    );

    // P >= 80 unlocks clean get_* outing options: no trouble penalty.
    let clean_p = WeekStatus {
        p_points: 100,
        ..base.clone()
    };
    let clean =
        recommend_week_action(&clean_p, &options, Some(&master), WeekHeuristicParams::legend())
            .unwrap();
    let clean_outing = clean.ranked.iter().find(|r| r.kind == "outing").unwrap();
    assert!(
        !clean_outing.reason.contains("眠気"),
        "P>=80 outing should not receive trouble penalty, got: {}",
        clean_outing.reason
    );

    // Moderate-low HP (17/36) where rest > allowance: do not yield outing to rest.
    let mid_hp = WeekStatus {
        stamina: Some(17),
        ..base
    };
    let keep_outing =
        recommend_week_action(&mid_hp, &options, Some(&master), WeekHeuristicParams::legend())
            .unwrap();
    assert_eq!(
        keep_outing.kind, "outing",
        "W11 P=40 HP=17/36 where rest > allowance must not flip outing to rest (ranked={:?})",
        keep_outing.ranked
    );
}
