use std::collections::BTreeMap;
use std::path::PathBuf;

use gk_exam::{
    Action, BattleUtility, BeamConfig, BeamMode, DelayedEntry, DistillModel, DistillScratch,
    DistillWeightsJson, N_DENSE, Objective, OptionKey, PctKind, PlanWeights, Rng, RolloutPolicy,
    ScoreCurve, SearchConfig, StageSetup, TurnBuff, apply, beam_evaluate, calibrated,
    choose_action, encode_dense, evaluate, evaluate_choices, evaluate_spread, legal_actions,
    lesson_effective_end_hp, lesson_outcome, new_state, plan_of, playout, playout_with_policy,
    projection, rollout_decks, rollout_decks_with_utility, terminal_utility, value, value_timed,
    variants, weights_for,
};
use gk_rules::{
    Card, CardFlag, CardRule, CardType, CmpOp, Cond, Cost, Effect, Resource, ValueSource,
    load_cards, load_drinks,
};

mod common;

use common::{gain_eff, mk_card_full, score_eff};

fn mk_card(name: &str, plan: &str, cost: i32, effects: Vec<Effect>) -> Card {
    mk_card_full(name, plan, CardType::Active, "R", cost, effects)
}

fn make_sense_deck() -> Vec<Card> {
    vec![
        mk_card("focus_up", "センス", 2, vec![gain_eff(Resource::Focus, 4.0)]),
        mk_card("good_up", "センス", 2, vec![gain_eff(Resource::Good, 3.0)]),
        mk_card("big_hit", "センス", 3, vec![score_eff(18)]),
        mk_card("small_hit", "センス", 1, vec![score_eff(6)]),
        mk_card("small_hit", "センス", 1, vec![score_eff(6)]),
        mk_card("genki_up", "フリー", 0, vec![gain_eff(Resource::Genki, 5.0)]),
        mk_card("big_hit", "センス", 3, vec![score_eff(18)]),
        mk_card("focus_up", "センス", 2, vec![gain_eff(Resource::Focus, 4.0)]),
    ]
}

#[test]
fn plan_weights_and_value_match_python_formulas() {
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(42);
    let mut s = new_state(&deck, &[1.0, 2.0, 3.0, 4.0, 5.0], 30, &mut rng, None, None, true);
    assert_eq!(plan_of(&s), "センス");
    let w = weights_for(&s);
    assert!(w.timed);
    assert_eq!(w.focus, PlanWeights::sense().focus);
    assert_eq!(w.good, PlanWeights::sense().good);
    // Synthetic Sense deck has no 絶好調 cards or 好調 gimmicks, so good_excess is 0.
    assert_eq!(w.good_excess, 0.0);

    s.score = 100;
    s.turn = 2;
    s.turn_over = false;
    s.focus = 5;
    s.good = 3;
    s.perfect = 1;
    s.impression = 4;
    s.motivation = 2;
    s.genki = 6;
    s.stamina = 20;
    s.fullpower = 3;
    s.add_pct(PctKind::ScoreBoost, 50.0, Some(2));

    // Manual calculation matching server/gk/exam/search.py:value for non-timed default_plan()
    // left = 5 - 2 + 1 = 4; mults = [2, 3, 4, 5], m = 3.5
    // k = min(4, 4) = 4 => imp_term = 1.0 * (4*4 - 4*3/2) = 10.0
    // focus: 1.0 * 5 * min(4, 6) = 20.0
    // good: 4.0 * min(3, 4) = 12.0; perfect: 3.0 * min(1, 4) = 3.0
    // mot: 0.6 * 2 * min(4, 6) = 4.8
    // genki/stam/fp: 0.35 * 6 + 0.15 * 20 + 1.0 * 3 = 2.1 + 3.0 + 3.0 = 8.1
    let wd = PlanWeights::default_plan();
    let expected_v = 10.0 + 20.0 + 12.0 + 3.0 + 4.8 + 8.1;
    let expected = 100.0 + 3.5 * expected_v;
    let got_default = value(&s, &wd);
    assert!(
        (got_default - expected).abs() < 1e-6,
        "got={got_default} expected={expected}"
    );

    // Sense & sense_timed dispatch to value_timed and return finite values strictly above score
    assert!(w.timed);
    let got_sense = value(&s, &w);
    assert!((got_sense - value_timed(&s, &w)).abs() < 1e-9);
    assert!(got_sense > 100.0);

    let wt = PlanWeights::sense_timed();
    let got_timed = value(&s, &wt);
    let got_timed_direct = value_timed(&s, &wt);
    assert!((got_timed - got_timed_direct).abs() < 1e-9);
    assert!(got_timed > 100.0);

    // Done state returns exact score
    s.done = true;
    assert_eq!(value(&s, &wd), 100.0);
    assert_eq!(value(&s, &w), 100.0);
    assert_eq!(value_timed(&s, &wt), 100.0);
}

#[test]
fn logic_value_holds_once_finisher_and_tracks_stage_events() {
    let mk_once = |name: &str, effects: Vec<Effect>| -> Card {
        CardRule {
            plan: "ロジック".to_string(),
            card_type: CardType::Active,
            rarity: "SSR".to_string(),
            upgraded: true,
            cost: Cost {
                stamina: 1,
                direct: false,
                resources: BTreeMap::new(),
            },
            flags: vec![CardFlag::Once],
            use_if: Vec::new(),
            rules: effects,
            ..Default::default()
        }
        .to_card(name)
    };
    let finisher = mk_once(
        "finisher+",
        vec![
            Effect::ScorePct {
                res: ValueSource::Genki,
                pct: 400.0,
                per: String::new(),
            },
            Effect::SetRes {
                res: Resource::Genki,
                value: 0,
                half: false,
            },
        ],
    );
    let builder = mk_card(
        "mot_up+",
        "ロジック",
        1,
        vec![gain_eff(Resource::Motivation, 5.0), gain_eff(Resource::Genki, 5.0)],
    );
    let mut deck = vec![finisher];
    for _ in 0..7 {
        deck.push(builder.clone());
    }
    let mults = vec![20.0; 12];
    let mut rng = Rng::seed_from_u64(1);
    let mut s = new_state(&deck, &mults, 40, &mut rng, None, None, true);
    assert_eq!(plan_of(&s), "ロジック");
    let w = weights_for(&s);
    assert!(w.timed);
    assert!(w.finisher >= 0.6, "expected genki finisher weight, got {}", w.finisher);
    assert!(w.mot_genki > 0.5, "expected positive mot_genki from deck, got {}", w.mot_genki);
    assert!(w.motivation > 2.0, "expected positive deck-derived motivation weight, got {}", w.motivation);

    // Put finisher (inst 0) and one builder (inst 1) in hand early (turn 2, low genki, high mot)
    s.turn = 2;
    s.turn_over = false;
    s.plays_left = 1;
    s.genki = 12;
    s.motivation = 30;
    s.hand.clear();
    s.deck.clear();
    s.discard.clear();
    s.hand.push(0);
    s.hand.push(1);
    for i in 2..deck.len() {
        s.deck.push(i);
    }

    let mut c_fin = s.clone();
    apply(&mut c_fin, Action::Play(0), &mut rng);
    let mut c_bld = s.clone();
    apply(&mut c_bld, Action::Play(1), &mut rng);
    assert!(
        value(&c_bld, &w) > value(&c_fin, &w),
        "early turn should hold once genki finisher instead of burning it at low genki"
    );

    // On the final turn with large genki, firing the finisher strictly dominates
    s.turn = s.max_turns;
    s.genki = 800;
    let mut c_fin_end = s.clone();
    apply(&mut c_fin_end, Action::Play(0), &mut rng);
    let mut c_bld_end = s.clone();
    apply(&mut c_bld_end, Action::Play(1), &mut rng);
    assert!(
        value(&c_fin_end, &w) > value(&c_bld_end, &w),
        "final turn should fire once genki finisher"
    );

    // Conditional stage event (HP >= 70% -> +200% score_boost) rewards staying above 70% HP
    let mut ev_hi = s.clone();
    ev_hi.turn = 10;
    ev_hi.turn_over = false;
    ev_hi.stamina = 32; // 80% of 40
    ev_hi.delayed.push(DelayedEntry {
        at_turn: 11,
        at_end: false,
        effects: std::sync::Arc::from(vec![Effect::If {
            cond: Cond::StaminaPct {
                op: CmpOp::Ge,
                value: 70.0,
            },
            then: vec![Effect::Buff {
                kind: "score_boost".to_string(),
                value: 200.0,
                turns: Some(4),
                per: String::new(),
            }],
        }]),
    });
    let mut ev_lo = ev_hi.clone();
    ev_lo.stamina = 22; // 55% of 40
    assert!(value(&ev_hi, &w) > value(&ev_lo, &w) + 5000.0);

    // no_genki penalizes and debuff_immune rewards Logic state value
    let mut ng = ev_hi.clone();
    ng.set_tbuff(TurnBuff::NoGenki, 2);
    assert!(value(&ng, &w) < value(&ev_hi, &w));
    let mut imm = ev_hi.clone();
    imm.debuff_immune = 2;
    assert!(value(&imm, &w) > value(&ev_hi, &w));
}

#[test]
fn playout_is_deterministic_and_records_traces() {
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(7);
    let s0 = new_state(&deck, &[1.0, 1.5, 2.0, 3.0, 4.0, 5.0], 30, &mut rng, None, None, true);
    let w = weights_for(&s0);

    let mut s1 = s0.clone();
    let mut tr1 = Vec::new();
    let mut r1 = Rng::seed_from_u64(123);
    let sc1 = playout(&mut s1, &mut r1, &w, 0.0, 1, Some(&mut tr1));

    let mut s2 = s0.clone();
    let mut tr2 = Vec::new();
    let mut r2 = Rng::seed_from_u64(123);
    let sc2 = playout(&mut s2, &mut r2, &w, 0.0, 1, Some(&mut tr2));

    assert_eq!(sc1, sc2);
    assert_eq!(tr1, tr2);
    assert_eq!(tr1.len(), 6);
    assert_eq!(*tr1.last().unwrap(), sc1);
    assert!(sc1 > 0);

    // Depth-2 playout also finishes cleanly
    let mut s3 = s0.clone();
    let mut r3 = Rng::seed_from_u64(123);
    let sc3 = playout(&mut s3, &mut r3, &w, 0.0, 2, None);
    assert!(s3.done);
    assert!(sc3 > 0);
}

#[test]
fn race_supports_all_four_objectives_and_is_deterministic() {
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(11);
    let s = new_state(&deck, &[1.0, 1.5, 2.0, 3.0, 4.0, 5.0], 30, &mut rng, None, None, true);
    assert!(legal_actions(&s).len() > 1);

    // Mean determinism (single-threaded)
    let cfg = SearchConfig {
        max_rollouts: Some(80),
        seed: 99,
        objective: Objective::Mean,
        ..Default::default()
    };
    let r1 = evaluate(&s, &cfg, None);
    let r2 = evaluate(&s, &cfg, None);
    assert_eq!(r1.best_action, r2.best_action);
    assert_eq!(r1.total_rollouts, r2.total_rollouts);
    for (a, b) in r1.actions.iter().zip(r2.actions.iter()) {
        assert_eq!(a.action, b.action);
        assert!((a.mean - b.mean).abs() < 1e-9);
        assert_eq!(a.rollouts, b.rollouts);
    }

    // Parallel workers determinism
    let cfg_par = SearchConfig {
        max_rollouts: Some(120),
        workers: 2,
        seed: 99,
        ..Default::default()
    };
    let p1 = evaluate(&s, &cfg_par, None);
    let p2 = evaluate(&s, &cfg_par, None);
    assert_eq!(p1.best_action, p2.best_action);
    assert_eq!(p1.total_rollouts, p2.total_rollouts);
    assert!(p1.total_rollouts > 0);
    // With elimination disabled, parallel workers hit at least max_rollouts
    let cfg_par_full = SearchConfig {
        max_rollouts: Some(120),
        workers: 2,
        z: 1e9,
        seed: 99,
        ..Default::default()
    };
    let p_full = evaluate(&s, &cfg_par_full, None);
    assert!(p_full.total_rollouts >= 120);

    // Target objective
    let cfg_target = SearchConfig {
        max_rollouts: Some(80),
        seed: 99,
        objective: Objective::Target(120.0),
        ..Default::default()
    };
    let rt = evaluate(&s, &cfg_target, None);
    for a in &rt.actions {
        let p = a.p_reach.expect("target objective must populate p_reach");
        assert!((0.0..=1.0).contains(&p));
        assert!((a.objective_value - p).abs() < 1e-9);
    }

    // Upside (p90) and Safe (p10): racing must drop nothing early, so every action gets equal rollouts
    for obj in [Objective::Upside, Objective::Safe] {
        let cfg_q = SearchConfig {
            max_rollouts: Some(100),
            seed: 99,
            objective: obj,
            ..Default::default()
        };
        let rq = evaluate(&s, &cfg_q, None);
        let counts: Vec<usize> = rq.actions.iter().map(|a| a.rollouts).collect();
        assert!(counts.iter().all(|&c| c == counts[0] && c > 0));
    }

    // Spread & projection
    let sp = evaluate_spread(&s, &cfg, None);
    assert_eq!(sp.rows.len(), r1.actions.len());
    for row in &sp.rows {
        assert!(row.p10.unwrap() <= row.p50.unwrap() + 1e-6);
        assert!(row.p50.unwrap() <= row.p90.unwrap() + 1e-6);
        assert!(row.calibrated >= row.mean);
    }
    let proj = projection(&sp.traces[&sp.best_action], s.turn).expect("projection present");
    assert_eq!(proj.turns.len(), s.max_turns);
    assert_eq!(proj.turns[0].turn, s.turn);
    assert!(calibrated(&s, 100.0) > 100.0);
}

#[test]
fn race_expands_choice_points_and_evaluates_choices() {
    let copy_card = mk_card(
        "copier",
        "センス",
        1,
        vec![Effect::Zone {
            op: "copy_hand_bottom".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
    );
    let strong = mk_card("strong_hit", "センス", 1, vec![score_eff(40)]);
    let weak = mk_card("weak_hit", "センス", 1, vec![score_eff(1)]);
    let deck = vec![
        copy_card,
        strong.clone(),
        weak.clone(),
        weak.clone(),
        weak.clone(),
        weak,
    ];
    let mut rng = Rng::seed_from_u64(0);
    let mut s = new_state(&deck, &[1.0, 2.0, 3.0, 4.0], 30, &mut rng, None, None, false);
    s.hand = smallvec::smallvec![0, 1, 2];
    s.deck = smallvec::smallvec![3, 4, 5];

    let vs = variants(&s, Action::Play(0));
    // Options: None (skip), strong_hit, weak_hit => 3 distinct variants
    assert_eq!(vs.len(), 3);
    assert!(vs.iter().any(|v| v == &[OptionKey::None]));

    let cfg = SearchConfig {
        max_rollouts: Some(90),
        seed: 7,
        ..Default::default()
    };
    let res = evaluate(&s, &cfg, None);
    assert!(!res.variants.is_empty());
    let copy_choices = res.best_choices(Action::Play(0));
    assert_eq!(copy_choices.len(), 1);

    // evaluate_choices ranks all 3 answers, preferring strong_hit over weak_hit/None
    let rows = evaluate_choices(&s, Action::Play(0), &cfg, None);
    assert_eq!(rows.len(), 3);
    assert!(rows[0].mean >= rows[1].mean - 1e-6);
    assert!(matches!(
        rows[0].forced.first(),
        Some(OptionKey::Card { name, .. }) if name == "strong_hit"
    ));
}

#[test]
fn race_preserves_fixed_deal_known_prefix() {
    let bomb = mk_card("bomb", "センス", 1, vec![score_eff(100)]);
    let dud = mk_card("dud", "センス", 1, vec![score_eff(1)]);
    let draw1 = mk_card(
        "draw1",
        "センス",
        0,
        vec![Effect::Draw { n: 1 }, Effect::ExtraPlay { n: 1 }],
    );
    let deck = vec![draw1, dud.clone(), dud.clone(), dud.clone(), dud.clone(), bomb];
    let mut rng = Rng::seed_from_u64(0);
    let mut s = new_state(&deck, &[1.0], 30, &mut rng, None, None, false);
    s.hand = smallvec::smallvec![0, 1];
    // Top of deck is index 5 (bomb); mark top 1 card as known!
    s.deck = smallvec::smallvec![2, 3, 4, 5];
    s.known = 1;

    let cfg = SearchConfig {
        max_rollouts: Some(40),
        seed: 5,
        ..Default::default()
    };
    let res = evaluate(&s, &cfg, None);
    // Because bomb is known to be on top of the deck, drawing it + playing it ALWAYS yields 100!
    assert_eq!(res.best_action, Action::Play(0));
    let draw_stats = res.action(Action::Play(0)).unwrap();
    assert!((draw_stats.mean - 100.0).abs() < 1e-6, "mean={}", draw_stats.mean);
    assert!(draw_stats.samples.iter().all(|&v| (v - 100.0).abs() < 1e-6));
}

#[test]
fn distill_json_model_and_rollout_work() {
    // Build a tiny deterministic JSON model with h1=4, h2=2, emb_dim=2
    let weights = DistillWeightsJson {
        names: vec!["?".into(), "big_hit".into(), "focus_up".into()],
        emb: vec![0.0, 0.0, 0.5, -0.5, 0.25, 0.75],
        emb_dim: 2,
        w1: vec![0.01; (N_DENSE + 6) * 4],
        b1: vec![0.1, 0.2, -0.1, 0.05],
        w2: vec![0.2; 4 * 2],
        b2: vec![0.0, 0.1],
        w3: vec![1.0, -0.5],
        b3: 0.25,
        mu: vec![0.0; N_DENSE],
        sd: vec![1.0; N_DENSE],
        ymu: 0.5,
        ysd: 2.0,
        qmode: true,
    };
    let json_bytes = serde_json::to_vec(&weights).unwrap();
    let model = DistillModel::from_json_bytes(&json_bytes).unwrap();
    assert!(model.is_qmode());
    assert_eq!(model.vocab_size(), 3);
    assert_eq!(model.hidden_dims(), (4, 2));

    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(1);
    let s = new_state(&deck, &[1.0, 2.0, 3.0], 30, &mut rng, None, None, true);

    let mut dense = [0.0f32; N_DENSE];
    encode_dense(&s, &mut dense);
    assert_eq!(dense[1], 3.0); // 3 turns left

    let map = model.map_pool(&s.pool);
    let mut scratch = DistillScratch::new(&model);
    let v1 = model.value_single(&s, &map, &mut scratch);
    let v2 = model.value(&s);
    assert!((v1 - v2).abs() < 1e-6);

    // Run distilled race
    let cfg = SearchConfig {
        max_rollouts: Some(40),
        seed: 12,
        ..Default::default()
    };
    let res = evaluate(&s, &cfg, Some(&model));
    assert!(res.total_rollouts >= 40);
    let _chosen = choose_action(&s, &cfg, Some(&model));
}

#[test]
fn distill_loads_real_q12_npz_if_present() {
    let q12 = PathBuf::from(std::env::var("HOME").unwrap_or_default())
        .join(".cache/gk-research/q12.npz");
    if !q12.is_file() {
        return;
    }
    let model = DistillModel::load(&q12).expect("load q12.npz");
    assert!(model.is_qmode());
    assert_eq!(model.vocab_size(), 913);
    assert_eq!(model.hidden_dims(), (128, 64));
    assert_eq!(model.emb_dim(), 16);

    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real rules");
    let deck_names = [
        "国民的アイドル+",
        "魅惑の視線+",
        "存在感+",
        "シュプレヒコール+",
        "ハイタッチ+",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
        "表現の基本",
    ];
    let deck: Vec<Card> = deck_names.iter().map(|n| lib[*n].clone()).collect();
    let mut rng = Rng::seed_from_u64(42);
    let s = new_state(
        &deck,
        &[2.0, 2.0, 3.0, 3.0, 4.0, 5.0, 6.0, 8.0],
        35,
        &mut rng,
        None,
        Some(&lib),
        true,
    );

    let map = model.map_pool(&s.pool);
    let mut scratch = DistillScratch::new(&model);
    let mut sc = s.clone();
    let mut r = Rng::seed_from_u64(1);
    let score = playout_with_policy(
        &mut sc,
        &mut r,
        RolloutPolicy::Distilled {
            model: &model,
            map: &map,
            eps: 0.0,
            horizon: 0,
        },
        Some(&mut scratch),
        None,
    );
    assert!(sc.done);
    assert!(score > 0.0, "expected positive score from q12 distilled playout");

    let cfg = SearchConfig {
        max_rollouts: Some(40),
        seed: 7,
        ..Default::default()
    };
    let res = evaluate(&s, &cfg, Some(&model));
    assert!(res.total_rollouts > 0);
    assert!(res.actions.iter().any(|a| a.rollouts >= 2));
}

#[test]
fn distill_incremental_base_matches_raw_single_across_battles() {
    use gk_exam::{PoolVocabMap, State, end_turn};
    // 1. Generic (non-128/64) model parity check
    let weights = DistillWeightsJson {
        names: vec!["?".into(), "big_hit".into(), "focus_up".into(), "filler".into()],
        emb: vec![0.0, 0.0, 0.5, -0.5, 0.25, 0.75, -0.3, 0.4],
        emb_dim: 2,
        w1: (0..(N_DENSE + 6) * 4).map(|i| ((i % 13) as f32 - 6.0) * 0.02).collect(),
        b1: vec![0.1, 0.2, -0.1, 0.05],
        w2: (0..4 * 2).map(|i| ((i % 7) as f32 - 3.0) * 0.1).collect(),
        b2: vec![0.0, 0.1],
        w3: vec![1.0, -0.5],
        b3: 0.25,
        mu: vec![0.0; N_DENSE],
        sd: vec![1.0; N_DENSE],
        ymu: 0.5,
        ysd: 2.0,
        qmode: true,
    };
    let tiny = DistillModel::from_json_bytes(&serde_json::to_vec(&weights).unwrap()).unwrap();
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(11);
    let mut s = new_state(&deck, &[1.0, 2.0, 3.0, 4.0, 5.0], 30, &mut rng, None, None, true);
    let map = tiny.map_pool(&s.pool);
    let mut sc_base = DistillScratch::new(&tiny);
    let mut sc_ref = DistillScratch::new(&tiny);
    let mut tiny_checked = 0usize;
    let mut tiny_max_diff = 0.0f64;
    while !s.done {
        if s.turn_over {
            end_turn(&mut s, &mut rng);
            continue;
        }
        let acts = legal_actions(&s);
        tiny.prepare_base(&s, &map, &mut sc_base);
        let mut best_next = None;
        let mut best_v = f64::NEG_INFINITY;
        for a in acts {
            let mut c = s.clone();
            apply(&mut c, a, &mut rng);
            c.chosen.clear();
            let v_inc = tiny.value_from_base(&s, &c, &map, &mut sc_base);
            let v_ref = tiny.value_single(&c, &map, &mut sc_ref);
            tiny_max_diff = tiny_max_diff.max((v_inc - v_ref).abs());
            tiny_checked += 1;
            if v_inc > best_v {
                best_v = v_inc;
                best_next = Some(c);
            }
        }
        if let Some(nxt) = best_next {
            s = nxt;
        }
    }
    assert!(tiny_checked >= 10);
    assert!(
        tiny_max_diff < 1e-5,
        "generic raw_from_base diverged from raw_single: max_abs_diff = {tiny_max_diff:.3e}"
    );

    // 2. Synthetic 128x64 (AVX2+FMA fast path) parity + microbenchmark across all 3 plans
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real rules");
    let mut names = vec!["?".to_string()];
    let mut lib_keys: Vec<String> = lib.keys().cloned().collect();
    lib_keys.sort();
    names.extend(lib_keys);
    let emb_dim = 16usize;
    let in_dim = N_DENSE + 3 * emb_dim;
    let synth_128 = DistillWeightsJson {
        emb: (0..names.len() * emb_dim)
            .map(|i| ((i % 17) as f32 - 8.0) * 0.015)
            .collect(),
        names,
        emb_dim,
        w1: (0..in_dim * 128)
            .map(|i| ((i % 19) as f32 - 9.0) * 0.01)
            .collect(),
        b1: (0..128).map(|i| ((i % 7) as f32 - 3.0) * 0.02).collect(),
        w2: (0..128 * 64)
            .map(|i| ((i % 13) as f32 - 6.0) * 0.015)
            .collect(),
        b2: (0..64).map(|i| ((i % 5) as f32 - 2.0) * 0.02).collect(),
        w3: (0..64).map(|i| ((i % 11) as f32 - 5.0) * 0.03).collect(),
        b3: 0.1,
        mu: vec![0.0; N_DENSE],
        sd: vec![1.0; N_DENSE],
        ymu: 0.0,
        ysd: 1.0,
        qmode: true,
    };
    let model = DistillModel::from_json_bytes(&serde_json::to_vec(&synth_128).unwrap()).unwrap();
    assert_eq!(model.hidden_dims(), (128, 64));

    let decks: [&[&str]; 3] = [
        // センス (extra play, draw, triggers, focus/good)
        &[
            "国民的アイドル+",
            "魅惑の視線+",
            "存在感+",
            "シュプレヒコール+",
            "ハイタッチ+",
            "成就+",
            "静かな意志+",
            "アピールの基本",
            "ポーズの基本",
            "表現の基本",
        ],
        // ロジック (genki, motivation, impression, draw, once)
        &[
            "200%スマイル+",
            "手書きのメッセージ+",
            "星屑センセーション+",
            "輝くキミへ+",
            "みんなの応援+",
            "ラブリーウインク+",
            "イメトレ+",
            "アピールの基本",
            "ポーズの基本",
            "表現の基本",
        ],
        // アノマリー (stances, hold, fullpower, reshuffle)
        &[
            "プライド+",
            "アイドル魂+",
            "積み重ね+",
            "全身全霊+",
            "頂点へ+",
            "総合芸術+",
            "カウントダウン+",
            "アピールの基本",
            "ポーズの基本",
            "表現の基本",
        ],
    ];

    let mut checked = 0usize;
    let mut max_diff = 0.0f64;
    let mut bench_pairs: Vec<(PoolVocabMap, State, Vec<State>)> = Vec::new();
    for (di, names) in decks.iter().enumerate() {
        let cards: Vec<Card> = names
            .iter()
            .filter_map(|n| lib.get(*n).cloned())
            .collect();
        if cards.len() < 6 {
            continue;
        }
        let mut r = Rng::seed_from_u64(100 + di as u64);
        let mut st = new_state(
            &cards,
            &[2.0, 2.0, 3.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0],
            40,
            &mut r,
            None,
            Some(&lib),
            true,
        );
        let pmap = model.map_pool(&st.pool);
        let mut sc_i = DistillScratch::new(&model);
        let mut sc_r = DistillScratch::new(&model);
        while !st.done {
            if st.turn_over {
                end_turn(&mut st, &mut r);
                continue;
            }
            let acts = legal_actions(&st);
            model.prepare_base(&st, &pmap, &mut sc_i);
            let mut kids = Vec::with_capacity(acts.len());
            let mut best_idx = 0usize;
            let mut best_v = f64::NEG_INFINITY;
            for (idx, a) in acts.into_iter().enumerate() {
                let mut c = st.clone();
                apply(&mut c, a, &mut r);
                c.chosen.clear();
                let v_inc = model.value_from_base(&st, &c, &pmap, &mut sc_i);
                let v_ref = model.value_single(&c, &pmap, &mut sc_r);
                max_diff = max_diff.max((v_inc - v_ref).abs());
                checked += 1;
                if v_inc > best_v {
                    best_v = v_inc;
                    best_idx = idx;
                }
                kids.push(c);
            }
            let next_st = kids[best_idx].clone();
            if kids.len() >= 2 {
                bench_pairs.push((pmap.clone(), st.clone(), kids));
            }
            st = next_st;
        }
    }
    assert!(checked >= 50, "expected >= 50 checked transitions, got {checked}");
    assert!(
        max_diff < 1e-5,
        "128x64 raw_from_base diverged from raw_single: max_abs_diff = {max_diff:.3e}"
    );

    // Quick microbenchmark (visible with `cargo test --release -- --nocapture`)
    if !bench_pairs.is_empty() {
        let mut sc = DistillScratch::new(&model);
        let iters = 200usize;
        let total_evals: usize = bench_pairs.iter().map(|(_, _, ks)| ks.len()).sum::<usize>() * iters;

        let t0 = std::time::Instant::now();
        let mut sink = 0.0f64;
        for _ in 0..iters {
            for (pmap, _, kids) in &bench_pairs {
                for c in kids {
                    sink += model.value_single(c, pmap, &mut sc);
                }
            }
        }
        let dt_single = t0.elapsed();

        let t1 = std::time::Instant::now();
        let mut sink2 = 0.0f64;
        for _ in 0..iters {
            for (pmap, parent, kids) in &bench_pairs {
                model.prepare_base(parent, pmap, &mut sc);
                for c in kids {
                    sink2 += model.value_from_base(parent, c, pmap, &mut sc);
                }
            }
        }
        let dt_inc = t1.elapsed();
        assert!((sink - sink2).abs() / (total_evals as f64) < 1e-5);
        eprintln!(
            "[128x64 microbench] checked={checked} max_abs_diff={max_diff:.3e} | raw_single={:.0} ns/eval | prepare+from_base={:.0} ns/eval ({:.2}x)",
            dt_single.as_nanos() as f64 / total_evals as f64,
            dt_inc.as_nanos() as f64 / total_evals as f64,
            dt_single.as_secs_f64() / dt_inc.as_secs_f64().max(1e-9),
        );
    }
}

#[test]
fn rollout_decks_coupled_reduces_variance_and_scores_cleanly() {
    let base = make_sense_deck();
    let mut upgraded = base.clone();
    upgraded[2] = mk_card("big_hit+", "センス", 3, vec![score_eff(30)]);

    let lib: BTreeMap<String, Card> = base
        .iter()
        .chain(upgraded.iter())
        .map(|c| (c.name.clone(), c.clone()))
        .collect();
    let stage = StageSetup {
        mults: vec![1.0, 2.0, 3.0, 4.0, 5.0],
        turn_types: Vec::new(),
        stamina: 30,
        max_stamina: None,
        extra_draw: 0,
        events: BTreeMap::new(),
        items: Vec::new(),
        type_counts: None,
        mult_by_type: [1.0, 1.0, 1.0],
    };
    let rows = rollout_decks(&lib, &[base, upgraded], &stage, 16, 5000, true, 2, None);
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].scores.len(), 16);
    assert!(
        rows[1].mean > rows[0].mean,
        "stronger deck ({}) should outscore base ({})",
        rows[1].mean,
        rows[0].mean
    );
}

#[test]
fn rollout_decks_supports_seeded_type_counts() {
    let deck = make_sense_deck();
    let lib: BTreeMap<String, Card> = deck.iter().map(|c| (c.name.clone(), c.clone())).collect();
    let stage = StageSetup {
        mults: Vec::new(),
        turn_types: Vec::new(),
        stamina: 30,
        max_stamina: None,
        extra_draw: 0,
        events: BTreeMap::new(),
        items: Vec::new(),
        type_counts: Some([4, 2, 2]),
        mult_by_type: [5.0, 20.0, 12.0],
    };
    let a = rollout_decks(&lib, &[deck.clone()], &stage, 8, 100, true, 1, None);
    let b = rollout_decks(&lib, &[deck.clone()], &stage, 8, 100, true, 1, None);
    let c = rollout_decks(&lib, &[deck], &stage, 8, 200, true, 1, None);
    assert_eq!(a[0].scores, b[0].scores);
    assert_ne!(a[0].scores, c[0].scores);
    assert!(a[0].mean > 0.0);
}

#[test]
fn beam_exploits_discard_order_manipulation_via_reshuffle_u() {
    // 6-card deck across 4 turns with a massive 100x jackpot on Turn 4:
    // Turn 1 hand: [0: build (focus+5), 1: finisher (score 100), 2: filler (score 1)]
    // Opening deck (top drawn first): [5: filler, 4: filler, 3: filler] -> Turn 2 draws [3, 4, 5].
    // Backward-FY stream u = [0.05, 0.99, 0.99, 0.99, 0.99] swaps arr[5] <-> arr[0] and leaves
    // indices 1..4 untouched, so discard[0] (the card played on Turn 1!) lands at arr[5] -> drawn
    // on Turn 4 (100x mult), while the unplayed Turn 1 cards stay at indices 1..2 -> Turn 3 (1x)!
    let c_build = mk_card("build", "センス", 0, vec![gain_eff(Resource::Focus, 5.0)]);
    let c_fin = mk_card("finisher", "センス", 0, vec![score_eff(100)]);
    let c_fill = mk_card("filler", "フリー", 0, vec![score_eff(1)]);
    let deck = vec![
        c_build,
        c_fin,
        c_fill.clone(),
        c_fill.clone(),
        c_fill.clone(),
        c_fill,
    ];
    let mut rng = Rng::seed_from_u64(0);
    let mut s = new_state(&deck, &[1.0, 1.0, 1.0, 100.0], 30, &mut rng, None, None, false);
    s.hand.clear();
    s.hand.extend([0, 1, 2]);
    s.deck.clear();
    s.deck.extend([5, 4, 3]);
    s.known = 3;
    s.plays_left = 1;
    // Narrow pinned intervals: u_0 in [0.04, 0.06) -> j=0 for m=6; u_1..u_4 in [0.98, 0.999) -> j=i
    s.reshuffle_u = Some(std::sync::Arc::from(vec![
        (0.04, 0.06),
        (0.98, 0.999),
        (0.98, 0.999),
        (0.98, 0.999),
        (0.98, 0.999),
    ]));
    s.reshuffle_pos = 0;

    let cfg = BeamConfig {
        budget_s: 1.0,
        max_rollouts: Some(200),
        width: 16,
        depth: 4,
        worlds: 4,
        seed: 7,
        ..Default::default()
    };
    let res = beam_evaluate(&s, &cfg, None);
    assert_eq!(
        res.best_action,
        Action::Play(1),
        "beam should play finisher on T1 to route it via discard[0] to the 100x Turn 4; stats={:?}",
        res.actions.iter().map(|a| (a.action, a.mean)).collect::<Vec<_>>()
    );
    let fin_mean = res.action(Action::Play(1)).unwrap().mean;
    let build_mean = res.action(Action::Play(0)).unwrap().mean;
    assert!(
        fin_mean > 9_000.0 && fin_mean > build_mean * 5.0,
        "finisher T1 ({fin_mean}) should massively beat build T1 ({build_mean})"
    );
}

#[test]
fn beam_all_objectives_modes_and_determinism() {
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(13);
    let mut s = new_state(&deck, &[2.0, 3.0, 4.0, 5.0, 8.0], 30, &mut rng, None, None, true);
    s.known = s.deck.len();

    let objectives = [
        (Objective::Mean, None),
        (Objective::Target(120.0), Some(120.0)),
        (Objective::Upside, None),
        (Objective::Safe, None),
        (Objective::Mean, Some(120.0)),
    ];
    for mode in [BeamMode::Auto, BeamMode::Pimc, BeamMode::Shared] {
        for (obj, target) in objectives {
            let cfg = BeamConfig {
                budget_s: 1.0,
                max_rollouts: Some(120),
                objective: obj,
                target,
                width: 12,
                depth: 3,
                worlds: 4,
                workers: 2,
                seed: 42,
                mode,
                ..Default::default()
            };
            let r1 = beam_evaluate(&s, &cfg, None);
            let r2 = beam_evaluate(&s, &cfg, None);
            assert_eq!(r1.best_action, r2.best_action);
            assert_eq!(r1.total_rollouts, r2.total_rollouts);
            assert_eq!(r1.actions.len(), legal_actions(&s).len());
            for (a1, a2) in r1.actions.iter().zip(r2.actions.iter()) {
                assert_eq!(a1.action, a2.action);
                assert_eq!(a1.samples, a2.samples);
                assert_eq!(a1.rollouts, a1.samples.len());
                assert_eq!(a1.traces.len(), a1.samples.len());
                for (tr, &sm) in a1.traces.iter().zip(a1.samples.iter()) {
                    assert_eq!(*tr.last().unwrap() as f64, sm);
                }
                if target.is_some() {
                    assert!(a1.p_reach.is_some());
                } else {
                    assert!(a1.p_reach.is_none());
                }
            }
        }
    }
}

#[test]
fn beam_expands_choice_points_and_picks_strongest_copy() {
    let copy_card = mk_card(
        "copy_obj",
        "センス",
        0,
        vec![Effect::Zone {
            op: "copy_hand_bottom".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
    );
    let strong = mk_card("strong_hit", "センス", 0, vec![score_eff(80)]);
    let weak = mk_card("weak_hit", "センス", 0, vec![score_eff(1)]);
    let deck = vec![
        copy_card,
        strong,
        weak.clone(),
        weak.clone(),
        weak.clone(),
        weak,
    ];
    let mut rng = Rng::seed_from_u64(0);
    let mut s = new_state(&deck, &[1.0, 2.0, 3.0, 10.0], 20, &mut rng, None, None, false);
    s.hand = smallvec::smallvec![0, 1, 2];
    s.deck = smallvec::smallvec![3, 4, 5];
    s.known = 3;

    let cfg = BeamConfig {
        budget_s: 1.0,
        max_rollouts: Some(120),
        width: 16,
        depth: 3,
        worlds: 4,
        expand: true,
        seed: 5,
        ..Default::default()
    };
    let res = beam_evaluate(&s, &cfg, None);
    assert!(!res.variants.is_empty(), "choice variants must be populated");
    let chosen = res.best_choices(Action::Play(0));
    assert_eq!(chosen.len(), 1);
    match &chosen[0] {
        OptionKey::Card { name, .. } => assert_eq!(name, "strong_hit"),
        other => panic!("expected strong_hit choice, got {other:?}"),
    }
}

#[test]
fn beam_respects_budget_and_handles_straddling_reshuffle_u() {
    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(99);
    let mut s = new_state(&deck, &[2.0; 10], 30, &mut rng, None, None, true);
    s.known = s.deck.len();
    // Straddling intervals across multiple swaps
    s.reshuffle_u = Some(std::sync::Arc::from(vec![(0.1, 0.9); 12]));
    s.reshuffle_pos = 0;

    let t0 = std::time::Instant::now();
    let cfg = BeamConfig {
        budget_s: 0.05,
        max_rollouts: None,
        width: 32,
        depth: 8,
        worlds: 8,
        workers: 2,
        seed: 123,
        ..Default::default()
    };
    let res = beam_evaluate(&s, &cfg, None);
    let dt = t0.elapsed().as_secs_f64();
    assert!(dt < 0.35, "beam overshot tight 0.05s budget: took {dt:.3}s");
    assert!(res.total_rollouts > 0);
    assert_eq!(res.actions.len(), legal_actions(&s).len());
    for a in &res.actions {
        assert!(a.rollouts >= 1, "every legal action must have >= 1 sample");
    }
}

/// Synthetic Q-model that strongly rewards higher raw score (`dense[0]`) and ignores remaining
/// drinks — mimicking an exam-trained score-only Q-model inside rollouts.
fn make_score_greedy_distill_model() -> DistillModel {
    let mut w1 = vec![0.0f32; (N_DENSE + 6) * 4];
    // dense[0] is score/1000; route it positively into hidden unit 0.
    w1[0] = 2.0;
    let weights = DistillWeightsJson {
        names: vec!["?".into()],
        emb: vec![0.0, 0.0],
        emb_dim: 2,
        w1,
        b1: vec![0.0; 4],
        w2: vec![1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        b2: vec![0.0, 0.0],
        w3: vec![1.0, 0.0],
        b3: 0.0,
        mu: vec![0.0; N_DENSE],
        sd: vec![1.0; N_DENSE],
        ymu: 0.0,
        ysd: 100.0,
        qmode: true,
    };
    DistillModel::from_json_bytes(&serde_json::to_vec(&weights).unwrap()).unwrap()
}

#[test]
fn lesson_conserves_p_drinks_when_cards_reach_perfect() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 4-turn lesson, clear=80, perfect=120: 3 card plays of 45 score (cost 4 HP each) comfortably
    // reach 135 >= 120 without touching either P-drink, even though drinking would save HP or
    // boost raw score.
    let deck: Vec<Card> = (0..6)
        .map(|i| mk_card(&format!("hit_{i}"), "センス", 4, vec![score_eff(45)]))
        .collect();
    let mut rng = Rng::seed_from_u64(42);
    let mut s = new_state(&deck, &[1.0; 4], 30, &mut rng, None, None, true);
    s.set_lesson(Some(80), Some(120));
    s.set_drinks(&[
        drinks["フレッシュビネガー"].clone(),
        drinks["初星ホエイプロテイン"].clone(),
        drinks["初星水"].clone(),
    ]);

    let cfg = SearchConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        seed: 11,
        ..Default::default()
    };
    let res_heur = evaluate(&s, &cfg, None);
    assert!(
        !matches!(res_heur.best_action, Action::Drink(_)),
        "heuristic lesson search should conserve drinks when cards reach perfect, got {:?}",
        res_heur.best_action
    );

    let model = make_score_greedy_distill_model();
    let res_distill = evaluate(&s, &cfg, Some(&model));
    assert!(
        !matches!(res_distill.best_action, Action::Drink(_)),
        "distilled lesson search should conserve drinks when cards reach perfect, got {:?}",
        res_distill.best_action
    );

    // Deterministic beam (known deck, e.g. small early-week lesson) must also conserve drinks.
    s.known = s.deck.len();
    let bcfg = BeamConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        width: 16,
        depth: 4,
        seed: 11,
        ..Default::default()
    };
    let res_beam = beam_evaluate(&s, &bcfg, Some(&model));
    assert!(
        !matches!(res_beam.best_action, Action::Drink(_)),
        "beam lesson search should conserve drinks when cards reach perfect, got {:?}",
        res_beam.best_action
    );
}

#[test]
fn lesson_uses_p_drink_when_needed_for_tier_jump() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 1. CLEAR -> PERFECT jump: 1 turn left, mult=2.0, card gives 50*2=100 (< perfect=120),
    //    drinking 初星水 (+10*2=20) before playing reaches 120 == perfect!
    let deck = vec![mk_card("hit", "センス", 2, vec![score_eff(50)])];
    let mut rng = Rng::seed_from_u64(7);
    let mut s = new_state(&deck, &[2.0], 30, &mut rng, None, None, true);
    s.set_lesson(Some(80), Some(120));
    s.set_drinks(&[drinks["初星水"].clone()]);

    let cfg = SearchConfig {
        max_rollouts: Some(32),
        objective: Objective::Lesson,
        seed: 7,
        ..Default::default()
    };
    let res_heur = evaluate(&s, &cfg, None);
    assert_eq!(
        res_heur.best_action,
        Action::Drink(0),
        "lesson search must use drink to jump from CLEAR to PERFECT"
    );

    let model = make_score_greedy_distill_model();
    let res_distill = evaluate(&s, &cfg, Some(&model));
    assert_eq!(
        res_distill.best_action,
        Action::Drink(0),
        "distilled lesson search must use drink to jump from CLEAR to PERFECT"
    );

    let bcfg = BeamConfig {
        max_rollouts: Some(32),
        objective: Objective::Lesson,
        width: 8,
        depth: 3,
        seed: 7,
        ..Default::default()
    };
    let res_beam = beam_evaluate(&s, &bcfg, Some(&model));
    assert_eq!(
        res_beam.best_action,
        Action::Drink(0),
        "beam lesson search must use drink to jump from CLEAR to PERFECT"
    );

    // 2. FAIL -> CLEAR jump: card gives 35*2=70 (< clear=80), 初星水 gives +20 -> 90 >= 80.
    let deck2 = vec![mk_card("small_hit", "センス", 2, vec![score_eff(35)])];
    let mut s2 = new_state(&deck2, &[2.0], 30, &mut rng, None, None, true);
    s2.set_lesson(Some(80), Some(120));
    s2.set_drinks(&[drinks["初星水"].clone()]);
    let res2 = evaluate(&s2, &cfg, Some(&model));
    assert_eq!(
        res2.best_action,
        Action::Drink(0),
        "lesson search must use drink to jump from FAIL to CLEAR"
    );
}

#[test]
fn lesson_compares_actual_capped_gain_to_remaining_drink_value() {
    let rules = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drink = load_drinks(&rules).unwrap()["初星水"].clone();
    let deck = vec![mk_card("hit", "センス", 2, vec![score_eff(50)])];
    let mut rng = Rng::seed_from_u64(7);
    let mut s = new_state(&deck, &[2.0], 30, &mut rng, None, None, true);
    s.set_drinks(&[drink.clone()]);
    let model = make_score_greedy_distill_model();
    let cfg = SearchConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        seed: 7,
        ..Default::default()
    };
    let beam = BeamConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        width: 8,
        depth: 3,
        seed: 7,
        ..Default::default()
    };

    // Play alone gives 100. 初星水 then Play gives 120 but earns only 10 more
    // stat points at a 110 cap. Preserve a 15-point drink even across a tier.
    for (perfect, reserve, expected) in [
        (Some(110), 0.0, Action::Drink(0)),
        (Some(110), 15.0, Action::Play(0)),
        (Some(130), 5.0, Action::Drink(0)), // productive even without a tier jump
        (None, 0.0, Action::Play(0)), // no evidence for gain above clear
    ] {
        s.set_lesson(Some(80), perfect);
        s.set_utility(Some(BattleUtility {
            drink_values: Some(vec![reserve]),
            ..Default::default()
        }));
        for policy in [None, Some(&model)] {
            let ranked = evaluate(&s, &cfg, policy);
            assert_eq!(ranked.best_action, expected, "{:?}", ranked.actions);
            assert!(ranked.action(Action::Drink(0)).is_some());
            assert_eq!(beam_evaluate(&s, &beam, policy).best_action, expected);
        }
    }

    // Consuming a drink leaves a hole, without shifting later prices.
    s.set_lesson(Some(80), Some(110));
    s.set_drinks(&[drink.clone(), drink]);
    s.set_utility(Some(BattleUtility {
        drink_values: Some(vec![0.0, 15.0]),
        ..Default::default()
    }));
    s.drinks[0] = None;
    assert_eq!(evaluate(&s, &cfg, None).best_action, Action::Play(0));
}

#[test]
fn exam_still_uses_p_drinks_aggressively() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // In exams (is_lesson == false), P-drinks do not carry over and must still be spent
    // aggressively for higher exam score (both heuristic and distilled).
    let deck = vec![
        mk_card("hit_a", "センス", 2, vec![score_eff(20)]),
        mk_card("hit_b", "センス", 2, vec![score_eff(20)]),
        mk_card("hit_c", "センス", 2, vec![score_eff(20)]),
    ];
    let mut rng = Rng::seed_from_u64(19);
    let mut s = new_state(&deck, &[2.0, 2.0], 30, &mut rng, None, None, true);
    assert!(!s.is_lesson);
    s.set_drinks(&[drinks["初星ホエイプロテイン"].clone()]);

    let cfg = SearchConfig {
        max_rollouts: Some(48),
        objective: Objective::Mean,
        seed: 19,
        ..Default::default()
    };
    let res_heur = evaluate(&s, &cfg, None);
    assert_eq!(
        res_heur.best_action,
        Action::Drink(0),
        "exam heuristic search should still spend P-drink for extra play & higher score"
    );

    let model = make_score_greedy_distill_model();
    let res_distill = evaluate(&s, &cfg, Some(&model));
    assert_eq!(
        res_distill.best_action,
        Action::Drink(0),
        "exam distilled search should still spend P-drink for extra play & higher score"
    );
}

#[test]
fn lesson_outcome_rewards_remaining_turns_hp_capped_at_max_stamina() {
    let deck = vec![mk_card("hit", "センス", 0, vec![score_eff(20)])];
    let mut rng = Rng::seed_from_u64(1);
    let base = new_state(&deck, &[1.0; 8], 30, &mut rng, None, None, true);

    // Hit PERFECT on T5 of 8 with 22 HP -> 3 remaining turns (T6..T8) -> min(30, 22 + 6) = 28 HP.
    let mut t5_22hp = base.clone();
    t5_22hp.set_lesson(Some(60), Some(120));
    t5_22hp.turn = 5;
    t5_22hp.score = 120;
    t5_22hp.stamina = 22;
    assert_eq!(t5_22hp.turns_left(), 4);
    assert_eq!(lesson_effective_end_hp(&t5_22hp), 28);

    // Hit PERFECT on T8 of 8 with 24 HP -> 0 remaining turns -> 24 HP.
    let mut t8_24hp = base.clone();
    t8_24hp.set_lesson(Some(60), Some(120));
    t8_24hp.turn = 8;
    t8_24hp.score = 120;
    t8_24hp.stamina = 24;
    assert_eq!(t8_24hp.turns_left(), 1);
    assert_eq!(lesson_effective_end_hp(&t8_24hp), 24);
    assert!(
        lesson_outcome(&t5_22hp) > lesson_outcome(&t8_24hp),
        "earlier PERFECT with +6 remaining-turn HP (28) must beat later PERFECT (24)"
    );

    // Heal +4 HP first, finish 1 turn later on T6 -> 26 + 2*2 = 30 HP > 28 HP.
    let mut t6_26hp = base.clone();
    t6_26hp.set_lesson(Some(60), Some(120));
    t6_26hp.turn = 6;
    t6_26hp.score = 120;
    t6_26hp.stamina = 26;
    assert_eq!(lesson_effective_end_hp(&t6_26hp), 30);
    assert!(lesson_outcome(&t6_26hp) > lesson_outcome(&t5_22hp));

    // Remaining-turn HP recovery must cap at max_stamina (30), with only a tiny
    // tie-breaker for finishing earlier when both lines cap at max_stamina.
    let mut t2_26hp = base.clone();
    t2_26hp.set_lesson(Some(60), Some(120));
    t2_26hp.turn = 2;
    t2_26hp.score = 120;
    t2_26hp.stamina = 26;
    assert_eq!(lesson_effective_end_hp(&t2_26hp), 30);
    assert!(lesson_outcome(&t2_26hp) > lesson_outcome(&t6_26hp));
    assert!((lesson_outcome(&t2_26hp) - lesson_outcome(&t6_26hp)) < 0.1);

    let mut t2_capped_28 = t2_26hp.clone();
    t2_capped_28.max_stamina = 28;
    t2_capped_28.stamina = 22;
    assert_eq!(lesson_effective_end_hp(&t2_capped_28), 28);
    let mut t7_uncapped_29 = base.clone();
    t7_uncapped_29.set_lesson(Some(60), Some(120));
    t7_uncapped_29.turn = 7;
    t7_uncapped_29.score = 120;
    t7_uncapped_29.stamina = 27;
    assert_eq!(lesson_effective_end_hp(&t7_uncapped_29), 29);
    assert!(lesson_outcome(&t7_uncapped_29) > lesson_outcome(&t2_capped_28));

    // Excess score above perfect_score has zero value; even +1 effective_end_hp dominates +500 raw score.
    let mut t5_overkill_less_hp = t5_22hp.clone();
    t5_overkill_less_hp.score = 620;
    t5_overkill_less_hp.stamina = 21;
    assert!(lesson_outcome(&t5_22hp) > lesson_outcome(&t5_overkill_less_hp));

    // Natural end after final turn (turn = max_turns + 1) yields 0 remaining turns.
    let mut t9_natural = t8_24hp.clone();
    t9_natural.turn = 9;
    assert_eq!(lesson_effective_end_hp(&t9_natural), 24);
}

#[test]
fn lesson_search_maximizes_effective_end_hp_across_turns_and_excess_score() {
    let model = make_score_greedy_distill_model();
    let cfg = SearchConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        seed: 13,
        ..Default::default()
    };
    let bcfg = BeamConfig {
        max_rollouts: Some(64),
        objective: Objective::Lesson,
        width: 16,
        depth: 4,
        seed: 13,
        ..Default::default()
    };

    // 1. Finishing earlier on T5 (22 HP + 3*2 = 28 HP) beats stalling a turn on T5 (22 HP -> T6 26 HP)
    //    and beats overkill HP-burning card (score 100, cost 8 -> 14 + 6 = 20 HP).
    let deck1 = vec![
        mk_card("finish_cheap", "センス", 0, vec![score_eff(40)]),
        mk_card("stall_tap", "センス", 0, vec![score_eff(20)]),
        mk_card("overkill_costly", "センス", 8, vec![score_eff(100)]),
        mk_card("follow_up", "センス", 0, vec![score_eff(40)]),
    ];
    let mut rng = Rng::seed_from_u64(5);
    let mut s1 = new_state(&deck1, &[1.0; 8], 30, &mut rng, None, None, false);
    s1.set_lesson(Some(60), Some(120));
    s1.turn = 5;
    s1.score = 80;
    s1.stamina = 22;
    s1.hand = smallvec::smallvec![0, 1, 2];
    s1.deck = smallvec::smallvec![3];
    s1.known = 1;

    assert_eq!(evaluate(&s1, &cfg, None).best_action, Action::Play(0));
    assert_eq!(evaluate(&s1, &cfg, Some(&model)).best_action, Action::Play(0));
    assert_eq!(beam_evaluate(&s1, &bcfg, Some(&model)).best_action, Action::Play(0));

    // 2. Healing +4 HP first on T5 and finishing on T6 (26 + 2*2 = 30 HP) beats finishing
    //    immediately on T5 (22 + 3*2 = 28 HP).
    let deck2 = vec![
        mk_card("finish_now", "センス", 0, vec![score_eff(40)]),
        mk_card("heal_four", "センス", 0, vec![gain_eff(Resource::Stamina, 4.0)]),
        mk_card("finish_t6", "センス", 0, vec![score_eff(40)]),
    ];
    let mut s2 = new_state(&deck2, &[1.0; 8], 30, &mut rng, None, None, false);
    s2.set_lesson(Some(60), Some(120));
    s2.turn = 5;
    s2.score = 80;
    s2.stamina = 22;
    s2.hand = smallvec::smallvec![0, 1];
    s2.deck = smallvec::smallvec![2];
    s2.known = 1;

    assert_eq!(evaluate(&s2, &cfg, None).best_action, Action::Play(1));
    assert_eq!(evaluate(&s2, &cfg, Some(&model)).best_action, Action::Play(1));
    assert_eq!(beam_evaluate(&s2, &bcfg, Some(&model)).best_action, Action::Play(1));

    // 3. Multi-turn Sense lesson from Turn 1 (22/30 HP over 8 turns, and 30/30 HP over 4 turns):
    //    heuristic & distilled rollouts must NOT stall with Rest due to turn_val saturation,
    //    must finish early with cheap cards (29 HP vs 22 HP), and still conserve P-drinks.
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");
    let deck3 = vec![
        mk_card("cheap_45", "センス", 1, vec![score_eff(45)]),
        mk_card("costly_55", "センス", 8, vec![score_eff(55)]),
        mk_card("cheap_45_b", "センス", 1, vec![score_eff(45)]),
        mk_card("cheap_45_c", "センス", 1, vec![score_eff(45)]),
        mk_card("cheap_45_d", "センス", 1, vec![score_eff(45)]),
        mk_card("cheap_45_e", "センス", 1, vec![score_eff(45)]),
    ];
    let mut s3 = new_state(&deck3, &[1.0; 8], 22, &mut rng, None, None, false);
    s3.max_stamina = 30;
    s3.set_lesson(Some(60), Some(120));
    s3.set_drinks(&[drinks["初星水"].clone(), drinks["烏龍茶"].clone()]);
    s3.hand = smallvec::smallvec![0, 1];
    s3.deck = smallvec::smallvec![2, 3, 4, 5];
    s3.known = 4;

    assert_eq!(evaluate(&s3, &cfg, None).best_action, Action::Play(0));
    assert_eq!(evaluate(&s3, &cfg, Some(&model)).best_action, Action::Play(0));
    assert_eq!(beam_evaluate(&s3, &bcfg, Some(&model)).best_action, Action::Play(0));

    let mut s4 = new_state(&deck3, &[1.0; 4], 30, &mut rng, None, None, false);
    s4.set_lesson(Some(60), Some(120));
    s4.set_drinks(&[drinks["初星水"].clone(), drinks["烏龍茶"].clone()]);
    s4.hand = smallvec::smallvec![0, 1];
    s4.deck = smallvec::smallvec![2, 3, 4, 5];
    s4.known = 4;

    assert_eq!(evaluate(&s4, &cfg, None).best_action, Action::Play(0));
    assert_eq!(evaluate(&s4, &cfg, Some(&model)).best_action, Action::Play(0));
    assert_eq!(beam_evaluate(&s4, &bcfg, Some(&model)).best_action, Action::Play(0));
}

#[test]
fn lesson_zero_hp_price_skips_only_when_perfect_preserves_resources() {
    let model = make_score_greedy_distill_model();
    let cfg = SearchConfig {
        max_rollouts: Some(128),
        objective: Objective::Lesson,
        seed: 13,
        ..Default::default()
    };
    let beam = BeamConfig {
        max_rollouts: Some(128),
        objective: Objective::Lesson,
        mode: BeamMode::Pimc,
        seed: 13,
        ..Default::default()
    };
    let assert_choice = |state: &gk_exam::State, expected: Action| {
        for result in [
            evaluate(state, &cfg, None),
            evaluate(state, &cfg, Some(&model)),
            beam_evaluate(state, &beam, Some(&model)),
        ] {
            assert_eq!(result.best_action, expected, "{:?}", result.actions);
            let best = result.actions.iter().find(|a| a.action == expected).unwrap();
            for other in result.actions.iter().filter(|a| a.action != expected) {
                assert!(best.objective_value > other.objective_value, "{:?}", result.actions);
            }
        }
    };
    let mut rng = Rng::seed_from_u64(5);
    let deck = vec![
        mk_card("costly_hit", "センス", 5, vec![score_eff(50)]),
        mk_card("cheap_hit", "センス", 1, vec![score_eff(20)]),
        mk_card("blank", "センス", 0, vec![]),
        mk_card("blank", "センス", 0, vec![]),
        mk_card("blank", "センス", 0, vec![]),
    ];
    let mut s = new_state(&deck, &[1.0; 2], 15, &mut rng, Some(30), None, false);
    s.set_lesson(Some(10), Some(20));
    s.set_utility(Some(BattleUtility {
        hp_weight: 0.0,
        drink_weight: 200.0,
        drink_values: None,
        score_curve: ScoreCurve::Linear,
        clear_bonus: 0.0,
        lesson_eval: None,
    }));
    s.hand = smallvec::smallvec![0];
    s.deck = smallvec::smallvec![1, 2, 3];
    s.known = s.deck.len();
    // Skip +2 then spend 1 vs spend 5 now then receive the +2 early-finish refund.
    assert_choice(&s, Action::Rest);

    // If the next hit is equally expensive, take the guaranteed earlier PERFECT.
    s.hand = smallvec::smallvec![1];
    s.deck = smallvec::smallvec![0, 2, 3];
    s.stamina = s.max_stamina;
    s.genki = 5;
    assert_choice(&s, Action::Play(1));

    // Passive end-of-turn damage finishes at full HP either way. No play needed.
    s.impression = 20;
    assert_choice(&s, Action::Rest);
    s.impression = 0;
    s.genki = 0;
    s.stamina = 15;
    s.hand = smallvec::smallvec![0];
    s.deck = smallvec::smallvec![1, 2, 3, 4];
    s.known = 0;
    // With an unknown draw, skipping can miss the only cheap hit and fail.
    assert_eq!(evaluate(&s, &cfg, None).best_action, Action::Play(0));
    assert_eq!(evaluate(&s, &cfg, Some(&model)).best_action, Action::Play(0));

    // On the last turn a mere CLEAR from passive damage is no substitute for PERFECT.
    s.turn = s.max_turns;
    s.impression = 10;
    assert_choice(&s, Action::Play(0));
    s.impression = 0;
    s.set_lesson(Some(10), None);
    assert_choice(&s, Action::Play(0));
}

#[test]
fn score_curve_legend_midterm_and_final_exact_knots() {
    // 1. Legend Midterm exact knots (no fail cutoff)
    let mid0 = ScoreCurve::legend_midterm(0);
    let mid_knots = [
        (0_i64, 0.0_f64),
        (5_000, 550.0),
        (10_000, 1100.0),
        (15_000, 1500.0),
        (20_000, 1900.0),
        (25_000, 2150.0),
        (30_000, 2400.0),
        (30_200, 2401.6),
        (40_000, 2480.0),
        (50_000, 2510.0),
        (60_000, 2530.0),
        (200_000, 2670.0),
        (500_000, 2670.0),
    ];
    let mut prev = -1.0;
    for (sc, exp) in mid_knots {
        let got = mid0.eval(sc);
        assert!(
            (got - exp).abs() < 1e-9,
            "midterm({sc}): got={got} expected={exp}"
        );
        assert!(got >= prev, "midterm curve must be monotone non-decreasing at {sc}");
        prev = got;
    }

    // Check continuity across every Midterm segment boundary
    for knot in [10_000_i64, 20_000, 30_000, 40_000, 50_000, 60_000, 200_000] {
        let lo = mid0.eval(knot - 1);
        let at = mid0.eval(knot);
        let hi = mid0.eval(knot + 1);
        assert!(lo <= at && at <= hi);
        assert!((at - lo) <= 0.12 && (hi - at) <= 0.12);
    }

    // Fail cutoff: below fail_score uses fail_slope = 0.22; passing embeds pass continuation
    // (+4000) + 3rd/2nd/1st stat bonuses (+126 / +252 / +504) so passing strictly beats failing!
    let mid_fail = BattleUtility {
        hp_weight: 30.0,
        drink_weight: 150.0,
        drink_values: None,
        score_curve: ScoreCurve::legend_midterm(4_000),
        clear_bonus: 0.0,
        lesson_eval: None,
    };
    assert!((mid_fail.eval(3_000, 0, 0) - 660.0).abs() < 1e-9);
    // Crossing fail_score = 4,000 strictly beats failing at 3,999 (unlike old +504 bug).
    assert!(mid_fail.eval(4_000, 0, 0) > mid_fail.eval(3_999, 0, 0) + 3_000.0);
    // 1st > 2nd > 3rd stat bonus tiers (+126 -> +252 -> +504 above pass continuation)
    assert!((mid_fail.eval(4_000, 0, 0) - (440.0 + 4_000.0 + 126.0)).abs() < 1e-9);
    assert!((mid_fail.eval(30_200, 10, 2) - (2401.6 + 4_000.0 + 504.0 + 300.0 + 300.0)).abs() < 1e-9);

    // 2. Legend Final base exact knots (no rank bonuses)
    let fin_base = ScoreCurve::legend_final_base();
    let fin_knots = [
        (0_i64, 0.0_f64),
        (100_000, 1500.0),
        (300_000, 4500.0),
        (400_000, 5500.0),
        (500_000, 6500.0),
        (600_000, 7300.0),
        (1_000_000, 7700.0),
        (2_000_000, 8700.0),
        (5_000_000, 8700.0),
    ];
    let mut prev_f = -1.0;
    for (sc, exp) in fin_knots {
        let got = fin_base.eval(sc);
        assert!(
            (got - exp).abs() < 1e-9,
            "final_base({sc}): got={got} expected={exp}"
        );
        assert!(got >= prev_f, "final curve must be monotone non-decreasing at {sc}");
        prev_f = got;
    }

    // 3. Legend Final multi-tier rank cliffs (+752 / +1,404 / +2,708)
    let fin_tiers = ScoreCurve::legend_final_with_thresholds(120_000, 230_000, 350_000);
    assert!((fin_tiers.eval(119_999) - fin_base.eval(119_999)).abs() < 1e-6);
    assert!((fin_tiers.eval(120_000) - (fin_base.eval(120_000) + 752.0)).abs() < 1e-6);
    assert!((fin_tiers.eval(230_000) - (fin_base.eval(230_000) + 1_404.0)).abs() < 1e-6);
    assert!((fin_tiers.eval(350_000) - (fin_base.eval(350_000) + 2_708.0)).abs() < 1e-6);

    // Default legend_final() embeds real multi-tier rival cliffs (not dead fail_score: 0)
    let fin_def = ScoreCurve::legend_final();
    assert!((fin_def.eval(50_000) - fin_base.eval(50_000)).abs() < 1e-6);
    assert!((fin_def.eval(400_000) - (fin_base.eval(400_000) + 2_708.0)).abs() < 1e-6);
    assert!(fin_def.eval(200_000) > fin_base.eval(200_000) + 700.0);

    // Linear default preserves exact raw score + HP/drink weights
    let lin = BattleUtility::default();
    assert_eq!(lin.eval(12_345, 20, 2), 12_345.0);
}

#[test]
fn unified_lesson_utility_has_zero_overkill_and_allows_interior_drink_rescue() {
    use gk_exam::state::LessonUtility;

    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    let le = LessonUtility {
        eval_delta_clear: 955.5,    // 455 * 2.1
        eval_delta_perfect: 1680.0, // 800 * 2.1
        eval_fail_slope: 1.05,
        hp_free_cap: 14,
        hp_eval_below_cap: 4.0,
        hp_eval_above_cap: 0.0,
        default_drink_eval: 260.0,
        drink_exam_values: Vec::new(),
        refill_values: Vec::new(),
        drink_capacity: 3,
    };
    // 1. Zero marginal value for overkill past perfect_score=800
    assert!((le.eval_score(800, Some(455), Some(800)) - le.eval_score(1_025, Some(455), Some(800))).abs() < 1e-9);
    // Strictly increasing below perfect_score
    assert!(le.eval_score(800, Some(455), Some(800)) > le.eval_score(700, Some(455), Some(800)));
    assert!(le.eval_score(455, Some(455), Some(800)) > le.eval_score(454, Some(455), Some(800)) + 400.0);
    // Piecewise HP continuation: flat above hp_free_cap=14
    assert!((le.eval_hp(14) - 56.0).abs() < 1e-9);
    assert!((le.eval_hp(30) - 56.0).abs() < 1e-9);
    assert!((le.eval_hp(10) - 40.0).abs() < 1e-9);

    // 2. When Turn 1 already reaches PERFECT cleanly without drinking, unified E[Eval]
    // conserves drinks instead of burning them on Turn 1.
    let deck = vec![
        mk_card("big_hit", "センス", 2, vec![score_eff(500)]),
        mk_card("big_hit2", "センス", 2, vec![score_eff(500)]),
        mk_card("filler", "センス", 0, vec![score_eff(10)]),
    ];
    let mut rng = Rng::seed_from_u64(41);
    let mut s = new_state(&deck, &[1.0; 2], 25, &mut rng, Some(45), None, false);
    s.set_lesson(Some(455), Some(800));
    s.set_drinks(&[drinks["初星水"].clone()]);
    s.set_utility(Some(BattleUtility {
        hp_weight: le.hp_eval_below_cap,
        drink_weight: le.default_drink_eval,
        drink_values: Some(vec![300.0]),
        score_curve: ScoreCurve::Linear,
        clear_bonus: le.eval_delta_perfect,
        lesson_eval: Some(le.clone()),
    }));
    s.hand = smallvec::smallvec![0];
    s.deck = smallvec::smallvec![1, 2];
    s.known = 2;
    let cfg = SearchConfig {
        max_rollouts: Some(48),
        objective: Objective::Lesson,
        seed: 7,
        ..Default::default()
    };
    assert_eq!(
        evaluate(&s, &cfg, None).best_action,
        Action::Play(0),
        "must conserve 300-Eval drink when cards already hit PERFECT"
    );

    // 3. When overkill is the only difference after reaching PERFECT, Rest beats wasting HP.
    let mut s_done = s.clone();
    s_done.score = 855;
    s_done.stamina = 10; // below hp_free_cap=14
    s_done.turn = 2;
    s_done.hand = smallvec::smallvec![0];
    assert_eq!(
        evaluate(&s_done, &cfg, None).best_action,
        Action::Rest,
        "after PERFECT, must Rest to save HP instead of overkilling 855 -> 1355"
    );

    // 4. Interior drink rescue: 2-turn lesson where Turn 1 + Turn 2 cards alone score 450
    // (5 short of CLEAR=455 -> FAIL ~579 Eval), while using `初星水` (+10 score) inside the
    // Turn-2 rollout crosses CLEAR=460 (~1022 Eval >> 50 Eval drink cost).
    let clear_rescue_deck = vec![
        mk_card("hit_225", "センス", 2, vec![score_eff(225)]),
        mk_card("hit_225b", "センス", 2, vec![score_eff(225)]),
        mk_card("filler0", "センス", 0, vec![score_eff(0)]),
    ];
    let mut rng_c = Rng::seed_from_u64(101);
    let mut s_clear = new_state(&clear_rescue_deck, &[1.0; 2], 25, &mut rng_c, Some(45), None, false);
    s_clear.set_lesson(Some(455), Some(800));
    s_clear.set_drinks(&[drinks["初星水"].clone()]);
    let mut le_res = le.clone();
    le_res.default_drink_eval = 50.0;
    s_clear.set_utility(Some(BattleUtility {
        hp_weight: le_res.hp_eval_below_cap,
        drink_weight: le_res.default_drink_eval,
        drink_values: Some(vec![50.0]),
        score_curve: ScoreCurve::Linear,
        clear_bonus: le_res.eval_delta_perfect,
        lesson_eval: Some(le_res),
    }));
    s_clear.hand = smallvec::smallvec![0];
    s_clear.deck = smallvec::smallvec![1, 2];
    s_clear.known = 2;
    // `ActionStats.mean` reports raw score: Play(0) (225) + interior `初星水` (+10) + Play(1) (225)
    // = 460 (crosses CLEAR=455), whereas legacy non-unified suppresses interior drinks and stalls at 450.
    let res_clear = evaluate(&s_clear, &cfg, None);
    let play0_clear = res_clear
        .actions
        .iter()
        .find(|a| a.action == Action::Play(0))
        .expect("Play(0) must be evaluated")
        .mean;
    assert!(
        play0_clear >= 455.0,
        "unified T1 Play(0) rollout must rescue CLEAR (460) on T2 via interior drink, got {play0_clear:.1}"
    );
    let mut s_legacy = s_clear.clone();
    s_legacy.set_utility(Some(BattleUtility {
        hp_weight: 0.0,
        drink_weight: 50.0,
        drink_values: Some(vec![50.0]),
        score_curve: ScoreCurve::Linear,
        clear_bonus: 0.0,
        lesson_eval: None,
    }));
    let play0_legacy = evaluate(&s_legacy, &cfg, None)
        .actions
        .iter()
        .find(|a| a.action == Action::Play(0))
        .expect("Play(0) must be evaluated")
        .mean;
    assert!(
        play0_legacy < 455.0,
        "legacy non-unified lesson rollout suppresses interior drink (expected 450, got {play0_legacy:.1})"
    );
}

#[test]
fn midterm_utility_conserves_hp_and_drinks_past_30k_cliff_while_final_spends_all() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // Midterm scenario past the 30,000 knee (where marginal slope drops 6.25x to 0.008/pt):
    // Card 0 costs 6 HP and gives +200 score (+1.6 eval, -180 HP eval vs Rest +60 HP eval).
    // Drink 0 (初星水) gives +10 score (+0.08 eval, -150 drink eval).
    let costly_hit = mk_card("costly_200", "センス", 6, vec![score_eff(200)]);
    let filler = mk_card("filler_costly", "センス", 5, vec![score_eff(100)]);
    let deck = vec![costly_hit, filler.clone(), filler.clone(), filler];
    let mut rng = Rng::seed_from_u64(31);
    let mut base = new_state(&deck, &[1.0, 1.0, 1.0], 20, &mut rng, Some(30), None, false);
    base.turn = 2; // 2 turns left (T2..T3), tests both interior value() and terminal evaluation
    base.score = 32_000;
    base.hand = smallvec::smallvec![0, 1];
    base.deck = smallvec::smallvec![2, 3];
    base.known = 2;
    base.set_drinks(&[drinks["初星水"].clone()]);

    let midterm_util = BattleUtility {
        hp_weight: 30.0,
        drink_weight: 150.0,
        drink_values: None,
        score_curve: ScoreCurve::legend_midterm(4_000),
        clear_bonus: 504.0,
        lesson_eval: None,
    };
    let final_util = BattleUtility {
        hp_weight: 0.0,
        drink_weight: 0.0,
        drink_values: None,
        score_curve: ScoreCurve::legend_final(),
        clear_bonus: 0.0,
        lesson_eval: None,
    };

    // 1. Heuristic + Distilled + Beam search with Midterm utility conserve HP & drink (choose Rest)
    let mut s_mid = base.clone();
    s_mid.set_utility(Some(midterm_util.clone()));
    let cfg = SearchConfig {
        max_rollouts: Some(64),
        seed: 17,
        ..Default::default()
    };
    assert_eq!(
        choose_action(&s_mid, &cfg, None),
        Action::Rest,
        "midterm utility past 30k must rest to conserve HP & drink instead of spending HP for +200 score"
    );

    let model = make_score_greedy_distill_model();
    assert_eq!(
        choose_action(&s_mid, &cfg, Some(&model)),
        Action::Rest,
        "distilled search with midterm utility must conserve HP & drink past 30k"
    );

    let bcfg = BeamConfig {
        max_rollouts: Some(64),
        width: 16,
        depth: 4,
        seed: 17,
        ..Default::default()
    };
    assert_eq!(
        beam_evaluate(&s_mid, &bcfg, None).best_action,
        Action::Rest,
        "beam search with midterm utility must conserve HP & drink past 30k"
    );

    // Direct playout_with_policy returns BattleUtility::eval and keeps the drink & HP
    let mut s_play = s_mid.clone();
    let w_play = weights_for(&s_play);
    let mut prng = Rng::seed_from_u64(99);
    let play_u = playout_with_policy(
        &mut s_play,
        &mut prng,
        RolloutPolicy::Heuristic {
            weights: w_play,
            eps: 0.0,
            depth: 1,
        },
        None,
        None,
    );
    assert!(s_play.done);
    assert_eq!(s_play.remaining_drinks(), 1);
    assert!(s_play.stamina >= 20, "playout should conserve HP, got {}", s_play.stamina);
    assert!((play_u - terminal_utility(&s_play)).abs() < 1e-9);

    // 2. With utility = None (raw score) or Final utility (hp_weight = 0.0, drink_weight = 0.0),
    // search spends the P-drink / HP cards aggressively for higher raw score!
    let cfg_final = SearchConfig {
        max_rollouts: Some(64),
        seed: 17,
        ..Default::default()
    };
    assert_ne!(
        choose_action(&base, &cfg_final, None),
        Action::Rest,
        "utility = None should spend HP/drinks for raw exam score"
    );

    let mut s_fin = base.clone();
    s_fin.set_utility(Some(final_util));
    assert_ne!(
        choose_action(&s_fin, &cfg_final, None),
        Action::Rest,
        "final utility (hp_weight=0, drink_weight=0) should spend HP/drinks for score"
    );
    assert_ne!(
        choose_action(&s_fin, &cfg_final, Some(&model)),
        Action::Rest,
        "distilled search with final utility should spend HP/drinks for score"
    );
}

#[test]
fn lesson_and_deck_rollouts_respect_custom_battle_utility() {
    let deck = vec![
        mk_card("cheap_hit", "センス", 0, vec![score_eff(20)]),
        mk_card("costly_hit", "センス", 6, vec![score_eff(60)]),
    ];
    let mut rng = Rng::seed_from_u64(5);
    let mut s_default = new_state(&deck, &[1.0; 6], 20, &mut rng, Some(30), None, false);
    s_default.set_lesson(Some(40), Some(80));
    s_default.turn = 4;
    s_default.score = 80;
    s_default.stamina = 20;

    // Default (utility = None) uses LESSON_HP_WEIGHT = 10.0 and LESSON_DRINK_WEIGHT = 200.0
    // effective_end_hp = min(30, 20 + 2*2) = 24
    assert_eq!(lesson_effective_end_hp(&s_default), 24);
    let base_out = lesson_outcome(&s_default);

    // Custom utility overrides hp_weight and drink_weight on lesson stages
    let mut s_custom = s_default.clone();
    s_custom.set_utility(Some(BattleUtility {
        hp_weight: 50.0,
        drink_weight: 400.0,
        drink_values: None,
        score_curve: ScoreCurve::Linear,
        clear_bonus: 0.0,
        lesson_eval: None,
    }));
    let custom_out = lesson_outcome(&s_custom);
    // Difference is (50 - 10) * 24 = 960.0 (0 drinks)
    assert!(
        ((custom_out - base_out) - 960.0).abs() < 1e-9,
        "base={base_out} custom={custom_out}"
    );

    // rollout_decks_with_utility evaluates decks in 評価値 units
    let lib: BTreeMap<String, Card> = deck.iter().map(|c| (c.name.clone(), c.clone())).collect();
    let stage = StageSetup {
        mults: vec![1.0, 1.0, 1.0],
        turn_types: Vec::new(),
        stamina: 20,
        max_stamina: Some(30),
        extra_draw: 0,
        events: BTreeMap::new(),
        items: Vec::new(),
        type_counts: None,
        mult_by_type: [1.0, 1.0, 1.0],
    };
    let u = BattleUtility {
        hp_weight: 30.0,
        drink_weight: 150.0,
        drink_values: None,
        score_curve: ScoreCurve::legend_midterm(0),
        clear_bonus: 504.0,
        lesson_eval: None,
    };
    let rows_raw = rollout_decks(&lib, &[deck.clone()], &stage, 4, 42, true, 1, None);
    let rows_util = rollout_decks_with_utility(&lib, &[deck], &stage, 4, 42, true, 1, None, Some(&u));
    assert!(rows_util[0].mean > rows_raw[0].mean);
    assert!(rows_util[0].mean >= 504.0);
}

// ───────────── スキルカードサポート with the coupled keyed RNG (produce battles) ─────────────

fn upgrade_deck() -> (gk_exam::CardPool, Vec<gk_exam::CardId>) {
    let mut lib = BTreeMap::new();
    let mut deck = Vec::new();
    for (i, n) in ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l"].iter().enumerate() {
        let base = mk_card(n, "センス", 1, vec![score_eff(5 + i as i32)]);
        let up = mk_card(&format!("{n}+"), "センス", 1, vec![score_eff(20 + i as i32)]);
        lib.insert(base.name.clone(), base.clone());
        lib.insert(up.name.clone(), up);
        deck.push(base);
    }
    gk_exam::CardPool::build(&deck, &lib)
}

fn upgrade_stage() -> StageSetup {
    StageSetup {
        mults: vec![1.0; 8],
        turn_types: Vec::new(),
        stamina: 30,
        max_stamina: None,
        extra_draw: 0,
        events: BTreeMap::new(),
        items: Vec::new(),
        type_counts: None,
        mult_by_type: [1.0, 1.0, 1.0],
    }
}

fn upgraded_in_hand(s: &gk_exam::State) -> usize {
    s.hand.iter().filter(|&&i| s.card(i).name.ends_with('+')).count()
}

#[test]
fn opening_hand_rolls_support_upgrades() {
    let (pool, ids) = upgrade_deck();
    let pool = std::sync::Arc::new(pool);
    let sure = |key| gk_exam::SupportUpgrade { permil: 1000, turn_type: None, key };
    let ups = [sure(1), sure(2), sure(3)];
    for coupled in [true, false] {
        let (s, _) = gk_exam::build_keyed_state_with(pool.clone(), &ids, &upgrade_stage(), 9, coupled, |s| {
            s.set_support_upgrades(&ups)
        });
        assert!(s.hand.len() >= 3);
        // Three sure supports, one success each per turn: three upgraded cards in the opening hand.
        assert_eq!(upgraded_in_hand(&s), 3, "coupled={coupled}");
    }
    // Set after the deal (the old order), the opening hand never rolled.
    let (mut s, _) = gk_exam::build_keyed_state(pool, &ids, &upgrade_stage(), 9, true);
    s.set_support_upgrades(&ups);
    assert_eq!(upgraded_in_hand(&s), 0);
}

#[test]
fn coupled_draws_do_not_depend_on_support_upgrades() {
    let (pool, ids) = upgrade_deck();
    let pool = std::sync::Arc::new(pool);
    let base_names = |ups: &[gk_exam::SupportUpgrade], seed: u64| -> (Vec<Vec<String>>, usize) {
        let (mut s, mut rng) =
            gk_exam::build_keyed_state_with(pool.clone(), &ids, &upgrade_stage(), seed, true, |s| {
                s.set_support_upgrades(ups)
            });
        let mut hands = Vec::new();
        let mut upgraded = 0;
        while !s.done {
            let mut h: Vec<String> =
                s.hand.iter().map(|&i| s.card(i).name.trim_end_matches('+').to_string()).collect();
            h.sort();
            hands.push(h);
            upgraded += upgraded_in_hand(&s);
            gk_exam::step(&mut s, Action::Rest, &mut rng);
        }
        (hands, upgraded)
    };
    let sup = |permil, key| gk_exam::SupportUpgrade { permil, turn_type: None, key };
    let mut rolled = 0;
    for seed in 0..8u64 {
        let (none, n0) = base_names(&[], seed);
        let (one, _) = base_names(&[sup(400, 11)], seed);
        let (two, n2) = base_names(&[sup(400, 11), sup(600, 22)], seed);
        assert_eq!(n0, 0);
        rolled += n2;
        // Same deck, same seed: the same cards are dealt every turn whatever the supports.
        assert_eq!(none, one, "seed {seed}");
        assert_eq!(none, two, "seed {seed}");
    }
    assert!(rolled > 0, "upgrades happened");
    // A support's own rolls do not move when another support is added before it: support 22's
    // successes are keyed by its key, not by its position.
    let first = |ups: &[gk_exam::SupportUpgrade]| {
        let (s, _) = gk_exam::build_keyed_state_with(pool.clone(), &ids, &upgrade_stage(), 3, true, |s| {
            s.set_support_upgrades(ups)
        });
        s.hand.iter().map(|&i| s.card(i).name.clone()).collect::<Vec<_>>()
    };
    let only = first(&[sup(1000, 22)]);
    let never_then = first(&[sup(0, 11), sup(1000, 22)]);
    assert_eq!(only, never_then);
}

// ───────────── Wave 10A: hoisted workspace, terminal shortcut & adaptive race ─────────────

fn assert_search_result_bit_exact(expected: &gk_exam::SearchResult, actual: &gk_exam::SearchResult) {
    assert_eq!(expected.objective, actual.objective);
    assert_eq!(expected.best_action, actual.best_action);
    assert_eq!(expected.total_rollouts, actual.total_rollouts);
    assert_eq!(expected.actions.len(), actual.actions.len());
    for (ea, aa) in expected.actions.iter().zip(&actual.actions) {
        assert_eq!(ea.action, aa.action);
        assert_eq!(ea.mean.to_bits(), aa.mean.to_bits(), "mean mismatch on {:?}", ea.action);
        assert_eq!(ea.rollouts, aa.rollouts);
        assert_eq!(
            ea.p_reach.map(f64::to_bits),
            aa.p_reach.map(f64::to_bits),
            "p_reach mismatch on {:?}",
            ea.action
        );
        assert_eq!(
            ea.objective_value.to_bits(),
            aa.objective_value.to_bits(),
            "objective_value mismatch on {:?}",
            ea.action
        );
        assert_eq!(ea.best_choices, aa.best_choices);
        assert_eq!(ea.samples.len(), aa.samples.len());
        for (es, as_) in ea.samples.iter().zip(&aa.samples) {
            assert_eq!(es.to_bits(), as_.to_bits());
        }
        assert_eq!(ea.traces, aa.traces);
    }
    assert_eq!(expected.variants.len(), actual.variants.len());
    for (ev, av) in expected.variants.iter().zip(&actual.variants) {
        assert_eq!(ev.action, av.action);
        assert_eq!(ev.forced, av.forced);
        assert_eq!(ev.mean.to_bits(), av.mean.to_bits());
        assert_eq!(ev.rollouts, av.rollouts);
        assert_eq!(ev.objective_value.to_bits(), av.objective_value.to_bits());
        assert_eq!(ev.samples.len(), av.samples.len());
        for (es, as_) in ev.samples.iter().zip(&av.samples) {
            assert_eq!(es.to_bits(), as_.to_bits());
        }
    }
}

#[test]
fn search_workspace_and_evaluate_with_pool_map_are_bit_exact_across_battle() {
    use gk_exam::{
        AdaptiveRaceConfig, DistillScratch, ExamRng, SearchWorkspace, evaluate_with_options,
        evaluate_with_pool_map,
    };

    // Build a >256-card library so deck-compact proj_local is exercised end-to-end.
    let mut lib = BTreeMap::new();
    for i in 0..320 {
        let c = mk_card(&format!("filler_{i:03}"), "センス", 1, vec![score_eff(5 + (i % 7))]);
        lib.insert(c.name.clone(), c);
    }
    let deck_cards = vec![
        mk_card("strike_a", "センス", 2, vec![score_eff(28)]),
        mk_card("strike_b", "センス", 1, vec![score_eff(16)]),
        mk_card("focus_up", "センス", 1, vec![gain_eff(Resource::Focus, 3.0)]),
        mk_card("good_up", "センス", 1, vec![gain_eff(Resource::Good, 3.0)]),
        mk_card("draw_one", "センス", 1, vec![Effect::Draw { n: 1 }, score_eff(8)]),
        mk_card("strike_c", "センス", 2, vec![score_eff(22)]),
        mk_card("genki_up", "センス", 0, vec![gain_eff(Resource::Genki, 6.0)]),
        mk_card("strike_d", "センス", 1, vec![score_eff(14)]),
    ];
    for c in &deck_cards {
        lib.insert(c.name.clone(), c.clone());
    }

    let mut vocab_names = vec!["?".to_string()];
    for c in &deck_cards {
        vocab_names.push(c.name.clone());
    }
    let nv = vocab_names.len();
    let emb_dim = 16usize;
    let h1 = 128usize;
    let h2 = 64usize;
    let nin = N_DENSE + 3 * emb_dim;
    let mut prng = Rng::seed_from_u64(0x10a_5eed);
    let mut next_w = || ((prng.next_u64() % 1000) as f32 / 1000.0 - 0.5) * 0.2;
    let model = DistillModel::from_raw_arrays(
        vocab_names,
        &(0..nv * emb_dim).map(|_| next_w()).collect::<Vec<_>>(),
        nv,
        emb_dim,
        &(0..nin * h1).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h1).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h1 * h2).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h2).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h2).map(|_| next_w()).collect::<Vec<_>>(),
        0.05,
        &vec![0.0; N_DENSE],
        &vec![1.0; N_DENSE],
        0.0,
        100.0,
        N_DENSE,
        h1,
        h2,
        true,
    )
    .expect("build synthetic 128x64 model");
    let mut rng = Rng::seed_from_u64(1337);
    let mut s = new_state(
        &deck_cards,
        &[1.0, 1.2, 1.5, 2.0, 2.5, 3.0],
        30,
        &mut rng,
        Some(30),
        Some(&lib),
        true,
    );
    assert!(s.pool.len() > 256);

    let mut ws = SearchWorkspace::for_state(&s, Some(&model));
    assert!(ws.pool_map().is_some_and(|m| m.has_proj_local()));
    let hoisted_map = model.map_pool_for_state(&s);
    let mut hoisted_scratch = DistillScratch::new(&model);

    let mut step_rng = Rng::seed_from_u64(9001);
    let mut decisions = 0usize;
    while !s.done {
        let cfg = SearchConfig {
            budget_s: 0.0,
            max_rollouts: Some(32),
            objective: Objective::Mean,
            workers: 1,
            seed: 500 + decisions as u64,
            collect_traces: true,
            ..Default::default()
        };
        let r_base = evaluate(&s, &cfg, Some(&model));
        let r_ws = ws.evaluate(&s, &cfg, Some(&model));
        let r_map = evaluate_with_pool_map(
            &s,
            &cfg,
            Some(&model),
            Some(&hoisted_map),
            Some(&mut hoisted_scratch),
        );
        let r_opt_off = evaluate_with_options(
            &s,
            &cfg,
            Some(&model),
            Some(&hoisted_map),
            Some(&mut hoisted_scratch),
            AdaptiveRaceConfig::default(),
        );
        assert_search_result_bit_exact(&r_base, &r_ws);
        assert_search_result_bit_exact(&r_base, &r_map);
        assert_search_result_bit_exact(&r_base, &r_opt_off);

        // Also check heuristic mode via SearchWorkspace
        let mut ws_heur = SearchWorkspace::new(None);
        let h_base = evaluate(&s, &cfg, None);
        let h_ws = ws_heur.evaluate(&s, &cfg, None);
        assert_search_result_bit_exact(&h_base, &h_ws);

        gk_exam::step(&mut s, r_base.best_action, &mut step_rng);
        decisions += 1;
    }
    assert!(decisions >= 4, "expected multi-turn battle, got {decisions} decisions");
}

#[test]
fn deterministic_terminal_shortcut_is_bit_exact_and_skips_stochastic_actions() {
    use gk_exam::apply;

    // 1. Last turn of exam: all deterministic scoring cards + Rest finish immediately.
    let deck = vec![
        mk_card("big_hit", "センス", 2, vec![score_eff(60)]),
        mk_card("mid_hit", "センス", 1, vec![score_eff(30)]),
        mk_card("low_hit", "センス", 0, vec![score_eff(10)]),
        mk_card("filler_1", "センス", 1, vec![score_eff(5)]),
        mk_card("filler_2", "センス", 1, vec![score_eff(5)]),
    ];
    let mut rng = Rng::seed_from_u64(11);
    let mut s_last = new_state(&deck, &[2.0], 20, &mut rng, Some(20), None, false);
    // Pin big_hit, mid_hit, low_hit in hand with filler_1, filler_2 in hidden deck.
    s_last.hand.clear();
    s_last.deck.clear();
    for i in 0..3 {
        s_last.hand.push(i);
    }
    for i in 3..5 {
        s_last.deck.push(i);
    }
    s_last.turn = 1;
    s_last.plays_left = 1;
    assert_eq!(s_last.turn, 1);
    assert_eq!(s_last.max_turns, 1);
    let cfg = SearchConfig {
        budget_s: 0.0,
        max_rollouts: Some(32),
        objective: Objective::Mean,
        workers: 1,
        seed: 77,
        collect_traces: true,
        ..Default::default()
    };
    let res = evaluate(&s_last, &cfg, None);
    // Verify exact action score matches direct single-world apply + end_turn for every action
    for astat in &res.actions {
        let mut c = s_last.clone();
        let mut r = Rng::seed_from_u64(999);
        apply(&mut c, astat.action, &mut r);
        gk_exam::end_turn(&mut c, &mut r);
        assert!(c.done);
        let exact = c.score as f64;
        assert!(astat.rollouts > 0);
        for &sm in &astat.samples {
            assert_eq!(sm.to_bits(), exact.to_bits());
        }
        assert_eq!(astat.traces.len(), astat.rollouts);
        for tr in &astat.traces {
            assert_eq!(tr, &vec![c.score]);
        }
    }
    let best_card_name = match res.best_action {
        Action::Play(i) => s_last.card(i).name.clone(),
        other => panic!("expected Play, got {other:?}"),
    };
    assert_eq!(best_card_name, "big_hit");

    // 2. Time-budgeted tied deterministic terminal state exits immediately without spinning.
    let tied_deck = vec![
        mk_card("tie_a", "センス", 1, vec![score_eff(25)]),
        mk_card("tie_b", "センス", 1, vec![score_eff(25)]),
        mk_card("tie_c", "センス", 1, vec![score_eff(25)]),
    ];
    let mut trng = Rng::seed_from_u64(5);
    let s_tied = new_state(&tied_deck, &[1.0], 20, &mut trng, Some(20), None, true);
    let t0 = std::time::Instant::now();
    let res_tied = evaluate(
        &s_tied,
        &SearchConfig {
            budget_s: 0.5,
            max_rollouts: None,
            workers: 1,
            seed: 1,
            collect_traces: false,
            ..Default::default()
        },
        None,
    );
    let elapsed = t0.elapsed();
    assert!(
        elapsed.as_millis() < 200,
        "tied deterministic terminal state should exit early, took {elapsed:?}"
    );
    assert!(res_tied.total_rollouts <= 64);

    // 3. Lesson state: one card hits perfect immediately (c.done = true mid-battle), others continue.
    let lesson_deck = vec![
        mk_card("finisher", "センス", 1, vec![score_eff(100)]),
        mk_card("weak", "センス", 1, vec![score_eff(5)]),
        mk_card("weak2", "センス", 1, vec![score_eff(5)]),
        mk_card("weak3", "センス", 1, vec![score_eff(5)]),
    ];
    let mut lrng = Rng::seed_from_u64(3);
    let mut s_lesson = new_state(&lesson_deck, &[1.0; 5], 20, &mut lrng, Some(25), None, true);
    s_lesson.set_lesson(Some(50), Some(100));
    let lres = evaluate(&s_lesson, &cfg, None);
    if let Some(&fin_inst) = s_lesson.hand.iter().find(|&&i| s_lesson.card(i).name == "finisher") {
        assert_eq!(lres.best_action, Action::Play(fin_inst));
        let fstat = lres.action(Action::Play(fin_inst)).unwrap();
        assert!(fstat.rollouts > 0);
        // Immediate lesson perfect finishes during apply so playout records 0 end-of-turn traces.
        assert!(fstat.traces.is_empty());
        assert!(fstat.samples.iter().all(|&v| v == 100.0));
    }

    // 4. Stochastic terminal action on last turn (play_gen_upgraded consumes RNG):
    // must NOT be falsely cached to round-0's value!
    let mut lib = BTreeMap::new();
    for score_v in [10, 40, 80, 120, 200] {
        let c = mk_card(&format!("gen_{score_v}+"), "センス", 0, vec![score_eff(score_v)]);
        lib.insert(c.name.clone(), c);
    }
    let stoch_card = mk_card(
        "random_finisher",
        "センス",
        0,
        vec![Effect::Zone {
            op: "play_gen_upgraded".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
    );
    let fixed_card = mk_card("fixed_hit", "センス", 0, vec![score_eff(50)]);
    let stoch_deck = vec![stoch_card.clone(), fixed_card.clone()];
    lib.insert(stoch_card.name.clone(), stoch_card);
    lib.insert(fixed_card.name.clone(), fixed_card);
    let mut srng = Rng::seed_from_u64(21);
    let s_stoch = new_state(&stoch_deck, &[1.0], 20, &mut srng, Some(20), Some(&lib), true);
    let sres = evaluate(
        &s_stoch,
        &SearchConfig {
            budget_s: 0.0,
            max_rollouts: Some(48),
            elim0: 100, // keep all candidates alive so stochastic card gets many samples
            workers: 1,
            seed: 42,
            collect_traces: false,
            ..Default::default()
        },
        None,
    );
    let stoch_inst = *s_stoch
        .hand
        .iter()
        .find(|&&i| s_stoch.card(i).name == "random_finisher")
        .unwrap();
    let stoch_samples = &sres.action(Action::Play(stoch_inst)).unwrap().samples;
    assert!(stoch_samples.len() >= 10);
    let first_sample = stoch_samples[0];
    assert!(
        stoch_samples.iter().any(|&v| v != first_sample),
        "stochastic terminal action must vary across worlds (not cached): {stoch_samples:?}"
    );
}

#[test]
fn adaptive_race_config_formula_and_early_elimination() {
    use gk_exam::{AdaptiveRaceConfig, SearchWorkspace};

    // 1. Default is OFF -> exact passthrough.
    let off = AdaptiveRaceConfig::default();
    assert!(!off.auto_elim0);
    assert!(!off.adaptive_rollouts);
    assert_eq!(off.resolve(Some(32), 8, 2, 1), (Some(32), 8));
    assert_eq!(off.resolve(None, 8, 2, 1), (None, 8));

    // 2. auto_elim0 clamps elim0 to 4 iff effective max_rollouts <= 48.
    let elim_only = AdaptiveRaceConfig {
        auto_elim0: true,
        adaptive_rollouts: false,
    };
    assert_eq!(elim_only.resolve(Some(32), 8, 5, 6), (Some(32), 4));
    assert_eq!(elim_only.resolve(Some(48), 8, 5, 6), (Some(48), 4));
    assert_eq!(elim_only.resolve(Some(49), 8, 5, 6), (Some(49), 8));
    assert_eq!(elim_only.resolve(Some(32), 2, 5, 6), (Some(32), 2));
    assert_eq!(elim_only.resolve(None, 8, 5, 6), (None, 8));

    // 3. adaptive_rollouts formula: (base * acts / 5).clamp(12.min(base), base), halved on turns_left <= 2.
    let both = AdaptiveRaceConfig::enabled();
    assert_eq!(both.resolve(Some(32), 8, 5, 6), (Some(32), 4));
    assert_eq!(both.resolve(Some(32), 8, 8, 6), (Some(32), 4));
    assert_eq!(both.resolve(Some(32), 8, 3, 6), (Some(19), 4)); // 32 * 3 / 5 = 19
    assert_eq!(both.resolve(Some(32), 8, 2, 6), (Some(12), 4)); // clamp(12, 32)
    assert_eq!(both.resolve(Some(32), 8, 5, 2), (Some(16), 4)); // halved at turns_left <= 2
    assert_eq!(both.resolve(Some(32), 8, 2, 1), (Some(6), 4));  // 12 / 2 = 6
    assert_eq!(both.resolve(Some(8), 8, 2, 5), (Some(8), 4));   // base < 12 does not panic
    assert_eq!(both.resolve(Some(8), 8, 2, 2), (Some(4), 4));
    assert_eq!(both.resolve(Some(100), 8, 2, 5), (Some(40), 4)); // 40 <= 48 triggers auto_elim0

    // 4. Live search at max_rollouts = 32 with 5 legal actions (4 cards + Rest):
    // default elim0 = 8 never eliminates (5 * 7 = 35 >= 32, stops at 7 rounds < 8),
    // whereas auto_elim0 = true (elim0 = 4) eliminates dominated actions at round 4!
    let deck = vec![
        mk_card("best_card", "センス", 1, vec![score_eff(80)]),
        mk_card("weak_a", "センス", 1, vec![score_eff(5)]),
        mk_card("weak_b", "センス", 1, vec![score_eff(5)]),
        mk_card("weak_c", "センス", 1, vec![score_eff(5)]),
        mk_card("deck_fill_1", "センス", 1, vec![score_eff(10)]),
        mk_card("deck_fill_2", "センス", 1, vec![score_eff(10)]),
    ];
    let mut rng = Rng::seed_from_u64(19);
    let mut s = new_state(&deck, &[1.0; 6], 30, &mut rng, Some(30), None, false);
    // Pin a 4-card hand so acts.len() == 5 (4 plays + Rest)
    s.hand.clear();
    s.deck.clear();
    for i in 0..4 {
        s.hand.push(i);
    }
    for i in 4..6 {
        s.deck.push(i);
    }
    s.turn = 1;
    s.plays_left = 1;
    assert_eq!(legal_actions(&s).len(), 5);

    let cfg = SearchConfig {
        budget_s: 0.0,
        max_rollouts: Some(32),
        workers: 1,
        seed: 123,
        collect_traces: false,
        ..Default::default()
    };
    let r_default = evaluate(&s, &cfg, None);
    let mut ws_auto = SearchWorkspace::new(None).with_adaptive(elim_only);
    let r_auto = ws_auto.evaluate(&s, &cfg, None);

    assert_eq!(r_default.best_action, r_auto.best_action);
    // Under default elim0=8, all 5 actions run all 7 rounds (35 rollouts total, 7 each).
    assert_eq!(r_default.total_rollouts, 35);
    assert!(r_default.actions.iter().all(|a| a.rollouts == 7));
    // Under auto_elim0 (elim0=4), dominated actions are eliminated at round 4 -> strictly fewer rollouts!
    assert!(
        r_auto.total_rollouts < r_default.total_rollouts,
        "auto_elim0 should eliminate early at max_rollouts=32: auto={} vs default={}",
        r_auto.total_rollouts,
        r_default.total_rollouts
    );
    assert!(
        r_auto.actions.iter().any(|a| a.rollouts == 4),
        "expected dominated actions pruned at round 4, got {:?}",
        r_auto.actions.iter().map(|a| a.rollouts).collect::<Vec<_>>()
    );

    // 5. Adaptive rollout cap halves budget on turns_left <= 2
    let mut s_late = s.clone();
    s_late.turn = 5; // turns_left = 6 - 5 + 1 = 2
    assert_eq!(s_late.turns_left(), 2);
    let mut ws_adapt = SearchWorkspace::new(None).with_adaptive(both);
    let r_late_base = evaluate(&s_late, &cfg, None);
    let r_late_adapt = ws_adapt.evaluate(&s_late, &cfg, None);
    assert!(
        r_late_adapt.total_rollouts < r_late_base.total_rollouts,
        "adaptive_rollouts should halve cap on turns_left <= 2: adapt={} vs base={}",
        r_late_adapt.total_rollouts,
        r_late_base.total_rollouts
    );
}

#[test]
fn search_workspace_rejects_stale_cache_across_equal_length_distinct_pools() {
    use std::sync::Arc;
    use gk_exam::{CardPool, ExamRng, SearchWorkspace};

    let vocab_names = vec![
        "card_a".to_string(),
        "card_b".to_string(),
        "card_c".to_string(),
        "card_d".to_string(),
        "card_e".to_string(),
        "card_f".to_string(),
    ];
    let mut full_vocab = vec!["?".to_string()];
    full_vocab.extend(vocab_names.iter().cloned());
    let nv = full_vocab.len();
    let emb_dim = 16usize;
    let h1 = 128usize;
    let h2 = 64usize;
    let nin = N_DENSE + 3 * emb_dim;
    let mut prng = Rng::seed_from_u64(0x57a1e_cace);
    let mut next_w = || ((prng.next_u64() % 1000) as f32 / 1000.0 - 0.5) * 0.2;
    let model = DistillModel::from_raw_arrays(
        full_vocab,
        &(0..nv * emb_dim).map(|_| next_w()).collect::<Vec<_>>(),
        nv,
        emb_dim,
        &(0..nin * h1).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h1).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h1 * h2).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h2).map(|_| next_w()).collect::<Vec<_>>(),
        &(0..h2).map(|_| next_w()).collect::<Vec<_>>(),
        0.05,
        &vec![0.0; N_DENSE],
        &vec![1.0; N_DENSE],
        0.0,
        100.0,
        N_DENSE,
        h1,
        h2,
        true,
    )
    .expect("build synthetic 128x64 model");

    let cfg = SearchConfig {
        budget_s: 0.0,
        max_rollouts: Some(12),
        workers: 1,
        seed: 77,
        collect_traces: false,
        ..Default::default()
    };

    // 1. Small distinct pools of equal length (<= 256 cards)
    let deck1 = vec![
        mk_card(&vocab_names[0], "センス", 1, vec![score_eff(25)]),
        mk_card(&vocab_names[1], "センス", 1, vec![score_eff(10)]),
        mk_card(&vocab_names[2], "センス", 1, vec![score_eff(15)]),
    ];
    let deck2 = vec![
        mk_card(&vocab_names[3], "センス", 1, vec![score_eff(10)]),
        mk_card(&vocab_names[4], "センス", 1, vec![score_eff(45)]),
        mk_card(&vocab_names[5], "センス", 1, vec![score_eff(15)]),
    ];
    let mut rng1 = Rng::seed_from_u64(901);
    let mut rng2 = Rng::seed_from_u64(902);
    let mut s1 = new_state(&deck1, &[1.0; 6], 30, &mut rng1, Some(30), None, true);
    let mut s2 = new_state(&deck2, &[1.0; 6], 30, &mut rng2, Some(30), None, true);
    assert_eq!(s1.pool.len(), s2.pool.len());
    assert_ne!(s1.pool.pool_id(), s2.pool.pool_id());

    let mut ws = SearchWorkspace::new(Some(&model));
    let ws1 = ws.evaluate(&s1, &cfg, Some(&model));
    let ws2 = ws.evaluate(&s2, &cfg, Some(&model));
    let fresh1 = evaluate(&s1, &cfg, Some(&model));
    let fresh2 = evaluate(&s2, &cfg, Some(&model));
    assert_ne!(fresh1.actions[0].mean.to_bits(), fresh2.actions[0].mean.to_bits());
    assert_eq!(ws1.best_action, fresh1.best_action);
    assert_eq!(ws1.actions.len(), fresh1.actions.len());
    for (a, b) in ws1.actions.iter().zip(&fresh1.actions) {
        assert_eq!(a.mean.to_bits(), b.mean.to_bits());
    }
    assert_eq!(ws2.best_action, fresh2.best_action);
    for (a, b) in ws2.actions.iter().zip(&fresh2.actions) {
        assert_eq!(a.mean.to_bits(), b.mean.to_bits());
    }

    // 2. Large (> 256) extended pools of equal length with distinct custom cards
    let mut lib = BTreeMap::new();
    for i in 0..270 {
        let name = if i < vocab_names.len() {
            vocab_names[i].clone()
        } else {
            format!("大域カード_{i}")
        };
        lib.insert(name.clone(), mk_card(&name, "センス", 1, vec![score_eff(10)]));
    }
    let base_pool = CardPool::from_lib(&lib);
    let c1 = mk_card(&vocab_names[0], "センス", 0, vec![score_eff(60)]);
    let c2 = mk_card(&vocab_names[4], "センス", 0, vec![score_eff(75)]);
    let (p1, ids1) = base_pool.extend_from_base_with_ids(&[c1, lib[&vocab_names[1]].clone(), lib[&vocab_names[2]].clone()]);
    let (p2, ids2) = base_pool.extend_from_base_with_ids(&[c2, lib[&vocab_names[3]].clone(), lib[&vocab_names[5]].clone()]);
    assert_eq!(p1.len(), p2.len());
    assert_ne!(p1.pool_id(), p2.pool_id());
    s1.pool = Arc::new(p1);
    s1.cards = ids1.iter().copied().collect();
    s2.pool = Arc::new(p2);
    s2.cards = ids2.iter().copied().collect();
    s1.hand = vec![0, 1].into();
    s1.deck = vec![2].into();
    s1.discard.clear();
    s2.hand = vec![0, 1].into();
    s2.deck = vec![2].into();
    s2.discard.clear();

    let mut ws_large = SearchWorkspace::new(Some(&model));
    let wsl1 = ws_large.evaluate(&s1, &cfg, Some(&model));
    let wsl2 = ws_large.evaluate(&s2, &cfg, Some(&model));
    let fl1 = evaluate(&s1, &cfg, Some(&model));
    let fl2 = evaluate(&s2, &cfg, Some(&model));
    assert_ne!(fl1.actions[0].mean.to_bits(), fl2.actions[0].mean.to_bits());
    for (a, b) in wsl1.actions.iter().zip(&fl1.actions) {
        assert_eq!(a.mean.to_bits(), b.mean.to_bits());
    }
    for (a, b) in wsl2.actions.iter().zip(&fl2.actions) {
        assert_eq!(a.mean.to_bits(), b.mean.to_bits());
    }
}

#[test]
fn lesson_outcome_perfect_safety_margin_beats_borderline_skip_hp_tiebreak() {
    use gk_exam::{BattleUtility, lesson_perfect_safety_margin};
    use gk_exam::state::LessonUtility;

    assert!((lesson_perfect_safety_margin(550) - 16.5).abs() < 1e-9);
    assert!((lesson_perfect_safety_margin(180) - 15.0).abs() < 1e-9);

    let deck = vec![mk_card("ファンサの基本+", "ロジック", 0, vec![score_eff(64)])];
    let mut rng = Rng::seed_from_u64(42);
    let mut base = new_state(&deck, &[1.0; 9], 45, &mut rng, None, None, true);
    base.set_lesson(Some(280), Some(550));
    base.turn = 9;
    base.done = true;

    // Unified LessonUtility mirroring Live Run #5 W14 Da SP (hp_free_cap = 16, hp_eval_above_cap = 0.0).
    let unified = BattleUtility {
        hp_weight: 1.75,
        drink_weight: 260.0,
        clear_bonus: 1712.752,
        lesson_eval: Some(LessonUtility {
            eval_delta_clear: 870.352,
            eval_delta_perfect: 1712.752,
            eval_fail_slope: 1.5612,
            hp_free_cap: 16,
            hp_eval_below_cap: 1.75,
            hp_eval_above_cap: 0.0,
            default_drink_eval: 260.0,
            drink_exam_values: vec![129.72, 129.72],
            refill_values: vec![90.08, 24.88],
            drink_capacity: 3,
        }),
        ..Default::default()
    };

    // 1. Unified mode: borderline SKIP (553, HP 45) must lose to clean card play (617, HP 44).
    let mut skip_borderline = base.clone();
    skip_borderline.set_utility(Some(unified.clone()));
    skip_borderline.score = 553;
    skip_borderline.stamina = 45;
    skip_borderline.cards_used = 11;

    let mut play_clean = base.clone();
    play_clean.set_utility(Some(unified.clone()));
    play_clean.score = 617;
    play_clean.stamina = 44;
    play_clean.cards_used = 12;

    assert!(
        lesson_outcome(&play_clean) > lesson_outcome(&skip_borderline),
        "clean PERFECT (617, HP 44) must beat borderline SKIP (553, HP 45): play={} vs skip={}",
        lesson_outcome(&play_clean),
        lesson_outcome(&skip_borderline)
    );

    // 2. Unified mode: once SKIP has comfortable cushion (>= 550 + 16.5 = 566.5), higher-HP SKIP (580, HP 45)
    //    must still win the HP tie-break over card play (617, HP 44).
    let mut skip_cushioned = skip_borderline.clone();
    skip_cushioned.score = 580;
    assert!(
        lesson_outcome(&skip_cushioned) > lesson_outcome(&play_clean),
        "cushioned SKIP (580, HP 45) must win HP tie-break over card play (617, HP 44): skip={} vs play={}",
        lesson_outcome(&skip_cushioned),
        lesson_outcome(&play_clean)
    );

    // 3. Non-final turn (turn < max_turns): remaining turns already provide a recovery net,
    //    so higher-HP early PERFECT (553, HP 45) still beats overkill (617, HP 44).
    let mut early_borderline = skip_borderline.clone();
    early_borderline.turn = 6;
    let mut early_overkill = play_clean.clone();
    early_overkill.turn = 6;
    assert!(
        lesson_outcome(&early_borderline) > lesson_outcome(&early_overkill),
        "non-final-turn PERFECT (553, HP 45) must keep HP tie-break over overkill (617, HP 44)"
    );

    // 4. End-to-end search on final turn T9/9:
    //    - With impression=54 (EOT +108 -> SKIP=553 vs card=617), search picks the card.
    //    - With impression=68 (EOT +136 -> SKIP=581 vs card=645), search picks SKIP (Rest) for +1 HP.
    let mut s_t9 = new_state(&deck, &[1.0; 9], 45, &mut rng, None, None, false);
    s_t9.set_lesson(Some(280), Some(550));
    s_t9.set_utility(Some(unified));
    s_t9.turn = 9;
    s_t9.score = 445;
    s_t9.stamina = 44;
    s_t9.cards_used = 11;
    s_t9.plays_left = 1;
    s_t9.hand = smallvec::smallvec![0];
    s_t9.deck.clear();
    s_t9.pct.push(gk_exam::PctEntry {
        kind: gk_exam::PctKind::BoostImpression,
        value: 100.0,
        turns: None,
        fresh: false,
    });
    let cfg = SearchConfig {
        max_rollouts: Some(16),
        objective: Objective::Lesson,
        seed: 7,
        ..Default::default()
    };

    let mut s_borderline = s_t9.clone();
    s_borderline.impression = 54; // SKIP -> 445 + 108 = 553 (borderline); Play(0) -> 445 + 64 + 108 = 617
    assert_eq!(
        evaluate(&s_borderline, &cfg, None).best_action,
        Action::Play(0),
        "final-turn search must play card (617) over borderline SKIP (553)"
    );

    let mut s_cushioned = s_t9;
    s_cushioned.impression = 68; // SKIP -> 445 + 136 = 581 (cushioned); Play(0) -> 445 + 64 + 136 = 645
    assert_eq!(
        evaluate(&s_cushioned, &cfg, None).best_action,
        Action::Rest,
        "final-turn search must still pick SKIP (581, HP 45) once safely above perfect_score + margin"
    );
}

#[test]
fn wave49a_plan_parameterized_sense_heuristics_and_expiry_rules() {
    use gk_exam::{DelayedEntry, PctEntry, RepeatEntry, TriggerEntry};
    use gk_rules::{TriggerData, TriggerEvent};
    use std::sync::Arc;

    // 1. Plan isolation: Logic keeps all new Sense-only PlanWeights fields at 0.0.
    let wl = PlanWeights::logic();
    assert_eq!(wl.trig_extra_play, 0.0);
    assert_eq!(wl.trig_draw, 0.0);
    assert_eq!(wl.delayed_extra_play, 0.0);
    assert_eq!(wl.delayed_gain_good, 0.0);
    assert_eq!(wl.pct_add_good, 0.0);
    assert_eq!(wl.pct_gain_good, 0.0);
    assert_eq!(wl.pct_boost_sense, 0.0);

    // 1b. Logic override hook isolates Sense and Anomaly bit-exact.
    let sense_before = PlanWeights::for_plan("センス");
    let anomaly_before = PlanWeights::for_plan("アノマリー");
    let mut custom_logic = PlanWeights::logic();
    custom_logic.turn_val = 77.7;
    gk_exam::set_logic_weights_override(Some(custom_logic));
    assert_eq!(PlanWeights::for_plan("ロジック"), custom_logic);
    assert_eq!(PlanWeights::for_plan("logic"), custom_logic);
    assert_eq!(PlanWeights::for_plan("センス"), sense_before);
    assert_eq!(PlanWeights::for_plan("アノマリー"), anomaly_before);
    gk_exam::set_logic_weights_override(None);
    assert_eq!(PlanWeights::for_plan("ロジック"), PlanWeights::logic());

    let ws = PlanWeights::sense();
    assert!(ws.trig_extra_play > 0.0);
    assert!(ws.trig_draw > 0.0);
    assert!(ws.delayed_extra_play > 0.0);
    assert!(ws.delayed_gain_good > 0.0);
    assert!(ws.pct_add_good > 0.0);
    assert!(ws.pct_gain_good > 0.0);
    assert!(ws.pct_boost_sense > 0.0);

    let deck = make_sense_deck();
    let mut rng = Rng::seed_from_u64(42);
    let mut base = new_state(&deck, &[2.0, 2.0, 4.0, 6.0, 10.0], 30, &mut rng, None, None, true);
    base.turn = 2;
    base.turn_over = false;
    base.focus = 10;
    base.good = 6;
    base.stamina = 20;

    // 2. Trigger ExtraPlay/Draw valued on Sense, zero on Logic.
    let mut s_trig = base.clone();
    s_trig.triggers.push(TriggerEntry {
        id: 1,
        trigger: Arc::new(TriggerData {
            event: TriggerEvent::TurnStart,
            filter: String::new(),
            n: 0,
            then: vec![Effect::Draw { n: 2 }, Effect::ExtraPlay { n: 1 }],
            limit: None,
            turns: Some(3),
            cond: None,
            until: None,
            direct: false,
        }),
        left: None,
        expiry: Some(5),
        count: 0,
        owner: None,
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
    });
    assert!(
        value_timed(&s_trig, &ws) > value_timed(&base, &ws),
        "Sense must price trigger Draw + ExtraPlay positively"
    );
    assert!(
        (value_timed(&s_trig, &wl) - value_timed(&base, &wl)).abs() < 1e-9,
        "Logic must leave trigger Draw + ExtraPlay at 0.0"
    );

    // 3. Delayed ExtraPlay + Gain(Good) valued on Sense, zero on Logic.
    let mut s_del = base.clone();
    s_del.delayed.push(DelayedEntry {
        at_turn: 3,
        at_end: false,
        effects: Arc::from(vec![
            Effect::ExtraPlay { n: 1 },
            Effect::Gain {
                res: Resource::Good,
                amount: 3.0,
                mot_mult: 0.0,
                fixed: false,
                per_used: None,
                turns: None,
            },
        ]),
    });
    assert!(
        value_timed(&s_del, &ws) > value_timed(&base, &ws),
        "Sense must price delayed ExtraPlay + Gain(Good) positively"
    );
    assert!(
        (value_timed(&s_del, &wl) - value_timed(&base, &wl)).abs() < 1e-9,
        "Logic must leave delayed ExtraPlay + Gain(Good) at 0.0"
    );

    // 4. PctKind::Add(Good) / Gain(Good) / BoostFocus / BoostGood valued on Sense, zero on Logic.
    for kind in [
        PctKind::Add(Resource::Good),
        PctKind::Gain(Resource::Good),
        PctKind::BoostFocus,
        PctKind::BoostGood,
    ] {
        let mut s_pct = base.clone();
        s_pct.pct.push(PctEntry {
            kind: kind.clone(),
            value: 50.0,
            turns: Some(2),
            fresh: true,
        });
        assert!(
            value_timed(&s_pct, &ws) > value_timed(&base, &ws),
            "Sense must price {kind:?} positively"
        );
        assert!(
            (value_timed(&s_pct, &wl) - value_timed(&base, &wl)).abs() < 1e-9,
            "Logic must leave {kind:?} at 0.0"
        );
    }

    // 5. ScoreBoost turn_over && !fresh expiry: 1-turn non-fresh expires at turn_over, fresh survives.
    let mut s_over = base.clone();
    s_over.turn_over = true;
    let mut s_sb_exp = s_over.clone();
    s_sb_exp.pct.push(PctEntry {
        kind: PctKind::ScoreBoost,
        value: 50.0,
        turns: Some(1),
        fresh: false,
    });
    let mut s_sb_fresh = s_over.clone();
    s_sb_fresh.pct.push(PctEntry {
        kind: PctKind::ScoreBoost,
        value: 50.0,
        turns: Some(1),
        fresh: true,
    });
    assert!(
        (value_timed(&s_sb_exp, &ws) - value_timed(&s_over, &ws)).abs() < 1e-9,
        "non-fresh 1-turn ScoreBoost must expire at turn_over"
    );
    assert!(
        value_timed(&s_sb_fresh, &ws) > value_timed(&s_over, &ws),
        "fresh 1-turn ScoreBoost must survive turn_over"
    );

    // 6. RepeatNext with plays_left == 0 and non-fresh turns == Some(1) expires unused.
    let mut s_no_play = base.clone();
    s_no_play.plays_left = 0;
    let mut s_rep_wasted = s_no_play.clone();
    s_rep_wasted.repeat.push(RepeatEntry {
        n: 1,
        active_only: false,
        uses: 1,
        turns: Some(1),
        fresh: false,
        filter: String::new(),
    });
    assert!(
        (value_timed(&s_rep_wasted, &ws) - value_timed(&s_no_play, &ws)).abs() < 1e-9,
        "non-fresh 1-turn RepeatNext with plays_left == 0 must have 0 value"
    );

    // 7. Final turn (future_turns == 0) disables low HP deficit penalty.
    let mut s_last_hi = base.clone();
    s_last_hi.turn = 5;
    s_last_hi.turn_over = false;
    s_last_hi.stamina = 8;
    let mut s_last_lo = s_last_hi.clone();
    s_last_lo.stamina = 2;
    let diff_last = value_timed(&s_last_hi, &ws) - value_timed(&s_last_lo, &ws);
    let expected_stamina_only = ws.stamina * 6.0 * 10.0;
    assert!(
        (diff_last - expected_stamina_only).abs() < 1e-6,
        "final turn should only charge linear stamina weight, not low deficit penalty: diff={diff_last} expected={expected_stamina_only}"
    );
}
