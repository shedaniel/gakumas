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
