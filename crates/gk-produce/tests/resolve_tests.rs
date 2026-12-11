//! Resolver checks against the real masterdata extract (`$GK_DATA/master` or `<repo>/data/master`).
//! Skipped when no extract is present: gakumasu-diff data is never committed.

use std::path::{Path, PathBuf};
use std::time::Instant;

use gk_produce::{CatalogKind, Constraints, ListRole, MasterResolver, MatchedBy, ResolveQuery};

fn master_dir() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("master");
        if p.join("items.json").is_file() {
            return Some(p);
        }
    }
    let local = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data/master");
    local.join("items.json").is_file().then_some(local)
}

fn sense() -> Constraints {
    Constraints {
        plans: vec!["センス".into()],
        ..Default::default()
    }
}

#[test]
fn real_master_last_battle_items() {
    let Some(dir) = master_dir() else {
        eprintln!("no master extract; skipping");
        return;
    };
    let r = MasterResolver::from_dir(&dir).unwrap();
    assert!(r.len(CatalogKind::Item) > 500);
    assert!(r.len(CatalogKind::Card) > 500);
    assert!(r.len(CatalogKind::Drink) > 10);
    assert!(r.len(CatalogKind::Idol) > 50);

    let res = r.resolve_item("王子様隠しかほちや", None, &sense()).unwrap();
    assert_eq!(res.name, "王子様隠しかぼちゃ");

    let rows: Vec<ResolveQuery> = [
        "天性の才能",
        "王子様隠しかぼちゃ",
        "仲良しアルバム",
        "はつぼし記章",
        "名前に「基本」を含むスドを除",
        "名前に「基本」を含むスカドを除",
        "王子様隠しかほちや",
    ]
    .iter()
    .map(|s| ResolveQuery::new(*s))
    .collect();
    let t0 = Instant::now();
    let out = r.resolve_list(CatalogKind::Item, &rows, &sense(), None);
    eprintln!("resolve_list of 7 items: {:?}", t0.elapsed());
    let kept: Vec<&str> = out
        .iter()
        .filter(|l| l.role == ListRole::Entry)
        .map(|l| l.resolution.name.as_str())
        .collect();
    assert_eq!(kept, ["天性の才能", "王子様隠しかぼちゃ", "仲良しアルバム", "はつぼし記章"]);
    assert_eq!(out[4].role, ListRole::Description);
    assert_eq!(out[5].role, ListRole::Description);
    assert_eq!(out[6].role, ListRole::Duplicate);
}

#[test]
fn real_master_every_name_resolves_to_itself() {
    let Some(dir) = master_dir() else {
        return;
    };
    let r = MasterResolver::from_dir(&dir).unwrap();
    let raw: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(dir.join("cards.json")).unwrap()).unwrap();
    let mut wrong = Vec::new();
    for row in raw.as_array().unwrap() {
        let name = row["name"].as_str().unwrap();
        let res = r.resolve_card(name, None, &Constraints::default()).unwrap();
        if res.name != name || res.matched_by != MatchedBy::Exact {
            wrong.push((name.to_string(), res.name));
        }
    }
    assert!(wrong.is_empty(), "{wrong:?}");
}

#[test]
fn real_master_support_and_memory_catalogs() {
    let Some(dir) = master_dir() else {
        eprintln!("no master extract; skipping");
        return;
    };
    if !dir.join("supports.json").is_file() || !dir.join("memories.json").is_file() {
        eprintln!("no supports.json / memories.json (re-run tools/exam/masterdata.py); skipping");
        return;
    }
    let r = MasterResolver::from_dir(&dir).unwrap();
    assert!(r.len(CatalogKind::Support) > 200);
    assert!(r.len(CatalogKind::MemoryAbility) > 500);
    assert!(r.len(CatalogKind::Memory) >= 20);

    // A real SSR Vocal support card (s_card-3-0010), read with two dropped characters.
    let res = r
        .resolve_support("可愛いと可愛い可愛い", None, &Constraints::default())
        .unwrap();
    assert_eq!(res.name, "可愛いと可愛いで可愛い！");
    assert_eq!(res.id, "s_card-3-0010");
    assert_eq!(res.rarity, "SSR");

    // The rarity constraint filters the candidates of a fuzzy read (an exact name outside it still wins).
    let only_r = Constraints {
        rarities: vec!["r".into()],
        ..Default::default()
    };
    let res = r.resolve_support("可愛いと可愛い可愛い", None, &only_r).unwrap();
    assert_eq!(res.rarity, "R");

    // Memory abilities snap by their effect text and carry the plan.
    let res = r
        .resolve(
            CatalogKind::MemoryAbility,
            &ResolveQuery::new("ダンスレッスン終了時、30%の確率で体力回復4"),
            &Constraints::default(),
        )
        .unwrap();
    assert_eq!(res.name, "ダンスレッスン終了時、30%の確率で体力回復4");

    // A named memory (MemoryGift).
    let res = r
        .resolve_memory("初めてのライブ", None, &Constraints::default())
        .unwrap();
    assert_eq!(res.name, "初めてのライブ");
}

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules")
}

/// Every rule-DB key (a master name or an OCR alias such as `步`, `POW!`, `ハッピー♪ +`) resolves to its
/// canonical rules card — the master name it aliases — with or without a plan filter, never to
/// another card.
#[test]
fn real_rule_keys_resolve_to_their_canonical_card() {
    let Some(dir) = master_dir() else {
        return;
    };
    let mut r = MasterResolver::from_dir(&dir).unwrap();
    let aliases = gk_rules::RuleAliases::load(rules_dir()).unwrap();
    assert!(aliases.cards.len() > 90, "{}", aliases.cards.len());
    assert!(r.add_rule_aliases(&aliases) > 150);
    let masters: std::collections::HashSet<String> = {
        let raw: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("cards.json")).unwrap()).unwrap();
        raw.as_array().unwrap().iter().map(|r| r["name"].as_str().unwrap().to_string()).collect()
    };
    let db = gk_rules::load_card_db(rules_dir()).unwrap();
    let mut wrong = Vec::new();
    let mut checked = 0;
    // Every alias under every plan; master names (`real_master_every_name_resolves_to_itself` covers
    // them without a plan) under a plan that is not theirs, every 4th to keep the debug build quick.
    for (n, (key, rule)) in db.iter().enumerate() {
        let want = aliases.card(key);
        if !masters.contains(want) {
            continue; // a zukan-only key with no master entry (`パラメータ+13`)
        }
        let plans: Vec<Option<&str>> = if aliases.cards.contains_key(key) {
            vec![None, Some("センス"), Some("ロジック"), Some("アノマリー")]
        } else if n % 4 == 0 {
            vec![Some(if rule.plan == "センス" { "ロジック" } else { "センス" })]
        } else {
            continue;
        };
        for plan in plans {
            let c = Constraints {
                plans: plan.map(|p| vec![p.to_string()]).unwrap_or_default(),
                ..Default::default()
            };
            let res = r.resolve_card(key, None, &c).unwrap();
            checked += 1;
            if res.name != want {
                wrong.push(format!("{key} ({plan:?}) → {} ({})", res.name, res.confidence));
            }
        }
    }
    assert!(checked > 500, "{checked}");
    assert!(wrong.is_empty(), "{} wrong: {wrong:?}", wrong.len());

    let res = r.resolve_card("步", None, &sense()).unwrap();
    assert_eq!((res.name.as_str(), res.confidence), ("一歩", 1.0));
    assert_eq!(r.resolve_card("步+", None, &sense()).unwrap().name, "一歩+");
    assert_eq!(r.resolve_card("気分転换", None, &sense()).unwrap().name, "気分転換");
}

/// Without the rule aliases (a resolver over master data only), a plan filter still never beats a
/// strong unconstrained name match.
#[test]
fn real_plan_filter_never_beats_a_strong_name() {
    let Some(dir) = master_dir() else {
        return;
    };
    let r = MasterResolver::from_dir(&dir).unwrap();
    let res = r.resolve_card("気分転换", None, &sense()).unwrap();
    assert_eq!(res.name, "気分転換");
    assert!(res.relaxed);
}

/// The pickers' `ScreenCatalog` returns the same canonical spelling the resolver does.
#[test]
fn real_screen_catalog_returns_canonical_spelling() {
    let cards = gk_rules::load_cards(rules_dir()).unwrap();
    let drinks = gk_rules::load_drinks(rules_dir()).unwrap();
    let items = gk_rules::load_item_db(rules_dir()).unwrap();
    let aliases = gk_rules::RuleAliases::load(rules_dir()).unwrap();
    let cat = gk_produce::ScreenCatalog::from_rules(&cards, &drinks, &items).with_aliases(&aliases);
    for (read, want) in [
        ("POW!", "POW！"),
        ("POW！", "POW！"),
        ("ハッピー♪ +", "ハッピー♪+"),
        ("コール&レスポンス", "コール＆レスポンス"),
        ("なに聴いてるの?", "なに聴いてるの？"),
        ("お姉ちゃんだもの!", "お姉ちゃんだもの！"),
        ("全カサポート", "全力サポート"),
    ] {
        let got = cat.match_card(read, 0.6).map(|(n, _)| n);
        assert_eq!(got.as_deref(), Some(want), "{read}");
    }
    // Every name the catalogue can return is a key of the rule DB the engine loads.
    for key in cards.keys() {
        if let Some((n, _)) = cat.match_card(key, 0.6) {
            assert!(cards.contains_key(&n), "{key} → {n}");
            assert!(!aliases.cards.contains_key(&n), "{key} → alias {n}");
        }
    }
}
