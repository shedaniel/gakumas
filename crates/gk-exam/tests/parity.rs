use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use std::sync::Arc;

use gk_exam::{
    Action, ExamRng, ForcedChoice, MetaPhase, OptionKey, PctKind, Rng, State, TriggerEntry,
    TurnBuff, WHIM_COSTS, add_stage, apply, apply_effects, begin, choice_points, end_turn,
    legal_actions, new_state, playable, stamina_cost, step, upgrade_inst,
};
use gk_rules::{
    Card, CardFlag, CardModData, CardModRule, CardRule, CardType, CmpOp, Cond, Cost, Effect,
    Resource, StanceKind, TriggerData, TriggerEvent, TriggerRule, TurnType, ValueSource,
    load_cards,
};

fn mk_card(name: &str, effects: Vec<Effect>) -> Card {
    CardRule {
        plan: "センス".to_string(),
        card_type: CardType::Active,
        rarity: "R".to_string(),
        upgraded: name.ends_with('+'),
        cost: Cost::default(),
        flags: Vec::new(),
        use_if: Vec::new(),
        rules: effects,
        ..Default::default()
    }
    .to_card(name)
}

fn score_eff(value: i32) -> Effect {
    Effect::Score {
        value,
        times: 1,
        focus_mult: 1.0,
        good_mult: 1.0,
        enth_mult: 1.0,
        fp_pct: 0,
        per_used: None,
    }
}

fn gain_eff(res: Resource, amount: f64) -> Effect {
    Effect::Gain {
        res,
        amount,
        mot_mult: 1.0,
        fixed: false,
        per_used: None,
        turns: None,
    }
}

fn filler() -> Card {
    let mut c = mk_card("filler", vec![score_eff(1)]);
    c.cost = 1;
    c
}

fn make_state(
    hand: Vec<Card>,
    turns: &[f64],
    stamina: i32,
    filler_count: usize,
    lib: Option<&BTreeMap<String, Card>>,
) -> (State, Rng) {
    let mut rng = Rng::seed_from_u64(0);
    let hand_len = hand.len();
    let mut deck = hand;
    for _ in 0..filler_count {
        deck.push(filler());
    }
    let mut s = new_state(&deck, turns, stamina, &mut rng, None, lib, false);
    s.deck = (hand_len..hand_len + filler_count).collect();
    s.hand = (0..hand_len).collect();
    (s, rng)
}

fn play(s: &mut State, inst: usize, rng: &mut Rng) {
    assert!(playable(s, inst), "expected card {inst} to be playable");
    apply(s, Action::Play(inst), rng);
}

// ── score ──

#[test]
fn score_plain_and_focus() {
    let (mut s, mut rng) = make_state(vec![mk_card("a", vec![score_eff(10)])], &[1.0; 6], 30, 10, None);
    s.focus = 5;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 15);
}

#[test]
fn score_good_perfect_and_turn_multiplier() {
    let (mut s, mut rng) = make_state(vec![mk_card("a", vec![score_eff(10)])], &[18.99; 3], 30, 10, None);
    s.good = 3;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 285); // ceil(10 * 1.5 * 18.99) = ceil(284.85)

    let (mut s2, mut rng2) = make_state(vec![mk_card("a", vec![score_eff(10)])], &[1.0; 6], 30, 10, None);
    s2.good = 3;
    s2.perfect = 1;
    play(&mut s2, 0, &mut rng2);
    assert_eq!(s2.score, 18); // 10 * (1.5 + 0.3)
}

#[test]
fn score_focus_multiplier_and_times() {
    let c = mk_card(
        "a",
        vec![
            Effect::Score {
                value: 4,
                times: 2,
                focus_mult: 1.0,
                good_mult: 1.0,
                enth_mult: 1.0,
                fp_pct: 0,
                per_used: None,
            },
            Effect::Score {
                value: 6,
                times: 1,
                focus_mult: 1.5,
                good_mult: 1.0,
                enth_mult: 1.0,
                fp_pct: 0,
                per_used: None,
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    s.focus = 4;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 2 * (4 + 4) + (6 + 6));
}

#[test]
fn metamorphosis_multiplies_on_top_of_score_boost() {
    // 氷渡香名江 stage 19 T13: 2 * ceil(ceil(177 * 1.5 * 2 * 1.25) * 6.98) == 9270
    let c = mk_card(
        "a",
        vec![Effect::Score {
            value: 5,
            times: 2,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        }],
    );
    let (mut s, mut rng) = make_state(vec![c], &[6.98; 3], 30, 10, None);
    s.focus = 143;
    s.good = 8;
    s.meta = MetaPhase::Show;
    s.add_pct(PctKind::ScoreBoost, 100.0, None);
    s.add_pct(PctKind::BoostFocus, 20.0, Some(3));
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 9270);
}

#[test]
fn focus_boost_rounds_up_before_focus_multiplier() {
    // Stage 19 T11 (Vi 34.83, focus 67, boost_focus 20%, good 11, score_boost 100%, 披露) == 32915
    let c = mk_card(
        "a",
        vec![
            score_eff(15),
            Effect::If {
                cond: Cond::Res {
                    res: ValueSource::Focus,
                    op: CmpOp::Ge,
                    value: 3.0,
                },
                then: vec![Effect::Score {
                    value: 34,
                    times: 1,
                    focus_mult: 1.5,
                    good_mult: 1.0,
                    enth_mult: 1.0,
                    fp_pct: 0,
                    per_used: None,
                }],
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[34.83; 3], 30, 10, None);
    s.focus = 67;
    s.good = 11;
    s.meta = MetaPhase::Show;
    s.add_pct(PctKind::ScoreBoost, 100.0, None);
    s.add_pct(PctKind::BoostFocus, 20.0, Some(2));
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 32915);
}

#[test]
fn score_pct_of_genki_and_reset() {
    let mut c = mk_card(
        "a",
        vec![
            Effect::ScorePct {
                res: ValueSource::Genki,
                pct: 400.0,
            },
            Effect::SetRes {
                res: Resource::Genki,
                value: 0,
                half: false,
            },
        ],
    );
    c.cost = 1;
    c.direct = true;
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    s.genki = 7;
    play(&mut s, 0, &mut rng);
    assert_eq!((s.score, s.genki, s.stamina), (28, 0, 29));
}

// ── costs ──

#[test]
fn cost_takes_genki_first() {
    let mut c = mk_card("a", vec![score_eff(1)]);
    c.cost = 5;
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    s.genki = 3;
    play(&mut s, 0, &mut rng);
    assert_eq!((s.genki, s.stamina), (0, 28));
}

#[test]
fn direct_cost_ignores_genki_and_blocks_play() {
    let mut c = mk_card("a", vec![score_eff(1)]);
    c.cost = 6;
    c.direct = true;
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 5, 10, None);
    s.genki = 50;
    assert!(!playable(&s, 0));
    s.stamina = 6;
    play(&mut s, 0, &mut rng);
    assert_eq!((s.genki, s.stamina), (50, 0));
}

#[test]
fn cost_exceeding_stamina_plus_genki_is_illegal() {
    let mut c = mk_card("a", vec![score_eff(1)]);
    c.cost = 8;
    let (mut s, _) = make_state(vec![c], &[1.0; 6], 5, 10, None);
    s.genki = 2;
    assert_eq!(legal_actions(&s), vec![Action::Rest]);
}

#[test]
fn half_double_and_flat_cost() {
    let mut c = mk_card("a", vec![score_eff(1)]);
    c.cost = 5;
    let (mut s, _) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    s.set_tbuff(TurnBuff::HalfCost, 2);
    assert_eq!(stamina_cost(&s, 0), 3);
    s.cost_cut = 1;
    assert_eq!(stamina_cost(&s, 0), 2);
    s.set_tbuff(TurnBuff::HalfCost, 0);
    s.set_tbuff(TurnBuff::DoubleCost, 1);
    s.cost_cut = 0;
    assert_eq!(stamina_cost(&s, 0), 10);
}

#[test]
fn resource_cost_and_condition() {
    let mut c = mk_card("a", vec![gain_eff(Resource::Impression, 5.0)]);
    c.res_costs = vec![(Resource::Motivation, 3)];
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    assert!(!playable(&s, 0));
    s.motivation = 3;
    play(&mut s, 0, &mut rng);
    assert_eq!((s.motivation, s.impression), (0, 5));

    let mut c2 = mk_card("b", vec![score_eff(2)]);
    c2.conds = vec![Cond::Active { res: Resource::Good }];
    let (mut s2, _) = make_state(vec![c2], &[1.0; 6], 30, 10, None);
    assert!(!playable(&s2, 0));
    s2.good = 1;
    assert!(playable(&s2, 0));
}

// ── resources & turn-end ticking ──

#[test]
fn motivation_adds_to_genki() {
    let c = mk_card(
        "a",
        vec![
            gain_eff(Resource::Genki, 4.0),
            Effect::Gain {
                res: Resource::Genki,
                amount: 3.0,
                mot_mult: 2.0,
                fixed: false,
                per_used: None,
                turns: None,
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    s.motivation = 3;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.genki, (4 + 3) + (3 + 6));
}

#[test]
fn impression_scores_at_turn_end_then_decays() {
    let (mut s, mut rng) = make_state(
        vec![mk_card("a", vec![gain_eff(Resource::Impression, 5.0)])],
        &[2.0; 4],
        30,
        10,
        None,
    );
    play(&mut s, 0, &mut rng);
    assert!(s.turn_over);
    end_turn(&mut s, &mut rng);
    assert_eq!((s.score, s.impression), (10, 5));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!((s.score, s.impression), (20, 4));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!((s.score, s.impression), (28, 3));
}

#[test]
fn impression_boost_applies_at_turn_end() {
    let c = mk_card(
        "a",
        vec![
            gain_eff(Resource::Impression, 4.0),
            Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 50.0,
                turns: None,
                per: String::new(),
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    play(&mut s, 0, &mut rng);
    end_turn(&mut s, &mut rng);
    assert_eq!(s.score, 6);
}

#[test]
fn buff_turns_tick_from_next_turn_and_running_status_ticks_immediately() {
    let c = mk_card(
        "a",
        vec![
            gain_eff(Resource::Good, 2.0),
            Effect::Buff {
                kind: "half_cost".to_string(),
                value: 0.0,
                turns: Some(2),
                per: String::new(),
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    play(&mut s, 0, &mut rng);
    end_turn(&mut s, &mut rng);
    assert_eq!((s.good, s.tbuff(TurnBuff::HalfCost)), (2, 2));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!((s.good, s.tbuff(TurnBuff::HalfCost)), (1, 1));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!((s.good, s.tbuff(TurnBuff::HalfCost)), (0, 0));

    // Running status added to during the turn DOES tick at turn end (1 + 3 + 3 - 1 = 6; 1 + 2 - 1 = 2)
    let mut c1 = mk_card(
        "a",
        vec![
            gain_eff(Resource::Good, 3.0),
            Effect::Buff {
                kind: "half_cost".to_string(),
                value: 0.0,
                turns: Some(2),
                per: String::new(),
            },
            Effect::ExtraPlay { n: 1 },
        ],
    );
    c1.card_type = CardType::Mental;
    let c2 = mk_card("b", vec![gain_eff(Resource::Good, 3.0)]);
    let (mut s2, mut rng2) = make_state(vec![c1, c2], &[1.0; 6], 30, 10, None);
    s2.good = 1;
    s2.set_tbuff(TurnBuff::HalfCost, 1);
    play(&mut s2, 0, &mut rng2);
    play(&mut s2, 1, &mut rng2);
    end_turn(&mut s2, &mut rng2);
    assert_eq!((s2.good, s2.tbuff(TurnBuff::HalfCost)), (6, 2));
}

// ── turn flow, piles, once, start_in_hand ──

#[test]
fn extra_play_rest_draw_reshuffle_once_and_innate() {
    let c1 = mk_card("a", vec![score_eff(1)]);
    let mut c2 = mk_card("b", vec![Effect::ExtraPlay { n: 1 }]);
    c2.card_type = CardType::Mental;
    let (mut s, mut rng) = make_state(vec![c1, c2], &[1.0; 6], 30, 10, None);
    play(&mut s, 1, &mut rng);
    assert!(!s.turn_over && s.plays_left == 1);
    play(&mut s, 0, &mut rng);
    assert!(s.turn_over);

    // Rest heals 2
    let (mut s, mut rng) = make_state(vec![mk_card("a", vec![score_eff(1)])], &[1.0; 6], 30, 10, None);
    s.stamina = 20;
    apply(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.stamina, 22);
    assert!(s.turn_over);

    // Draw & hand limit (max 5, overflow to discard)
    let (mut s, mut rng) = make_state(
        vec![mk_card("a", vec![Effect::Draw { n: 3 }]), filler(), filler(), filler()],
        &[1.0; 6],
        30,
        6,
        None,
    );
    play(&mut s, 0, &mut rng);
    assert_eq!((s.hand.len(), s.discard.len()), (5, 2));
    end_turn(&mut s, &mut rng);
    assert_eq!((s.hand.len(), s.turn), (3, 2));

    // Reshuffle when deck runs out
    let (mut s, mut rng) = make_state(vec![filler()], &[1.0; 6], 30, 2, None);
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.hand.len(), 3);
    assert!(s.deck.is_empty());

    // Once card moves to removed
    let once_card = CardRule {
        flags: vec![CardFlag::Once],
        rules: vec![score_eff(1)],
        ..Default::default()
    }
    .to_card("once_a");
    let (mut s, mut rng) = make_state(vec![once_card, mk_card("b", vec![score_eff(1)])], &[1.0; 6], 30, 10, None);
    play(&mut s, 0, &mut rng);
    assert!(s.removed.contains(&0));

    // Start in hand card always drawn on turn 1
    let innate = CardRule {
        flags: vec![CardFlag::StartInHand],
        rules: vec![score_eff(1)],
        ..Default::default()
    }
    .to_card("innate");
    for seed in 0..5 {
        let mut deck = vec![innate.clone()];
        for _ in 0..10 {
            deck.push(filler());
        }
        let mut r = Rng::seed_from_u64(seed);
        let st = new_state(&deck, &[1.0; 6], 30, &mut r, None, None, true);
        assert!(st.hand.contains(&0) && st.hand.len() == 3);
    }

    // Exam ends after last turn without ticking
    let (mut s, mut rng) = make_state(vec![], &[1.0, 1.0], 30, 10, None);
    s.good = 3;
    s.set_tbuff(TurnBuff::HalfCost, 2);
    end_turn(&mut s, &mut rng);
    assert_eq!((s.good, s.tbuff(TurnBuff::HalfCost)), (2, 1));
    end_turn(&mut s, &mut rng);
    assert!(s.done && legal_actions(&s).is_empty());
    assert_eq!((s.good, s.tbuff(TurnBuff::HalfCost)), (2, 1));
}

// ── delayed, triggers, every_use, growth ──

#[test]
fn delayed_and_persistent_triggers() {
    let c = mk_card(
        "a",
        vec![
            Effect::Delayed {
                turns: 1,
                then: vec![gain_eff(Resource::Genki, 5.0)],
                at_end: false,
            },
            Effect::Delayed {
                turns: 2,
                then: vec![score_eff(7)],
                at_end: false,
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![c], &[1.0; 6], 30, 10, None);
    play(&mut s, 0, &mut rng);
    assert_eq!(s.genki, 0);
    end_turn(&mut s, &mut rng);
    assert_eq!((s.genki, s.score), (5, 0));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.score, 7);

    // Persistent turn_end trigger
    let c2 = mk_card(
        "t",
        vec![Effect::Trigger(TriggerData {
            event: TriggerEvent::TurnEnd,
            then: vec![gain_eff(Resource::Impression, 2.0)],
            filter: String::new(),
            n: 0,
            limit: None,
            turns: None,
            cond: None,
            until: None,
            direct: false,
        })],
    );
    let (mut s, mut rng) = make_state(vec![c2], &[1.0; 4], 30, 10, None);
    play(&mut s, 0, &mut rng);
    end_turn(&mut s, &mut rng);
    assert_eq!((s.score, s.impression), (2, 2));
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!((s.score, s.impression), (6, 3));
}

#[test]
fn every_use_skips_installing_card_even_when_another_trigger_expires() {
    let trig = TriggerData {
        event: TriggerEvent::EveryUse,
        then: vec![score_eff(4)],
        filter: String::new(),
        n: 2,
        limit: None,
        turns: None,
        cond: None,
        until: None,
        direct: false,
    };
    let c0 = mk_card("夏夜", vec![gain_eff(Resource::Genki, 1.0), Effect::Trigger(trig)]);
    let c1 = mk_card("c1", vec![gain_eff(Resource::Genki, 1.0)]);
    let (mut s, mut rng) = make_state(vec![c0, c1], &[1.0; 6], 30, 10, None);
    s.plays_left = 2;
    // Install a 1-use gain trigger that expires while c0 runs
    s.triggers.push(TriggerEntry {
        id: s.next_trigger_id,
        trigger: Arc::new(TriggerData {
            event: TriggerEvent::Gain,
            then: vec![score_eff(4)],
            filter: "genki".to_string(),
            n: 1,
            limit: Some(1),
            turns: None,
            cond: None,
            until: None,
            direct: false,
        }),
        left: Some(1),
        expiry: None,
        count: 0,
        owner: None,
    });
    s.next_trigger_id += 1;

    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 4);
    assert_eq!(s.triggers.len(), 1);
    play(&mut s, 1, &mut rng);
    assert_eq!(s.score, 4); // only 1 use since install; 2nd use would fire
}

// ── stances, fullpower, growth ──

#[test]
fn stances_release_bonuses_and_fullpower_transition() {
    // Enter preserve L1, then strength L1 -> releases +5 enthusiasm, +0 genki, +1 play, strength score x2
    let c_pres = mk_card(
        "p",
        vec![Effect::Stance {
            kind: StanceKind::Preserve,
            level: 1,
        }],
    );
    let c_str = mk_card(
        "s",
        vec![
            Effect::Stance {
                kind: StanceKind::Strength,
                level: 1,
            },
            score_eff(10),
        ],
    );
    let (mut s, mut rng) = make_state(vec![c_pres, c_str], &[1.0; 6], 30, 10, None);
    s.plays_left = 1;
    play(&mut s, 0, &mut rng);
    assert_eq!((s.stance, s.stance_level), (Some(StanceKind::Preserve), 1));
    // Give 1 more play to play c_str in same turn
    s.plays_left = 1;
    s.turn_over = false;
    play(&mut s, 1, &mut rng);
    // Preserve L1 released: enthusiasm +5, plays_left +1; strength L1 score x2 -> (10 + 5) * 2 = 30
    assert_eq!(s.score, 30);
    assert_eq!(s.plays_left, 1);
    assert_eq!(s.stance, Some(StanceKind::Strength));

    // Reaching fullpower >= 10 enters 全力 at next turn start, pulls held cards to hand, +1 play, x3 score
    let c_fp = mk_card("fp", vec![gain_eff(Resource::Fullpower, 10.0)]);
    let (mut s, mut rng) = make_state(vec![c_fp], &[1.0; 6], 30, 10, None);
    s.held.push(2); // put a filler in held
    s.deck.retain(|x| *x != 2);
    play(&mut s, 0, &mut rng);
    assert_eq!(s.fullpower, 10);
    assert_eq!(s.stance, None);
    end_turn(&mut s, &mut rng);
    assert_eq!(s.stance, Some(StanceKind::Fullpower));
    assert_eq!(s.fullpower, 0);
    assert_eq!(s.fullpower_total, 10);
    assert_eq!(s.plays_left, 2);
    assert!(s.hand.contains(&2));
    // Next turn start exits fullpower
    end_turn(&mut s, &mut rng);
    assert_eq!(s.stance, None);
}

#[test]
fn growth_mods_self_on_trigger() {
    let g_card = mk_card(
        "grow",
        vec![
            Effect::Stance {
                kind: StanceKind::Strength,
                level: 1,
            },
            score_eff(8),
            Effect::Growth {
                event: TriggerRule::Trigger(TriggerData {
                    event: TriggerEvent::StanceEnter,
                    then: Vec::new(),
                    filter: "strength".to_string(),
                    n: 0,
                    limit: None,
                    turns: None,
                    cond: None,
                    until: None,
                    direct: false,
                }),
                mods: vec![CardModRule::CardMod(CardModData {
                    scope: "self".to_string(),
                    field: "param".to_string(),
                    delta: 5,
                    limit: None,
                })],
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![g_card], &[1.0; 6], 30, 10, None);
    play(&mut s, 0, &mut rng);
    // Growth updates s.mods[0].param += 5, while current card run uses snapshotted mods (matching sim.py:662):
    // first play scores 8 * 2 = 16; mods[0].param is now 5 for subsequent plays.
    assert_eq!(s.mods[0].param, 5);
    assert_eq!(s.score, 16);
    // Play the grown card again from hand: strength steps to L2 (x2.5), base = 8 + 5 = 13 -> ceil(13 * 2.5) = 33
    s.discard.clear();
    s.hand.push(0);
    s.plays_left = 1;
    s.turn_over = false;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.mods[0].param, 10);
    assert_eq!(s.score, 16 + 33);
}

// ── master-data rules & debuffs ──

#[test]
fn bad_unremove_debuff_immune_no_tag_turn_drawn_whim_mulres_upgrade() {
    // Bad = 667 permil
    let (mut s, mut rng) = make_state(vec![mk_card("a", vec![score_eff(1000)])], &[1.0; 6], 30, 10, None);
    s.set_tbuff(TurnBuff::Bad, 2);
    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 667);

    // Unremove to bottom
    let (mut s, mut rng) = make_state(vec![mk_card("a", vec![score_eff(1)])], &[1.0; 6], 30, 10, None);
    s.removed = smallvec::smallvec![3, 5, 7];
    s.deck = smallvec::smallvec![1, 2];
    apply_effects(
        &mut s,
        &[Effect::Zone {
            op: "unremove".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
        &mut rng,
        None,
        0,
    );
    assert!(s.removed.is_empty());
    assert_eq!(s.deck.as_slice(), &[3, 5, 7, 1, 2]);

    // Debuff immune blocks all debuff types
    let own = mk_card(
        "own",
        vec![
            gain_eff(Resource::Genki, 15.0),
            Effect::Buff {
                kind: "no_genki".to_string(),
                value: 0.0,
                turns: Some(2),
                per: String::new(),
            },
        ],
    );
    let (mut s, mut rng) = make_state(vec![own], &[1.0; 6], 30, 10, None);
    s.debuff_immune = 1;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.debuff_immune, 0);
    assert_eq!(s.tbuff(TurnBuff::NoGenki), 0);

    // Family card ban no_tag:motivation
    let mut mot = mk_card("m", vec![gain_eff(Resource::Motivation, 3.0)]);
    mot.card_type = CardType::Mental;
    let (mut s, mut rng) = make_state(vec![mot, mk_card("a", vec![score_eff(1)])], &[1.0; 6], 30, 10, None);
    apply_effects(
        &mut s,
        &[Effect::Buff {
            kind: "no_tag:motivation".to_string(),
            value: 0.0,
            turns: Some(1),
            per: String::new(),
        }],
        &mut rng,
        None,
        0,
    );
    assert!(!playable(&s, 0) && playable(&s, 1));

    // turn_drawn runs after draw, turn_start runs before draw
    let mut lib = BTreeMap::new();
    lib.insert("filler+".to_string(), mk_card("filler+", vec![score_eff(2)]));
    for ev in [TriggerEvent::TurnDrawn, TriggerEvent::TurnStart] {
        let (mut s, mut rng) = make_state(vec![], &[1.0; 6], 30, 10, Some(&lib));
        s.triggers.push(TriggerEntry {
            id: 1,
            trigger: Arc::new(TriggerData {
                event: ev,
                then: vec![Effect::Zone {
                    op: "upgrade_hand".to_string(),
                    n: 1,
                    src: String::new(),
                    where_: String::new(),
                    name: String::new(),
                }],
                filter: String::new(),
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
        });
        begin(&mut s, &mut rng);
        let ups = s.hand.iter().filter(|&&i| s.card(i).upgraded).count();
        assert_eq!(ups, if ev == TriggerEvent::TurnDrawn { 3 } else { 0 });
    }

    // Whim assigns random costs starting turn 2
    let (mut s, mut rng) = make_state(vec![], &[1.0; 6], 30, 12, None);
    s.set_tbuff(TurnBuff::Whim, 3);
    begin(&mut s, &mut rng);
    assert!(s.whim.is_empty());
    end_turn(&mut s, &mut rng);
    assert_eq!(s.whim.len(), s.hand.len());
    for &(inst, cost) in &s.whim {
        assert!(WHIM_COSTS.contains(&cost));
        assert_eq!(stamina_cost(&s, inst), cost);
    }

    // MulRes skips gain buffs and metamorphosis
    let (mut s, mut rng) = make_state(vec![], &[1.0; 6], 30, 10, None);
    s.focus = 10;
    s.meta = MetaPhase::Prep;
    s.add_pct(PctKind::Gain(Resource::Focus), 50.0, None);
    apply_effects(
        &mut s,
        &[Effect::MulRes {
            res: Resource::Focus,
            factor: 2.0,
        }],
        &mut rng,
        None,
        0,
    );
    assert_eq!(s.focus, 20);

    // Kanji 一 -> ー upgrade fallback
    let base = mk_card("ドリーマ一", vec![gain_eff(Resource::Impression, 1.0)]);
    let plus = mk_card("ドリーマー+", vec![gain_eff(Resource::Impression, 4.0)]);
    let mut lib2 = BTreeMap::new();
    lib2.insert("ドリーマ一".to_string(), base.clone());
    lib2.insert("ドリーマー+".to_string(), plus);
    let (mut s, _) = make_state(vec![base], &[1.0; 6], 30, 10, Some(&lib2));
    upgrade_inst(&mut s, 0);
    assert_eq!(s.card(0).name, "ドリーマー+");
}

#[test]
fn choice_points_and_add_stage() {
    let copy_card = mk_card(
        "copy",
        vec![Effect::Zone {
            op: "copy_hand_bottom".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
    );
    let target = mk_card("target", vec![score_eff(5)]);
    let (s, _) = make_state(vec![copy_card, target], &[1.0; 6], 30, 5, None);
    let cps = choice_points(&s, Action::Play(0), &[ForcedChoice::Name("target".to_string())]);
    assert_eq!(cps.len(), 1);
    assert_eq!(cps[0].kind, "copy_hand_bottom");
    assert!(matches!(&cps[0].chosen, OptionKey::Card { name, .. } if name == "target"));

    // add_stage with turn_types and StageStart + Delayed
    let (mut s, mut rng) = make_state(vec![], &[2.0, 3.0, 4.0], 30, 10, None);
    let mut events = BTreeMap::new();
    events.insert(2usize, vec![gain_eff(Resource::Focus, 4.0)]);
    let items = vec![vec![Effect::StageStart {
        then: vec![
            gain_eff(Resource::Good, 2.0),
            Effect::Delayed {
                turns: 2,
                then: vec![gain_eff(Resource::Motivation, 3.0)],
                at_end: false,
            },
        ],
    }]];
    add_stage(
        &mut s,
        &events,
        &items,
        Some(&[TurnType::Vo, TurnType::Da, TurnType::Vi]),
        0,
        0,
    );
    begin(&mut s, &mut rng);
    assert_eq!(s.good, 2);
    assert_eq!(s.focus, 0);
    step(&mut s, Action::Rest, &mut rng); // -> turn 2
    assert_eq!(s.focus, 4);
    assert_eq!(s.motivation, 0);
    step(&mut s, Action::Rest, &mut rng); // -> turn 3 (1 + 2)
    assert_eq!(s.motivation, 3);
}

#[test]
fn full_rollout_with_real_rule_db() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real cards");

    let deck_names = [
        "リアクションの基本",
        "ハッスル",
        "存在感+",
        "ひと呼吸+",
        "表情の基本",
        "立ち位置チェック+",
        "アピールの基本",
        "ポーズの基本",
        "ステップの基本",
        "パフォーマンスの基本",
    ];
    let deck: Vec<Card> = deck_names
        .iter()
        .map(|n| lib.get(*n).unwrap_or_else(|| panic!("missing card {n}")).clone())
        .collect();
    let turns = [2.0, 3.0, 2.5, 4.0, 3.0, 5.0, 4.0, 6.0];
    let mut rng = Rng::seed_from_u64(42);
    let mut s = new_state(&deck, &turns, 40, &mut rng, None, Some(&lib), true);

    while !s.done {
        let acts = legal_actions(&s);
        assert!(!acts.is_empty());
        // Pick first playable card when available, else rest
        let chosen = if acts.len() > 1 {
            acts[rng.gen_range(acts.len() - 1)]
        } else {
            acts[0]
        };
        step(&mut s, chosen, &mut rng);
    }

    assert!(s.done);
    assert!(s.score > 0, "expected positive score in real-deck rollout");
    assert_eq!(s.turn, turns.len() + 1);
    let _ = BTreeSet::<String>::new();
}

#[test]
fn reshuffle_u_backward_fy_pinned_continuous_and_straddling() {
    use std::sync::Arc;

    // 6 distinct cards: 2 turns of 3 draws per cycle; R1 consumes 5 uniforms, R2 consumes next 5.
    let deck: Vec<Card> = (0..6)
        .map(|i| mk_card(&format!("C{i}"), vec![score_eff((i + 1) as i32)]))
        .collect();
    let u = [0.21, 0.77, 0.09, 0.61, 0.34, 0.88, 0.15, 0.49, 0.92, 0.11];
    let intervals: Vec<(f64, f64)> = u.iter().map(|&x| (x - 0.001, x + 0.001)).collect();

    let back_fy = |src: &[usize], us: &[f64]| -> Vec<usize> {
        let mut arr = src.to_vec();
        let n = arr.len();
        for step in 0..(n - 1) {
            let i = n - 1 - step;
            let m = i + 1;
            let j = ((us[step] * (m as f64)) as usize).min(m - 1);
            arr.swap(i, j);
        }
        arr
    };
    let exp_r1 = back_fy(&[0, 1, 2, 3, 4, 5], &u[0..5]);
    let exp_r2 = back_fy(&exp_r1, &u[5..10]);

    for seed in 0..8u64 {
        let mut rng = Rng::seed_from_u64(seed);
        let mut s = new_state(&deck, &[1.0; 8], 30, &mut rng, None, None, false);
        s.deck = (0..6).rev().collect(); // top = 0, 1, 2, 3, 4, 5
        s.reshuffle_u = Some(Arc::from(intervals.clone().into_boxed_slice()));
        s.reshuffle_pos = 0;
        begin(&mut s, &mut rng);

        let mut hands = Vec::new();
        for _ in 0..6 {
            hands.push(s.hand.to_vec());
            step(&mut s, Action::Rest, &mut rng);
        }
        assert_eq!(hands[0], vec![0, 1, 2]);
        assert_eq!(hands[1], vec![3, 4, 5]);
        assert_eq!([hands[2].clone(), hands[3].clone()].concat(), exp_r1);
        assert_eq!([hands[4].clone(), hands[5].clone()].concat(), exp_r2);
        assert_eq!(s.reshuffle_pos, 15); // T6->T7 triggered R3 (pos 10 -> 15)
    }

    // Straddling interval: [0.4, 0.6) for m=4 overlaps ONLY j=1 and j=2
    let deck4: Vec<Card> = (0..4)
        .map(|i| mk_card(&format!("D{i}"), vec![score_eff(1)]))
        .collect();
    let straddle: Arc<[(f64, f64)]> = Arc::from(vec![(0.4, 0.6), (0.01, 0.05), (0.01, 0.05)]);
    let mut last_cards = BTreeSet::new();
    for seed in 0..100u64 {
        let mut rng = Rng::seed_from_u64(seed);
        let mut s = new_state(&deck4, &[1.0; 4], 30, &mut rng, None, None, false);
        s.deck.clear();
        s.discard = smallvec::smallvec![0, 1, 2, 3];
        s.reshuffle_u = Some(Arc::clone(&straddle));
        s.reshuffle_pos = 0;
        begin(&mut s, &mut rng);
        assert_eq!(s.reshuffle_pos, 3);
        assert_eq!(s.deck.len(), 1);
        last_cards.insert(s.deck[0]);
    }
    assert_eq!(last_cards, BTreeSet::from([1, 2]));
}
