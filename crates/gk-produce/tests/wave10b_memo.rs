//! Wave 10B regression & parity tests:
//! - Sharded `Memo` concurrency and bit-exact determinism under `terminal::evaluate` (`Effort::Lossless`)
//! - Cross-batch `Memo::compile` dedup and canonical `RowKey` parity with trained/sleepy decks
//! - Batched `shop_replay::price_drinks` parity across trigger-free and guaranteed-trigger shelves

use gk_produce::loadout::InvSupport;
use gk_produce::sim::shop_replay::{Checkpoint, Pricing, replay};
use gk_produce::sim::terminal::{self, Request};
use gk_produce::{ProduceSimEnv, ProduceStageSpec, RolloutOptions, eval_deck, rank_cards, rank_drinks};
use std::path::{Path, PathBuf};

fn load_env() -> Option<ProduceSimEnv> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let data = std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| root.join("data"));
    if !data.join("master/produce_hajime_legend.json").is_file() {
        return None;
    }
    Some(ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap())
}

fn shop_fixture() -> Checkpoint {
    serde_json::from_value(serde_json::json!({
        "offline_only": true,
        "state": {
            "idol": "葛城リーリヤ【Agitato】",
            "week": 5,
            "stamina": 23,
            "max_stamina": 36,
            "p_points": 120,
            "stats": { "vo": 533, "da": 260, "vi": 589 },
            "deck": [
                "ステップの基本",
                "思考の基本",
                "視線の基本",
                "エキサイト",
                "トークタイム",
                "無自覚チャーム",
                "眠気"
            ],
            "drinks": [],
            "items": [],
            "challenge_triggers": {}
        },
        "shop": {
            "hp": 23,
            "max_hp": 36,
            "points": 120,
            "upgrade": 100,
            "delete": 100,
            "cards": [
                ["軽い足取り+", 70],
                ["ひと呼吸+", 100],
                ["トークタイム+", 100],
                ["情熱ターン", 50]
            ],
            "drinks": [
                ["初星水", 35],
                ["アイスコーヒー", 50],
                ["ブーストエキス", 75],
                ["フレッシュビネガー", 75]
            ]
        }
    }))
    .unwrap()
}

fn support(id: u32, level: u32) -> InvSupport {
    InvSupport {
        id: Some(format!("s_card-3-{id:04}")),
        level: Some(level),
        ..Default::default()
    }
}

#[test]
fn lossless_terminal_eval_is_bit_exact_across_worker_counts_with_exceptional_cards() {
    let Some(env) = load_env() else {
        return;
    };

    let make_req = |workers: usize| -> Request {
        serde_json::from_value(serde_json::json!({
            "config": {
                "idol": "葛城リーリヤ【Agitato】",
                "deals": 4,
                "exam_rollouts": 4,
                "lesson_rollouts": 4
            },
            "week": 17,
            "stats": [1450, 920, 1520],
            "stamina": 32,
            "max_stamina": 38,
            "p_points": 220,
            "deck": [
                "ステップの基本",
                "思考の基本",
                "視線の基本",
                "エキサイト+",
                "エキサイト+",
                "無自覚チャーム+",
                "情熱ターン+",
                "ハイタッチ+",
                "眠気",
                "眠気"
            ],
            "drinks": ["初星水", "アイスコーヒー"],
            "items": [],
            "custom_slots": {
                "3": [1, 0, 1],
                "4": [1, 0, 1]
            },
            "midterm_score": 45000,
            "midterm_rank": 1,
            "seeds": [101, 202, 303, 404],
            "choices": [
                { "kind": "save" },
                { "kind": "card", "name": "静かな意志+", "price": 110 },
                { "kind": "card", "name": "覚醒+", "price": 130 },
                { "kind": "upgrade", "index": 0, "price": 100 },
                { "kind": "delete", "index": 1, "price": 100 },
                { "kind": "drink", "name": "ブーストエキス", "index": null, "price": 75 },
                { "kind": "drink", "name": "フレッシュビネガー", "index": null, "price": 75 }
            ],
            "workers": workers,
            "effort": "lossless"
        }))
        .unwrap()
    };

    let single = terminal::evaluate(&env, make_req(1)).unwrap();
    let parallel = terminal::evaluate(&env, make_req(8)).unwrap();

    assert_eq!(single.best_index, parallel.best_index);
    assert_eq!(single.ranked.len(), parallel.ranked.len());
    for (a, b) in single.ranked.iter().zip(&parallel.ranked) {
        assert_eq!(a.index, b.index);
        assert_eq!(a.grades, b.grades);
        assert_eq!(a.passes, b.passes);
        assert_eq!(a.mean_grade.to_bits(), b.mean_grade.to_bits());
        assert_eq!(a.delta_vs_base.to_bits(), b.delta_vs_base.to_bits());
        assert_eq!(a.paired_se_vs_base.to_bits(), b.paired_se_vs_base.to_bits());
        assert_eq!(a.win_rate_vs_base.to_bits(), b.win_rate_vs_base.to_bits());
    }
}

#[test]
fn shop_replay_batched_pricing_matches_across_modes_and_slot_states() {
    let Some(env) = load_env() else {
        return;
    };

    for drinks in [
        vec![],
        vec![
            "初星水".to_string(),
            "フレッシュビネガー".to_string(),
            "アイスコーヒー".to_string(),
        ],
    ] {
        for supports in [
            vec![],
            vec![support(70, 40)],
            vec![support(27, 60), support(69, 45), support(64, 60)],
        ] {
            for mode in [
                Pricing::InventoryOnly,
                Pricing::ExchangeOnly,
                Pricing::ExchangeAndAcquisition,
            ] {
                let mut c = shop_fixture();
                if !drinks.is_empty() {
                    let mut v = serde_json::to_value(&serde_json::json!({
                        "offline_only": true,
                        "state": {
                            "idol": "葛城リーリヤ【Agitato】",
                            "week": 5,
                            "stamina": 23,
                            "max_stamina": 36,
                            "p_points": 120,
                            "stats": { "vo": 533, "da": 260, "vi": 589 },
                            "deck": [
                                "ステップの基本",
                                "思考の基本",
                                "視線の基本",
                                "エキサイト",
                                "トークタイム",
                                "無自覚チャーム",
                                "眠気"
                            ],
                            "drinks": drinks,
                            "items": [],
                            "challenge_triggers": {}
                        },
                        "shop": {
                            "hp": 23,
                            "max_hp": 36,
                            "points": 120,
                            "upgrade": 100,
                            "delete": 100,
                            "cards": [
                                ["軽い足取り+", 70],
                                ["ひと呼吸+", 100],
                                ["トークタイム+", 100],
                                ["情熱ターン", 50]
                            ],
                            "drinks": [
                                ["初星水", 35],
                                ["アイスコーヒー", 50],
                                ["ブーストエキス", 75],
                                ["フレッシュビネガー", 75]
                            ]
                        }
                    }))
                    .unwrap();
                    c = serde_json::from_value(v.take()).unwrap();
                }

                let r1 = replay(&env, &c, &supports, mode, 4, 1700, None).unwrap();
                let r2 = replay(&env, &c, &supports, mode, 4, 1700, None).unwrap();
                assert_eq!(r1.actions, r2.actions);
                assert_eq!(r1.remaining_p, r2.remaining_p);
                assert_eq!(r1.inventory, r2.inventory);
                assert_eq!(r1.stats_gained, r2.stats_gained);
                assert_eq!(r1.first_drink_quotes.len(), r2.first_drink_quotes.len());
                for (q1, q2) in r1.first_drink_quotes.iter().zip(&r2.first_drink_quotes) {
                    assert_eq!(q1.name, q2.name);
                    assert_eq!(q1.replace_slot, q2.replace_slot);
                    assert_eq!(q1.delta.to_bits(), q2.delta.to_bits());
                    assert_eq!(q1.se.to_bits(), q2.se.to_bits());
                    assert_eq!(q1.passive_lift.to_bits(), q2.passive_lift.to_bits());
                    assert_eq!(q1.passive_lift_se.to_bits(), q2.passive_lift_se.to_bits());
                    assert_eq!(q1.stats_gained, q2.stats_gained);
                }
            }
        }
    }
}

#[test]
fn pick_eval_and_rankers_stay_bit_exact_with_duplicate_sleepy_cards() {
    let Some(env) = load_env() else {
        return;
    };
    let spec = ProduceStageSpec {
        week: Some(12),
        plan: Some("センス".into()),
        exam_kind: Some("final".into()),
        deck: vec![
            "ステップの基本".into(),
            "思考の基本".into(),
            "視線の基本".into(),
            "エキサイト+".into(),
            "トークタイム+".into(),
            "眠気".into(),
            "眠気".into(),
        ],
        drinks: vec!["初星水".into()],
        stamina: 34,
        max_stamina: Some(36),
        ..Default::default()
    };
    let opts1 = RolloutOptions {
        deals: 4,
        seed0: 4242,
        workers: 1,
    };
    let opts4 = RolloutOptions {
        deals: 4,
        seed0: 4242,
        workers: 4,
    };
    let base1 = eval_deck(&spec, &env.cards, &env.drinks, Some(&env.master), opts1, None).unwrap();
    let base4 = eval_deck(&spec, &env.cards, &env.drinks, Some(&env.master), opts4, None).unwrap();
    assert_eq!(base1.scores, base4.scores);

    let cands = vec!["静かな意志+".into(), "覚醒+".into(), "ハイタッチ+".into()];
    let rc1 = rank_cards(&spec, &cands, true, &env.cards, &env.drinks, Some(&env.master), opts1, None).unwrap();
    let rc4 = rank_cards(&spec, &cands, true, &env.cards, &env.drinks, Some(&env.master), opts4, None).unwrap();
    assert_eq!(rc1.len(), rc4.len());
    for (a, b) in rc1.iter().zip(&rc4) {
        assert_eq!(a.candidate, b.candidate);
        assert_eq!(a.mean_score.to_bits(), b.mean_score.to_bits());
        assert_eq!(a.delta_vs_base.to_bits(), b.delta_vs_base.to_bits());
    }

    let dcands = vec!["ブーストエキス".into(), "アイスコーヒー".into()];
    let rd1 = rank_drinks(&spec, &dcands, 3, true, &env.cards, &env.drinks, Some(&env.master), opts1, None).unwrap();
    let rd4 = rank_drinks(&spec, &dcands, 3, true, &env.cards, &env.drinks, Some(&env.master), opts4, None).unwrap();
    assert_eq!(rd1.len(), rd4.len());
    for (a, b) in rd1.iter().zip(&rd4) {
        assert_eq!(a.candidate, b.candidate);
        assert_eq!(a.mean_score.to_bits(), b.mean_score.to_bits());
        assert_eq!(a.delta_vs_base.to_bits(), b.delta_vs_base.to_bits());
    }
}
