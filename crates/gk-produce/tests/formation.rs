use gk_produce::{
    formation,
    loadout::MapEvent,
    sim::{ProduceSimEnv, StartChoice},
};
use serde_json::Value;
use std::{fs, path::PathBuf};

fn data_dir() -> PathBuf {
    std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data"))
}

#[test]
fn inputs_separate_opening_cards_and_rewards() {
    let memories = formation::inferred_memories().unwrap();
    for fixture in [
        include_str!("../fixtures/agitato/first.json"),
        include_str!("../fixtures/agitato/second.json"),
    ] {
        let f: Value = serde_json::from_str(fixture).unwrap();
        let deck = f["opening_deck"].as_array().unwrap();
        assert_eq!(deck.len(), 7);
        assert_eq!(deck.iter().filter(|c| *c == "無自覚チャーム+").count(), 1);
        assert!(!deck.iter().any(|c| c == "眠気"));
        for (i, m) in memories.iter().enumerate() {
            let card = m.card.as_ref().unwrap();
            assert_eq!(f["memories"][i], m.idx);
            assert!(!deck.iter().any(|c| c == &card.name));
            assert_eq!(card.after_midterm, i > 0);
        }
        assert_eq!(f["rental"]["level"], 60);
        assert_eq!(f["rental"]["limit_break"], 4);
        assert!(f["supports"]
            .as_array()
            .unwrap()
            .iter()
            .all(|s| s["id"] != f["rental"]["id"]));
    }
}

#[test]
#[ignore = "requires extracted game master data"]
fn archived_openings() {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let env =
        ProduceSimEnv::load(data_dir().join("master"), root.join("server/gk/exam/rules")).unwrap();
    for (config, vo, hp, p, sp) in [
        (
            formation::first(&env).unwrap(),
            140,
            45,
            110,
            [0., 21., 63.],
        ),
        (
            formation::second(&env).unwrap(),
            257,
            36,
            70,
            [42., 21., 63.],
        ),
    ] {
        assert_eq!(config.producer_level, 60);
        assert_eq!(config.start_choice, StartChoice::Whey);
        assert!(!config.legacy_mechanics);
        let s = config.support.unwrap();
        let idol = env.master.idol_plan(&config.idol).unwrap();
        assert_eq!(idol.stamina + s.bonus_max_stamina, hp);
        assert_eq!(
            env.master.scenario.settings.initial_produce_point + s.initial_p_points,
            p
        );
        assert_eq!(s.sp_rate_by_stat.unwrap().as_array(), sp);
        assert_eq!(s.memory_cards, ["存在感+"]);
        assert_eq!(
            s.memory_cards_after_midterm,
            ["国民的アイドル+", "シュプレヒコール+", "至高のエンタメ+"]
        );
        assert_eq!(config.challenge.unwrap().lesson_limit_up, 90);
        let base = idol.base_stats;
        let mut stats = [
            base.vo + s.initial_stats.vo,
            base.da + s.initial_stats.da,
            base.vi + s.initial_stats.vi,
        ];
        assert_eq!(stats, [vo, 182, 321]);
        // Only unconditional gains for the actual opening memory and whey.
        for event in [MapEvent::CardGet("存在感+"), MapEvent::DrinkGet] {
            let card = match event {
                MapEvent::CardGet(name) => env.cards.get(name),
                _ => None,
            };
            for t in &s.triggers {
                if t.fires_on(&event, card)
                    && t.owned_min.is_none()
                    && t.stat_min.is_none()
                    && t.deck_min.is_none()
                    && t.rate == 1.0
                {
                    for (stat, gain) in stats.iter_mut().zip(t.gains) {
                        *stat += gain;
                    }
                }
            }
        }
        assert_eq!(stats, [vo, 186, 323]);
    }
}

#[test]
#[ignore = "requires December 12 run archives and midterm trace"]
fn second_class_and_midterm_receipts() {
    let data = data_dir();
    let read =
        |path: PathBuf| -> Value { serde_json::from_slice(&fs::read(path).unwrap()).unwrap() };
    let segment = |id: &str| {
        read(data.join(format!(
            "produce/runs/20261212-{id}-初-legend-葛城リーリヤ_Agitato_.json"
        )))
    };
    let setup = segment("101342");
    let fixture: Value =
        serde_json::from_str(include_str!("../fixtures/agitato/second.json")).unwrap();
    assert_eq!(setup["setup_challenge_equipped"], fixture["challenge"]);
    for (i, text) in [
        (21, "132"),
        (22, "仲良しアルバム"),
        (23, "197"),
        (31, "257 | 182 | 321"),
    ] {
        assert!(setup["guard_audit"][i]["screen_summary"]
            .as_str()
            .unwrap()
            .contains(text));
    }
    let first = segment("101537");
    assert!(first["guard_audit"][12]["screen_summary"]
        .as_str()
        .unwrap()
        .contains("眠気"));
    let mid = read(
        data.join("road/traces/葛城リーリヤ【Agitato】-produce-midterm-1797087333.config.json"),
    );
    let deck = mid["deck"].as_array().unwrap();
    for name in ["眠気", "存在感+"] {
        assert_eq!(deck.iter().filter(|c| *c == name).count(), 1);
    }
    let grants = segment("155535");
    for (i, m) in formation::inferred_memories()
        .unwrap()
        .iter()
        .skip(1)
        .enumerate()
    {
        let name = &m.card.as_ref().unwrap().name;
        assert!(!deck.iter().any(|c| c == name));
        assert!(grants["guard_audit"][i]["screen_summary"]
            .as_str()
            .unwrap()
            .contains(name));
    }
}
