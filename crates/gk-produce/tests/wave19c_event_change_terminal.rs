//! Wave 19C: unified `produce_terminal` tests for `Choice::Change` (pool sampling)
//! and structured `Choice::Event` (`眠気` pricing in true `E[Eval]`).
use gk_produce::sim::{ChallengeLoadout, ProduceSimEnv, terminal};
use serde_json::json;
use std::path::PathBuf;

fn load_env() -> Option<ProduceSimEnv> {
    let data = std::env::var("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("/media/gakumas/data"));
    let master = data.join("master");
    let rules = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    if !master.join("produce_hajime_legend.json").is_file() || !rules.is_dir() {
        return None;
    }
    Some(ProduceSimEnv::load(&master, &rules).expect("load ProduceSimEnv"))
}

#[test]
fn terminal_change_samples_pool_and_prefers_changing_basic_over_strong_ssr() {
    let Some(env) = load_env() else {
        return;
    };
    // Compare same-upgrade-state cards (`ステップの基本+` vs core Sense SSR+ `国民的アイドル+`)
    // on a real passing W17 deck so E[Eval] cleanly separates weak Basic from strong SSR+.
    let deck = vec![
        "ステップの基本+",
        "視線の基本",
        "思考の基本",
        "国民的アイドル+",
        "魅惑のパフォーマンス+",
        "存在感+",
        "情熱ターン+",
        "楽観的+",
        "エキサイト+",
        "眠気",
    ];

    // 1. Random pool change (no explicit `name`): changing a weak Basic+ beats
    //    changing a core SSR+ (`国民的アイドル+`), and `card` alias matches `index` bit-exact.
    let req: terminal::Request = serde_json::from_value(json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 8,
            "lesson_rollouts": 4,
            "challenge": ChallengeLoadout::disabled()
        },
        "week": 17,
        "stats": [1500, 1800, 1800],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 100,
        "deck": deck,
        "drinks": ["センブリソーダ"],
        "items": [],
        "midterm_score": 25000,
        "midterm_rank": 1,
        "seeds": [101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112],
        "workers": 4,
        "choices": [
            { "kind": "save" },
            { "kind": "change", "index": 0 },
            { "kind": "change", "card": "ステップの基本+" },
            { "kind": "change", "index": 3 }
        ]
    }))
    .unwrap();

    let rep = terminal::evaluate(&env, req).unwrap();
    let by_idx = |i: usize| rep.ranked.iter().find(|e| e.index == i).unwrap();
    let basic_by_index = by_idx(1);
    let basic_by_card = by_idx(2);
    let ssr_change = by_idx(3);

    assert_eq!(
        basic_by_index.grades, basic_by_card.grades,
        "change by card name must match change by index bit-exact"
    );
    assert!(
        basic_by_index.mean_grade > ssr_change.mean_grade,
        "changing weak Basic+ ({:.1}) must beat changing core SSR+ 国民的アイドル+ ({:.1})",
        basic_by_index.mean_grade,
        ssr_change.mean_grade
    );

    // 2. Changing `眠気` (CardType::Trouble) must be rejected as illegal.
    let bad_req: terminal::Request = serde_json::from_value(json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 4,
            "challenge": ChallengeLoadout::disabled()
        },
        "week": 17,
        "stats": [1500, 1800, 1800],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 100,
        "deck": deck,
        "drinks": [],
        "items": [],
        "midterm_score": 25000,
        "midterm_rank": 1,
        "seeds": [101],
        "choices": [
            { "kind": "change", "index": 9 }
        ]
    }))
    .unwrap();
    assert!(
        terminal::evaluate(&env, bad_req).is_err(),
        "Choice::Change on 眠気 (CardType::Trouble) must fail"
    );
}

#[test]
fn terminal_event_rejects_sleepy_when_clean_option_wins_and_accepts_when_eval_is_higher() {
    let Some(env) = load_env() else {
        return;
    };
    let base_deck = vec![
        "ステップの基本",
        "視線の基本",
        "思考の基本",
        "無自覚チャーム+",
        "情熱ターン+",
        "存在感+",
        "楽観的+",
    ];

    // 1. Clean heal vs identical heal + permanent 眠気: E[Eval] must strictly prefer clean heal
    //    (use a Sense idol without Agitato's 眠気-in-hand P-item synergy).
    let req_clean_wins: terminal::Request = serde_json::from_value(json!({
        "config": {
            "idol": "i_card-amao-1-000",
            "deals": 2,
            "exam_rollouts": 8,
            "lesson_rollouts": 4,
            "challenge": ChallengeLoadout::disabled()
        },
        "week": 17,
        "stats": [1100, 1300, 1400],
        "stamina": 14,
        "max_stamina": 38,
        "p_points": 120,
        "deck": base_deck,
        "drinks": ["センブリソーダ"],
        "items": [],
        "midterm_score": 25000,
        "midterm_rank": 1,
        "seeds": [201, 202, 203, 204, 205, 206, 207, 208],
        "workers": 4,
        "choices": [
            { "kind": "event", "label": "clean_heal", "stamina_pct": 40.0 },
            { "kind": "event", "label": "sleepy_heal", "stamina_pct": 40.0, "add_trouble": "眠気" }
        ]
    }))
    .unwrap();
    let rep_clean = terminal::evaluate(&env, req_clean_wins).unwrap();
    let clean_row = rep_clean.ranked.iter().find(|e| e.index == 0).unwrap();
    let sleepy_row = rep_clean.ranked.iter().find(|e| e.index == 1).unwrap();
    assert_eq!(rep_clean.best_index, 0, "clean heal must beat sleepy heal");
    assert!(
        clean_row.mean_grade > sleepy_row.mean_grade,
        "clean heal ({:.1}) must strictly outscore 眠気 heal ({:.1})",
        clean_row.mean_grade,
        sleepy_row.mean_grade
    );

    // 2. Massive stat boost + 眠気 vs save: when E[Eval] is genuinely higher despite 眠気, accept it!
    let req_sleepy_wins: terminal::Request = serde_json::from_value(json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 8,
            "lesson_rollouts": 4,
            "challenge": ChallengeLoadout::disabled()
        },
        "week": 17,
        "stats": [1000, 1200, 1200],
        "stamina": 30,
        "max_stamina": 38,
        "p_points": 120,
        "deck": base_deck,
        "drinks": ["センブリソーダ"],
        "items": [],
        "midterm_score": 25000,
        "midterm_rank": 1,
        "seeds": [201, 202, 203, 204, 205, 206],
        "workers": 4,
        "choices": [
            { "kind": "save" },
            { "kind": "event", "label": "huge_stats_with_sleepy", "stat_deltas": [600, 600, 600], "add_trouble": true }
        ]
    }))
    .unwrap();
    let rep_accept = terminal::evaluate(&env, req_sleepy_wins).unwrap();
    let save_row = rep_accept.ranked.iter().find(|e| e.index == 0).unwrap();
    let boost_row = rep_accept.ranked.iter().find(|e| e.index == 1).unwrap();
    assert_eq!(
        rep_accept.best_index, 1,
        "massive stat boost with 眠気 must be accepted when E[Eval] is genuinely higher"
    );
    assert!(boost_row.mean_grade > save_row.mean_grade);
}
