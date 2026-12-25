//! Shared integration-test fixtures and helpers for `gk-exam`.
#![allow(dead_code)]

use std::collections::BTreeMap;
use std::path::PathBuf;

use gk_exam::{
    ExamRng, ForcedChoice, Objective, OptionKey, Rng, SearchConfig, SearchWorkspace, State,
    add_stage, begin, legal_actions, new_state, shuffle_pile, step,
};
use gk_rules::{
    Card, CardRule, CardType, CmpOp, Cond, Cost, Drink, Effect, ItemRule, Resource, TurnType,
    ValueSource,
};

pub fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("server")
        .join("gk")
        .join("exam")
        .join("rules")
}

pub fn load_deck(names: &[&str], lib: &BTreeMap<String, Card>) -> Vec<Card> {
    names
        .iter()
        .map(|&name| {
            if name == "眠気" {
                gk_exam::sleepy_card()
            } else {
                lib.get(name)
                    .unwrap_or_else(|| panic!("missing card in rules: {name}"))
                    .clone()
            }
        })
        .collect()
}

pub fn load_item_effects(names: &[&str], items: &BTreeMap<String, ItemRule>) -> Vec<Vec<Effect>> {
    names
        .iter()
        .filter_map(|&name| items.get(name).map(|it| it.rules.clone()))
        .filter(|effs| !effs.is_empty())
        .collect()
}

pub fn load_drink_list(names: &[&str], drinks_db: &BTreeMap<String, Drink>) -> Vec<Drink> {
    names
        .iter()
        .filter_map(|&name| drinks_db.get(name).cloned())
        .collect()
}

pub fn standard_12_turn_types() -> [TurnType; 12] {
    // 12-turn Legend Final Exam ending with [Da, Vo, Vi] (lo, mid, hi for Vi-primary)
    [
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Vi,
        TurnType::Da,
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vo,
        TurnType::Vi,
    ]
}

pub fn mults_for_turns(tts: &[TurnType], vo: f64, da: f64, vi: f64) -> Vec<f64> {
    tts.iter()
        .map(|t| match t {
            TurnType::Vo => vo,
            TurnType::Da => da,
            TurnType::Vi => vi,
        })
        .collect()
}

/// Exact Wave 15 Logic `白線` (`好印象`) W18 Final Exam from `20261218-150414`.
pub fn build_hakusen_imp_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, ItemRule>,
    drinks_db: Option<&BTreeMap<String, Drink>>,
    seed: u64,
) -> (State, Rng) {
    let deck_names = [
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "眠気",
        "もう怖くないから",
        "手拍子+",
        "ゆるふわおしゃべり",
        "みんな大好き+",
        "オトメゴコロ+",
        "手拍子+",
        "私がスター",
        "星屑センセーション+",
        "止められない想い+",
        "本番前夜+",
        "おまもりミラクル+",
        "幸せのおまじない+",
        "キラメキ+",
        "幸せのおまじない+",
        "究極スマイル",
        "トキメキ+",
        "ふれあい+",
        "輝くキミへ+",
        "キセキの魔法+",
        "ゆるふわおしゃべり+",
        "冒険心",
    ];
    let mut deck = load_deck(&deck_names, lib);
    // Apply exact W18 customizations from 20261218-150414:
    // みんな大好き+: 好印象120% -> 200%, 止められない想い+: 好印象+5 -> +8
    for c in &mut deck {
        if c.name == "みんな大好き+" {
            for e in &mut c.effects {
                if let Effect::ScorePct {
                    res: ValueSource::Impression,
                    pct,
                    ..
                } = e
                {
                    *pct = 200.0;
                }
            }
        } else if c.name == "止められない想い+" {
            for e in &mut c.effects {
                if let Effect::Gain {
                    res: Resource::Impression,
                    amount,
                    ..
                } = e
                {
                    *amount = 8.0;
                }
            }
        }
    }
    let tts = standard_12_turn_types();
    let mults = mults_for_turns(&tts, 10.62, 7.94, 21.06);
    let mut rng = Rng::seed_from_u64(seed);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(lib), true);
    if let Some(drinks_db) = drinks_db {
        let drinks = load_drink_list(
            &["厳選初星ティー", "特製ハツボシエキス", "初星ホエイプロテイン"],
            drinks_db,
        );
        s.set_drinks(&drinks);
    }

    let mut events = BTreeMap::new();
    events.insert(
        2,
        vec![Effect::Gain {
            res: Resource::Impression,
            amount: 8.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        }],
    );
    events.insert(
        4,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 14.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Impression,
                amount: 15.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    events.insert(
        6,
        vec![Effect::If {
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
        }],
    );
    events.insert(
        8,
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
        }],
    );
    let item_names = [
        "負けず嫌いの勲章",
        "咲季の完全食・改",
        "はつぼしメダル（白）",
        "夢へのライフログ+",
        "会長の完璧な計画",
        "素敵なお仕事",
        "とうちょーのきろく",
        "初星チャーム（黄）",
        "初星名刺ケース（白）",
        "メイクアップミラー",
    ];
    let items = load_item_effects(&item_names, items_db);
    add_stage(&mut s, &events, &items, Some(&tts), 0, 1);
    begin(&mut s, &mut rng);
    (s, rng)
}

/// Representative Sense (`Agitato`) W18 Final Exam state.
pub fn build_agitato_sense_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, ItemRule>,
    drinks_db: Option<&BTreeMap<String, Drink>>,
    seed: u64,
) -> (State, Rng) {
    let deck_names = [
        "ステップの基本+",
        "ステップの基本",
        "視線の基本",
        "思考の基本",
        "タイミングの基本",
        "成功への道筋",
        "眠気",
        "無自覚チャーム",
        "シュプレヒコール+",
        "存在感+",
        "なりきりデビル+",
        "スリリング+",
        "スポットライト+",
        "楽観的+",
        "エキサイト+",
        "アドリブ+",
        "大胆不敵+",
        "魅惑のパフォーマンス",
        "至高のエンタメ",
        "静かな意志",
        "アイドル魂+",
        "鳴り止まない拍手",
        "天下無双",
        "国民的アイドル+",
        "一発勝負+",
        "ひと呼吸+",
        "コール＆レスポンス",
        "願いの力",
        "意地",
    ];
    let mut deck = load_deck(&deck_names, lib);
    for c in &mut deck {
        if c.name == "アドリブ+" {
            for e in &mut c.effects {
                if let Effect::Score { value, .. } = e {
                    *value = 15;
                }
            }
            c.effects.push(Effect::Gain {
                res: Resource::Focus,
                amount: 2.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
    }
    let tts = standard_12_turn_types();
    let mults = mults_for_turns(&tts, 10.58, 12.18, 20.81);
    let mut rng = Rng::seed_from_u64(seed);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(lib), true);
    if let Some(drinks_db) = drinks_db {
        let drinks = load_drink_list(
            &["初星ブーストエナジー", "初星黒酢", "初星ホエイプロテイン"],
            drinks_db,
        );
        s.set_drinks(&drinks);
    }

    let mut events = BTreeMap::new();
    events.insert(
        3,
        vec![Effect::If {
            cond: Cond::Active { res: Resource::Good },
            then: vec![Effect::Gain {
                res: Resource::Good,
                amount: 2.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    events.insert(
        5,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Good,
                op: CmpOp::Ge,
                value: 8.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Focus,
                amount: 3.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    events.insert(
        7,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Good,
                op: CmpOp::Ge,
                value: 12.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Focus,
                amount: 4.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    events.insert(
        9,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Good,
                op: CmpOp::Ge,
                value: 17.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Good,
                amount: 6.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    let item_names = [
        "はつぼしメダル（橙）",
        "天性の才能",
        "星のリトルプリンス",
        "素敵なお仕事",
        "私が見つけた逸材メモ",
        "ピークタイムフラッグ",
        "はつぼし手鏡（紫）",
        "初星名刺ケース（橙）",
        "メイクアップミラー",
    ];
    let items = load_item_effects(&item_names, items_db);
    add_stage(&mut s, &events, &items, Some(&tts), 0, 1);
    begin(&mut s, &mut rng);
    (s, rng)
}

pub fn run_searched_battle(mut s: State, mut brng: Rng, seed: u64, rollouts: usize) -> i64 {
    let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
    let mut search_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
    let mut ws = SearchWorkspace::for_state(&s, None);
    let mut view = s.clone();
    while !s.done {
        let acts = legal_actions(&s);
        if acts.is_empty() {
            break;
        }
        let (chosen, forced) = if acts.len() == 1 {
            (acts[0], Vec::new())
        } else {
            view.clone_from_state(&s);
            shuffle_pile(&mut view, &mut hide_rng);
            let cfg = SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(rollouts),
                objective: Objective::Mean,
                workers: 1,
                seed: search_rng.next_u64(),
                collect_traces: false,
                ..Default::default()
            };
            let res = ws.evaluate(&view, &cfg, None);
            let forced = res
                .best_choices(res.best_action)
                .iter()
                .map(|k| match k {
                    OptionKey::None => ForcedChoice::None,
                    OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
                })
                .collect();
            (res.best_action, forced)
        };
        s.forced = forced;
        step(&mut s, chosen, &mut brng);
        s.forced.clear();
    }
    s.score
}

pub fn summarize(label: &str, mut scores: Vec<i64>, elapsed_ms: f64) {
    scores.sort_unstable();
    let n = scores.len();
    let mean = scores.iter().sum::<i64>() as f64 / n as f64;
    let p50 = scores[n / 2];
    let p90 = scores[(n * 9) / 10];
    let ms_per = elapsed_ms / n as f64;
    println!(
        "{label:38} | mean={mean:9.1} | p50={p50:7} | p90={p90:7} | {ms_per:6.1} ms/battle (n={n})"
    );
}

pub fn mk_card_full(
    name: &str,
    plan: &str,
    card_type: CardType,
    rarity: &str,
    cost: i32,
    effects: Vec<Effect>,
) -> Card {
    CardRule {
        plan: plan.to_string(),
        card_type,
        rarity: rarity.to_string(),
        upgraded: name.ends_with('+'),
        cost: Cost {
            stamina: cost,
            direct: false,
            resources: BTreeMap::new(),
        },
        flags: Vec::new(),
        use_if: Vec::new(),
        rules: effects,
        ..Default::default()
    }
    .to_card(name)
}

pub fn score_eff_focus(value: i32, focus_mult: f64) -> Effect {
    Effect::Score {
        value,
        times: 1,
        focus_mult,
        good_mult: 1.0,
        enth_mult: 1.0,
        fp_pct: 0,
        per_used: None,
    }
}

pub fn score_eff(value: i32) -> Effect {
    score_eff_focus(value, 1.0)
}

pub fn gain_eff(res: Resource, amount: f64) -> Effect {
    Effect::Gain {
        res,
        amount,
        mot_mult: 1.0,
        fixed: false,
        per_used: None,
        turns: None,
    }
}
