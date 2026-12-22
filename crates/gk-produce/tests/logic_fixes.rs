use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use gk_exam::{Action, PctKind, Rng, add_stage, begin, new_state, step};
use gk_produce::loadout::Inventory;
use gk_produce::loadout_search::{SearchOptions, fast_search_loadout};
use gk_produce::sim::{ProduceSimConfig, ProduceSimEnv, SupportLoadout, compile_gimmicks};
use gk_rules::{Card, CardType, CmpOp, Cond, Effect, Resource, ValueSource};
use serde_json::json;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

fn find_master_dir() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("master");
        if p.join("produce_hajime_legend.json").is_file() && p.join("supports.json").is_file() {
            return Some(p);
        }
    }
    for p in [
        repo_root().join("data/master"),
        PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/master"),
    ] {
        if p.join("produce_hajime_legend.json").is_file() && p.join("supports.json").is_file() {
            return Some(p);
        }
    }
    None
}

fn dummy_card(name: &str) -> Card {
    Card {
        name: name.to_string(),
        plan: "ロジック".to_string(),
        card_type: CardType::Mental,
        rarity: String::new(),
        upgraded: false,
        cost: 0,
        direct: false,
        res_costs: vec![],
        conds: vec![],
        effects: vec![],
        once: false,
        unique: false,
        start_in_hand: false,
        lines: vec![],
        unknown: vec![],
        tags: BTreeSet::new(),
    }
}

#[test]
fn compile_gimmicks_maps_boost_impression_and_logic_actions() {
    let gimmicks = vec![
        json!({
            "turn": 2,
            "text": "好印象+8",
            "cond": null
        }),
        json!({
            "turn": 4,
            "text": "好印象が14以上の場合、好印象+15",
            "cond": ["ReviewUp", 14]
        }),
        json!({
            "turn": 6,
            "text": "好印象が24以上の場合、好印象強化+50%",
            "cond": ["ReviewUp", 24]
        }),
        json!({
            "turn": 8,
            "text": "好印象が28以上の場合、好印象1.3倍",
            "cond": ["ReviewUp", 28]
        }),
        json!({
            "turn": 6,
            "text": "やる気が16以上の場合、やる気+10",
            "cond": ["CardPlayAggressiveUp", 16]
        }),
        json!({
            "turn": 9,
            "text": "やる気が24以上の場合、元気+8",
            "cond": ["CardPlayAggressiveUp", 24]
        }),
    ];

    let events = compile_gimmicks(&gimmicks);

    // T6 review gimmick must map 好印象強化+50% to buff "boost_impression", NOT "gain_impression".
    let t6 = &events[&6];
    assert_eq!(t6.len(), 2);
    assert_eq!(
        t6[0],
        Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 24.0,
            },
            then: vec![Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 50.0,
                turns: None,
                per: String::new(),
            }],
        }
    );

    // T6 aggressive gimmick: やる気+10
    assert!(matches!(
        &t6[1],
        Effect::If {
            cond: Cond::Res {
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value,
            },
            then,
        } if *value == 16.0
            && matches!(
                then.as_slice(),
                [Effect::Gain { res: Resource::Motivation, amount, .. }] if *amount == 10.0
            )
    ));

    // T8 review gimmick: 好印象1.3倍
    assert_eq!(
        events[&8],
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 28.0,
            },
            then: vec![Effect::MulRes {
                res: Resource::Impression,
                factor: 1.3,
            }],
        }]
    );

    // T9 aggressive gimmick: 元気+8
    assert!(matches!(
        events[&9].as_slice(),
        [Effect::If {
            cond: Cond::Res {
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value,
            },
            then,
        }] if *value == 24.0
            && matches!(
                then.as_slice(),
                [Effect::Gain { res: Resource::Genki, amount, .. }] if *amount == 8.0
            )
    ));
}

#[test]
fn review_final_exam_t6_gimmick_boosts_impression_score() {
    let gimmicks = vec![json!({
        "turn": 6,
        "text": "好印象が24以上の場合、好印象強化+50%",
        "cond": ["ReviewUp", 24]
    })];
    let events = compile_gimmicks(&gimmicks);

    // Run with the T6 gimmick active and impression == 24 entering T6.
    let run_with_events = |ev: &BTreeMap<usize, Vec<Effect>>, start_imp_t6: i32| {
        let deck = vec![dummy_card("filler"); 6];
        let mut rng = Rng::seed_from_u64(42);
        let mut s = new_state(&deck, &[1.0; 6], 40, &mut rng, Some(40), None, false);
        add_stage(&mut s, ev, &[], None, 0, 1);
        begin(&mut s, &mut rng);
        // Rest through turns 1..=5, setting impression just before turn 6 begins.
        for turn in 1..=5 {
            if turn == 5 {
                // End of turn 5 will tick impression if > 0; instead set impression after T5?
                // Turn 5 end_turn decrements impression by 1 if > 0, so set start_imp_t6 + 1
                // and reset score right when turn 6 starts.
                s.impression = start_imp_t6 + 1;
            }
            step(&mut s, Action::Rest, &mut rng);
        }
        assert_eq!(s.turn, 6);
        assert_eq!(s.impression, start_imp_t6);
        let score_before_t6_end = s.score;
        let boost_imp = s.pct_sum(&PctKind::BoostImpression);
        let gain_imp = s.pct_sum(&PctKind::Gain(Resource::Impression));
        step(&mut s, Action::Rest, &mut rng);
        let t6_score_delta = s.score - score_before_t6_end;
        (boost_imp, gain_imp, t6_score_delta)
    };

    let (boost_hit, gain_hit, delta_hit) = run_with_events(&events, 24);
    assert_eq!(boost_hit, 50.0, "T6 gimmick should grant +50% boost_impression");
    assert_eq!(gain_hit, 0.0, "T6 gimmick must NOT grant gain_impression");

    let empty = BTreeMap::new();
    let (boost_base, _, delta_base) = run_with_events(&empty, 24);
    assert_eq!(boost_base, 0.0);
    assert_eq!(delta_base, 24);
    assert_eq!(
        delta_hit, 36,
        "24 impression with +50% boost_impression should tick for 36 score"
    );

    // Below threshold (23 < 24): gimmick must not fire.
    let (boost_miss, _, delta_miss) = run_with_events(&events, 23);
    assert_eq!(boost_miss, 0.0);
    assert_eq!(delta_miss, 23);
}

#[test]
fn loadout_fast_shortlists_logic_memories_over_filler() {
    let Some(master_dir) = find_master_dir() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let env = ProduceSimEnv::load(&master_dir, repo_root().join("server/gk/exam/rules"))
        .expect("load env");

    // Pick any Logic idol from masterdata.
    let logic_idol = env
        .master
        .idols
        .iter()
        .find(|(_, info)| info.plan == "ロジック")
        .map(|(k, _)| k.clone())
        .expect("at least one Logic idol in masterdata");

    // Construct a temporary Logic inventory:
    // - indices 0..4: Logic memory cards (review + aggressive) with no abilities
    // - indices 4..8: filler/blank memories (アピール or empty) with no abilities
    // Because MEMORY_SLOTS == 4, memory_sets must rank the 4 Logic cards ahead of the fillers.
    let dir = std::env::temp_dir().join(format!(
        "gk-logic-loadout-test-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("supports.json"), r#"{"supports":[]}"#).unwrap();

    let memories_json = json!({
        "memories": [
            {
                "idx": 0,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "200%スマイル", "upgraded": true}],
                "items": []
            },
            {
                "idx": 1,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "びしっとキメ顔", "upgraded": true}],
                "items": []
            },
            {
                "idx": 2,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "開花", "upgraded": true}],
                "items": []
            },
            {
                "idx": 3,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "あのときの約束", "upgraded": true}],
                "items": []
            },
            {
                "idx": 4,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "アピールの基本", "upgraded": false}],
                "items": []
            },
            {
                "idx": 5,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "ポーズの基本", "upgraded": false}],
                "items": []
            },
            {
                "idx": 6,
                "plan": "ロジック",
                "abilities": [],
                "cards": [{"name": "表現の基本", "upgraded": false}],
                "items": []
            },
            {
                "idx": 7,
                "plan": "ロジック",
                "abilities": [],
                "cards": [],
                "items": []
            }
        ]
    });
    std::fs::write(
        dir.join("memories.json"),
        serde_json::to_string_pretty(&memories_json).unwrap(),
    )
    .unwrap();

    let inv = Inventory::load(&dir).expect("load synthetic Logic inventory");
    let _ = std::fs::remove_dir_all(&dir);

    let base = ProduceSimConfig {
        idol: logic_idol,
        deals: 1,
        exam_rollouts: Some(2),
        lesson_rollouts: Some(2),
        ..ProduceSimConfig::default()
    };
    let opts = SearchOptions {
        first_rung_runs: 1,
        rungs: 1,
        final_runs: 1,
        workers: 2,
        search_deals: 1,
        ..SearchOptions::default()
    };
    let report = fast_search_loadout(
        &env,
        &inv,
        &base,
        None,
        ("empty".to_string(), SupportLoadout::default()),
        opts,
    )
    .expect("fast_search_loadout for Logic");

    let chosen_idxs: Vec<u32> = report.memories.iter().map(|m| m.idx).collect();
    assert_eq!(chosen_idxs.len(), 4);
    // At least 3 of the 4 chosen slots (and the entire top shortlist) must be Logic cards (idx < 4);
    // memory_sets only swaps at most one of the bottom two slots with rank #5 (idx 4), so at least
    // 3 Logic cards are guaranteed in every shortlisted candidate and the top candidate has all 4.
    let logic_count = chosen_idxs.iter().filter(|&&idx| idx < 4).count();
    assert!(
        logic_count >= 3,
        "expected Logic memory cards (idx 0..4) to outrank fillers, got {chosen_idxs:?}"
    );
}

#[test]
fn fast_search_keeps_high_impact_after_midterm_memories() {
    let Some(master_dir) = find_master_dir() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let env = ProduceSimEnv::load(&master_dir, repo_root().join("server/gk/exam/rules"))
        .expect("load env");

    // Use a Logic Impression idol (葛城リーリヤ【白線】) from masterdata.
    let logic_idol = "葛城リーリヤ【白線】".to_string();
    if env.master.idol_plan(&logic_idol).is_none() {
        return;
    }

    // Synthetic Logic inventory with:
    // - 3 high-impact after_midterm memories (輝くキミへ+, 私がスター, ラブリーウインク+)
    // - 1 strong ProduceStart memory (みんな大好き+)
    // - 4 weak/off-specialty ProduceStart memories (がむしゃら+, アピールの基本, ポーズの基本, 表現の基本)
    // The shortlist & coordinate search must NOT drop the after_midterm engines below weak early cards.
    let dir = std::env::temp_dir().join(format!(
        "gk-after-midterm-loadout-test-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("supports.json"), r#"{"supports":[]}"#).unwrap();

    let memories_json = json!({
        "memories": [
            {
                "idx": 35,
                "plan": "ロジック",
                "phase": "EndAuditionMid",
                "abilities": [],
                "cards": [{"name": "輝くキミへ+", "upgraded": true, "produce": true}],
                "items": []
            },
            {
                "idx": 38,
                "plan": "ロジック",
                "phase": "EndAuditionMid",
                "abilities": [],
                "cards": [{"name": "私がスター", "upgraded": false, "produce": true}],
                "items": []
            },
            {
                "idx": 33,
                "plan": "ロジック",
                "phase": "EndAuditionMid",
                "abilities": [],
                "cards": [{"name": "ラブリーウインク+", "upgraded": true, "produce": true}],
                "items": []
            },
            {
                "idx": 112,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "abilities": [],
                "cards": [{"name": "みんな大好き+", "upgraded": true, "produce": true}],
                "items": []
            },
            {
                "idx": 54,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "abilities": [],
                "cards": [{"name": "がむしゃら+", "upgraded": true, "produce": true}],
                "items": []
            },
            {
                "idx": 201,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "abilities": [],
                "cards": [{"name": "アピールの基本", "upgraded": false, "produce": true}],
                "items": []
            },
            {
                "idx": 202,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "abilities": [],
                "cards": [{"name": "ポーズの基本", "upgraded": false, "produce": true}],
                "items": []
            },
            {
                "idx": 203,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "abilities": [],
                "cards": [{"name": "表現の基本", "upgraded": false, "produce": true}],
                "items": []
            }
        ]
    });
    std::fs::write(
        dir.join("memories.json"),
        serde_json::to_string_pretty(&memories_json).unwrap(),
    )
    .unwrap();

    let inv = Inventory::load(&dir).expect("load synthetic after_midterm inventory");
    let _ = std::fs::remove_dir_all(&dir);

    let base = ProduceSimConfig {
        idol: logic_idol,
        deals: 1,
        exam_rollouts: Some(2),
        lesson_rollouts: Some(2),
        ..ProduceSimConfig::default()
    };
    let opts = SearchOptions {
        first_rung_runs: 2,
        rungs: 1,
        final_runs: 1,
        workers: 2,
        search_deals: 1,
        ..SearchOptions::default()
    };
    let report = fast_search_loadout(
        &env,
        &inv,
        &base,
        None,
        ("empty".to_string(), SupportLoadout::default()),
        opts,
    )
    .expect("fast_search_loadout with after_midterm engines");

    // Step 0's initial top-4 quartet must contain all 3 after_midterm engines + みんな大好き+
    // rather than dropping them for weak ProduceStart cards.
    let step0_label = report.steps[0].chosen.as_deref().unwrap_or("");
    assert!(
        step0_label.contains("35") && step0_label.contains("38") && step0_label.contains("33"),
        "expected initial top-4 shortlist to include after_midterm engines #35, #38, #33, got step0={step0_label}"
    );
    assert_eq!(report.memories.len(), 4);
}
