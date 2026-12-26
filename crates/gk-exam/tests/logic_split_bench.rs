//! Matched-deal offline benchmark & unit tests for Wave 17A:
//! deck-calculated Logic (`好印象` vs `やる気`) and Sense (`Agitato`) search weights.

mod common;

use std::collections::BTreeMap;
use std::time::Instant;

use common::{
    load_deck, load_item_effects, mults_for_turns, rules_dir, run_searched_battle,
    standard_12_turn_types, summarize,
};
use gk_exam::{
    Action, Rng, State, add_stage, apply, begin, new_state, playout, value, weights_for,
};
use gk_rules::{
    Card, CmpOp, Cond, Effect, Resource, ValueSource, load_cards, load_item_db,
};

fn build_hakusen_imp_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
    seed: u64,
) -> (State, Rng) {
    common::build_hakusen_imp_state(lib, items_db, None, seed)
}

fn build_agitato_sense_state(
    lib: &BTreeMap<String, Card>,
    items_db: &BTreeMap<String, gk_rules::ItemRule>,
    seed: u64,
) -> (State, Rng) {
    common::build_agitato_sense_state(lib, items_db, None, seed)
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
    assert!(w_imp.imp_rate > 4.5, "hakusen imp_rate={}", w_imp.imp_rate);
    assert!(w_imp.imp > 1.3, "hakusen imp={}", w_imp.imp);
    assert!(w_imp.imp_finisher >= 0.80, "hakusen imp_finisher={}", w_imp.imp_finisher);
    assert!(w_imp.motivation < 2.0, "hakusen motivation should stay low, got {}", w_imp.motivation);

    let (mot, _) = build_logic_mot_state(&lib, &items_db, 0);
    let w_mot = weights_for(&mot);
    assert!(w_mot.motivation >= 7.5, "logic_mot motivation={}", w_mot.motivation);
    assert!(w_mot.mot_genki >= 0.8, "logic_mot mot_genki={}", w_mot.mot_genki);
    assert!(w_mot.genki >= 0.65, "logic_mot genki={}", w_mot.genki);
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
