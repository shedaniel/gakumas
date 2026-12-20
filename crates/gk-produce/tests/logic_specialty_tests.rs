use std::collections::{BTreeMap, HashSet};
use std::path::PathBuf;

use gk_produce::pick::{
    LogicSpecialty, infer_logic_specialty_from_deck, is_plan_engine_card_for_specialty,
    select_logic_mature_proxies,
};
use gk_rules::{Card, Effect, Resource, ValueSource, load_cards};

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("server")
        .join("gk")
        .join("exam")
        .join("rules")
}

fn has_imp_effect(c: &Card) -> bool {
    let mut found = false;
    gk_rules::walk_effects(&c.effects, &mut |e| match e {
        Effect::Gain {
            res: Resource::Impression,
            amount,
            ..
        } if *amount > 0.0 => found = true,
        Effect::ScorePct {
            res: ValueSource::Impression,
            pct,
            ..
        } if *pct > 0.0 => found = true,
        _ => {}
    });
    found
}

fn has_mot_or_genki_finisher_effect(c: &Card) -> bool {
    let mut found = false;
    gk_rules::walk_effects(&c.effects, &mut |e| match e {
        Effect::Gain {
            res: Resource::Motivation,
            amount,
            ..
        } if *amount > 0.0 => found = true,
        Effect::ScorePct {
            res: ValueSource::Genki | ValueSource::Motivation,
            pct,
            ..
        } if *pct > 0.0 => found = true,
        _ => {}
    });
    found
}

#[test]
fn infer_logic_specialty_distinguishes_impression_motivation_and_mixed() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let custom = BTreeMap::new();

    // W1 白線 starter deck: basic cards + unique card もう怖くないから (好印象)
    let hakusen_w1: Vec<String> = vec![
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "もう怖くないから",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&hakusen_w1, &lib, &custom),
        LogicSpecialty::Impression
    );

    // やる気 starter deck: basic cards + イメトレ+ + 元気な挨拶+
    let mot_deck: Vec<String> = vec![
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "イメトレ+",
        "元気な挨拶+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&mot_deck, &lib, &custom),
        LogicSpecialty::Motivation
    );

    // Basic-only deck -> Mixed
    let basic_only: Vec<String> = vec!["笑顔の基本", "セリフの基本", "ファンサの基本"]
        .into_iter()
        .map(String::from)
        .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&basic_only, &lib, &custom),
        LogicSpecialty::Mixed
    );
}

#[test]
fn select_logic_mature_proxies_derives_pure_specialty_cards_without_hardcoding() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let empty: HashSet<&str> = HashSet::new();

    let imp_proxies = select_logic_mature_proxies(LogicSpecialty::Impression, &empty, &lib);
    assert_eq!(imp_proxies.len(), 5, "expected 5 impression proxies: {imp_proxies:?}");
    for name in &imp_proxies {
        let card = lib.get(name).expect("proxy exists in cards.json");
        assert_eq!(card.plan, "ロジック");
        assert!(card.upgraded);
        assert!(!card.unique);
        assert!(has_imp_effect(card), "impression proxy {name} should have impression effect");
        assert!(
            !has_mot_or_genki_finisher_effect(card),
            "impression proxy {name} should not dilute with motivation/genki finisher"
        );
    }

    let mot_proxies = select_logic_mature_proxies(LogicSpecialty::Motivation, &empty, &lib);
    assert_eq!(mot_proxies.len(), 5, "expected 5 motivation proxies: {mot_proxies:?}");
    let mut seen_effects: Vec<&Vec<Effect>> = Vec::new();
    for name in &mot_proxies {
        let card = lib.get(name).expect("proxy exists in cards.json");
        assert_eq!(card.plan, "ロジック");
        assert!(card.upgraded);
        assert!(!card.unique);
        assert!(
            !has_imp_effect(card),
            "motivation proxy {name} should not dilute with impression effect"
        );
        assert!(
            !seen_effects.iter().any(|prev| *prev == &card.effects),
            "motivation proxies should deduplicate identical-effect aliases: {mot_proxies:?}"
        );
        seen_effects.push(&card.effects);
    }

    // Candidate exclusion: offering 手拍子 must exclude 手拍子+ from proxies
    let cands: HashSet<&str> = HashSet::from(["手拍子"]);
    let imp_excl = select_logic_mature_proxies(LogicSpecialty::Impression, &cands, &lib);
    assert!(
        !imp_excl.iter().any(|n| n.trim_end_matches('+') == "手拍子"),
        "candidate base must be excluded from proxies: {imp_excl:?}"
    );
}

#[test]
fn is_plan_engine_card_respects_logic_specialty() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let imp_card = lib.get("幸せのおまじない+").expect("幸せのおまじない+");
    let mot_card = lib.get("イメトレ+").expect("イメトレ+");
    let basic_card = lib.get("笑顔の基本").expect("笑顔の基本");

    assert!(is_plan_engine_card_for_specialty(
        imp_card,
        "ロジック",
        LogicSpecialty::Impression
    ));
    assert!(!is_plan_engine_card_for_specialty(
        imp_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));

    assert!(is_plan_engine_card_for_specialty(
        mot_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));
    assert!(!is_plan_engine_card_for_specialty(
        mot_card,
        "ロジック",
        LogicSpecialty::Impression
    ));

    assert!(!is_plan_engine_card_for_specialty(
        basic_card,
        "ロジック",
        LogicSpecialty::Impression
    ));
    assert!(!is_plan_engine_card_for_specialty(
        basic_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));
}
