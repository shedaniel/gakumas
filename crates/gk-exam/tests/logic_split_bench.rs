//! Matched-deal offline benchmark & unit tests for Wave 17A:
//! deck-calculated Logic (`好印象` vs `やる気`) and Sense (`Agitato`) search weights.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

use gk_exam::{
    Action, ExamRng, ForcedChoice, Objective, OptionKey, Rng, SearchConfig, SearchWorkspace, State,
    add_stage, apply, begin, legal_actions, new_state, playout, shuffle_pile, step, value,
    weights_for,
};
use gk_rules::{
    Card, CmpOp, Cond, Effect, Resource, TurnType, ValueSource, load_cards, load_item_db,
};

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("server")
        .join("gk")
        .join("exam")
        .join("rules")
}

fn load_deck(names: &[&str], lib: &BTreeMap<String, Card>) -> Vec<Card> {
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

fn load_item_effects(names: &[&str], items: &BTreeMap<String, gk_rules::ItemRule>) -> Vec<Vec<Effect>> {
    names
        .iter()
        .filter_map(|&name| items.get(name).map(|it| it.rules.clone()))
        .filter(|effs| !effs.is_empty())
        .collect()
}

fn standard_12_turn_types() -> [TurnType; 12] {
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

fn mults_for_turns(tts: &[TurnType], vo: f64, da: f64, vi: f64) -> Vec<f64> {
    tts.iter()
        .map(|t| match t {
            TurnType::Vo => vo,
            TurnType::Da => da,
            TurnType::Vi => vi,
        })
        .collect()
}

/// Exact Wave 15 Logic `白線` (`好印象`) W18 Final Exam from `20261218-150414`.
fn build_hakusen_imp_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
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

/// Representative `やる気` Logic W18 Final Exam deck.
fn build_logic_mot_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
    seed: u64,
) -> (State, Rng) {
    let deck_names = [
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "眠気",
        "イメトレ+",
        "イメトレ+",
        "あふれる思い出+",
        "あふれる思い出+",
        "えいえいおー+",
        "えいえいおー+",
        "ゆるふわおしゃべり+",
        "ゆるふわおしゃべり+",
        "ありがとうの言葉+",
        "ごきげんスキップ+",
        "ハートの合図+",
        "ハートの合図+",
        "元気な挨拶+",
        "元気な挨拶+",
        "本番前夜+",
        "トキメキ+",
        "私がスター",
        "あのときの約束+",
        "お嬢様の晴れ舞台+",
        "せのびの魔法+",
        "わたしらしい色+",
    ];
    let deck = load_deck(&deck_names, lib);
    let tts = standard_12_turn_types();
    let mults = mults_for_turns(&tts, 10.62, 7.94, 21.06);
    let mut rng = Rng::seed_from_u64(seed);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(lib), true);

    let mut events = BTreeMap::new();
    events.insert(
        2,
        vec![Effect::Gain {
            res: Resource::Motivation,
            amount: 5.0,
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
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value: 16.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Motivation,
                amount: 10.0,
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
                res: ValueSource::Motivation,
                op: CmpOp::Ge,
                value: 24.0,
            },
            then: vec![Effect::Gain {
                res: Resource::Genki,
                amount: 8.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            }],
        }],
    );
    let item_names = [
        "はつぼしメダル（白）",
        "素敵なお仕事",
        "初星チャーム（黄）",
        "初星名刺ケース（白）",
        "メイクアップミラー",
    ];
    let items = load_item_effects(&item_names, items_db);
    add_stage(&mut s, &events, &items, Some(&tts), 0, 1);
    begin(&mut s, &mut rng);
    (s, rng)
}

/// Exact Wave 16 Sense `Agitato` W18 Final Exam from `20261219-225218`.
fn build_agitato_sense_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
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

fn run_searched_battle(mut s: State, mut brng: Rng, seed: u64, rollouts: usize) -> i64 {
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

fn summarize(label: &str, mut scores: Vec<i64>, elapsed_ms: f64) {
    scores.sort_unstable();
    let n = scores.len();
    let mean = scores.iter().sum::<i64>() as f64 / n as f64;
    let p50 = scores[n / 2];
    let p90 = scores[(n * 9) / 10];
    let ms_per = elapsed_ms / n as f64;
    println!(
        "{label:34} | mean={mean:9.1} | p50={p50:7} | p90={p90:7} | {ms_per:6.1} ms/battle (n={n})"
    );
}

#[test]
#[ignore = "offline matched-deal benchmark"]
fn bench_wave17a_matched_deals() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let items_db = load_item_db(&dir).expect("load items");

    let cases: [(&str, fn(&BTreeMap<String, Card>, &BTreeMap<String, gk_rules::ItemRule>, u64) -> (State, Rng)); 3] = [
        ("hakusen_imp (Logic 好印象)", build_hakusen_imp_state),
        ("logic_mot   (Logic やる気)", build_logic_mot_state),
        ("agitato     (Sense 好調)", build_agitato_sense_state),
    ];

    println!("=== Wave 17A Matched-Deal Offline Benchmark ===");
    for (name, builder) in cases {
        let (sample, _) = builder(&lib, &items_db, 0);
        let w = weights_for(&sample);
        println!(
            "\n--- {name} (imp={:.2} imp_fin={:.2} mot={:.2} genki={:.2} fin={:.2} mot_g={:.2} focus={:.2} good={:.2}) ---",
            w.imp, w.imp_finisher, w.motivation, w.genki, w.finisher, w.mot_genki, w.focus, w.good
        );

        // 1. Direct heuristic playout (n=48)
        let t0 = Instant::now();
        let mut greedy_scores = Vec::with_capacity(48);
        for seed in 0..48u64 {
            let (mut s, mut rng) = builder(&lib, &items_db, seed);
            let sc = playout(&mut s, &mut rng, &w, 0.0, 1, None);
            greedy_scores.push(sc);
        }
        summarize("  playout (0-search heuristic)", greedy_scores, t0.elapsed().as_secs_f64() * 1000.0);

        // 2. semifast (rollouts=16, n=24)
        let t0 = Instant::now();
        let mut semi_scores = Vec::with_capacity(24);
        for seed in 0..24u64 {
            let (s, rng) = builder(&lib, &items_db, seed);
            semi_scores.push(run_searched_battle(s, rng, seed, 16));
        }
        summarize("  semifast (rollouts=16)", semi_scores, t0.elapsed().as_secs_f64() * 1000.0);

        // 3. balanced (rollouts=24, n=24)
        let t0 = Instant::now();
        let mut bal_scores = Vec::with_capacity(24);
        for seed in 0..24u64 {
            let (s, rng) = builder(&lib, &items_db, seed);
            bal_scores.push(run_searched_battle(s, rng, seed, 24));
        }
        summarize("  balanced (rollouts=24)", bal_scores, t0.elapsed().as_secs_f64() * 1000.0);
    }
}

#[test]
fn deck_calculated_weights_separate_impression_and_motivation_logic_decks() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let items_db = load_item_db(&dir).expect("load items");

    let (hakusen, _) = build_hakusen_imp_state(&lib, &items_db, 0);
    let w_imp = weights_for(&hakusen);
    assert!(w_imp.imp_rate > 5.0, "hakusen imp_rate={}", w_imp.imp_rate);
    assert!(w_imp.imp > 1.3, "hakusen imp={}", w_imp.imp);
    assert!(w_imp.imp_finisher >= 0.85, "hakusen imp_finisher={}", w_imp.imp_finisher);
    assert!(w_imp.motivation < 2.0, "hakusen motivation should stay low, got {}", w_imp.motivation);

    let (mot, _) = build_logic_mot_state(&lib, &items_db, 0);
    let w_mot = weights_for(&mot);
    assert!(w_mot.motivation >= 8.0, "logic_mot motivation={}", w_mot.motivation);
    assert!(w_mot.mot_genki >= 0.8, "logic_mot mot_genki={}", w_mot.mot_genki);
    assert!(w_mot.genki >= 0.9, "logic_mot genki={}", w_mot.genki);
    assert!(w_mot.imp_rate < 2.5, "logic_mot imp_rate={}", w_mot.imp_rate);

    let (agitato, _) = build_agitato_sense_state(&lib, &items_db, 0);
    let w_sense = weights_for(&agitato);
    assert!(w_sense.good_excess > 0.0, "agitato has 絶好調 & 好調 gimmicks");
}

#[test]
fn impression_heuristic_holds_once_finisher_early_and_values_trigger_at_zero_imp() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let items_db = load_item_db(&dir).expect("load items");
    let (mut s, mut rng) = build_hakusen_imp_state(&lib, &items_db, 1);
    let w = weights_for(&s);

    // Locate キセキの魔法+ (500%+ once finisher), 幸せのおまじない+ (+9 imp builder), and 輝くキミへ+ (on-use 50% imp trigger)
    let find_inst = |name: &str| {
        s.cards
            .iter()
            .position(|&cid| s.pool.get(cid).name == name)
            .unwrap_or_else(|| panic!("missing {name} in hakusen deck"))
    };
    let fin_inst = find_inst("キセキの魔法+");
    let bld_inst = find_inst("幸せのおまじない+");
    let trig_inst = find_inst("輝くキミへ+");

    // Turn 2 with low impression: building 好印象 strictly beats burning once 500% finisher
    s.turn = 2;
    s.turn_over = false;
    s.plays_left = 1;
    s.impression = 12;
    s.stamina = 40;
    s.hand = vec![fin_inst, bld_inst].into();
    s.deck = (0..s.cards.len())
        .filter(|&i| i != fin_inst && i != bld_inst)
        .collect();
    s.discard.clear();
    let mut c_fin = s.clone();
    apply(&mut c_fin, Action::Play(fin_inst), &mut rng);
    let mut c_bld = s.clone();
    apply(&mut c_bld, Action::Play(bld_inst), &mut rng);
    assert!(
        value(&c_bld, &w) > value(&c_fin, &w),
        "early turn must hold once %好印象 finisher: bld={} vs fin={}",
        value(&c_bld, &w),
        value(&c_fin, &w)
    );

    // Turn 1 with impression=0: installing 輝くキミへ+ must strictly beat resting (positive future trigger value)
    s.turn = 1;
    s.impression = 0;
    s.plays_left = 1;
    s.hand = vec![trig_inst].into();
    s.deck = (0..s.cards.len()).filter(|&i| i != trig_inst).collect();
    let mut c_trig = s.clone();
    apply(&mut c_trig, Action::Play(trig_inst), &mut rng);
    let mut c_rest = s.clone();
    apply(&mut c_rest, Action::Rest, &mut rng);
    assert!(
        value(&c_trig, &w) > value(&c_rest, &w),
        "Turn 1 輝くキミへ+ must be valued above Rest even at impression=0: trig={} vs rest={}",
        value(&c_trig, &w),
        value(&c_rest, &w)
    );
}
