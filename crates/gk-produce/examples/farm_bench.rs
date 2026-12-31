//! Matched W17 reward probes. Time decisions only, then rescore both with held-out seeds.
use gk_produce::{farm::*, sim::terminal, ProduceSimEnv};
use serde_json::json;
use std::{path::PathBuf, time::Instant};

fn main() {
    let data = PathBuf::from(std::env::var_os("GK_DATA").expect("set GK_DATA"));
    let env = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let policy: FarmPolicy = serde_json::from_value(json!({
        "version":1, "targets":["情熱ターン"], "max_acquired":4, "pass_floor":0.75
    }))
    .unwrap();
    policy.validate(&env).unwrap();
    for strong in [true, false] {
        probe(&env, &policy, strong);
    }
}

fn probe(env: &ProduceSimEnv, policy: &FarmPolicy, strong: bool) {
    let mut state: FarmState = serde_json::from_value(json!({
        "week":17, "stamina":38, "p_points":0,
        "deck":["視線の基本","ステップの基本","ステージングの基本","思考の基本","タイミングの基本","楽観的+","静かな意志+","存在感+","ハイタッチ+"],
        "acquired":["楽観的+","静かな意志+","存在感+","ハイタッチ+"]
    })).unwrap();
    if strong {
        state.acquired.extend(
            [
                "バズワード+",
                "天真爛漫+",
                "シュプレヒコール+",
                "アドレナリン全開+",
                "アイドル宣言+",
                "コール＆レスポンス+",
                "国民的アイドル+",
                "魅惑のパフォーマンス+",
            ]
            .map(str::to_owned),
        );
        state.deck.clone_from(&state.acquired);
    }
    let (items, drinks) = if strong {
        (
            vec![
                "必携ステンレスボトル+",
                "ふらいとライオン+",
                "フレフレあたし！+",
            ],
            vec!["ビタミンドリンク", "ビタミンドリンク", "厳選初星マキアート"],
        )
    } else {
        (vec![], vec![])
    };
    let stats = if strong {
        [2600, 2600, 2600]
    } else {
        [1570, 1580, 1390]
    };
    let simulate = |choices, seeds: std::ops::Range<u64>, effort| {
        let request = serde_json::from_value(json!({
            "config":{"exam_rollouts":16,"rank_by_evaluation":true,"deals":8},
            "week":state.week,"stats":stats,"midterm_rank":1,"midterm_score":21000,
            "max_stamina":40,"stamina":state.stamina,"p_points":state.p_points,"deck":state.deck,
            "items":items,"drinks":drinks,"seeds":seeds.collect::<Vec<_>>(),"workers":2,
            "effort":effort,"choices":choices
        }))
        .unwrap();
        terminal::evaluate(env, request).unwrap()
    };
    let pilot = simulate(json!([{"kind":"save"}]), 0..8, "turbofast");
    let row = &pilot.ranked[0];
    state.pass_estimate = Some(row.passes as f64 / row.seeds_evaluated as f64);
    println!("strong={strong} shared pilot {:?}", state.pass_estimate);
    let menus = [
        ["情熱ターン", "飛躍+"],
        ["深呼吸", "飛躍"],
        ["決めポーズ", "情熱ターン"],
        ["バランス感覚", "決めポーズ+"],
    ];
    for farm in [false, true] {
        let mut elapsed = std::time::Duration::ZERO;
        let (mut passed, mut hits, mut pool, mut share) = (0, 0, 0, 0.);
        for menu in menus {
            let choices = json!([{"kind":"save"},{"kind":"card","name":menu[0]},{"kind":"card","name":menu[1]}]);
            let offers: Vec<RewardOffer> = serde_json::from_value(choices.clone()).unwrap();
            let start = Instant::now();
            let index = if farm {
                match decide_reward(policy, &state, &offers) {
                    FarmDecision::Decided { index, .. } => index,
                    FarmDecision::Defer { .. } => {
                        simulate(choices.clone(), 8..16, "turbofast").best_index
                    }
                }
            } else {
                simulate(choices.clone(), 8..16, "lossless").best_index
            };
            elapsed += start.elapsed();
            let outcome = simulate(json!([choices[index]]), 16..32, "lossless");
            let row = &outcome.ranked[0];
            assert_eq!(row.seeds_evaluated, 16);
            passed += row.passes;
            let mut acquired = state.acquired.clone();
            if index > 0 {
                acquired.push(menu[index - 1].to_owned());
            }
            let n = pool_size(&acquired);
            let hit = usize::from(acquired.contains(&policy.targets[0]));
            hits += hit;
            pool += n;
            share += hit as f64 / n as f64;
            println!("{menu:?} -> {} {}/16", choices[index], row.passes);
        }
        println!("farm={farm} passed={passed}/64 hits={hits}/4 mean_pool={} mean_share={} decisions={elapsed:?}",pool as f64/4.,share/4.);
    }
}
