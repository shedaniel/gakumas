//! Shared integration-test paths, environment loaders, and fixtures for `gk-produce`.
#![allow(dead_code)]

use std::path::{Path, PathBuf};

use gk_exam::DistillModel;
use gk_produce::loadout::{
    AccountBonus, InvSupport, LoadoutSpec, build_loadout_with_account, resolve_support,
};
use gk_produce::sim::ProduceSimEnv;
use gk_produce::sim::terminal::Report;
use serde_json::{Value, json};

pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

pub fn rules_dir() -> PathBuf {
    repo_root().join("server/gk/exam/rules")
}

pub fn data_dir() -> PathBuf {
    std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| repo_root().join("data"))
}

pub fn find_master_dir() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("master");
        if p.join("produce_hajime_legend.json").is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/master");
    if local.join("produce_hajime_legend.json").is_file() {
        return Some(local);
    }
    let proj = PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/master");
    if proj.join("produce_hajime_legend.json").is_file() {
        return Some(proj);
    }
    None
}

pub fn find_master_dir_with_supports() -> Option<PathBuf> {
    find_master_dir().filter(|p| p.join("supports.json").is_file())
}

pub fn find_real_master_json() -> Option<PathBuf> {
    find_master_dir().map(|p| p.join("produce_hajime_legend.json"))
}

pub fn find_q_v2_npz() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("models/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/models/q_v2.npz");
    if local.is_file() {
        return Some(local);
    }
    let proj = PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data/models/q_v2.npz");
    if proj.is_file() {
        return Some(proj);
    }
    if let Ok(home) = std::env::var("HOME") {
        let p = Path::new(&home).join(".cache/gk-research/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

pub fn load_env() -> Option<ProduceSimEnv> {
    let master = find_master_dir()?;
    let rules = rules_dir();
    if !rules.is_dir() {
        return None;
    }
    Some(ProduceSimEnv::load(&master, &rules).expect("load ProduceSimEnv"))
}

pub fn load_env_with_supports() -> Option<ProduceSimEnv> {
    let master = find_master_dir_with_supports()?;
    let rules = rules_dir();
    if !rules.is_dir() {
        return None;
    }
    Some(ProduceSimEnv::load(&master, &rules).expect("load ProduceSimEnv"))
}

pub fn load_model() -> Option<DistillModel> {
    let p = data_dir().join("models/q_v2.npz");
    p.is_file().then(|| DistillModel::load(p).unwrap())
}

pub fn first_idol_for_plan(env: &ProduceSimEnv, plan: &str) -> String {
    env.master
        .idols
        .iter()
        .filter(|(_, info)| info.plan == plan && !info.signature_card_name.is_empty())
        .map(|(id, _)| id.clone())
        .min()
        .unwrap()
}

pub fn assert_report_sig(
    label: &str,
    rep: &Report,
    expected_best: usize,
    expected_ranked: &[(usize, &[i32], usize, u64)],
) {
    assert_eq!(rep.best_index, expected_best, "{label}: best_index mismatch");
    assert_eq!(
        rep.ranked.len(),
        expected_ranked.len(),
        "{label}: ranked len mismatch"
    );
    for (got, &(idx, grades, passes, mean_bits)) in rep.ranked.iter().zip(expected_ranked) {
        assert_eq!(got.index, idx, "{label}: rank index mismatch");
        assert_eq!(got.grades.as_slice(), grades, "{label}: grades mismatch");
        assert_eq!(got.passes, passes, "{label}: passes mismatch");
        assert_eq!(
            got.mean_grade.to_bits(),
            mean_bits,
            "{label}: mean_grade bits mismatch"
        );
    }
}

/// Shared `Effort::Lossless` / `InnerPolicy::Full` golden tables (updated in Wave 60A:
/// `POLICY[WEEK-11]` / `POLICY[SHOP-05]` 6-deal LCB shop/training + `DEFAULT_PRODUCER_LEVEL=61`),
/// reused across `wave10c_inner` and `wave10d_schedule` so both suites stay in lockstep.
pub const GOLDEN_W8_NONE: (usize, &[(usize, &[i32], usize, u64)]) = (
    1,
    &[
        (1, &[11075, 10019], 0, 4667023888897540096),
        (3, &[8723, 10110], 0, 4666402389949939712),
        (2, &[4301, 4489], 0, 4661554368305168384),
        (0, &[4057, 3980], 0, 4661055190026158080),
    ],
);

pub const GOLDEN_W13_NONE: (usize, &[(usize, &[i32], usize, u64)]) = (
    0,
    &[
        (0, &[10901, 10096], 0, 4666997225740566528),
        (1, &[10759, 10106], 0, 4666960941856849920),
        (3, &[9383, 11402], 0, 4666938951624294400),
        (5, &[10168, 10433], 0, 4666888374089416704),
        (4, &[10171, 10106], 0, 4666799313647566848),
        (2, &[9383, 10366], 0, 4666654178112700416),
    ],
);

pub const GOLDEN_W17_NONE: (usize, &[(usize, &[i32], usize, u64)]) = (
    0,
    &[
        (0, &[11204, 11199], 0, 4667383704077729792),
        (1, &[10825, 11316], 0, 4667311686066110464),
    ],
);

pub const GOLDEN_W17_GREEDY_NONE: (usize, &[(usize, &[i32], usize, u64)]) = (
    2,
    &[
        (2, &[10919, 11220], 0, 4667311136310296576),
        (1, &[10919, 10772], 0, 4667187991007985664),
        (0, &[10736, 10737], 0, 4667128067624271872),
    ],
);

pub fn assert_reports_bit_exact(label: &str, a: &Report, b: &Report) {
    assert_eq!(a.best_index, b.best_index, "{label}: best_index");
    assert_eq!(a.effort, b.effort, "{label}: effort");
    assert_eq!(
        a.exam_rollouts_used, b.exam_rollouts_used,
        "{label}: exam_rollouts_used"
    );
    assert_eq!(
        a.stage1_survivors, b.stage1_survivors,
        "{label}: stage1_survivors"
    );
    assert_eq!(a.ranked.len(), b.ranked.len(), "{label}: ranked.len()");
    for (x, y) in a.ranked.iter().zip(&b.ranked) {
        assert_eq!(x.index, y.index, "{label}: index");
        assert_eq!(x.grades, y.grades, "{label}: grades");
        assert_eq!(x.passes, y.passes, "{label}: passes");
        assert_eq!(x.seeds_evaluated, y.seeds_evaluated, "{label}: seeds_evaluated");
        assert_eq!(x.eliminated, y.eliminated, "{label}: eliminated");
        assert_eq!(
            x.mean_grade.to_bits(),
            y.mean_grade.to_bits(),
            "{label}: mean_grade"
        );
        assert_eq!(
            x.delta_vs_base.to_bits(),
            y.delta_vs_base.to_bits(),
            "{label}: delta_vs_base"
        );
        assert_eq!(
            x.paired_se_vs_base.to_bits(),
            y.paired_se_vs_base.to_bits(),
            "{label}: paired_se_vs_base"
        );
        assert_eq!(
            x.win_rate_vs_base.to_bits(),
            y.win_rate_vs_base.to_bits(),
            "{label}: win_rate_vs_base"
        );
    }
}

pub fn w8_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4,
            "offer_rerolls": 2
        },
        "week": 8,
        "stats": [620, 410, 710],
        "stamina": 24,
        "max_stamina": 38,
        "p_points": 180,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト", "トークタイム", "無自覚チャーム", "眠気"
        ],
        "drinks": ["初星水", "初星水"],
        "items": [],
        "rerolls_left": 2,
        "seeds": [11, 22],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "save" },
            { "kind": "card", "name": "情熱ターン+", "price": 0 },
            { "kind": "card", "name": "ハイタッチ+", "price": 0 },
            { "kind": "reroll", "allow_skip": true, "family": null }
        ]
    })
}

pub fn w13_shop_request(env: &ProduceSimEnv, workers: usize, reversed_prices: bool) -> Value {
    let cats = env.catalogs.as_ref().unwrap();
    let trig_support = build_loadout_with_account(
        cats,
        &LoadoutSpec {
            supports: vec![
                resolve_support(
                    cats,
                    &InvSupport {
                        id: Some("s_card-3-0070".into()),
                        level: Some(40),
                        ..Default::default()
                    },
                )
                .unwrap(),
            ],
            memories: vec![],
        },
        "センス",
        AccountBonus::none(),
    )
    .unwrap();
    let choices = if reversed_prices {
        json!([
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "delete", "index": 1, "price": 100 },
            { "kind": "upgrade", "index": 0, "price": 100 },
            { "kind": "drink", "name": "フレッシュビネガー", "index": 0, "price": 75 },
            { "kind": "drink", "name": "ブーストエキス", "index": 0, "price": 75 },
            { "kind": "save" }
        ])
    } else {
        json!([
            { "kind": "save" },
            { "kind": "drink", "name": "ブーストエキス", "index": 0, "price": 75 },
            { "kind": "drink", "name": "フレッシュビネガー", "index": 0, "price": 75 },
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "upgrade", "index": 0, "price": 100 },
            { "kind": "delete", "index": 1, "price": 100 }
        ])
    };
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "support": trig_support,
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4,
            "offer_rerolls": 2
        },
        "week": 13,
        "stats": [980, 720, 1120],
        "stamina": 28,
        "max_stamina": 38,
        "p_points": 240,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "エキサイト+", "無自覚チャーム+",
            "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "初星水", "アイスコーヒー"],
        "items": [],
        "rerolls_left": 2,
        "midterm_score": 42000,
        "midterm_rank": 1,
        "seeds": [31, 32],
        "workers": workers,
        "effort": "lossless",
        "choices": choices
    })
}

pub fn w17_visit_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 4,
            "lesson_rollouts": 4
        },
        "week": 17,
        "stats": [1450, 920, 1520],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 260,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "エキサイト+", "無自覚チャーム+",
            "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "初星水"],
        "items": [],
        "custom_slots": { "3": [1, 0, 1] },
        "midterm_score": 45000,
        "midterm_rank": 1,
        "seeds": [51, 52],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "activity", "name": "consult" },
            { "kind": "activity", "name": "training" }
        ]
    })
}

pub fn w17_greedy_request(workers: usize) -> Value {
    json!({
        "config": {
            "idol": "葛城リーリヤ【Agitato】",
            "deals": 2,
            "exam_rollouts": 0,
            "lesson_rollouts": 0
        },
        "week": 17,
        "stats": [1450, 920, 1520],
        "stamina": 32,
        "max_stamina": 38,
        "p_points": 220,
        "deck": [
            "ステップの基本", "思考の基本", "視線の基本",
            "エキサイト+", "無自覚チャーム+", "情熱ターン+", "ハイタッチ+", "眠気"
        ],
        "drinks": ["初星水", "アイスコーヒー"],
        "items": [],
        "midterm_score": 45000,
        "midterm_rank": 1,
        "seeds": [71, 72],
        "workers": workers,
        "effort": "lossless",
        "choices": [
            { "kind": "save" },
            { "kind": "card", "name": "静かな意志+", "price": 110 },
            { "kind": "upgrade", "index": 0, "price": 100 }
        ]
    })
}
