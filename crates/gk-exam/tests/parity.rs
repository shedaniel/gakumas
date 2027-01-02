use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use std::sync::Arc;

use gk_exam::{
    Action, DRINK_BASE, ExamRng, ForcedChoice, MetaPhase, Objective, OptionKey, PctKind, REST, Rng,
    SearchConfig, State, TriggerEntry, TurnBuff, WHIM_COSTS, add_stage, apply, apply_effects,
    begin, choice_points, end_turn, evaluate, legal_actions, lesson_outcome, new_state, playable,
    stamina_cost, step, upgrade_inst,
};
use gk_rules::{
    Card, CardFlag, CardModData, CardModRule, CardRule, CardType, CmpOp, Cond, Effect,
    Resource, StanceKind, TriggerData, TriggerEvent, TriggerRule, TurnType, ValueSource,
    load_cards, load_drinks,
};

mod common;

use common::{gain_eff, mk_card_full, rules_dir as repeat_test_rules_dir, score_eff};

fn mk_card(name: &str, effects: Vec<Effect>) -> Card {
    mk_card_full(name, "センス", CardType::Active, "R", 0, effects)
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
                per: String::new(),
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
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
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
            per_turn: None,
            fired_this_turn: 0,
            replay_self: false,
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

// ── P-drinks & produce lesson mode ──

#[test]
fn drink_action_encoding_never_collides_with_rest_or_cards() {
    assert_eq!(Action::Rest.to_i32(), REST);
    assert_eq!(Action::from_i32(REST), Action::Rest);
    assert_eq!(Action::Play(0).to_i32(), 0);
    assert_eq!(Action::from_i32(0), Action::Play(0));
    for slot in 0..5usize {
        let code = Action::Drink(slot).to_i32();
        assert_eq!(code, DRINK_BASE - slot as i32);
        assert_ne!(code, REST);
        assert!(code < REST);
        assert_eq!(Action::from_i32(code), Action::Drink(slot));
    }
}

#[test]
fn drink_usage_does_not_spend_plays_left_and_uses_direct_false() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    let (mut s, mut rng) = make_state(vec![mk_card("hit", vec![score_eff(10)])], &[1.0; 4], 30, 6, None);
    // Two identical 初星水 plus アイスコーヒー (tests deduplication + slot consumption)
    s.set_drinks(&[
        drinks["初星水"].clone(),
        drinks["初星水"].clone(),
        drinks["アイスコーヒー"].clone(),
    ]);

    // Install a `direct=true` trigger on focus gain: drink must NOT trigger it (`direct=false`).
    s.triggers.push(TriggerEntry {
        id: 999,
        trigger: Arc::new(TriggerData {
            event: TriggerEvent::Gain,
            then: vec![gain_eff(Resource::Genki, 50.0)],
            filter: "focus".to_string(),
            n: 1,
            limit: None,
            turns: None,
            cond: None,
            until: None,
            direct: true,
        }),
        left: None,
        expiry: None,
        count: 0,
        owner: None,
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
    });

    // Deduplicated: card 0, Drink(0) (not Drink(1) since same name), Drink(2), Rest
    assert_eq!(
        legal_actions(&s),
        vec![Action::Play(0), Action::Drink(0), Action::Drink(2), Action::Rest]
    );
    assert_eq!(s.plays_left, 1);

    // Drink アイスコーヒー (slot 2): focus +3, plays_left unchanged, turn not over, direct trigger skipped
    step(&mut s, Action::Drink(2), &mut rng);
    assert_eq!((s.focus, s.genki, s.plays_left, s.turn_over, s.cards_used), (3, 0, 1, false, 0));
    assert_eq!(s.remaining_drinks(), 2);

    // Drink 初星水 (slot 0): scores 10 + 3 focus = 13, plays_left still 1, slot 1 now surfaces
    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!((s.score, s.plays_left, s.turn_over), (13, 1, false));
    assert_eq!(
        legal_actions(&s),
        vec![Action::Play(0), Action::Drink(1), Action::Rest]
    );

    // Play the card: scores 10 + 3 = 13 -> total 26, turn advances to turn 2
    step(&mut s, Action::Play(0), &mut rng);
    assert_eq!((s.score, s.turn, s.remaining_drinks()), (26, 2, 1));
}

#[test]
fn real_compiled_drinks_execute_special_effects() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real cards");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 1. 初星ホエイプロテイン (+1 play), 初星湯 (+1 turn, -2 stamina, double_cost), 初星黒酢 (hand_pick + next_cost 0 x2)
    let mut target = mk_card("pick_me", vec![score_eff(15)]);
    target.cost = 6;
    target.unique = true;
    let mut rng = Rng::seed_from_u64(0);
    let (pool, ids) = gk_exam::CardPool::build(&[mk_card("a", vec![score_eff(5)]), target], &lib);
    let mut s = gk_exam::new_state_with_pool(Arc::new(pool), &ids, &[1.0; 3], 30, &mut rng, None, false);
    s.hand = smallvec::smallvec![0];
    s.deck = smallvec::smallvec![1];
    s.set_drinks(&[
        drinks["初星ホエイプロテイン"].clone(),
        drinks["初星湯"].clone(),
        drinks["初星黒酢"].clone(),
    ]);

    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!(s.plays_left, 2);

    step(&mut s, Action::Drink(1), &mut rng);
    assert_eq!((s.max_turns, s.stamina, s.tbuff(TurnBuff::DoubleCost)), (4, 28, 1));

    s.forced = vec![ForcedChoice::Name("pick_me".to_string())];
    step(&mut s, Action::Drink(2), &mut rng);
    assert_eq!(s.hand.len(), 2);
    assert_eq!(s.card(s.hand[1]).name, "pick_me");
    assert_eq!(s.next_cost, Some((0, 2)));
    assert_eq!(stamina_cost(&s, s.hand[1]), 0);
    assert_eq!(s.stamina, 26);

    // 2. 初星スペシャル青汁 generates an upgraded SSR card into hand
    let (mut s2, mut rng2) = make_state(vec![mk_card("a", vec![score_eff(1)])], &[1.0; 3], 30, 2, Some(&lib));
    s2.set_drinks(&[drinks["初星スペシャル青汁"].clone()]);
    step(&mut s2, Action::Drink(0), &mut rng2);
    assert_eq!(s2.hand.len(), 2);
    let gen = s2.card(s2.hand[1]);
    assert!(gen.upgraded && gen.rarity == "SSR");
}

#[test]
fn lesson_early_exit_preserves_stamina_and_clear_pct_le() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 1. Card play hitting perfect_score ends lesson immediately without turn-end / further turns
    let mut big = mk_card("big", vec![score_eff(50)]);
    big.cost = 4;
    let mut clear_gated = mk_card("clear_only", vec![score_eff(20)]);
    clear_gated.conds = vec![Cond::ClearPctLe { value: 100.0, negate: false }];
    let (mut s, mut rng) = make_state(vec![big, clear_gated], &[1.0; 5], 30, 4, None);
    s.set_lesson(Some(40), Some(80));
    s.set_drinks(&[drinks["初星水"].clone()]);
    assert!(playable(&s, 1)); // score 0 <= 40

    // Play big (score 50 > clear_score 40, < perfect_score 80): advances to turn 2, clear_only now blocked
    step(&mut s, Action::Play(0), &mut rng);
    assert!(!s.done);
    assert_eq!((s.score, s.stamina, s.turn), (50, 26, 2));
    s.hand = smallvec::smallvec![1];
    assert!(!playable(&s, 1)); // 50 > clear_score 40 => clear_pct_le(100) is false

    // Set score to 75 and drink 初星水 (+10 -> 85 >= 80): ends immediately, stamina preserved at 26!
    s.score = 75;
    step(&mut s, Action::Drink(0), &mut rng);
    assert!(s.done && s.turn_over);
    assert_eq!((s.score, s.stamina, s.turn), (85, 26, 2));
    assert!(legal_actions(&s).is_empty());

    // 2. Turn-end 好印象 hitting perfect_score also ends immediately
    let imp_card = mk_card("imp", vec![gain_eff(Resource::Impression, 20.0)]);
    let (mut s2, mut rng2) = make_state(vec![imp_card], &[2.0; 5], 25, 4, None);
    s2.set_lesson(Some(20), Some(30));
    step(&mut s2, Action::Play(0), &mut rng2); // turn end scores 20 * 2.0 = 40 >= 30
    assert!(s2.done && s2.turn_over);
    assert_eq!((s2.score, s2.stamina, s2.turn), (40, 25, 1));
}

#[test]
fn search_uses_drinks_and_prefers_higher_hp_in_lessons() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 1. Drink search: on the last turn with a weak hand card (score 1) and 初星水 (score 10),
    // drinking 初星水 before playing beats playing the card directly (11 vs 1).
    let (mut s, _) = make_state(vec![mk_card("tap", vec![score_eff(1)])], &[1.0], 30, 0, None);
    s.set_drinks(&[drinks["初星水"].clone()]);
    let cfg = SearchConfig {
        max_rollouts: Some(32),
        seed: 7,
        ..Default::default()
    };
    let res = evaluate(&s, &cfg, None);
    assert_eq!(res.best_action, Action::Drink(0), "search should use 初星水 before ending the last turn");

    // 2. Lesson HP preservation: two cards both hit perfect_score=20 immediately,
    // one costs 8 HP (score 30 overkill), the other costs 0 HP (score 20 exact).
    let mut expensive = mk_card("overkill", vec![score_eff(30)]);
    expensive.cost = 8;
    let cheap = mk_card("exact_cheap", vec![score_eff(20)]);
    let (mut s2, _) = make_state(vec![expensive, cheap], &[1.0; 4], 30, 4, None);
    s2.set_lesson(Some(10), Some(20));

    let mut c_exp = s2.clone();
    let mut r = Rng::seed_from_u64(0);
    step(&mut c_exp, Action::Play(0), &mut r);
    let mut c_cheap = s2.clone();
    step(&mut c_cheap, Action::Play(1), &mut r);
    assert!(c_exp.done && c_cheap.done);
    assert!(lesson_outcome(&c_cheap) > lesson_outcome(&c_exp));

    let cfg2 = SearchConfig {
        max_rollouts: Some(32),
        seed: 7,
        objective: Objective::Lesson,
        ..Default::default()
    };
    let res2 = evaluate(&s2, &cfg2, None);
    assert_eq!(res2.best_action, Action::Play(1), "lesson search should prefer higher remaining HP once target is hit");
}

#[test]
fn scripted_drink_and_lesson_parity_sequence() {
    // Deterministic sequence mirrored identically in server/tests/exam/test_drinks_lesson.py
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    let mut strike = mk_card("strike", vec![score_eff(12)]);
    strike.cost = 3;
    let mut buff = mk_card("buff", vec![gain_eff(Resource::Focus, 4.0)]);
    buff.cost = 2;
    let (mut s, mut rng) = make_state(vec![strike, buff], &[2.0, 2.0, 2.0, 2.0], 30, 2, None);
    s.set_lesson(Some(40), Some(80));
    s.set_drinks(&[drinks["ブーストエキス"].clone(), drinks["初星水"].clone()]);

    // Drink ブーストエキス: score_boost +30% (3t), half_cost (3t), -2 HP -> hp 28
    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!((s.stamina, s.plays_left, s.turn, s.done), (28, 1, 1, false));
    // Play strike: cost ceil(3 * 0.5)=2 -> hp 26; score ceil(ceil(12 * 1.3) * 2.0) = ceil(16 * 2) = 32
    step(&mut s, Action::Play(0), &mut rng);
    assert_eq!((s.score, s.stamina, s.turn, s.done), (32, 26, 2, false));
    // Drink 初星水 on turn 2: score += ceil(ceil(10 * 1.3) * 2.0) = 26 -> total 58, plays_left still 1
    step(&mut s, Action::Drink(1), &mut rng);
    assert_eq!((s.score, s.stamina, s.plays_left, s.turn, s.done), (58, 26, 1, 2, false));
    // Give hand strike again and finish lesson: +32 -> 90 >= 80, done immediately on turn 2, hp=24
    s.hand = smallvec::smallvec![0];
    step(&mut s, Action::Play(0), &mut rng);
    assert_eq!((s.score, s.stamina, s.turn, s.done, s.remaining_drinks()), (90, 24, 2, true, 0));
}

#[test]
fn replay_turn_drawn_last_turn() {
    // Mirrors 光り輝く道しるべ+: 好印象+4, やる気+3, スキルカード使用数追加+1,
    // 再演：最終ターンのターン開始後、自身を再使用（3回まで・ターン内1回まで）
    let mut guide = mk_card(
        "光り輝く道しるべ+",
        vec![
            gain_eff(Resource::Impression, 4.0),
            gain_eff(Resource::Motivation, 3.0),
            Effect::ExtraPlay { n: 1 },
            Effect::Replay {
                event: gk_rules::TriggerRule::Trigger(TriggerData {
                    event: TriggerEvent::TurnDrawn,
                    then: vec![],
                    filter: String::new(),
                    n: 0,
                    limit: None,
                    turns: None,
                    cond: Some(Cond::LastTurn { negate: false }),
                    until: None,
                    direct: false,
                }),
                limit: 3,
                per_turn: 1,
            },
        ],
    );
    guide.once = true;
    guide.cost = 4;
    let filler = mk_card("filler", vec![score_eff(1)]);

    let (mut s, mut rng) = make_state(vec![guide, filler.clone(), filler], &[1.0; 3], 30, 1, None);
    let guide_inst = s.hand.iter().copied().find(|&i| s.card(i).name == "光り輝く道しるべ+").unwrap();

    // Turn 1: play guide -> pays cost 4, gains +4 impression, +3 motivation, +1 play, goes to removed,
    // installs 1 replay trigger, zero skipped.
    step(&mut s, Action::Play(guide_inst), &mut rng);
    assert_eq!(s.turn, 1);
    assert_eq!(s.stamina, 26);
    assert_eq!(s.impression, 4);
    assert_eq!(s.motivation, 3);
    assert_eq!(s.plays_left, 1);
    assert!(s.removed.contains(&guide_inst));
    assert!(s.skipped.is_empty());
    assert_eq!(s.triggers.len(), 1);
    assert!(s.triggers[0].replay_self);

    // End turn 1 -> turn 2 (not last turn): replay must NOT fire
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 2);
    assert_eq!(s.motivation, 3);
    assert_eq!(s.plays_left, 1);

    // End turn 2 -> turn 3 (last turn): replay MUST fire cost-free after draw
    let hp_before = s.stamina;
    let cards_used_before = s.cards_used;
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 3);
    // Rest healed +2 (capped at 30), replay paid 0 stamina
    assert_eq!(s.stamina, (hp_before + 2).min(s.max_stamina));
    assert_eq!(s.motivation, 6, "replay should grant +3 motivation again");
    assert_eq!(s.plays_left, 2, "replay should grant +1 extra play on turn 3");
    assert_eq!(s.cards_used, cards_used_before + 1);
    // Trigger must NOT be duplicated by replay, and left should decrement 3 -> 2
    assert_eq!(s.triggers.len(), 1);
    assert_eq!(s.triggers[0].left, Some(2));
}

#[test]
fn replay_on_used_respects_per_turn_and_limit() {
    // Mirrors お姉さんの感覚+ / クールすぎるアイドル+:
    // 再演：スキルカード使用後、自身を再使用（2回まで・ターン内1回まで）
    let mut encore = mk_card(
        "encore",
        vec![
            gain_eff(Resource::Focus, 3.0),
            Effect::Replay {
                event: gk_rules::TriggerRule::Trigger(TriggerData {
                    event: TriggerEvent::Used,
                    then: vec![],
                    filter: String::new(),
                    n: 0,
                    limit: None,
                    turns: None,
                    cond: None,
                    until: None,
                    direct: false,
                }),
                limit: 2,
                per_turn: 1,
            },
        ],
    );
    encore.once = true;
    let mut extra = mk_card("extra", vec![Effect::ExtraPlay { n: 1 }]);
    extra.cost = 0;

    let (mut s, mut rng) = make_state(
        vec![encore, extra.clone(), extra.clone(), extra.clone(), extra],
        &[1.0; 4],
        30,
        1,
        None,
    );
    s.plays_left = 4;
    let enc_i = s.hand.iter().copied().find(|&i| s.card(i).name == "encore").unwrap();

    // Initial play must NOT self-trigger replay
    step(&mut s, Action::Play(enc_i), &mut rng);
    assert_eq!(s.focus, 3);
    assert_eq!(s.triggers[0].left, Some(2));
    assert_eq!(s.triggers[0].fired_this_turn, 0);

    // Next card on turn 1 triggers replay #1
    let ex1 = s.hand[0];
    step(&mut s, Action::Play(ex1), &mut rng);
    assert_eq!(s.focus, 6);
    assert_eq!(s.triggers[0].left, Some(1));
    assert_eq!(s.triggers[0].fired_this_turn, 1);

    // Second card on turn 1 must NOT trigger replay (per_turn = 1)
    let ex2 = s.hand[0];
    step(&mut s, Action::Play(ex2), &mut rng);
    assert_eq!(s.focus, 6);
    assert_eq!(s.triggers[0].left, Some(1));

    // Advance to turn 2: fired_this_turn resets, playing a card triggers replay #2 and exhausts limit
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 2);
    let ex3 = s.hand[0];
    step(&mut s, Action::Play(ex3), &mut rng);
    assert_eq!(s.focus, 9);
    assert!(s.triggers.is_empty(), "replay trigger should be removed once limit reaches 0");
}

#[test]
fn replay_every_turns_fires_at_interval() {
    // Mirrors わたしだけの思い出+: 再演：2ターンごとに、体力が80%以上の場合、自身を再使用（2回まで・ターン内1回まで）
    let mut mem = mk_card(
        "mem",
        vec![
            gain_eff(Resource::Focus, 2.0),
            Effect::Replay {
                event: gk_rules::TriggerRule::Trigger(TriggerData {
                    event: TriggerEvent::EveryTurns,
                    then: vec![],
                    filter: String::new(),
                    n: 2,
                    limit: None,
                    turns: None,
                    cond: Some(Cond::StaminaPct {
                        op: gk_rules::CmpOp::Ge,
                        value: 80.0,
                    }),
                    until: None,
                    direct: false,
                }),
                limit: 2,
                per_turn: 1,
            },
        ],
    );
    mem.once = true;
    let filler = mk_card("filler", vec![score_eff(1)]);

    let (mut s, mut rng) = make_state(vec![mem, filler.clone(), filler], &[1.0; 6], 30, 1, None);
    let mem_i = s.hand.iter().copied().find(|&i| s.card(i).name == "mem").unwrap();
    step(&mut s, Action::Play(mem_i), &mut rng);
    assert_eq!(s.focus, 2);
    assert_eq!(s.turn, 2, "playing mem ended turn 1; turn 2 start is count=1 (no fire yet)");
    assert_eq!(s.focus, 2);

    // Turn 2 -> Turn 3: count=2 -> fires!
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 3);
    assert_eq!(s.focus, 4);

    // Turn 3 -> Turn 4: count=3 -> no fire
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 4);
    assert_eq!(s.focus, 4);

    // Turn 4 -> Turn 5: count=4 -> fires (#2, limit exhausted)
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 5);
    assert_eq!(s.focus, 6);
    assert!(s.triggers.is_empty());
}

#[test]
fn filtered_next_cost_and_res_cost_up() {
    // 1. NextCost with name filter (奇跡を起こした一番星): only zeroes matching card, does not decrement on others.
    let mut setter = mk_card(
        "setter",
        vec![
            Effect::NextCost {
                value: 0,
                uses: 2,
                filter: "name:日が差す方へ".to_string(),
            },
            Effect::ExtraPlay { n: 2 },
        ],
    );
    setter.cost = 0;
    let mut target = mk_card("日が差す方へ+", vec![score_eff(5)]);
    target.cost = 6;
    let mut other = mk_card("other", vec![score_eff(2)]);
    other.cost = 4;

    let (mut s, mut rng) = make_state(vec![setter, target, other], &[1.0; 2], 30, 1, None);
    let set_i = s.hand.iter().copied().find(|&i| s.card(i).name == "setter").unwrap();
    let tgt_i = s.hand.iter().copied().find(|&i| s.card(i).name == "日が差す方へ+").unwrap();
    let oth_i = s.hand.iter().copied().find(|&i| s.card(i).name == "other").unwrap();

    step(&mut s, Action::Play(set_i), &mut rng);
    assert_eq!(stamina_cost(&s, tgt_i), 0);
    assert_eq!(stamina_cost(&s, oth_i), 4);
    // Playing non-matching card pays full cost and keeps uses=2
    step(&mut s, Action::Play(oth_i), &mut rng);
    assert_eq!(s.stamina, 26);
    assert_eq!(s.next_cost, Some((0, 2)));
    // Playing matching card pays 0 and decrements uses to 1
    step(&mut s, Action::Play(tgt_i), &mut rng);
    assert_eq!(s.stamina, 26);
    assert_eq!(s.next_cost, Some((0, 1)));

    // 2. ResCostUp (強化状態コスト増加): +50% rounded up on resource costs.
    let mut spender = mk_card("spender", vec![score_eff(10)]);
    spender.res_costs = vec![(Resource::Good, 2)];
    let mut debuffer = mk_card(
        "debuffer",
        vec![
            Effect::Buff {
                kind: "res_cost_up".to_string(),
                value: 0.0,
                turns: Some(1),
                per: String::new(),
            },
            Effect::ExtraPlay { n: 1 },
        ],
    );
    debuffer.cost = 0;
    let (mut s2, mut rng2) = make_state(vec![debuffer, spender], &[1.0; 2], 30, 1, None);
    s2.good = 2;
    let deb_i = s2.hand.iter().copied().find(|&i| s2.card(i).name == "debuffer").unwrap();
    let sp_i = s2.hand.iter().copied().find(|&i| s2.card(i).name == "spender").unwrap();
    assert!(playable(&s2, sp_i));
    step(&mut s2, Action::Play(deb_i), &mut rng2);
    // ceil(2 * 2.0) = 4 > good(2) => not playable
    assert!(!playable(&s2, sp_i));
    s2.good = 4;
    assert!(playable(&s2, sp_i));
    step(&mut s2, Action::Play(sp_i), &mut rng2);
    assert_eq!(s2.good, 0);
}

#[test]
fn produce_battle_items_and_aojiru_x() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real cards");
    let drinks = load_drinks(&rules_dir).expect("load real drinks");

    // 1. 初星スペシャル青汁X plays a generated upgraded unique SSR card cost-free with zero skips.
    let mut rng = Rng::seed_from_u64(42);
    let deck_cards: Vec<Card> = vec![lib["アピールの基本"].clone(); 4];
    let mut s = new_state(&deck_cards, &[1.0; 3], 30, &mut rng, None, Some(&lib), true);
    s.set_drinks(&[drinks["初星スペシャル青汁X"].clone()]);
    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!(s.cards_used, 1, "青汁X should play 1 generated SSR unique card");
    assert_eq!(s.plays_left, 1, "drink should not consume plays_left");
    assert!(s.skipped.is_empty(), "青汁X should have zero skipped ops: {:?}", s.skipped);

    // 2. pad_deck_basic (H.I.F応援棒) pads draw pile to 22 cards with 基本 cards;
    //    remove_basic moves all 基本 cards to removed.
    let mut sr = mk_card("sr_card", vec![score_eff(5)]);
    sr.rarity = "SR".to_string();
    let sr_cards = vec![sr; 5];
    let mut rng2 = Rng::seed_from_u64(7);
    let mut s2 = new_state(&sr_cards, &[1.0; 3], 30, &mut rng2, None, Some(&lib), false);
    add_stage(
        &mut s2,
        &BTreeMap::new(),
        &[vec![Effect::StageStart {
            then: vec![Effect::Zone {
                op: "pad_deck_basic".to_string(),
                n: 22,
                src: String::new(),
                where_: "random".to_string(),
                name: String::new(),
            }],
        }]],
        None,
        0,
        0,
    );
    begin(&mut s2, &mut rng2);
    // 22 cards in deck after stage start, then 3 drawn into hand -> 19 in deck + 3 in hand = 22 total.
    assert_eq!(s2.deck.len() + s2.hand.len(), 22);
    assert!(s2.skipped.is_empty());

    // Now test remove_basic removes all 17 added 基本 cards, leaving only the 5 SR cards.
    apply_effects(
        &mut s2,
        &[Effect::Zone {
            op: "remove_basic".to_string(),
            n: 1,
            src: String::new(),
            where_: String::new(),
            name: String::new(),
        }],
        &mut rng2,
        None,
        0,
    );
    assert_eq!(s2.removed.len(), 17);
    assert_eq!(s2.deck.len() + s2.hand.len() + s2.discard.len(), 5);

    // 3. ScorePct per removed card (最初の鳥) + move_named from removed (世界を魅了する姿)
    let mut prey = mk_card("獲物はあなた", vec![score_eff(5)]);
    prey.once = true;
    let mut bird = mk_card(
        "bird_test",
        vec![
            Effect::ScorePct {
                res: ValueSource::Genki,
                pct: 20.0,
                per: "removed:獲物はあなた".to_string(),
            },
            Effect::Zone {
                op: "move_named".to_string(),
                n: 1,
                src: "removed".to_string(),
                where_: "hand".to_string(),
                name: "獲物はあなた".to_string(),
            },
        ],
    );
    bird.cost = 0;
    let (mut s3, mut rng3) = make_state(vec![prey.clone(), prey, bird], &[1.0; 2], 30, 1, None);
    s3.genki = 50;
    // Move both 獲物はあなた into removed
    let prey_ids: Vec<usize> = s3.hand.iter().copied().filter(|&i| s3.card(i).name == "獲物はあなた").collect();
    assert_eq!(prey_ids.len(), 2);
    for pi in prey_ids {
        s3.hand.retain(|x| *x != pi);
        s3.removed.push(pi);
    }
    let bird_i = s3.hand[0];
    step(&mut s3, Action::Play(bird_i), &mut rng3);
    // 2 copies in removed * 20% of genki(50) = 40% of 50 = 20
    assert_eq!(s3.score, 20);
    // 1 copy moved back from removed to hand (at turn end it moves to discard, so removed has 1 left)
    assert_eq!(s3.removed.len(), 1);
}

#[test]
fn agitato_hand_sleepy_pitem_triggers_and_scales() {
    // 天性の才能: スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇
    let agitato_item = Effect::Trigger(TriggerData {
        event: TriggerEvent::Used,
        then: vec![Effect::ScorePct {
            res: ValueSource::Good,
            pct: 30.0,
            per: String::new(),
        }],
        filter: String::new(),
        n: 0,
        limit: None,
        turns: None,
        cond: Some(Cond::HandNamedGe {
            name: "眠気".to_string(),
            op: CmpOp::Ge,
            value: 1,
            negate: false,
        }),
        direct: false,
        until: None,
    });

    let noop = mk_card("noop", vec![]);
    let mut sleepy = mk_card("眠気", vec![]);
    sleepy.card_type = CardType::Trouble;
    sleepy.once = true;

    let (mut s, mut rng) = make_state(
        vec![noop.clone(), sleepy, noop],
        &[2.0; 4],
        30,
        10,
        None,
    );
    apply_effects(&mut s, &[agitato_item], &mut rng, None, 0);
    s.good = 10;
    s.perfect = 2;
    s.focus = 5;
    s.add_pct(PctKind::ScoreBoost, 50.0, Some(2));
    s.plays_left = 3;

    // 1) Play noop while 眠気 is in hand -> triggers ScorePct(Good, 30)
    // base = 10 * 0.3 = 3.0; v = ceil(3 + 5) = 8
    // m = (1 + (0.5 + 0.1 * 10)) * 1.5 = 2.5 * 1.5 = 3.75
    // ceil(8 * 3.75) = 30; * turn_mult(2.0) = 60
    let noop_idx = s.hand.iter().copied().find(|&i| s.card(i).name == "noop").unwrap();
    apply(&mut s, Action::Play(noop_idx), &mut rng);
    assert_eq!(s.score, 60);

    // 2) Play 眠気 away (once -> removed, no longer in hand when Used fires) -> must NOT trigger
    let sleepy_idx = s.hand.iter().copied().find(|&i| s.card(i).name == "眠気").unwrap();
    apply(&mut s, Action::Play(sleepy_idx), &mut rng);
    assert_eq!(s.score, 60);

    // 3) Play another noop with no 眠気 in hand -> must NOT trigger
    let noop2_idx = s.hand.iter().copied().find(|&i| s.card(i).name == "noop").unwrap();
    apply(&mut s, Action::Play(noop2_idx), &mut rng);
    assert_eq!(s.score, 60);
}

#[test]
fn hand_trouble_ge_and_agitato_plus() {
    // 天性の才能+: 元気+1, 好調の50%分パラメータ上昇 when 眠気 >= 1 in hand
    let agitato_plus = Effect::Trigger(TriggerData {
        event: TriggerEvent::Used,
        then: vec![
            Effect::Gain {
                res: Resource::Genki,
                amount: 1.0,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            },
            Effect::ScorePct {
                res: ValueSource::Good,
                pct: 50.0,
                per: String::new(),
            },
        ],
        filter: String::new(),
        n: 0,
        limit: None,
        turns: None,
        cond: Some(Cond::HandNamedGe {
            name: "眠気".to_string(),
            op: CmpOp::Ge,
            value: 1,
            negate: false,
        }),
        direct: false,
        until: None,
    });
    // Sibling HandTroubleGe condition
    let trouble_trig = Effect::Trigger(TriggerData {
        event: TriggerEvent::Used,
        then: vec![Effect::Gain {
            res: Resource::Focus,
            amount: 2.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        }],
        filter: String::new(),
        n: 0,
        limit: None,
        turns: None,
        cond: Some(Cond::HandTroubleGe {
            op: CmpOp::Ge,
            value: 1,
            negate: false,
        }),
        direct: false,
        until: None,
    });

    let noop = mk_card("noop", vec![]);
    let mut sleepy = mk_card("眠気", vec![]);
    sleepy.card_type = CardType::Trouble;
    sleepy.once = true;

    let (mut s, mut rng) = make_state(vec![noop.clone(), sleepy, noop], &[1.0; 4], 30, 10, None);
    apply_effects(&mut s, &[agitato_plus, trouble_trig], &mut rng, None, 0);
    s.good = 10;
    s.plays_left = 3;

    // Play noop with 眠気 in hand: genki +1, score_pct(good, 50) = ceil(5 * 1.5) = 8, focus +2
    let noop_idx = s.hand.iter().copied().find(|&i| s.card(i).name == "noop").unwrap();
    apply(&mut s, Action::Play(noop_idx), &mut rng);
    assert_eq!((s.genki, s.score, s.focus), (1, 8, 2));

    // Play 眠気 away -> neither trigger fires
    let sleepy_idx = s.hand.iter().copied().find(|&i| s.card(i).name == "眠気").unwrap();
    apply(&mut s, Action::Play(sleepy_idx), &mut rng);
    assert_eq!((s.genki, s.score, s.focus), (1, 8, 2));
}

#[test]
fn sumika_tsubasa_and_atashitachi_no_yakusoku_items() {
    use gk_rules::load_item_db;

    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real cards");
    let items = load_item_db(&rules_dir).expect("load real items");

    // 1. 翼 (Campus mode!! Sumika): after リスタート with genki>=7 -> impression x1.5, immediate -2 stamina,
    //    next turn move また、飛べる from removed to hand.
    let tsubasa = &items["翼"];
    assert_eq!(tsubasa.status.as_deref(), Some("ok"));
    let deck = vec![
        lib["また、飛べる"].clone(),
        lib["リスタート"].clone(),
        lib["アピールの基本"].clone(),
        lib["アピールの基本"].clone(),
    ];
    let mut rng = Rng::seed_from_u64(11);
    let mut s = new_state(&deck, &[1.0; 4], 30, &mut rng, None, Some(&lib), false);
    add_stage(&mut s, &BTreeMap::new(), &[tsubasa.rules.clone()], None, 0, 0);
    begin(&mut s, &mut rng);

    // Ensure また、飛べる and リスタート are in hand for deterministic test
    let fly_i = (0..s.cards.len()).find(|&i| s.card(i).name == "また、飛べる").unwrap();
    let restart_i = (0..s.cards.len()).find(|&i| s.card(i).name == "リスタート").unwrap();
    s.deck.retain(|x| *x != fly_i && *x != restart_i);
    s.hand.retain(|x| *x != fly_i && *x != restart_i);
    s.hand.push(fly_i);
    s.hand.push(restart_i);
    s.genki = 12; // また、飛べる (cost 4, +1) -> 9; リスタート (cost 4, +2) -> 7 (>=7) without touching stamina
    let hp_before = s.stamina;

    apply(&mut s, Action::Play(fly_i), &mut rng);
    assert!(s.removed.contains(&fly_i), "また、飛べる is once and should be removed");
    assert_eq!(s.impression, 3);
    apply(&mut s, Action::Play(restart_i), &mut rng);
    // impression: 3 + 3 = 6, then x1.5 = 9; immediate fixed stamina cost 2
    assert_eq!(s.impression, 9);
    assert_eq!(s.stamina, hp_before - 2, "翼 base must apply 固定体力消費2 immediately");
    assert!(s.skipped.is_empty(), "翼 had skipped ops: {:?}", s.skipped);

    // Advance to turn 2: また、飛べる should move from removed back into hand
    end_turn(&mut s, &mut rng);
    assert!(s.hand.contains(&fly_i), "また、飛べる should be moved from removed to hand next turn");
    assert!(!s.removed.contains(&fly_i));

    // 2. あたしたちの約束 (ときめきエモーション Sumika): turn end with fullpower_total>=13 ->
    //    いつもあなたの隣で times +1, immediate -1 stamina, next turn move it to hand (even from held).
    let yakusoku = &items["あたしたちの約束"];
    assert_eq!(yakusoku.status.as_deref(), Some("ok"));
    let deck2 = vec![
        lib["いつもあなたの隣で"].clone(),
        lib["アピールの基本"].clone(),
        lib["アピールの基本"].clone(),
        lib["アピールの基本"].clone(),
    ];
    let mut rng2 = Rng::seed_from_u64(22);
    let mut s2 = new_state(&deck2, &[1.0; 4], 30, &mut rng2, None, Some(&lib), false);
    add_stage(&mut s2, &BTreeMap::new(), &[yakusoku.rules.clone()], None, 0, 0);
    begin(&mut s2, &mut rng2);

    let tonari_i = (0..s2.cards.len()).find(|&i| s2.card(i).name == "いつもあなたの隣で").unwrap();
    s2.deck.retain(|x| *x != tonari_i);
    s2.hand.retain(|x| *x != tonari_i);
    s2.held.push(tonari_i);
    s2.fullpower_total = 13;
    let hp2_before = s2.stamina;

    end_turn(&mut s2, &mut rng2);
    assert_eq!(s2.mods[tonari_i].times, 1);
    assert_eq!(s2.stamina, hp2_before - 1);
    assert!(s2.hand.contains(&tonari_i), "いつもあなたの隣で should move from held to hand on next turn");
    assert!(!s2.held.contains(&tonari_i));
    assert!(s2.skipped.is_empty(), "あたしたちの約束 had skipped ops: {:?}", s2.skipped);
}

#[test]
fn legend_top_pick_gen_named_and_move_random_hand() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&rules_dir).expect("load real cards");

    // 1. 好きを集める一番星: top_pick x2 from pile
    let deck1 = vec![
        lib["好きを集める一番星"].clone(),
        lib["アピールの基本"].clone(),
        lib["ポーズの基本"].clone(),
        lib["表現の基本"].clone(),
        lib["アピールの基本+"].clone(),
    ];
    let mut rng1 = Rng::seed_from_u64(3);
    let mut s1 = new_state(&deck1, &[1.0; 3], 30, &mut rng1, None, Some(&lib), true);
    let star1 = s1.hand.iter().copied().find(|&i| s1.card(i).name == "好きを集める一番星").unwrap();
    apply(&mut s1, Action::Play(star1), &mut rng1);
    assert_eq!(s1.focus, 7);
    assert!(s1.skipped.is_empty(), "好きを集める一番星 skipped: {:?}", s1.skipped);

    // 2. 笑顔を生み出す一番星: gen_named x5 微熱ノスタルジー into deck, next turn move one to hand
    let deck2 = vec![
        lib["笑顔を生み出す一番星"].clone(),
        lib["アピールの基本"].clone(),
        lib["アピールの基本"].clone(),
        lib["アピールの基本"].clone(),
    ];
    let mut rng2 = Rng::seed_from_u64(4);
    let mut s2 = new_state(&deck2, &[1.0; 3], 30, &mut rng2, None, Some(&lib), true);
    let star2 = s2.hand.iter().copied().find(|&i| s2.card(i).name == "笑顔を生み出す一番星").unwrap();
    let count_before = s2.cards.len();
    apply(&mut s2, Action::Play(star2), &mut rng2);
    assert_eq!(s2.cards.len(), count_before + 5, "should generate 5 微熱ノスタルジー instances");
    assert!(s2.skipped.is_empty(), "笑顔を生み出す一番星 skipped: {:?}", s2.skipped);
    end_turn(&mut s2, &mut rng2);
    assert!(
        s2.hand.iter().any(|&i| s2.card(i).name.starts_with("微熱ノスタルジー")),
        "next turn should move 微熱ノスタルジー into hand"
    );

    // 3. move_random to hand with rarity ("SSR") and tag ("tag:strength")
    let mut ssr_card = mk_card("ssr_strength", vec![Effect::Stance { kind: StanceKind::Strength, level: 1 }]);
    ssr_card.rarity = "SSR".to_string();
    ssr_card.tags.insert("strength".to_string());
    let plain = mk_card("plain", vec![score_eff(1)]);
    let (mut s3, mut rng3) = make_state(vec![plain.clone(), plain.clone(), plain.clone(), ssr_card], &[1.0; 2], 30, 5, None);
    let ssr_i = (0..s3.cards.len()).find(|&i| s3.card(i).name == "ssr_strength").unwrap();
    s3.hand.retain(|x| *x != ssr_i);
    if !s3.deck.contains(&ssr_i) && !s3.discard.contains(&ssr_i) {
        s3.discard.push(ssr_i);
    }
    apply_effects(
        &mut s3,
        &[Effect::Zone {
            op: "move_random".to_string(),
            n: 1,
            src: "pile".to_string(),
            where_: "hand".to_string(),
            name: "tag:strength".to_string(),
        }],
        &mut rng3,
        None,
        0,
    );
    assert!(s3.hand.contains(&ssr_i), "move_random tag:strength should move ssr_strength into hand");
    assert!(s3.skipped.is_empty());
}

#[test]
fn scratch_trigger_mask_tracks_replacement_and_unrelated_expiry() {
    let (mut s, mut rng) = make_state(vec![filler()], &[1.0; 4], 30, 3, None);
    s.turn = 1;
    let entry = |event, expiry| TriggerEntry {
        id: 1,
        trigger: Arc::new(TriggerData {
            event,
            then: vec![gain_eff(Resource::Genki, 3.0)],
            filter: String::new(),
            n: 1,
            limit: None,
            turns: None,
            cond: None,
            until: None,
            direct: false,
        }),
        left: None,
        expiry,
        count: 0,
        owner: None,
        per_turn: None,
        fired_this_turn: 0,
        replay_self: false,
    };
    s.triggers.push(entry(TriggerEvent::Gain, Some(0)));
    let mut scratch = s.clone();
    apply(&mut scratch, Action::Rest, &mut rng);
    assert!(scratch.triggers.is_empty());
    scratch.clone_from_state(&s);
    s.triggers.clear();
    s.triggers.push(entry(TriggerEvent::Skip, None));
    scratch.clone_from_state(&s);
    apply(&mut scratch, Action::Rest, &mut rng);
    assert_eq!(scratch.genki, 3);
    assert_eq!(scratch.triggers[0].fired_this_turn, 1);
    assert_eq!(s.triggers[0].fired_this_turn, 0);
}

#[test]
fn repeat_next_timed_hatsuboshi_extract_expires_after_next_turn() {
    let drinks = load_drinks(&repeat_test_rules_dir()).expect("load drinks");
    let extract = drinks["特製ハツボシエキス"].clone();
    let active = mk_card("strike", vec![score_eff(10)]);
    let (mut s, mut rng) = make_state(vec![active.clone(); 6], &[1.0; 6], 30, 0, None);
    s.set_drinks(&[extract]);

    // T1: drink 特製ハツボシエキス (turns=1, active_only=true, uses=1), do NOT play an active card.
    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.repeat[0].turns, Some(1));
    assert!(s.repeat[0].fresh);

    // End T1 via Rest -> T2: still active (1回1ターン, no longer fresh).
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 2);
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.repeat[0].turns, Some(1));
    assert!(!s.repeat[0].fresh);

    // Branch A: playing an active card on T2 consumes the repeat and doubles the score.
    let mut s_t2 = s.clone();
    let mut rng_t2 = rng.clone();
    let strike_t2 = s_t2.hand[0];
    step(&mut s_t2, Action::Play(strike_t2), &mut rng_t2);
    assert_eq!(s_t2.score, 20);
    assert!(s_t2.repeat.is_empty());

    // Branch B: resting on T2 expires the entry before T3.
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 3);
    assert!(s.repeat.is_empty(), "特製ハツボシエキス must expire at end of T2");

    let strike_t3 = s.hand[0];
    step(&mut s, Action::Play(strike_t3), &mut rng);
    assert_eq!(s.score, 10, "expired repeat must not fire on T3");
}

#[test]
fn repeat_next_timed_same_turn_active_play_fires_and_consumes() {
    let drinks = load_drinks(&repeat_test_rules_dir()).expect("load drinks");
    let extract = drinks["特製ハツボシエキス"].clone();
    let active = mk_card("strike", vec![score_eff(10)]);
    let (mut s, mut rng) = make_state(vec![active], &[1.0; 4], 30, 10, None);
    s.set_drinks(&[extract]);

    step(&mut s, Action::Drink(0), &mut rng);
    assert_eq!(s.repeat.len(), 1);
    assert!(s.repeat[0].fresh);

    step(&mut s, Action::Play(0), &mut rng);
    assert_eq!(s.score, 20, "same-turn active play must trigger RepeatNext immediately");
    assert!(s.repeat.is_empty(), "RepeatNext must be consumed after firing");
}

#[test]
fn repeat_next_timed_duplicate_drink_does_not_stack_charges() {
    let drinks = load_drinks(&repeat_test_rules_dir()).expect("load drinks");
    let extract = drinks["特製ハツボシエキス"].clone();
    let active = mk_card("strike", vec![score_eff(10)]);
    let (mut s, mut rng) = make_state(
        vec![active.clone(), active.clone(), active.clone(), active.clone(), active],
        &[1.0; 5],
        30,
        0,
        None,
    );
    s.set_drinks(&[extract.clone(), extract]);

    // Drinking 2x 特製ハツボシエキス on T1 must NOT bank 2 charges.
    step(&mut s, Action::Drink(0), &mut rng);
    step(&mut s, Action::Drink(1), &mut rng);
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.repeat[0].uses, 1);
    assert_eq!(s.repeat[0].turns, Some(1));
    assert!(s.repeat[0].fresh);

    // Carry into T2 via Rest.
    step(&mut s, Action::Rest, &mut rng);
    assert_eq!(s.turn, 2);
    assert_eq!(s.repeat.len(), 1);
    assert!(!s.repeat[0].fresh);

    // Play two active cards on T2: only the first repeats (20 + 10 = 30, not 40).
    s.plays_left = 2;
    let first = s.hand[0];
    apply(&mut s, Action::Play(first), &mut rng);
    assert_eq!(s.score, 20);
    assert!(s.repeat.is_empty());

    let second = s.hand[0];
    apply(&mut s, Action::Play(second), &mut rng);
    assert_eq!(s.score, 30);
}

#[test]
fn repeat_next_untimed_persists_across_turns_until_consumed() {
    let active = mk_card("strike", vec![score_eff(10)]);
    let (mut s, mut rng) = make_state(
        vec![active.clone(), active.clone(), active.clone(), active],
        &[1.0; 6],
        30,
        0,
        None,
    );

    // 国民的アイドル+ style untimed RepeatNext (turns: None).
    apply_effects(
        &mut s,
        &[Effect::RepeatNext {
            n: 1,
            active_only: false,
            uses: 1,
            turns: None,
            filter: String::new(),
        }],
        &mut rng,
        None,
        0,
    );
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.repeat[0].turns, None);
    assert!(!s.repeat[0].fresh);

    // Persists across T1 -> T2 -> T3 -> T4.
    for expected_turn in 2..=4 {
        step(&mut s, Action::Rest, &mut rng);
        assert_eq!(s.turn, expected_turn);
        assert_eq!(s.repeat.len(), 1);
        assert_eq!(s.repeat[0].turns, None);
    }

    // Consumed when a card is finally played on T4.
    let card = s.hand[0];
    step(&mut s, Action::Play(card), &mut rng);
    assert_eq!(s.score, 20);
    assert!(s.repeat.is_empty());
}

#[test]
fn repeat_next_filtered_matches_named_and_mental_without_blocking() {
    let other_active = mk_card("Strike", vec![score_eff(10)]);
    let mut target_mental = mk_card("TargetCard+", vec![gain_eff(Resource::Motivation, 2.0)]);
    target_mental.card_type = CardType::Mental;
    let mut other_mental = mk_card("OtherMental", vec![gain_eff(Resource::Genki, 5.0)]);
    other_mental.card_type = CardType::Mental;

    let (mut s, mut rng) = make_state(
        vec![other_active, target_mental, other_mental],
        &[1.0; 4],
        30,
        5,
        None,
    );
    s.plays_left = 3;

    // Install a named RepeatNext first, then a mental-only RepeatNext behind it.
    apply_effects(
        &mut s,
        &[
            Effect::RepeatNext {
                n: 1,
                active_only: false,
                uses: 1,
                turns: None,
                filter: "name:TargetCard".into(),
            },
            Effect::RepeatNext {
                n: 1,
                active_only: false,
                uses: 1,
                turns: None,
                filter: "mental".into(),
            },
        ],
        &mut rng,
        None,
        0,
    );
    assert_eq!(s.repeat.len(), 2);

    // Playing an active card matches neither filter.
    let active_inst = s.hand.iter().copied().find(|&i| s.card(i).name == "Strike").unwrap();
    step(&mut s, Action::Play(active_inst), &mut rng);
    assert_eq!(s.score, 10);
    assert_eq!(s.repeat.len(), 2);

    // Playing OtherMental skips the named entry and consumes the mental entry behind it.
    let other_m = s.hand.iter().copied().find(|&i| s.card(i).name == "OtherMental").unwrap();
    step(&mut s, Action::Play(other_m), &mut rng);
    assert_eq!(s.genki, 10, "mental filter must double OtherMental without being blocked by named entry");
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.repeat[0].filter, "name:TargetCard");

    // Playing TargetCard+ matches name:TargetCard (base name match) and consumes it.
    let target_m = s.hand.iter().copied().find(|&i| s.card(i).name == "TargetCard+").unwrap();
    step(&mut s, Action::Play(target_m), &mut rng);
    assert_eq!(s.motivation, 4, "named filter must match upgraded TargetCard+");
    assert!(s.repeat.is_empty());
}

#[test]
fn repeat_next_skips_legend_rarity_cards_without_consuming() {
    // Live traces (e.g. 国民的アイドル+ -> 最高傑作 / 天下無双 / 完全無欠) confirm that
    // Legend-rarity cards never trigger スキルカード追加発動 and leave the repeat charge intact
    // for the next eligible non-Legend card.
    let legend_active = mk_card_full(
        "LegendActive",
        "センス",
        CardType::Active,
        "legend",
        0,
        vec![score_eff(10), gain_eff(Resource::Focus, 2.0)],
    );
    let ssr_active = mk_card_full(
        "SsrActive+",
        "センス",
        CardType::Active,
        "SSR",
        0,
        vec![score_eff(10)],
    );
    let (mut s, mut rng) = make_state(vec![legend_active, ssr_active], &[1.0; 4], 30, 5, None);
    s.plays_left = 2;

    // Untimed repeat (e.g. 国民的アイドル+) and timed active-only repeat (e.g. 特製ハツボシエキス).
    apply_effects(
        &mut s,
        &[
            Effect::RepeatNext {
                n: 1,
                active_only: false,
                uses: 1,
                turns: None,
                filter: String::new(),
            },
            Effect::RepeatNext {
                n: 1,
                active_only: true,
                uses: 1,
                turns: Some(2),
                filter: String::new(),
            },
        ],
        &mut rng,
        None,
        0,
    );
    assert_eq!(s.repeat.len(), 2);

    let leg_inst = s.hand.iter().copied().find(|&i| s.card(i).name == "LegendActive").unwrap();
    step(&mut s, Action::Play(leg_inst), &mut rng);
    assert_eq!(s.score, 10, "Legend card must fire only once under RepeatNext");
    assert_eq!(s.focus, 2, "Legend card effects must not double under RepeatNext");
    assert_eq!(s.repeat.len(), 2, "Legend card must not consume RepeatNext entries");

    // Next eligible non-Legend active card consumes the queued untimed repeat and fires twice.
    let ssr_inst = s.hand.iter().copied().find(|&i| s.card(i).name == "SsrActive+").unwrap();
    step(&mut s, Action::Play(ssr_inst), &mut rng);
    // Focus is 2, so each hit scores 10 + 2 = 12; repeated once -> +24 (total 34).
    assert_eq!(s.score, 34, "subsequent SSR card must consume RepeatNext and fire twice");
    assert_eq!(s.repeat.len(), 1);
}

#[test]
fn impression_scoring_ignores_good_perfect_focus_and_enthusiasm() {
    // Bug L1: %好印象 cards and end-of-turn 好印象 ticks do NOT receive 好調 / 絶好調 / 集中 / 熱意,
    // while still receiving パラメータ上昇量増加 (score_boost) and 好印象強化 (boost_impression, EoT only).
    // 1) Run #11 Final Att 2 #06: 90% of imp=23 at mult=12.84 with good=4 and score_boost=45%
    //    -> ceil(23 * 0.9) = 21 -> ceil(21 * 1.45) = 31 -> ceil(31 * 12.84) = 399 (NOT 591).
    let pct_imp = mk_card(
        "pct_imp",
        vec![Effect::ScorePct {
            res: ValueSource::Impression,
            pct: 90.0,
            per: String::new(),
        }],
    );
    let pct_genki = mk_card(
        "pct_genki",
        vec![Effect::ScorePct {
            res: ValueSource::Genki,
            pct: 100.0,
            per: String::new(),
        }],
    );
    let (mut s, mut rng) = make_state(vec![pct_imp, pct_genki], &[12.84; 4], 30, 5, None);
    s.impression = 23;
    s.good = 4;
    s.perfect = 2;
    s.focus = 10;
    s.enthusiasm = 5;
    s.add_pct(PctKind::ScoreBoost, 45.0, None);
    s.plays_left = 2;

    play(&mut s, 0, &mut rng);
    assert_eq!(s.score, 399, "ScorePct(Impression) must ignore good/perfect/focus/enthusiasm");

    // Non-Impression ScorePct (e.g. Genki) MUST still receive good/perfect/focus/enthusiasm.
    s.genki = 10;
    let before = s.score;
    play(&mut s, 1, &mut rng);
    // base=10 + focus=10 + enth=5 = 25; good=4 + perfect=2 -> mult = 1 + (0.5 + 0.4) = 1.9; * 1.45 = 2.755
    // ceil(25 * 2.755) = 69; ceil(69 * 12.84) = 886
    assert_eq!(s.score - before, 886, "ScorePct(Genki) must keep good/perfect/focus/enthusiasm");

    // 2) End-of-turn 好印象 tick with good=5, perfect=2, focus=10, boost_impression=25%, score_boost=15%, mult=21.48:
    //    imp=28 -> ceil(28 * 1.25) = 35 -> ceil(35 * 1.15) = 41 -> ceil(41 * 21.48) = 881.
    let noop = mk_card("noop", vec![]);
    let (mut s2, mut rng2) = make_state(vec![noop], &[21.48; 3], 30, 5, None);
    s2.impression = 28;
    s2.good = 5;
    s2.perfect = 2;
    s2.focus = 10;
    s2.enthusiasm = 7;
    s2.add_pct(PctKind::BoostImpression, 25.0, None);
    s2.add_pct(PctKind::ScoreBoost, 15.0, None);
    end_turn(&mut s2, &mut rng2);
    assert_eq!(s2.score, 881, "EoT impression tick must ignore good/perfect/focus/enthusiasm");
}

#[test]
fn card_if_conditions_evaluate_against_pre_effect_state() {
    // Bug L3A: Top-level `Effect::If` on a card evaluates against state BEFORE the card's own effects run.
    // 1) Gain(Impression, 7) + If(Impression >= 10 -> Buff(gain_impression, 50%, 5t))
    let star = mk_card(
        "star_like",
        vec![
            gain_eff(Resource::Impression, 7.0),
            Effect::ExtraPlay { n: 1 },
            Effect::If {
                cond: Cond::Res {
                    res: ValueSource::Impression,
                    op: CmpOp::Ge,
                    value: 10.0,
                },
                then: vec![Effect::Buff {
                    kind: "gain_impression".to_string(),
                    value: 50.0,
                    turns: Some(5),
                    per: String::new(),
                }],
            },
        ],
    );
    // Starting at imp=3: 3 < 10 before play -> must NOT trigger gain_impression +50%
    let (mut s, mut rng) = make_state(vec![star.clone()], &[1.0; 4], 30, 5, None);
    s.impression = 3;
    play(&mut s, 0, &mut rng);
    assert_eq!(s.impression, 10);
    assert_eq!(s.pct_sum(&PctKind::Gain(Resource::Impression)), 0.0);

    // Starting at imp=10: 10 >= 10 before play -> MUST trigger gain_impression +50%
    let (mut s2, mut rng2) = make_state(vec![star], &[1.0; 4], 30, 5, None);
    s2.impression = 10;
    play(&mut s2, 0, &mut rng2);
    assert_eq!(s2.impression, 17);
    assert_eq!(s2.pct_sum(&PctKind::Gain(Resource::Impression)), 50.0);

    // 2) Gain(Motivation, 4) + If(Motivation >= 6 -> Gain(Impression, 5))
    let cheer = mk_card(
        "cheer_like",
        vec![
            gain_eff(Resource::Motivation, 4.0),
            Effect::If {
                cond: Cond::Res {
                    res: ValueSource::Motivation,
                    op: CmpOp::Ge,
                    value: 6.0,
                },
                then: vec![gain_eff(Resource::Impression, 5.0)],
            },
        ],
    );
    // Starting at mot=4: 4 < 6 before play -> must NOT grant impression
    let (mut s3, mut rng3) = make_state(vec![cheer], &[1.0; 4], 30, 5, None);
    s3.motivation = 4;
    play(&mut s3, 0, &mut rng3);
    assert_eq!(s3.motivation, 8);
    assert_eq!(s3.impression, 0);

    // 3) Stance(Preserve) + If(Stance(Strength) -> Gain(Fullpower, 3)):
    //    starting in Strength -> MUST see Strength before Preserve overwrites it!
    let stance_shift = mk_card(
        "stance_shift",
        vec![
            Effect::Stance {
                kind: StanceKind::Preserve,
                level: 1,
            },
            Effect::If {
                cond: Cond::Stance {
                    name: StanceKind::Strength,
                    value: 0,
                    negate: false,
                },
                then: vec![gain_eff(Resource::Fullpower, 3.0)],
            },
        ],
    );
    let (mut s4, mut rng4) = make_state(vec![stance_shift], &[1.0; 4], 30, 5, None);
    s4.stance = Some(StanceKind::Strength);
    s4.stance_level = 1;
    play(&mut s4, 0, &mut rng4);
    assert_eq!(s4.stance, Some(StanceKind::Preserve));
    assert_eq!(s4.fullpower, 3);
}

// ── Wave 78H: Sense / Legend engine parity regressions ──

#[test]
fn legend_repeat_next_immunity_saiko_kessaku_1798758140() {
    // Live trace 氷渡香名江【メタモルフォーゼ】-produce-final-1798758140 T4-T5:
    // T4: 国民的アイドル+ -> 最高傑作 (legend). 最高傑作 fires 1x (NOT 2x), installs only ONE
    // 3-turn trigger stack (plays_left=2 on T6, NOT 3), and leaves RepeatNext unconsumed so T5
    // 鳴り止まない拍手+ (SSR) fires 2x (granting half_cost=5 vs engine's buggy 2).
    let cards = load_cards(repeat_test_rules_dir()).expect("load cards.json");
    let kokumin = cards.get("国民的アイドル+").expect("国民的アイドル+").clone();
    let saiko = cards.get("最高傑作").expect("最高傑作").clone();
    let hakushu = cards.get("鳴り止まない拍手+").expect("鳴り止まない拍手+").clone();
    assert!(saiko.rarity.eq_ignore_ascii_case("legend"));
    assert!(hakushu.rarity.eq_ignore_ascii_case("SSR"));

    let (mut s, mut rng) = make_state(
        vec![kokumin, saiko, hakushu],
        &[10.0; 8],
        30,
        10,
        Some(&cards),
    );
    s.good = 10;
    s.focus = 20;
    s.turn = 4;

    // Play 国民的アイドル+: installs 1-use RepeatNext + extra play.
    play(&mut s, 0, &mut rng);
    assert_eq!(s.repeat.len(), 1);
    assert_eq!(s.plays_left, 1);

    // Play 最高傑作 (legend): must fire ONCE, leave RepeatNext intact, and install 1 trigger.
    let score_before_saiko = s.score;
    let triggers_before = s.triggers.len();
    play(&mut s, 1, &mut rng);
    let saiko_gain = s.score - score_before_saiko;
    // Compare against a fresh identical state without RepeatNext to prove exact 1x score.
    let (mut s_ctrl, mut rng_ctrl) = make_state(
        vec![cards.get("最高傑作").unwrap().clone()],
        &[10.0; 8],
        30,
        10,
        Some(&cards),
    );
    s_ctrl.good = 9; // 国民的アイドル+ consumed 1 good
    s_ctrl.focus = 20;
    s_ctrl.turn = 4;
    play(&mut s_ctrl, 0, &mut rng_ctrl);
    assert_eq!(
        saiko_gain, s_ctrl.score,
        "最高傑作 must score exact 1x under RepeatNext (not 2x)"
    );
    assert_eq!(
        s.repeat.len(),
        1,
        "Legend card must leave pending RepeatNext unconsumed"
    );
    assert_eq!(
        s.triggers.len() - triggers_before,
        s_ctrl.triggers.len(),
        "Legend card must install only one 3-turn trigger stack"
    );

    // Next turn: 鳴り止まない拍手+ (SSR) MUST consume the preserved RepeatNext and fire 2x.
    // Put 鳴り止まない拍手+ back in hand on T5 and check half_cost / repeat consumption.
    end_turn(&mut s, &mut rng);
    assert_eq!(
        s.repeat.len(),
        1,
        "RepeatNext without turn limit must survive to T5"
    );
    assert_eq!(
        s.plays_left, 2,
        "single 最高傑作 trigger grants +1 play (plays_left=2), not +2 (plays_left=3)"
    );
    // Ensure inst 2 (鳴り止まない拍手+) is in hand for deterministic T5 play.
    if !s.hand.contains(&2) {
        s.discard.retain(|i| *i != 2);
        s.deck.retain(|i| *i != 2);
        s.hand.push(2);
    }
    let hc_before = s.tbuff(TurnBuff::HalfCost);
    play(&mut s, 2, &mut rng);
    assert!(
        s.repeat.is_empty(),
        "T5 non-Legend SSR card must consume the preserved RepeatNext"
    );
    assert!(
        s.tbuff(TurnBuff::HalfCost) - hc_before >= 4,
        "鳴り止まない拍手+ fired 2x must grant doubled half_cost turns (got {})",
        s.tbuff(TurnBuff::HalfCost) - hc_before
    );
}

#[test]
fn legend_repeat_next_immunity_tenka_musou_kanzen_muketsu_and_active_only() {
    // Live traces:
    // - 1798545687 & 1797101489: 国民的アイドル+ -> 天下無双 (legend) fires 1x, next card consumes RepeatNext.
    // - 1798027601: 国民的アイドル+ -> 完全無欠 (legend) fires 1x, next card consumes RepeatNext.
    // - Active-only RepeatNext (特製ハツボシエキス) also skips Legend active cards.
    let cards = load_cards(repeat_test_rules_dir()).expect("load cards.json");
    let kokumin = cards.get("国民的アイドル+").expect("国民的アイドル+").clone();
    let tenka = cards.get("天下無双").expect("天下無双").clone();
    let kanzen = cards.get("完全無欠").expect("完全無欠").clone();
    let step_basic = cards.get("ステップの基本").expect("ステップの基本").clone();
    let perf_basic = cards.get("パフォーマンスの基本").expect("パフォーマンスの基本").clone();
    assert!(tenka.rarity.eq_ignore_ascii_case("legend"));
    assert!(kanzen.rarity.eq_ignore_ascii_case("legend"));

    // 1) 国民的アイドル+ -> 天下無双 -> ステップの基本
    let (mut s1, mut rng1) = make_state(
        vec![kokumin.clone(), tenka.clone(), step_basic.clone()],
        &[1.0; 6],
        30,
        10,
        Some(&cards),
    );
    s1.good = 5;
    s1.focus = 10;
    s1.plays_left = 2;
    play(&mut s1, 0, &mut rng1); // 国民的アイドル+ -> plays_left = 2, repeat = 1
    let before_tenka = s1.score;
    play(&mut s1, 1, &mut rng1); // 天下無双 (legend) -> 1x, repeat preserved
    let tenka_score = s1.score - before_tenka;
    assert_eq!(s1.repeat.len(), 1, "天下無双 must not consume RepeatNext");

    let (mut s1_ctrl, mut rng1_ctrl) = make_state(vec![tenka.clone()], &[1.0; 6], 30, 10, Some(&cards));
    s1_ctrl.good = 4; // after 国民的アイドル+ consumed 1 good
    s1_ctrl.focus = 10;
    play(&mut s1_ctrl, 0, &mut rng1_ctrl);
    assert_eq!(tenka_score, s1_ctrl.score, "天下無双 must score exact 1x");

    let mut s1_step_ctrl = s1.clone();
    s1_step_ctrl.repeat.clear();
    let mut rng1_step_ctrl = rng1.clone();
    let good_before_step = s1.good;
    let before_step = s1.score;
    play(&mut s1, 2, &mut rng1); // ステップの基本 (N) consumes RepeatNext -> 2x (+4 good), plus 1x 天下無双 used trigger
    assert!(s1.repeat.is_empty(), "ステップの基本 must consume preserved RepeatNext");
    play(&mut s1_step_ctrl, 2, &mut rng1_step_ctrl);
    assert_eq!(
        s1.good - good_before_step,
        (s1_step_ctrl.good - good_before_step) * 2,
        "ステップの基本 must apply its +2 good effect twice under preserved RepeatNext"
    );
    assert_eq!(
        s1.score - before_step,
        116,
        "2x ステップの基本 (31 + 34) + 1x 天下無双 used trigger (51) == 116 (1x control={})",
        s1_step_ctrl.score - before_step
    );

    // 2) 国民的アイドル+ -> 完全無欠 -> パフォーマンスの基本
    let (mut s2, mut rng2) = make_state(
        vec![kokumin, kanzen.clone(), perf_basic.clone()],
        &[1.0; 6],
        30,
        10,
        Some(&cards),
    );
    s2.good = 5;
    s2.focus = 10;
    s2.plays_left = 2;
    play(&mut s2, 0, &mut rng2);
    let focus_before_kanzen = s2.focus;
    let score_before_kanzen = s2.score;
    play(&mut s2, 1, &mut rng2);
    assert_eq!(s2.repeat.len(), 1, "完全無欠 must not consume RepeatNext");

    let (mut s2_ctrl, mut rng2_ctrl) = make_state(vec![kanzen], &[1.0; 6], 30, 10, Some(&cards));
    s2_ctrl.good = 4;
    s2_ctrl.focus = focus_before_kanzen;
    play(&mut s2_ctrl, 0, &mut rng2_ctrl);
    assert_eq!(s2.score - score_before_kanzen, s2_ctrl.score, "完全無欠 must score exact 1x");
    assert_eq!(s2.focus, s2_ctrl.focus, "完全無欠 must gain focus exact 1x");

    let before_perf = s2.score;
    play(&mut s2, 2, &mut rng2);
    assert!(s2.repeat.is_empty(), "パフォーマンスの基本 must consume preserved RepeatNext");
    assert!(s2.score > before_perf, "パフォーマンスの基本 fired after 完全無欠");

    // 3) Active-only RepeatNext (e.g. 特製ハツボシエキス) must also ignore Legend Active cards.
    let active_repeat = mk_card(
        "active_repeat",
        vec![
            Effect::RepeatNext {
                n: 1,
                active_only: true,
                turns: Some(1),
                uses: 1,
                filter: String::new(),
            },
            Effect::ExtraPlay { n: 2 },
        ],
    );
    let normal_active = mk_card("normal_active", vec![score_eff(10)]);
    let (mut s3, mut rng3) = make_state(
        vec![active_repeat, tenka, normal_active],
        &[1.0; 6],
        30,
        10,
        Some(&cards),
    );
    play(&mut s3, 0, &mut rng3);
    assert_eq!(s3.repeat.len(), 1);
    play(&mut s3, 1, &mut rng3); // Legend active card
    assert_eq!(s3.repeat.len(), 1, "active_only RepeatNext must not be consumed by Legend card");
    let before_norm = s3.score;
    play(&mut s3, 2, &mut rng3);
    assert!(s3.repeat.is_empty());
    // 2x normal_active (2 * 10 = 20) + 1x 天下無双 used trigger (2) == 22
    assert_eq!(s3.score - before_norm, 22, "normal active card fires 2x (+2 from 天下無双 trigger)");
}

#[test]
fn trigger_limit_not_burned_by_false_leading_if_tsutsumareru_yasashisa() {
    // Bug 3: 包まれるやさしさ (`s_card-3-0064`), 想定外のチケット (`s_card-3-0097`), and 27 other
    // items encode `【ビジュアルターンのみ】ターン開始時、好調が10ターン以上の場合、… (レッスン内1回)`
    // as Trigger { cond: Some(TurnType(Vi)), limit: Some(1), then: [If { cond: Good>=10, then: [...] }] }.
    // A false leading `Effect::If` MUST NOT burn `limit`, `fired_this_turn`, or `fired_log`.
    let items_db = gk_rules::load_item_db(repeat_test_rules_dir()).expect("load items.json");
    let yasashisa = items_db.get("包まれるやさしさ").expect("包まれるやさしさ");
    let ticket = items_db.get("想定外のチケット").expect("想定外のチケット");
    let startline = items_db.get("夢へのスタートライン").expect("夢へのスタートライン");

    // 1) 包まれるやさしさ without MetaPhase:
    //    T1 vi (good=0) -> must NOT burn limit!
    //    T2 da (good=10) -> wrong turn type, must NOT burn limit!
    //    T3 vi (good=10) -> MUST fire once (+4 perfect, +10 genki) and expire!
    //    T4 vi (good=10) -> already expired, must NOT fire again!
    let mut rng = Rng::seed_from_u64(0);
    let deck = vec![filler(); 12];
    let mut s = new_state(&deck, &[1.0; 6], 30, &mut rng, None, None, false);
    add_stage(
        &mut s,
        &BTreeMap::new(),
        &[yasashisa.rules.clone()],
        Some(&[TurnType::Vi, TurnType::Da, TurnType::Vi, TurnType::Vi, TurnType::Vo, TurnType::Da]),
        0,
        0,
    );
    begin(&mut s, &mut rng);
    assert_eq!(s.turn, 1);
    assert_eq!(s.perfect, 0);
    assert_eq!(s.genki, 0);
    assert_eq!(s.triggers.len(), 1, "包まれるやさしさ must survive T1 vi with good=0");
    assert_eq!(s.triggers[0].left, Some(1), "limit must stay 1 when leading If is false");

    // T2 da with good=10: still must not fire or burn limit
    s.good = 11; // decays to 10 at T1 end -> 10 on T2
    end_turn(&mut s, &mut rng);
    assert_eq!(s.turn, 2);
    assert_eq!(s.perfect, 0);
    assert_eq!(s.genki, 0);
    assert_eq!(s.triggers.len(), 1);
    assert_eq!(s.triggers[0].left, Some(1));

    // T3 vi with good=10: MUST fire (+4 perfect, +10 genki) and consume its 1 use!
    s.good = 11; // decays to 10 at T2 end -> 10 on T3
    end_turn(&mut s, &mut rng);
    assert_eq!(s.turn, 3);
    assert_eq!(s.perfect, 4, "包まれるやさしさ must grant +4 絶好調 on T3 vi");
    assert_eq!(s.genki, 10, "包まれるやさしさ must grant +10 元気 on T3 vi");
    assert!(s.triggers.is_empty(), "包まれるやさしさ must be removed after its 1 real fire");

    // T4 vi with good=10: must NOT fire a second time
    s.good = 11;
    let genki_t3 = s.genki;
    end_turn(&mut s, &mut rng);
    assert_eq!(s.turn, 4);
    assert_eq!(s.perfect, 3, "perfect decays 4 -> 3 with no second fire");
    assert_eq!(s.genki, genki_t3);

    // 2) 包まれるやさしさ under メタモルフォーゼ（支度） grants +5 絶好調 (+4 + 1) and +10 元気!
    let mut rng_m = Rng::seed_from_u64(0);
    let mut sm = new_state(&deck, &[1.0; 12], 30, &mut rng_m, None, None, false);
    let yokan = items_db.get("なにかが変わる予感").expect("なにかが変わる予感");
    add_stage(
        &mut sm,
        &BTreeMap::new(),
        &[yokan.rules.clone(), yasashisa.rules.clone()],
        Some(&[TurnType::Vi; 12]),
        0,
        0,
    );
    begin(&mut sm, &mut rng_m);
    assert_eq!(sm.meta, MetaPhase::Prep);
    assert_eq!(sm.perfect, 0);
    sm.good = 11;
    end_turn(&mut sm, &mut rng_m);
    assert_eq!(sm.turn, 2);
    assert_eq!(sm.perfect, 5, "包まれるやさしさ under 支度 grants +5 絶好調");
    assert_eq!(sm.genki, 10, "包まれるやさしさ grants +10 元気");

    // 3) 想定外のチケット (TurnDrawn, limit=1, vi + good>=10) survives T1 vi good=0 and fires on T2 vi good=10.
    let mut rng_t = Rng::seed_from_u64(0);
    let mut st = new_state(&deck, &[1.0; 6], 30, &mut rng_t, None, None, false);
    add_stage(
        &mut st,
        &BTreeMap::new(),
        &[ticket.rules.clone()],
        Some(&[TurnType::Vi; 6]),
        0,
        0,
    );
    begin(&mut st, &mut rng_t);
    assert_eq!(st.plays_left, 1);
    assert_eq!(st.triggers.len(), 1, "想定外のチケット must survive T1 vi with good=0");
    assert_eq!(st.triggers[0].left, Some(1));
    st.good = 11;
    end_turn(&mut st, &mut rng_t);
    assert_eq!(st.turn, 2);
    assert_eq!(st.good, 13, "想定外のチケット grants +3 好調");
    assert_eq!(st.plays_left, 2, "想定外のチケット grants +1 play");
    assert!(st.triggers.is_empty());

    // 4) Multi-limit trigger (夢へのスタートライン: da + good>=3, limit=2) survives false da turns and fires twice.
    let mut rng_s = Rng::seed_from_u64(0);
    let mut ss = new_state(&deck, &[1.0; 6], 30, &mut rng_s, None, None, false);
    add_stage(
        &mut ss,
        &BTreeMap::new(),
        &[startline.rules.clone()],
        Some(&[TurnType::Da; 6]),
        0,
        0,
    );
    begin(&mut ss, &mut rng_s);
    assert_eq!(ss.triggers.len(), 1);
    assert_eq!(ss.triggers[0].left, Some(2), "limit=2 untouched on T1 da with good=0");
    ss.good = 4; // decays to 3 at T1 end
    end_turn(&mut ss, &mut rng_s);
    assert_eq!(ss.triggers.len(), 1);
    assert_eq!(ss.triggers[0].left, Some(1), "limit decremented 2 -> 1 on first true fire");
    ss.good = 4;
    end_turn(&mut ss, &mut rng_s);
    assert!(ss.triggers.is_empty(), "limit decremented 1 -> 0 and removed on second true fire");
}

#[test]
fn metamorphosis_stage_after_ordering_invariant_to_item_order() {
    // Bug 4: なにかが変わる予感 (`開始後、メタモルフォーゼ（支度）集中+1`) must execute AFTER
    // all `開始時` / Challenge focus/good grants regardless of `items[]` order.
    // Live Metamorphose finals (7/7):
    // - ガラスはつみ（橙） (+5) + Challenge school_end (+3) + every3 (+5) + なにかが変わる予感 (1+1=2) => T1 focus=15.
    // - はつぼしメダル（橙） (+5 good) + Challenge (+3, +5) + なにかが変わる予感 (1+1=2) => T1 focus=10, good=5 (1798578181).
    // - Idol Road (なにかが変わる予感 alone) => T1 focus=2.
    let items_db = gk_rules::load_item_db(repeat_test_rules_dir()).expect("load items.json");
    let yokan = items_db.get("なにかが変わる予感").expect("なにかが変わる予感").rules.clone();
    let glass = items_db.get("ガラスはつみ（橙）").expect("ガラスはつみ（橙）").rules.clone();
    let medal = items_db.get("はつぼしメダル（橙）").expect("はつぼしメダル（橙）").rules.clone();
    let challenge_school = vec![Effect::StageStart {
        then: vec![gain_eff(Resource::Focus, 3.0)],
    }];
    let challenge_every3 = vec![Effect::StageStart {
        then: vec![
            gain_eff(Resource::Focus, 5.0),
            Effect::Buff {
                kind: "score_boost".to_string(),
                value: 15.0,
                turns: None,
                per: String::new(),
            },
        ],
    }];

    // Deck of 22 R cards so ガラスはつみ / はつぼしメダル (`deck_rarity_ge 21 R`) trigger.
    let deck = vec![filler(); 22];

    let run_case = |stage_items: Vec<Vec<Effect>>| -> (i32, i32, MetaPhase) {
        let mut rng = Rng::seed_from_u64(0);
        let mut s = new_state(&deck, &[1.0; 12], 30, &mut rng, None, None, false);
        add_stage(&mut s, &BTreeMap::new(), &stage_items, Some(&[TurnType::Vi; 12]), 0, 0);
        begin(&mut s, &mut rng);
        (s.focus, s.good, s.meta)
    };

    // Order A: なにかが変わる予感 FIRST (Runs #26, #27, #29 — previously leaked +3 focus -> 18!)
    let (f_first, g_first, m_first) = run_case(vec![
        yokan.clone(),
        glass.clone(),
        challenge_school.clone(),
        challenge_every3.clone(),
    ]);
    // Order B: なにかが変わる予感 LAST (Dec 31 1798757710 / 1798758140)
    let (f_last, g_last, m_last) = run_case(vec![
        glass,
        challenge_school.clone(),
        challenge_every3.clone(),
        yokan.clone(),
    ]);
    assert_eq!((f_first, g_first, m_first), (15, 0, MetaPhase::Prep));
    assert_eq!((f_last, g_last, m_last), (15, 0, MetaPhase::Prep));

    // Order C: はつぼしメダル（橙） (+5 good) with なにかが変わる予感 FIRST vs LAST (1798578181)
    let (fm_first, gm_first, _) = run_case(vec![
        yokan.clone(),
        medal.clone(),
        challenge_school.clone(),
        challenge_every3.clone(),
    ]);
    let (fm_last, gm_last, _) = run_case(vec![medal, challenge_school, challenge_every3, yokan.clone()]);
    assert_eq!((fm_first, gm_first), (10, 5), "はつぼしメダル good+5 must not become +6");
    assert_eq!((fm_last, gm_last), (10, 5));

    // Order D: Idol Road standalone (なにかが変わる予感 alone) => focus=2 (1 base + 1 Prep)
    let (f_solo, g_solo, m_solo) = run_case(vec![yokan]);
    assert_eq!((f_solo, g_solo, m_solo), (2, 0, MetaPhase::Prep));
}
