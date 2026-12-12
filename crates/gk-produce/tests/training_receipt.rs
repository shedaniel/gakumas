use gk_produce::guard::{check_training_tap, SceneItem};
use gk_produce::{sim::CustomCatalog, training_receipt::TrainingDebit};
use std::path::PathBuf;

fn catalog() -> CustomCatalog {
    let path = std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data"))
        .join("master/customs.json");
    if path.exists() {
        CustomCatalog::from_file(path).unwrap()
    } else {
        CustomCatalog::from_json(include_str!("fixtures/training-catalog.json")).unwrap()
    }
}

fn reason(q: &TrainingDebit) -> String {
    let levels = q
        .next
        .iter()
        .map(usize::to_string)
        .collect::<Vec<_>>()
        .join(",");
    format!(
        "confirm verified training at {}P {} {} {}",
        q.cost, q.name, q.option, levels
    )
}

#[test]
fn recorded_receipts_check_previous_pick_and_signed_projection() {
    let cat = catalog();
    let name = "楽観的+";
    let entry = cat.get(name).unwrap();
    for (source, previous, next, option, balance, cost, automatic_preview) in [
        (
            include_str!("fixtures/training-debit.json"),
            [0, 0, 0],
            [0, 0, 1],
            "パラメータ追加",
            270,
            70,
            false,
        ),
        (
            include_str!("fixtures/training-plus.json"),
            [0, 0, 1],
            [0, 1, 1],
            "好調+",
            200,
            40,
            false,
        ),
        (
            include_str!("fixtures/training-retained.json"),
            [0, 1, 1],
            [0, 2, 1],
            "好調+",
            160,
            40,
            true,
        ),
    ] {
        let items: Vec<SceneItem> = serde_json::from_str(source).unwrap();
        let q = TrainingDebit {
            name: name.into(),
            card_id: entry.id.clone(),
            previous: previous.to_vec(),
            next: next.to_vec(),
            option: option.into(),
            balance,
            cost,
            automatic_preview,
            zero_tile: None,
        };
        let allow = |v: &[SceneItem], q: &TrainingDebit| {
            check_training_tap(v, "実行する", &reason(q), &cat, q).allowed
        };
        assert!(allow(&items, &q), "{}", reason(&q));
        for bad in [
            TrainingDebit {
                balance: balance - 1,
                ..q.clone()
            },
            TrainingDebit {
                cost: cost - 1,
                ..q.clone()
            },
            TrainingDebit {
                card_id: "other".into(),
                ..q.clone()
            },
            TrainingDebit {
                previous: next.to_vec(),
                ..q.clone()
            },
            TrainingDebit {
                next: vec![1, 1, 1],
                ..q.clone()
            },
            TrainingDebit {
                automatic_preview: !automatic_preview,
                ..q.clone()
            },
        ] {
            assert!(!allow(&items, &bad));
        }
        for label in ["削除", "OK", "購入", "キャンセル"] {
            assert!(!check_training_tap(&items, label, &reason(&q), &cat, &q).allowed);
        }
        for field in [
            "好調状態の場合、",
            "集中+1",
            "パラメータ+6",
            "→",
            "実行する",
            "楽観的+",
            "楽観的",
            "カスタマイズ実行確認",
            "実行後",
            option,
        ] {
            let mut bad = items.clone();
            bad.retain(|e| e.text != field);
            assert!(!allow(&bad, &q), "missing {field}");
        }
        for extra in [
            "有償ジュエル",
            "-50",
            "マニー",
            "AP回復",
            "不明",
            "実行する",
        ] {
            let mut bad = items.clone();
            bad.push(SceneItem::with_box("text", extra, [0.51, 0.5, 0.05, 0.02]));
            assert!(!allow(&bad, &q), "extra {extra}");
        }
    }
}

#[test]
fn simulated_second_card_receipts_match_exact_master_progression() {
    let cat = catalog();
    // These layouts are controlled edits of the real first-card receipt,
    // not evidence the UI will present another card in exactly this shape.
    for (name, option, previous, next, balance, cost, effects) in [
        (
            "静かな意志+",
            "好調+",
            vec![0, 0, 0],
            vec![0, 1, 0],
            120,
            40,
            ["レッスン開始時手札に入る", "集中+4", "好調4ターン"],
        ),
        (
            "静かな意志+",
            "好調+",
            vec![0, 1, 0],
            vec![0, 2, 0],
            80,
            70,
            ["レッスン開始時手札に入る", "集中+4", "好調6ターン"],
        ),
        (
            "存在感+",
            "好調コスト値-",
            vec![0, 0],
            vec![1, 0],
            120,
            40,
            ["好調消費0ターン", "集中+5", "スキルカード使用数追加+1"],
        ),
    ] {
        let mut items: Vec<SceneItem> =
            serde_json::from_str(include_str!("fixtures/training-plus.json")).unwrap();
        items.retain(|i| i.text != "集中+1");
        for i in &mut items {
            i.text = match i.text.as_str() {
                "楽観的+" => name.into(),
                "楽観的" => name.strip_suffix('+').unwrap().into(),
                "好調+" => option.into(),
                "200" => balance.to_string(),
                "160" => (balance - cost).to_string(),
                "-40" => format!("-{cost}"),
                "40" => cost.to_string(),
                "好調5ターン" => effects[0].into(),
                "好調状態の場合、" => effects[1].into(),
                "パラメータ+6" => effects[2].into(),
                _ => continue,
            };
        }
        let q = TrainingDebit {
            name: name.into(),
            card_id: cat.get(name).unwrap().id.clone(),
            previous,
            next,
            option: option.into(),
            cost,
            balance,
            automatic_preview: false,
            zero_tile: None,
        };
        let allow = |v: &[SceneItem], q: &TrainingDebit| {
            check_training_tap(v, "実行する", &reason(q), &cat, q).allowed
        };
        assert!(allow(&items, &q), "{}", reason(&q));
        // The 静かな意志 test card retains once, the 存在感 example retains unique.
        // Both are decorations only when true before and after the purchase.
        let mut decorated = items.clone();
        let (correct, wrong) = if name == "静かな意志+" {
            ("レッスン中1回", "重複不可")
        } else {
            ("重複不可", "レッスン中1回")
        };
        decorated.push(SceneItem::with_box(
            "text",
            correct,
            [0.31, 0.54, 0.14, 0.025],
        ));
        assert!(allow(&decorated, &q));
        decorated.last_mut().unwrap().text = wrong.into();
        assert!(!allow(&decorated, &q));
        for field in effects {
            let mut bad = items.clone();
            bad.iter_mut()
                .find(|i| i.text == field)
                .unwrap()
                .text
                .push('1');
            assert!(!allow(&bad, &q));
        }
        let mut missing = items.clone();
        missing.retain(|i| i.text != format!("-{cost}"));
        assert!(!allow(&missing, &q));
        if q.previous.iter().any(|&v| v > 0) {
            assert!(allow(
                &missing,
                &TrainingDebit {
                    automatic_preview: true,
                    ..q.clone()
                }
            ));
        }
        // A consistent-looking price arithmetic error still disagrees with the master.
        let mut wrong = items.clone();
        for i in &mut wrong {
            if i.text == format!("-{cost}") {
                i.text = format!("-{}", cost + 1)
            } else if i.text == cost.to_string() {
                i.text = (cost + 1).to_string()
            } else if i.text == (balance - cost).to_string() {
                i.text = (balance - cost - 1).to_string()
            }
        }
        assert!(!allow(
            &wrong,
            &TrainingDebit {
                cost: cost + 1,
                ..q.clone()
            }
        ));
    }
}

#[test]
fn measured_zero_requires_matching_cost_effects_and_unchanged_flags() {
    let cat = catalog();
    let items: Vec<SceneItem> =
        serde_json::from_str(include_str!("fixtures/training-zero.json")).unwrap();
    let name = "存在感+";
    // Measured independently inside the upgraded tile in the receipt image.
    let glyph = [0.23148148, 0.49166667, 0.024074074, 0.015625];
    let quote = TrainingDebit {
        name: name.into(),
        card_id: cat.get(name).unwrap().id.clone(),
        previous: vec![0, 0],
        next: vec![1, 0],
        option: "好調コスト値-".into(),
        cost: 40,
        balance: 120,
        automatic_preview: false,
        zero_tile: Some(glyph),
    };
    let allow = |v: &[SceneItem], q: &TrainingDebit| {
        check_training_tap(v, "実行する", &reason(q), &cat, q).allowed
    };
    assert!(allow(&items, &quote));
    for bad in [
        None,
        Some([0.1, 0.11, 0.02, 0.01]),
        Some([0.18, 0.46, 0.02, 0.02]),
    ] {
        assert!(!allow(
            &items,
            &TrainingDebit {
                zero_tile: bad,
                ..quote.clone()
            }
        ));
    }
    for label in [
        "重複不可",
        "M",
        "集中+5",
        "スキルカード使用数追加+1",
        "-40",
        "40",
        "80",
        "120",
        "好調コスト値-",
    ] {
        let mut changed = items.clone();
        changed
            .iter_mut()
            .find(|e| e.text == label)
            .unwrap()
            .text
            .push('1');
        assert!(!allow(&changed, &quote), "{label}");
        let mut duplicate = items.clone();
        duplicate.push(items.iter().find(|e| e.text == label).unwrap().clone());
        assert!(!allow(&duplicate, &quote), "duplicate {label}");
    }
    let mut with_ocr = items.clone();
    with_ocr.push(SceneItem::with_box("text", "0", glyph));
    assert!(allow(&with_ocr, &quote));
    with_ocr.last_mut().unwrap().text = "1".into();
    assert!(!allow(&with_ocr, &quote));
    let mut stale = cat.clone();
    stale.entries.get_mut(name).unwrap().flags.clear();
    assert!(!check_training_tap(&items, "実行する", &reason(&quote), &stale, &quote).allowed);
}
