use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Arc;

use gk_exam::{
    Action, DistillModel, DistillWeightsJson, N_DENSE, Objective, Rng, SearchConfig, State,
    TriggerEntry, evaluate, evaluate_choices, evaluate_spread, legal_actions, new_state,
};
use gk_rules::{
    Card, CardFlag, CardRule, CardType, Cost, Effect, Resource, TriggerData, TriggerEvent,
    load_cards, load_drinks,
};

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules")
}

fn load_real_qv2() -> Option<DistillModel> {
    let mut candidates = Vec::new();
    if let Ok(gk_data) = std::env::var("GK_DATA") {
        candidates.push(PathBuf::from(gk_data).join("models/q_v2.npz"));
    }
    candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data/models/q_v2.npz"));
    candidates.push(PathBuf::from("/media/gakumas/data/models/q_v2.npz"));
    if let Ok(home) = std::env::var("HOME") {
        candidates.push(PathBuf::from(home).join(".cache/gk-research/q_v2.npz"));
    }
    candidates
        .into_iter()
        .find(|p| p.is_file())
        .and_then(|p| DistillModel::load(&p).ok())
}

fn mk_card(name: &str, plan: &str, card_type: CardType, cost: i32, effects: Vec<Effect>) -> Card {
    CardRule {
        plan: plan.to_string(),
        card_type,
        rarity: "SR".to_string(),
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

fn mk_card_res(
    name: &str,
    plan: &str,
    card_type: CardType,
    cost: i32,
    res_costs: &[(Resource, i32)],
    flags: Vec<CardFlag>,
    effects: Vec<Effect>,
) -> Card {
    let mut resources = BTreeMap::new();
    for &(r, amt) in res_costs {
        resources.insert(r, amt);
    }
    CardRule {
        plan: plan.to_string(),
        card_type,
        rarity: "SSR".to_string(),
        upgraded: name.ends_with('+'),
        cost: Cost {
            stamina: cost,
            direct: false,
            resources,
        },
        flags,
        use_if: Vec::new(),
        rules: effects,
        ..Default::default()
    }
    .to_card(name)
}

fn score_eff(v: i32, focus_mult: f64) -> Effect {
    Effect::Score {
        value: v,
        times: 1,
        focus_mult,
        good_mult: 1.0,
        enth_mult: 1.0,
        fp_pct: 0,
        per_used: None,
    }
}

/// Build a tiny distilled model that strongly prefers seeing `favored_in_discard` in the
/// discard/held zone (simulating a `DistillModel` blind spot that misplays a weak card over
/// the true optimal card whenever it gets control inside a non-turn-ending action).
fn make_misplaying_distill_model(favored_in_discard: &str, disfavored_in_discard: &str) -> DistillModel {
    // 1-dim embedding, h1 = 2, h2 = 2, qmode = true.
    // Input layout: [N_DENSE dense features | deck_emb (1) | hand_emb (1) | discard_emb (1)].
    // Index N_DENSE + 2 is the discard zone embedding sum.
    let in_dim = N_DENSE + 3;
    let h1 = 2usize;
    let mut w1 = vec![0.0f32; in_dim * h1];
    // Neuron 0 of h1 fires positively on discard_emb; neuron 1 fires negatively.
    w1[(N_DENSE + 2) * h1 + 0] = 10.0;
    w1[(N_DENSE + 2) * h1 + 1] = -10.0;
    // Also add a tiny positive weight on raw normalized score (dense[16]) so ties break sensibly.
    w1[16 * h1 + 0] = 0.01;
    let weights = DistillWeightsJson {
        names: vec![
            "?".to_string(),
            favored_in_discard.to_string(),
            disfavored_in_discard.to_string(),
        ],
        emb: vec![0.0, 5.0, -5.0],
        emb_dim: 1,
        w1,
        b1: vec![50.0, 50.0],
        w2: vec![1.0, 0.0, -1.0, 0.0],
        b2: vec![0.0, 0.0],
        w3: vec![1.0, 0.0],
        b3: 0.0,
        mu: vec![0.0; N_DENSE],
        sd: vec![1.0; N_DENSE],
        ymu: 0.0,
        ysd: 100.0,
        qmode: true,
    };
    DistillModel::from_json_bytes(&serde_json::to_vec(&weights).unwrap()).expect("valid tiny model")
}

#[test]
fn intra_turn_expand_false_is_bit_exact_with_default_search() {
    let dir = rules_dir();
    let cards = load_cards(&dir).expect("load cards");
    let drinks = load_drinks(&dir).expect("load drinks");

    let deck = vec![
        cards["国民的アイドル+"].clone(),
        cards["大胆不敵+"].clone(),
        cards["シュプレヒコール+"].clone(),
        cards["至高のエンタメ+"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["静かな意志+"].clone(),
        cards["スリリング+"].clone(),
        cards["アピールの基本"].clone(),
        cards["ポーズの基本"].clone(),
        cards["表現の基本"].clone(),
    ];
    let mut rng = Rng::seed_from_u64(123);
    let mut s = new_state(
        &deck,
        &[2.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        40,
        &mut rng,
        None,
        Some(&cards),
        false,
    );
    s.hand.clear();
    s.deck.clear();
    s.discard.clear();
    s.hand.extend_from_slice(&[0, 1, 2, 3]);
    s.deck.extend_from_slice(&[4, 5, 6, 7, 8, 9]);
    s.good = 3;
    s.focus = 2;
    s.plays_left = 1;
    s.set_drinks(&[
        drinks["アイスコーヒー"].clone(),
        drinks["初星スペシャル青汁"].clone(),
    ]);

    let default_cfg = SearchConfig::default();
    assert!(!default_cfg.intra_turn_expand, "intra_turn_expand must default to false");

    let qv2 = load_real_qv2();
    let models: [Option<&DistillModel>; 2] = [None, qv2.as_ref()];

    for model in models {
        for objective in [
            Objective::Mean,
            Objective::Target(1500.0),
            Objective::Upside,
            Objective::Safe,
        ] {
            for workers in [1usize, 2usize] {
                let cfg_default = SearchConfig {
                    max_rollouts: Some(48),
                    objective,
                    workers,
                    seed: 77,
                    ..Default::default()
                };
                let cfg_false = SearchConfig {
                    intra_turn_expand: false,
                    ..cfg_default.clone()
                };
                let r1 = evaluate(&s, &cfg_default, model);
                let r2 = evaluate(&s, &cfg_false, model);
                assert_eq!(r1.best_action, r2.best_action);
                assert_eq!(r1.total_rollouts, r2.total_rollouts);
                assert_eq!(r1.actions.len(), r2.actions.len());
                for (a, b) in r1.actions.iter().zip(r2.actions.iter()) {
                    assert_eq!(a.action, b.action);
                    assert_eq!(a.mean.to_bits(), b.mean.to_bits());
                    assert_eq!(a.rollouts, b.rollouts);
                    assert_eq!(a.objective_value.to_bits(), b.objective_value.to_bits());
                    assert_eq!(a.best_choices, b.best_choices);
                    assert_eq!(a.samples.len(), b.samples.len());
                    for (&x, &y) in a.samples.iter().zip(b.samples.iter()) {
                        assert_eq!(x.to_bits(), y.to_bits());
                    }
                    assert_eq!(a.traces, b.traces);
                }

                // Also check intra_turn_expand: true is 100% deterministic across repeated runs
                let cfg_true = SearchConfig {
                    intra_turn_expand: true,
                    ..cfg_default.clone()
                };
                let t1 = evaluate(&s, &cfg_true, model);
                let t2 = evaluate(&s, &cfg_true, model);
                assert_eq!(t1.best_action, t2.best_action);
                assert_eq!(t1.total_rollouts, t2.total_rollouts);
                assert_eq!(t1.actions.len(), t2.actions.len());
                for (a, b) in t1.actions.iter().zip(t2.actions.iter()) {
                    assert_eq!(a.action, b.action);
                    assert_eq!(a.mean.to_bits(), b.mean.to_bits());
                    assert_eq!(a.rollouts, b.rollouts);
                    assert_eq!(a.objective_value.to_bits(), b.objective_value.to_bits());
                }
            }
        }
    }
}

#[test]
fn synthetic_ice_coffee_t1_and_t3_rescued_from_distill_misplay() {
    let dir = rules_dir();
    let drinks = load_drinks(&dir).expect("load drinks");

    let big_finisher = mk_card_res(
        "big_finisher+",
        "センス",
        CardType::Active,
        0,
        &[(Resource::Focus, 2)],
        vec![CardFlag::Once],
        vec![score_eff(60, 2.0)],
    );
    let weak_filler = mk_card(
        "weak_filler",
        "センス",
        CardType::Active,
        0,
        vec![score_eff(2, 1.0)],
    );
    let medium_hit = mk_card(
        "medium_hit",
        "センス",
        CardType::Active,
        0,
        vec![score_eff(15, 1.0)],
    );

    // Adversarial DistillModel that picks weak_filler over big_finisher+ whenever it controls a turn
    let model = make_misplaying_distill_model("weak_filler", "big_finisher+");

    // Case 1: Turn 1 — big_finisher+ requires focus >= 2 (unplayable without アイスコーヒー).
    // Without intra-turn expansion, drinking アイスコーヒー hands Turn 1 to DistillModel, which
    // misplays weak_filler (score 2) instead of big_finisher+ (score 62), so medium_hit (15) beats
    // アイスコーヒー! With intra_turn_expand = true, root expands (アイスコーヒー -> big_finisher+)
    // and chooses Action::Drink(0)!
    let deck = vec![
        big_finisher.clone(),
        weak_filler.clone(),
        medium_hit.clone(),
        weak_filler.clone(),
        weak_filler.clone(),
    ];
    let mut rng = Rng::seed_from_u64(42);
    let mut s_t1 = new_state(&deck, &[3.0, 1.0], 30, &mut rng, None, None, false);
    s_t1.turn = 1;
    s_t1.hand.clear();
    s_t1.deck.clear();
    s_t1.discard.clear();
    s_t1.hand.extend_from_slice(&[0, 1, 2]);
    s_t1.deck.extend_from_slice(&[3, 4]);
    s_t1.focus = 0;
    s_t1.plays_left = 1;
    s_t1.set_drinks(&[drinks["アイスコーヒー"].clone()]);

    let cfg_off = SearchConfig {
        max_rollouts: Some(120),
        seed: 11,
        intra_turn_expand: false,
        ..Default::default()
    };
    let cfg_on = SearchConfig {
        intra_turn_expand: true,
        ..cfg_off.clone()
    };

    let res_off = evaluate(&s_t1, &cfg_off, Some(&model));
    let res_on = evaluate(&s_t1, &cfg_on, Some(&model));
    let drink_off = res_off.action(Action::Drink(0)).unwrap().mean;
    let drink_on = res_on.action(Action::Drink(0)).unwrap().mean;

    assert_ne!(
        res_off.best_action,
        Action::Drink(0),
        "baseline depth-1 search with misplaying DistillModel should penalize アイスコーヒー on T1"
    );
    assert_eq!(
        res_on.best_action,
        Action::Drink(0),
        "intra_turn_expand must rescue アイスコーヒー on T1 and return single root Drink(0)"
    );
    assert!(
        drink_on > drink_off + 100.0,
        "expected huge gain for アイスコーヒー on T1: on={drink_on:.1} vs off={drink_off:.1}"
    );

    // Case 2: Turn 3 (high-multiplier turn before a focus-scaled scoring card).
    // Even when big_finisher+ is already playable (focus = 2), アイスコーヒー (+3 focus -> +6 base
    // with focus x2 = +30 pts at 5x mult) followed by big_finisher+ strictly beats playing directly,
    // yet baseline depth-1 penalizes アイスコーヒー because DistillModel plays weak_filler after it!
    let mut s_t3 = new_state(&deck, &[1.0, 1.0, 5.0, 1.0], 30, &mut rng, None, None, false);
    s_t3.turn = 3;
    s_t3.hand.clear();
    s_t3.deck.clear();
    s_t3.discard.clear();
    s_t3.hand.extend_from_slice(&[0, 1, 2]);
    s_t3.deck.extend_from_slice(&[3, 4]);
    s_t3.focus = 2;
    s_t3.plays_left = 1;
    s_t3.set_drinks(&[drinks["アイスコーヒー"].clone()]);

    let res3_off = evaluate(&s_t3, &cfg_off, Some(&model));
    let res3_on = evaluate(&s_t3, &cfg_on, Some(&model));
    let drink3_off = res3_off.action(Action::Drink(0)).unwrap().mean;
    let drink3_on = res3_on.action(Action::Drink(0)).unwrap().mean;

    assert_ne!(
        res3_off.best_action,
        Action::Drink(0),
        "baseline depth-1 search should penalize アイスコーヒー on T3 when DistillModel misplays"
    );
    assert_eq!(
        res3_on.best_action,
        Action::Drink(0),
        "intra_turn_expand must pick アイスコーヒー before scoring card on T3"
    );
    assert!(
        drink3_on > drink3_off + 200.0,
        "expected huge gain for アイスコーヒー on T3: on={drink3_on:.1} vs off={drink3_off:.1}"
    );
}

/// Build a realistic Agitato final exam state (葛城リーリヤ【Agitato】 deck & drinks from real rules).
fn build_agitato_final_state(
    turn: usize,
    hand_names: &[&str],
    focus: i32,
    good: i32,
    drink_names: &[&str],
) -> State {
    let dir = rules_dir();
    let cards = load_cards(&dir).expect("load cards");
    let drinks = load_drinks(&dir).expect("load drinks");

    let deck_pool_names = [
        "至高のエンタメ+",
        "国民的アイドル+",
        "シュプレヒコール+",
        "大胆不敵+",
        "存在感+",
        "無自覚チャーム+",
        "大声援+",
        "静かな意志+",
        "始まりの合図+",
        "ハイタッチ+",
        "天真爛漫",
        "天下無双",
        "成功への道筋",
        "スリリング+",
        "楽観的+",
        "ステップの基本+",
        "ステップの基本",
        "アピールの基本",
    ];
    let mut deck: Vec<Card> = Vec::new();
    for &n in hand_names {
        deck.push(cards[n].clone());
    }
    for &n in &deck_pool_names {
        if !hand_names.contains(&n) {
            deck.push(cards[n].clone());
        }
    }

    // 12-turn legend final schedule (rising multipliers peaking on late turns)
    let mults = [
        15.0, 15.0, 22.0, 18.0, 22.0, 25.0, 25.0, 30.0, 35.0, 40.0, 45.0, 55.0,
    ];
    let mut rng = Rng::seed_from_u64(2026);
    let mut s = new_state(&deck, &mults, 36, &mut rng, Some(36), Some(&cards), false);
    s.turn = turn;
    s.hand.clear();
    s.deck.clear();
    s.discard.clear();
    for i in 0..hand_names.len() {
        s.hand.push(i);
    }
    for i in hand_names.len()..deck.len() {
        s.deck.push(i);
    }
    s.focus = focus;
    s.good = good;
    s.plays_left = 1;
    let ds: Vec<_> = drink_names.iter().map(|n| drinks[*n].clone()).collect();
    s.set_drinks(&ds);
    s
}

#[test]
fn agitato_final_t1_and_t3_ice_coffee_no_longer_penalized() {
    // Turn 1 Agitato final: hand has 至高のエンタメ+ (costs focus 2, unplayable at focus=0),
    // ステップの基本, アピールの基本, 静かな意志+; drinks = [アイスコーヒー, 厳選初星マキアート].
    let s_t1 = build_agitato_final_state(
        1,
        &["至高のエンタメ+", "ステップの基本", "アピールの基本", "静かな意志+"],
        0,
        0,
        &["アイスコーヒー", "厳選初星マキアート"],
    );

    // 1. With an adversarial DistillModel that misplays ステップの基本 over 至高のエンタメ+
    let bad_model = make_misplaying_distill_model("ステップの基本", "至高のエンタメ+");
    let cfg_off = SearchConfig {
        max_rollouts: Some(160),
        seed: 55,
        intra_turn_expand: false,
        ..Default::default()
    };
    let cfg_on = SearchConfig {
        intra_turn_expand: true,
        ..cfg_off.clone()
    };
    let r1_off = evaluate(&s_t1, &cfg_off, Some(&bad_model));
    let r1_on = evaluate(&s_t1, &cfg_on, Some(&bad_model));
    let coffee_off = r1_off.action(Action::Drink(0)).unwrap().mean;
    let coffee_on = r1_on.action(Action::Drink(0)).unwrap().mean;
    assert!(
        coffee_on > coffee_off,
        "Agitato T1 アイスコーヒー mean must improve with intra_turn_expand: on={coffee_on:.1} vs off={coffee_off:.1}"
    );
    assert!(legal_actions(&s_t1).contains(&r1_on.best_action));

    // 2. With real q_v2.npz (present under GK_DATA=/media/gakumas/data) on Agitato T1 & T3!
    if let Some(qv2) = load_real_qv2() {
        let q1_off = evaluate(&s_t1, &cfg_off, Some(&qv2));
        let q1_on = evaluate(&s_t1, &cfg_on, Some(&qv2));
        assert!(legal_actions(&s_t1).contains(&q1_on.best_action));
        let q1_coffee_off = q1_off.action(Action::Drink(0)).unwrap().mean;
        let q1_coffee_on = q1_on.action(Action::Drink(0)).unwrap().mean;
        assert!(
            q1_coffee_on >= q1_coffee_off - 150.0,
            "q_v2 Agitato T1 アイスコーヒー must not regress: on={q1_coffee_on:.1} vs off={q1_coffee_off:.1}"
        );
        // On T1 with 至高のエンタメ+ unlocked only by アイスコーヒー, Drink(0) or Drink(1) (which
        // can combo with Drink(0) -> 至高のエンタメ+) should beat playing ステップの基本 directly!
        let q1_step_on = q1_on.action(Action::Play(1)).unwrap().mean;
        assert!(
            q1_coffee_on > q1_step_on,
            "q_v2 Agitato T1 アイスコーヒー ({q1_coffee_on:.1}) should beat ステップの基本 ({q1_step_on:.1})"
        );

        // Turn 3 Agitato final (high-multiplier turn, focus=2, good=4, ハイタッチ+ in hand + アイスコーヒー)
        let s_t3 = build_agitato_final_state(
            3,
            &["ハイタッチ+", "至高のエンタメ+", "ステップの基本", "楽観的+"],
            2,
            4,
            &["アイスコーヒー"],
        );
        let q3_on = evaluate(&s_t3, &cfg_on, Some(&qv2));
        assert!(legal_actions(&s_t3).contains(&q3_on.best_action));
        let q3_coffee_on = q3_on.action(Action::Drink(0)).unwrap().mean;
        let q3_step_on = q3_on.action(Action::Play(2)).unwrap().mean;
        assert!(
            q3_coffee_on > q3_step_on,
            "q_v2 Agitato T3 アイスコーヒー ({q3_coffee_on:.1}) should beat ステップの基本 ({q3_step_on:.1})"
        );
    }

    // Turn 3 Agitato with adversarial DistillModel preferring ステップの基本 over ハイタッチ+
    let s_t3_adv = build_agitato_final_state(
        3,
        &["ハイタッチ+", "ステップの基本", "アピールの基本"],
        0,
        6,
        &["アイスコーヒー"],
    );
    let bad_t3 = make_misplaying_distill_model("ステップの基本", "ハイタッチ+");
    let t3_off = evaluate(&s_t3_adv, &cfg_off, Some(&bad_t3));
    let t3_on = evaluate(&s_t3_adv, &cfg_on, Some(&bad_t3));
    let t3_coffee_off = t3_off.action(Action::Drink(0)).unwrap().mean;
    let t3_coffee_on = t3_on.action(Action::Drink(0)).unwrap().mean;
    assert!(
        t3_coffee_on > t3_coffee_off + 200.0,
        "Agitato T3 アイスコーヒー rescued from DistillModel misplay: on={t3_coffee_on:.1} vs off={t3_coffee_off:.1}"
    );
    assert_eq!(t3_on.best_action, Action::Drink(0));
}

#[test]
fn chance_boundaries_stop_cleanly_and_evaluate_concrete_drawn_hands() {
    let dir = rules_dir();
    let cards = load_cards(&dir).expect("load cards");
    let drinks = load_drinks(&dir).expect("load drinks");

    // 1. Random-generate (初星スペシャル青汁), hand swap (ミックススムージー), draw (センブリソーダ & スリリング+),
    //    and active-use trigger draw on シュプレヒコール+ all return a single legal root action cleanly
    //    across many worlds (zero panics / zero clairvoyance / zero illegal follow-ups).
    let deck = vec![
        cards["シュプレヒコール+"].clone(),
        cards["スリリング+"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["大胆不敵+"].clone(),
        cards["国民的アイドル+"].clone(),
        cards["アピールの基本"].clone(),
        cards["ポーズの基本"].clone(),
    ];
    let mut rng = Rng::seed_from_u64(31);
    let mut s = new_state(&deck, &[2.0, 3.0, 4.0, 5.0], 40, &mut rng, None, Some(&cards), false);
    s.hand.clear();
    s.deck.clear();
    s.discard.clear();
    s.hand.extend_from_slice(&[0, 1, 2]);
    s.deck.extend_from_slice(&[3, 4, 5, 6]);
    s.focus = 3;
    s.good = 3;
    s.plays_left = 1;
    s.set_drinks(&[
        drinks["初星スペシャル青汁"].clone(),
        drinks["ミックススムージー"].clone(),
        drinks["センブリソーダ"].clone(),
    ]);
    // Attach an active-use draw trigger so シュプレヒコール+ also triggers a draw chance boundary
    s.triggers.push(TriggerEntry {
        id: 777,
        trigger: Arc::new(TriggerData {
            event: TriggerEvent::Use,
            then: vec![Effect::Draw { n: 1 }],
            filter: "active".to_string(),
            n: 0,
            limit: None,
            turns: None,
            cond: None,
            until: None,
            direct: false,
        }),
        left: None,
        expiry: None,
        count: 0,
        owner: None,
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
    });

    let qv2 = load_real_qv2();
    for workers in [1usize, 2usize] {
        let cfg = SearchConfig {
            max_rollouts: Some(120),
            workers,
            seed: 901,
            intra_turn_expand: true,
            ..Default::default()
        };
        let res = evaluate(&s, &cfg, qv2.as_ref());
        let legal = legal_actions(&s);
        assert!(
            legal.contains(&res.best_action),
            "best_action {:?} must always be a single legal root action in {:?}",
            res.best_action,
            legal
        );
        assert!(res.total_rollouts > 0);
        // Every legal root action is accounted for in ActionStats
        assert_eq!(res.actions.len(), legal.len());
        // Spread wrapper also stays consistent
        let sp = evaluate_spread(&s, &cfg, qv2.as_ref());
        assert_eq!(sp.best_action, res.best_action);
    }

    // 2. Verify concrete-hand post-chance lookahead beats surrendering to a misplaying DistillModel!
    // Last turn: current hand only has junk (score 1), while the draw pile holds a huge finisher
    // (score 80) + weak_filler (score 2). Misplaying DistillModel prefers weak_filler over big_draw_hit.
    // Drinking ミックススムージー (replace_hand) or センブリソーダ (draw 2) draws the concrete hand
    // containing big_draw_hit; with intra_turn_expand = true, concrete-hand lookahead plays big_draw_hit
    // (exact close_turn score 800) instead of surrendering to DistillModel (score 20)!
    let junk = mk_card("junk_card", "センス", CardType::Active, 0, vec![score_eff(1, 1.0)]);
    let weak = mk_card("weak_filler", "センス", CardType::Active, 0, vec![score_eff(2, 1.0)]);
    let big = mk_card("big_draw_hit", "センス", CardType::Active, 0, vec![score_eff(80, 1.0)]);
    let swap_deck = vec![junk.clone(), junk.clone(), big.clone(), weak.clone()];
    let mut s_swap = new_state(&swap_deck, &[10.0], 30, &mut rng, None, None, false);
    s_swap.turn = 1;
    s_swap.hand.clear();
    s_swap.deck.clear();
    s_swap.discard.clear();
    s_swap.hand.extend_from_slice(&[0, 1]); // only junk in hand
    s_swap.deck.extend_from_slice(&[2, 3]); // big + weak in deck
    s_swap.plays_left = 1;
    s_swap.set_drinks(&[drinks["ミックススムージー"].clone()]);

    let misplay = make_misplaying_distill_model("weak_filler", "big_draw_hit");
    let cfg_off = SearchConfig {
        max_rollouts: Some(100),
        seed: 7,
        intra_turn_expand: false,
        ..Default::default()
    };
    let cfg_on = SearchConfig {
        intra_turn_expand: true,
        ..cfg_off.clone()
    };

    let sw_off = evaluate(&s_swap, &cfg_off, Some(&misplay));
    let sw_on = evaluate(&s_swap, &cfg_on, Some(&misplay));
    let mean_off = sw_off.action(Action::Drink(0)).unwrap().mean;
    let mean_on = sw_on.action(Action::Drink(0)).unwrap().mean;
    assert_eq!(
        sw_on.best_action,
        Action::Drink(0),
        "hand-swap drink must win and return single root Action::Drink(0)"
    );
    assert!(
        mean_on > 700.0 && mean_on > mean_off + 500.0,
        "concrete-hand post-chance lookahead must play drawn big_draw_hit (800) instead of weak_filler: on={mean_on:.1} vs off={mean_off:.1}"
    );
}

#[test]
fn multi_card_deterministic_combos_choose_optimal_intra_turn_order() {
    let dir = rules_dir();
    let cards = load_cards(&dir).expect("load cards");

    // Combo 1 (Final turn burst): hand = [国民的アイドル+, 大胆不敵+, ハイタッチ+]
    // - Order A: 大胆不敵+ (good +3, focus +5, plays +1) -> 国民的アイドル+ (repeat_next +1, plays +1) -> ハイタッチ+ x2
    //   => 2 * ceil((23 + 5*2) * 1.5) * 10 = 2 * 50 * 10 = 1000 pts!
    // - Order B (best under 国民的アイドル+): 国民的アイドル+ -> ハイタッチ+ x2
    //   => 2 * ceil(23 * 1.5) * 10 = 2 * 35 * 10 = 700 pts! (beating 国民的アイドル+ -> 大胆不敵+ x2 -> ハイタッチ+ x1 = 650)
    // - Order C: ハイタッチ+ directly => 350 pts!
    let deck_burst = vec![
        cards["国民的アイドル+"].clone(),
        cards["大胆不敵+"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["アピールの基本"].clone(),
    ];
    let mut rng = Rng::seed_from_u64(99);
    let mut s_burst = new_state(&deck_burst, &[10.0], 40, &mut rng, None, Some(&cards), false);
    s_burst.turn = 1;
    s_burst.hand.clear();
    s_burst.deck.clear();
    s_burst.discard.clear();
    s_burst.hand.extend_from_slice(&[0, 1, 2]);
    s_burst.deck.push(3);
    s_burst.good = 2;
    s_burst.focus = 0;
    s_burst.plays_left = 1;

    let cfg = SearchConfig {
        max_rollouts: Some(120),
        seed: 21,
        intra_turn_expand: true,
        ..Default::default()
    };
    let burst_res = evaluate(&s_burst, &cfg, None);
    assert_eq!(
        burst_res.best_action,
        Action::Play(1),
        "final-turn burst must choose 大胆不敵+ first (for 大胆不敵+ -> 国民的アイドル+ -> ハイタッチ+ x2 = 1000)"
    );
    let bold_mean = burst_res.action(Action::Play(1)).unwrap().mean;
    let idol_mean = burst_res.action(Action::Play(0)).unwrap().mean;
    let hit_mean = burst_res.action(Action::Play(2)).unwrap().mean;
    assert!(
        (bold_mean - 1000.0).abs() < 1e-6
            && (idol_mean - 700.0).abs() < 1e-6
            && (hit_mean - 350.0).abs() < 1e-6,
        "expected exact burst means 1000 > 700 > 350, got bold={bold_mean}, idol={idol_mean}, hit={hit_mean}"
    );

    // Combo 2 (Early-turn engine setup): 8 turns left, hand = [国民的アイドル+, 大胆不敵+, アピールの基本]
    // - Order A: 国民的アイドル+ -> 大胆不敵+ x2 gives +10 focus & +6 good for all 8 turns (+ still plays アピールの基本)!
    // - Order B: 大胆不敵+ -> 国民的アイドル+ -> アピールの基本 x2 only gives +5 focus & +3 good!
    let deck_setup = vec![
        cards["国民的アイドル+"].clone(),
        cards["大胆不敵+"].clone(),
        cards["アピールの基本"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["ハイタッチ+"].clone(),
        cards["アピールの基本"].clone(),
        cards["アピールの基本"].clone(),
    ];
    let mut s_setup = new_state(
        &deck_setup,
        &[2.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0],
        40,
        &mut rng,
        None,
        Some(&cards),
        false,
    );
    s_setup.turn = 1;
    s_setup.hand.clear();
    s_setup.deck.clear();
    s_setup.discard.clear();
    s_setup.hand.extend_from_slice(&[0, 1, 2]);
    s_setup.deck.extend_from_slice(&[3, 4, 5, 6, 7]);
    s_setup.good = 2;
    s_setup.focus = 0;
    s_setup.plays_left = 1;

    let setup_cfg = SearchConfig {
        max_rollouts: Some(160),
        seed: 33,
        intra_turn_expand: true,
        ..Default::default()
    };
    let setup_res = evaluate(&s_setup, &setup_cfg, None);
    assert_eq!(
        setup_res.best_action,
        Action::Play(0),
        "early-turn setup must choose 国民的アイドル+ first (for 国民的アイドル+ -> 大胆不敵+ x2)"
    );
    let setup_idol = setup_res.action(Action::Play(0)).unwrap().mean;
    let setup_bold = setup_res.action(Action::Play(1)).unwrap().mean;
    assert!(
        setup_idol > setup_bold,
        "expected 国民的アイドル+ -> 大胆不敵+ ({setup_idol:.1}) to beat 大胆不敵+ -> 国民的アイドル+ ({setup_bold:.1})"
    );

    // Combo 3: Choice points + intra-turn expansion stay cleanly deduplicated in evaluate_choices
    let copy_card = mk_card(
        "copy_ep+",
        "センス",
        CardType::Mental,
        0,
        vec![
            Effect::Zone {
                op: "copy_hand_bottom".to_string(),
                n: 1,
                src: String::new(),
                where_: String::new(),
                name: String::new(),
            },
            Effect::ExtraPlay { n: 1 },
        ],
    );
    let choice_deck = vec![
        copy_card,
        cards["ハイタッチ+"].clone(),
        cards["アピールの基本"].clone(),
        cards["アピールの基本"].clone(),
    ];
    let mut s_choice = new_state(&choice_deck, &[2.0, 4.0, 6.0], 30, &mut rng, None, Some(&cards), false);
    s_choice.hand.clear();
    s_choice.deck.clear();
    s_choice.discard.clear();
    s_choice.hand.extend_from_slice(&[0, 1, 2]);
    s_choice.deck.push(3);
    s_choice.plays_left = 1;

    let rows = evaluate_choices(&s_choice, Action::Play(0), &cfg, None);
    assert_eq!(
        rows.len(),
        3,
        "evaluate_choices must return one deduplicated row per root choice option (None, ハイタッチ+, アピールの基本)"
    );
}
