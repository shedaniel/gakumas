use std::collections::BTreeMap;
use std::path::PathBuf;

use gk_rules::{
    CardOverride, CardRule, CmpOp, Cond, Cost, DrinkRule, Effect, Resource, StageConfig,
    StanceKind, apply_override, load_card_db, load_cards, load_cards_file, load_drink_db,
    load_drinks, load_drinks_file, load_item_db, load_items_file, load_overrides_file, render_card,
    render_effects, stage_rules,
};

fn repo_rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../server/gk/exam/rules")
}

#[test]
fn real_cards_json_deserializes_100_percent() {
    let path = repo_rules_dir().join("cards.json");
    let raw_map: BTreeMap<String, serde_json::Value> =
        serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    let cards = load_cards_file(&path).expect("every card in cards.json must deserialize cleanly");
    assert_eq!(cards.len(), raw_map.len());
    assert!(cards.len() >= 900, "expected >= 900 cards, got {}", cards.len());

    // Round-trip every card rule and check rendered rule_text matches cards.json verbatim.
    for (name, rule) in &cards {
        let json = serde_json::to_string(rule).expect("serialize card rule");
        let back: CardRule = serde_json::from_str(&json)
            .unwrap_or_else(|e| panic!("round-trip failed for card `{name}`: {e}"));
        assert_eq!(&back, rule, "round-trip mismatch for card `{name}`");

        if let Some(expected_text) = &rule.rule_text {
            let rendered = render_card(&rule.to_card(name));
            assert_eq!(
                &rendered, expected_text,
                "render_card mismatch for `{name}`"
            );
        }
    }
}

#[test]
fn real_items_json_deserializes_100_percent() {
    let path = repo_rules_dir().join("items.json");
    let raw_map: BTreeMap<String, serde_json::Value> =
        serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    let items = load_items_file(&path).expect("every item in items.json must deserialize cleanly");
    assert_eq!(items.len(), raw_map.len());
    assert!(items.len() >= 500, "expected >= 500 items, got {}", items.len());

    for (name, rule) in &items {
        let json = serde_json::to_string(rule).expect("serialize item rule");
        let back: gk_rules::ItemRule = serde_json::from_str(&json)
            .unwrap_or_else(|e| panic!("round-trip failed for item `{name}`: {e}"));
        assert_eq!(&back, rule, "round-trip mismatch for item `{name}`");

        if let Some(expected_text) = &rule.rule_text {
            let rendered = render_effects(&rule.rules);
            assert_eq!(
                &rendered, expected_text,
                "render_effects mismatch for item `{name}`"
            );
        }
    }
}

#[test]
fn real_overrides_and_load_card_db() {
    let dir = repo_rules_dir();
    let overrides = load_overrides_file(dir.join("overrides.json"))
        .expect("every override in overrides.json must deserialize cleanly");

    let db = load_card_db(&dir).expect("load_card_db should succeed");
    let cards = load_cards(&dir).expect("load_cards should succeed");
    let items = load_item_db(&dir).expect("load_item_db should succeed");
    assert_eq!(db.len(), cards.len());
    assert!(items.len() >= 500);

    for name in overrides.keys() {
        assert_eq!(
            db[name].status.as_deref(),
            Some("override"),
            "override card `{name}` must have status=override"
        );
        assert!(cards[name].parsed(), "override card `{name}` should have no unknown effects");
    }

    // Spot check ハッスル parses cleanly from master data
    assert_eq!(
        cards["ハッスル"].effects[0],
        Effect::Stance {
            kind: StanceKind::Strength,
            level: 1,
        }
    );
}

#[test]
fn apply_override_supports_list_and_patch_forms() {
    let base = CardRule {
        cost: Cost {
            stamina: 2,
            ..Default::default()
        },
        rules: vec![Effect::Score {
            value: 1,
            times: 1,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        }],
        ..Default::default()
    };

    // List override replaces rules only
    let list_ov: CardOverride =
        serde_json::from_str(r#"[{"do": "score", "value": 9, "times": 2}]"#).unwrap();
    let patched = apply_override(&base, &list_ov);
    assert_eq!(patched.status.as_deref(), Some("override"));
    assert_eq!(patched.cost.stamina, 2);
    assert_eq!(patched.rule_text.as_deref(), Some("cost 2\non use: score 9x2"));

    // Object patch replaces specified fields and ignores _why comments
    let obj_ov: CardOverride = serde_json::from_str(
        r#"{
            "_why": "test note",
            "cost": {"stamina": 5},
            "use_if": [{"test": "res", "res": "focus", "value": 3}]
        }"#,
    )
    .unwrap();
    let patched2 = apply_override(&base, &obj_ov);
    assert_eq!(patched2.cost.stamina, 5);
    assert_eq!(
        patched2.use_if,
        vec![Cond::Res {
            res: gk_rules::ValueSource::Focus,
            op: CmpOp::Ge,
            value: 3.0,
        }]
    );
    assert_eq!(patched2.rules, base.rules);
}

#[test]
fn stage_config_and_rules_parse() {
    let raw = r#"{
        "idol": "テスト",
        "stage": 1,
        "stamina": 30,
        "turns": [{"type": "vi", "mult": 2.0}, {"type": "da", "mult": 3.0}],
        "extra_draw": 1,
        "deck": ["アピールの基本"],
        "rules": {
            "source": "abc123",
            "events": {
                "2": [{"do": "if", "cond": {"test": "res", "res": "impression", "value": 3}, "then": [{"do": "gain", "res": "impression", "amount": 5}]}]
            },
            "items": [[{"do": "trigger", "event": "turn_start", "then": [{"do": "gain", "res": "genki", "amount": 2, "fixed": true}]}]],
            "custom": {
                "表情の基本": {
                    "type": "active",
                    "cost": {"stamina": 1},
                    "rules": [{"do": "score", "value": 9}]
                }
            }
        }
    }"#;
    let cfg: StageConfig = serde_json::from_str(raw).unwrap();
    assert_eq!(cfg.turns.len(), 2);
    assert_eq!(cfg.extra_draw, 1);
    let parsed = stage_rules(&cfg).unwrap();
    assert!(parsed.events.contains_key(&2));
    assert_eq!(parsed.items.len(), 1);
    assert_eq!(parsed.custom["表情の基本"].cost, 1);
    assert_eq!(parsed.custom["表情の基本"].effects[0], Effect::Score {
        value: 9,
        times: 1,
        focus_mult: 1.0,
        good_mult: 1.0,
        enth_mult: 1.0,
        fp_pct: 0,
        per_used: None,
    });
    assert_eq!(Resource::Genki.as_str(), "genki");
}

#[test]
fn real_drinks_json_deserializes_100_percent() {
    let dir = repo_rules_dir();
    let path = dir.join("drinks.json");
    let raw_map: BTreeMap<String, serde_json::Value> =
        serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    let drinks = load_drinks_file(&path).expect("every drink in drinks.json must deserialize cleanly");
    assert_eq!(drinks.len(), raw_map.len());
    assert!(drinks.len() >= 29, "expected >= 29 drinks, got {}", drinks.len());

    let mut ok_count = 0usize;
    for (name, rule) in &drinks {
        let json = serde_json::to_string(rule).expect("serialize drink rule");
        let back: DrinkRule = serde_json::from_str(&json)
            .unwrap_or_else(|e| panic!("round-trip failed for drink `{name}`: {e}"));
        assert_eq!(&back, rule, "round-trip mismatch for drink `{name}`");

        if let Some(expected_text) = &rule.rule_text {
            let rendered = render_effects(&rule.rules);
            assert_eq!(
                &rendered, expected_text,
                "render_effects mismatch for drink `{name}`"
            );
        }
        if rule.status.as_deref() == Some("ok") {
            ok_count += 1;
        }
    }
    assert!(ok_count >= 28, "expected >= 28 ok drinks, got {ok_count}");

    let db = load_drink_db(&dir).expect("load_drink_db should succeed");
    let loaded = load_drinks(&dir).expect("load_drinks should succeed");
    assert_eq!(db.len(), loaded.len());
    for name in [
        "初星水",
        "烏龍茶",
        "ブーストエキス",
        "センブリソーダ",
        "初星ホエイプロテイン",
        "初星スペシャル青汁",
        "初星黒酢",
        "特製ハツボシエキス",
        "初星湯",
    ] {
        assert!(loaded[name].parsed(), "drink `{name}` must parse cleanly");
    }
}

#[test]
fn stage_config_drinks_and_lesson_fields_parse() {
    let raw = r#"{
        "idol": "テスト",
        "stage": 1,
        "stamina": 30,
        "turns": [{"type": "vi", "mult": 1.0}],
        "deck": ["アピールの基本"],
        "drinks": ["初星水", "烏龍茶"],
        "is_lesson": true,
        "clear_score": 60,
        "perfect_score": 90
    }"#;
    let cfg: StageConfig = serde_json::from_str(raw).unwrap();
    assert_eq!(cfg.drinks, vec!["初星水", "烏龍茶"]);
    assert!(cfg.is_lesson);
    assert_eq!(cfg.clear_score, Some(60));
    assert_eq!(cfg.perfect_score, Some(90));
}
