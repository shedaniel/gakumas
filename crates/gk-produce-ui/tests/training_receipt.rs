use gk_produce::sim::CustomCatalog;
use gk_produce_ui::guard::{check_training_tap, SceneItem};
use gk_produce_ui::training_receipt::TrainingDebit;
use std::path::PathBuf;

fn catalog() -> CustomCatalog {
    let path = std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../data"))
        .join("master/customs.json");
    if path.exists() {
        CustomCatalog::from_file(path).unwrap()
    } else {
        CustomCatalog::from_json(include_str!("../../gk-produce/tests/fixtures/training-catalog.json")).unwrap()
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
            include_str!("../../gk-produce/tests/fixtures/training-debit.json"),
            [0, 0, 0],
            [0, 0, 1],
            "パラメータ追加",
            270,
            70,
            false,
        ),
        (
            include_str!("../../gk-produce/tests/fixtures/training-plus.json"),
            [0, 0, 1],
            [0, 1, 1],
            "好調+",
            200,
            40,
            false,
        ),
        (
            include_str!("../../gk-produce/tests/fixtures/training-retained.json"),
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
        ] {
            assert!(!allow(&items, &bad));
        }
        if !automatic_preview {
            assert!(!allow(
                &items,
                &TrainingDebit {
                    automatic_preview: true,
                    ..q.clone()
                }
            ));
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
            serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-plus.json")).unwrap();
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
        // Blurred top-left HUD debit may drop or blur '-' into '*', while the
        // unblurred modal still proves cost, from == balance, and from - to == cost.
        let mut missing = items.clone();
        missing.retain(|i| i.text != format!("-{cost}"));
        assert!(allow(&missing, &q));
        if q.previous.iter().any(|&v| v > 0) {
            assert!(allow(
                &missing,
                &TrainingDebit {
                    automatic_preview: true,
                    ..q.clone()
                }
            ));
        }
        for wrong_proj in [format!("-{}", cost + 10), format!("*{}", cost + 10)] {
            let mut bad_proj = items.clone();
            bad_proj
                .iter_mut()
                .find(|i| i.text == format!("-{cost}"))
                .unwrap()
                .text = wrong_proj;
            assert!(!allow(&bad_proj, &q));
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
        serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-zero.json")).unwrap();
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

fn optimistic(
    cat: &CustomCatalog,
    option: &str,
    next: [usize; 3],
    balance: i32,
    cost: i32,
) -> TrainingDebit {
    let entry = cat.get("楽観的+").unwrap();
    let mut previous = next;
    previous[entry
        .options
        .iter()
        .position(|op| op.label == option)
        .unwrap()] -= 1;
    TrainingDebit {
        name: "楽観的+".into(),
        card_id: entry.id.clone(),
        previous: previous.to_vec(),
        next: next.to_vec(),
        option: option.into(),
        balance,
        cost,
        automatic_preview: false,
        zero_tile: None,
    }
}

#[test]
fn w9_40p_receipt_uses_geometry_for_static_widgets() {
    // 20261213-120658 events[45], scene-013.png
    let items: Vec<SceneItem> =
        serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-w9.json")).unwrap();
    let cat = catalog();
    let q = TrainingDebit {
        name: "エキサイト+".into(),
        card_id: cat.get("エキサイト+").unwrap().id.clone(),
        previous: vec![0, 0, 1],
        next: vec![1, 0, 1],
        option: "絶好調+".into(),
        balance: 280,
        cost: 40,
        automatic_preview: false,
        zero_tile: None,
    };
    let allow = |v: &[SceneItem]| check_training_tap(v, "実行する", &reason(&q), &cat, &q).allowed;
    assert!(allow(&items));
    let mut varied = items.clone();
    for item in &mut varied {
        if matches!(
            item.text.as_str(),
            "P" | "絶好調+" | "280" | "240" | "40" | "次回以降表示しない"
        ) {
            item.kind = if item.kind == "button" {
                "text"
            } else {
                "button"
            }
            .into();
            item.state = "dim".into();
        }
    }
    assert!(allow(&varied));
    for field in [
        "240",
        "絶好調5ターン",
        "好調2ターン",
        "絶好調+",
        "エキサイト",
        "40",
        "実行する",
        "メキャンセル",
    ] {
        let mut bad = varied.clone();
        bad.iter_mut().find(|item| item.text == field).unwrap().text = "別".into();
        assert!(!allow(&bad), "{field}");
    }
}

#[test]
fn training_debit_requires_one_complete_p_only_receipt() {
    let items: Vec<SceneItem> =
        serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-debit.json")).unwrap();
    let cat = catalog();
    let q = optimistic(&cat, "パラメータ追加", [0, 0, 1], 270, 70);
    let decision = |v: &[SceneItem], label| check_training_tap(v, label, &reason(&q), &cat, &q);
    let ok = decision(&items, "実行する");
    assert!(ok.allowed && ok.in_consult_shop);
    for label in ["購入", "削除", "交換", "実行", "決定", "OK"] {
        assert!(!decision(&items, label).allowed, "{label}");
    }
    for extra in [
        "ジュエル50",
        "有償",
        "チケット1枚",
        "マニー",
        "コイン",
        "100P",
        "不明",
        "確認",
        "AP回復",
    ] {
        let mut v = items.clone();
        v.push(SceneItem::text(extra));
        assert!(!decision(&v, "実行する").allowed, "{extra}");
    }
    for item in [
        "カスタマイズ実行確認",
        "70",
        "楽観的+",
        "楽観的",
        "集中+1",
        "パラメータ+6",
        "パラメータ追加",
        "実行後",
        "実行する",
        "メキャンセル",
        "→",
        "270",
        "200",
    ] {
        let mut v = items.clone();
        let index = v.iter().position(|t| t.text == item).unwrap();
        v.remove(index);
        assert!(!decision(&v, "実行する").allowed, "missing {item}");
        let mut v = items.clone();
        v.push(v[index].clone());
        assert!(!decision(&v, "実行する").allowed, "duplicate {item}");
    }
    let mut dup_debit = items.clone();
    let debit_idx = dup_debit.iter().position(|t| t.text == "-70").unwrap();
    dup_debit.push(dup_debit[debit_idx].clone());
    assert!(!decision(&dup_debit, "実行する").allowed, "duplicate -70");
    for (from, to) in [
        ("200", "201"),
        ("270", "269"),
        ("70", "60"),
        ("-70", "-60"),
        ("-70", "*60"),
        ("楽観的+", "楽観的"),
        ("パラメータ+6", "パラメータ+5"),
    ] {
        let mut v = items.clone();
        v.iter_mut().find(|t| t.text == from).unwrap().text = to.into();
        assert!(!decision(&v, "実行する").allowed, "{from} -> {to}");
    }
    let mut v = items.clone();
    v.iter_mut().find(|t| t.text == "実行する").unwrap().state = "dim".into();
    assert!(!decision(&v, "実行する").allowed);
}

#[test]
fn repeated_training_checks_requested_option_levels_and_p_only_arithmetic() {
    // Mutate the saved 70P dialog. These are contract cases, not observed purchases.
    let source: Vec<SceneItem> =
        serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-debit.json")).unwrap();
    let cat = catalog();
    for (option, counts, after_good, after_focus, from, to) in [
        ("好調+", "0,1,1", "好調5ターン", "集中+1", "200", "160"),
        ("集中+", "1,0,1", "好調4ターン", "集中+2", "200", "160"),
        ("好調+", "0,2,1", "好調6ターン", "集中+1", "160", "120"),
        ("集中+", "2,0,1", "好調4ターン", "集中+3", "160", "120"),
        ("好調+", "1,1,1", "好調5ターン", "集中+2", "197", "157"),
        ("集中+", "1,1,1", "好調5ターン", "集中+2", "160", "120"),
    ] {
        let reason = format!("confirm verified training at 40P 楽観的+ {option} {counts}");
        let q = optimistic(
            &cat,
            option,
            serde_json::from_str(&format!("[{counts}]")).unwrap(),
            from.parse().unwrap(),
            40,
        );
        let allow = |items: &[SceneItem], r: &str| {
            check_training_tap(items, "実行する", r, &cat, &q).allowed
        };
        let mut items = source.clone();
        for item in &mut items {
            item.text = match item.text.as_str() {
                "パラメータ追加" => option,
                "-70" => "-40",
                "70" => "40",
                "270" => from,
                "200" => to,
                "好調4ターン" => after_good,
                "集中+1" => after_focus,
                _ => continue,
            }
            .into();
        }
        assert!(allow(&items, &reason), "{reason}");
        assert!(!allow(&source, &reason));
        let other = if option == "好調+" {
            "集中+"
        } else {
            "好調+"
        };
        for wrong in [
            "",
            "training",
            "confirm verified training at 40P",
            &reason.replace(option, other),
            &reason.replace(counts, "1,2,1"),
            &reason.replace(counts, "0,0,1"),
            &reason.replace(counts, "1,1,0"),
            &reason.replace("40P", "70P"),
            &reason.replace("楽観的+", "楽観的"),
        ] {
            assert!(!allow(&items, wrong), "{wrong}");
        }
        for (field, wrong) in [
            (option, other),
            (after_good, "好調7ターン"),
            (after_focus, "集中+4"),
            ("パラメータ+6", "パラメータ+5"),
            ("40", "41"),
            ("-40", "-41"),
            ("-40", "*41"),
            (from, "199"),
            (to, "121"),
            ("楽観的+", "楽観的"),
            ("カスタマイズ実行確認", "確認"),
        ] {
            let mut bad = items.clone();
            bad.iter_mut().find(|i| i.text == field).unwrap().text = wrong.into();
            assert!(!allow(&bad, &reason), "{field} -> {wrong}");
        }
        let mut bad = items.clone();
        bad.push(SceneItem::text("有償ジュエル"));
        assert!(!allow(&bad, &reason));
        for field in ["パラメータ+6", option, "40", "→", "実行する"] {
            let mut bad = items.clone();
            bad.retain(|it| it.text != field);
            assert!(!allow(&bad, &reason), "missing {field}");
        }
    }
}

#[test]
fn live_short_training_label_requires_exact_levels_and_verified_balance() {
    let mut items: Vec<SceneItem> =
        serde_json::from_str(include_str!("../../gk-produce/tests/fixtures/training-plus.json")).unwrap();
    let cat = catalog();
    let first = "confirm verified training at 40P 楽観的+ 好調+ 0,1,1";
    let next = "confirm verified training at 40P 楽観的+ 好調+ 0,2,1";
    let allow = |items: &[SceneItem], r: &str| {
        let q = if r == first {
            optimistic(&cat, "好調+", [0, 1, 1], 200, 40)
        } else {
            optimistic(&cat, "好調+", [0, 2, 1], 160, 40)
        };
        check_training_tap(items, "実行する", r, &cat, &q).allowed
    };
    assert!(allow(&items, first));
    assert!(!allow(&items, next));
    for field in [
        "好調+",
        "好調5ターン",
        "集中+1",
        "パラメータ+6",
        "200",
        "160",
        "40",
    ] {
        let mut bad = items.clone();
        bad.retain(|it| it.text != field);
        assert!(!allow(&bad, first), "missing {field}");
    }
    let mut bad = items.clone();
    bad.iter_mut().find(|it| it.text == "P").unwrap().text = "有償ジュエル".into();
    assert!(!allow(&bad, first));
    // Synthetic next level. The actual capture above only verifies the first.
    for item in &mut items {
        item.text = match item.text.as_str() {
            "200" => "160",
            "160" => "120",
            "好調5ターン" => "好調6ターン",
            _ => continue,
        }
        .into();
    }
    assert!(allow(&items, next));
    assert!(!allow(&items, first));
}

#[test]
fn grouped_debit_bottom_drink_belt_and_in_tile_badge_on_hitokoku() {
    let cat = catalog();
    let entry = cat.get("ひと呼吸+").unwrap();
    let quote = TrainingDebit {
        name: "ひと呼吸+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![0, 1, 0],
        option: "元気追加".into(),
        cost: 70,
        balance: 370,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-70 P", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ実行確認", [0.037, 0.1417, 0.7685, 0.05])
            .with_state("secondary"),
        SceneItem::with_box("text", "元気追加", [0.4259, 0.2781, 0.15, 0.0281]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "370", [0.0741, 0.6615, 0.4148, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4889, 0.6615, 0.1463, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "300", [0.6352, 0.6615, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.876, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5204, 0.8781, 0.3537, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4574, 0.0531, 0.137, 0.0271]),
        SceneItem::with_box("text", "370", [0.5, 0.0844, 0.1074, 0.0302]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8241, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0292]),
        SceneItem::with_box("text", "ひと呼吸+", [0.2926, 0.4021, 0.1944, 0.0292]),
        SceneItem::with_box("text", "9", [0.2296, 0.4135, 0.0259, 0.0125]),
        SceneItem::with_box("text", "好調4ターン", [0.4148, 0.4281, 0.2074, 0.0281]),
        SceneItem::with_box("text", "集中+5", [0.4185, 0.4542, 0.1315, 0.0292]),
        SceneItem::with_box("text", "元気+9", [0.3722, 0.4844, 0.1778, 0.0281]),
        SceneItem::with_box("text", "重複不可", [0.2944, 0.5146, 0.14, 0.024]),
        SceneItem::with_box("text", "レッスン中1回", [0.45, 0.5146, 0.21, 0.024]),
        SceneItem::with_box(
            "text",
            "次回以降表示しない",
            [0.3593, 0.7719, 0.3148, 0.024],
        ),
        SceneItem::with_box(
            "text",
            "「メニュ>設定」からいつでも変更できます。",
            [0.187, 0.8104, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0222, 0.0115]),
        SceneItem::with_box("tile", "ひと呼吸", [0.0778, 0.4042, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "フレッシュビネガー", [0.0519, 0.9094, 0.087, 0.0521])
            .with_tile_class("drink"),
    ];
    let allow = |v: &[SceneItem], q: &TrainingDebit| {
        check_training_tap(v, "実行する", &reason(q), &cat, q).allowed
    };
    assert!(allow(&items, &quote));

    // Cost-only transition must still be rejected.
    let cost_only = TrainingDebit {
        option: "コスト値-".into(),
        previous: vec![0, 0, 0],
        next: vec![1, 0, 0],
        cost: 20,
        ..quote.clone()
    };
    assert!(!allow(&items, &cost_only));

    // Moving the '9' badge outside the tile must be rejected.
    let mut badge_outside = items.clone();
    badge_outside
        .iter_mut()
        .find(|i| i.text == "9")
        .unwrap()
        .box_xywh = Some([0.30, 0.4135, 0.0259, 0.0125]);
    assert!(!allow(&badge_outside, &quote));

    // Moving the '9' badge into the lower-right cost zone (y > ty + 0.65 * th) must be rejected.
    let mut badge_bottom_right = items.clone();
    badge_bottom_right
        .iter_mut()
        .find(|i| i.text == "9")
        .unwrap()
        .box_xywh = Some([0.23, 0.48, 0.0259, 0.015]);
    assert!(!allow(&badge_bottom_right, &quote));

    // Placing a drink tile inside the modal (above 実行する) must be rejected.
    let mut drink_in_modal = items.clone();
    drink_in_modal.last_mut().unwrap().box_xywh = Some([0.0519, 0.72, 0.087, 0.0521]);
    assert!(!allow(&drink_in_modal, &quote));

    // Changing the bottom tile from drink to card or empty class must be rejected.
    for cls in ["card", ""] {
        let mut wrong_tile = items.clone();
        wrong_tile.last_mut().unwrap().tile_class = cls.into();
        assert!(!allow(&wrong_tile, &quote), "tile_class={cls}");
    }

    // Wrong grouped debit or duplicate unsigned debit alongside '-70 P' must be rejected.
    let mut wrong_debit = items.clone();
    wrong_debit[0].text = "-80 P".into();
    assert!(!allow(&wrong_debit, &quote));

    let mut dup_debit = items.clone();
    dup_debit.push(SceneItem::with_box("text", "-70", [0.36, 0.05, 0.05, 0.02]));
    assert!(!allow(&dup_debit, &quote));
}

#[test]
fn top_left_two_digit_artwork_badge_on_talk_time_is_filtered_strictly() {
    let cat = catalog();
    let Some(entry) = cat.get("トークタイム+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "トークタイム+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![0, 0, 1],
        option: "集中追加".into(),
        cost: 70,
        balance: 630,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-70", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ実行確認", [0.037, 0.1417, 0.7667, 0.049])
            .with_state("secondary"),
        SceneItem::with_box("text", "集中追加", [0.4222, 0.276, 0.1519, 0.0302]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "630", [0.0741, 0.6604, 0.4852, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.53887, 0.66041, 0.04169, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "560", [0.5593, 0.6604, 0.3667, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "25/36", [0.463, 0.0531, 0.1315, 0.026]),
        SceneItem::with_box("text", "630", [0.5074, 0.0844, 0.1, 0.0302]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "38", [0.0648, 0.3969, 0.0926, 0.0406]),
        SceneItem::with_box("text", "トークタイム+", [0.2981, 0.4, 0.263, 0.0312]),
        SceneItem::with_box("text", "好調状態の場合、使用可", [0.3537, 0.4271, 0.3833, 0.0281]),
        SceneItem::with_box("text", "パラメータ+38", [0.3167, 0.4531, 0.287, 0.0302]),
        SceneItem::with_box("text", "集中+2", [0.3667, 0.4844, 0.1815, 0.0292]),
        SceneItem::with_box("text", "レッスン中1回", [0.2963, 0.5135, 0.2278, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メ二ュ>設定」からいつでも変更できます。",
            [0.1852, 0.8094, 0.6296, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "トークタイム", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    let r = reason(&quote);
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Moving '38' outside the tile or into the bottom-right zone must still reject.
    for bad_box in [
        [0.30, 0.3969, 0.0926, 0.0406],
        [0.21, 0.48, 0.06, 0.03],
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == "38").unwrap().box_xywh = Some(bad_box);
        assert!(!check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed);
    }
}

#[test]
fn training_debit_accepts_upgraded_card_tile_label() {
    let cat = catalog();
    let card_id = cat.get("アドリブ+").unwrap().id.clone();
    let quote = TrainingDebit {
        name: "アドリブ+".into(),
        card_id,
        previous: vec![0, 0, 0],
        option: "集中追加".into(),
        next: vec![0, 0, 1],
        cost: 70,
        balance: 558,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-70 P", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7685, 0.05],
        )
        .with_state("secondary"),
        SceneItem::with_box("button", "集中追加", [0.363, 0.2677, 0.2759, 0.0708])
            .with_state("primary"),
        SceneItem::with_box("button", "558", [0.0741, 0.6615, 0.4148, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4889, 0.6615, 0.1463, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "488", [0.6352, 0.6615, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "メキャンセル", [0.1259, 0.876, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5204, 0.8781, 0.3537, 0.0594])
            .with_state("primary"),
        SceneItem::with_box("text", "36/45", [0.4593, 0.0531, 0.1352, 0.0271]),
        SceneItem::with_box("text", "558", [0.5093, 0.0865, 0.0944, 0.0271]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.087, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "70", [0.4889, 0.3177, 0.0593, 0.024]),
        SceneItem::with_box("text", "実行後", [0.0778, 0.3573, 0.1185, 0.0292]),
        SceneItem::with_box("text", "アドリブ+", [0.2907, 0.4, 0.1963, 0.0312]),
        SceneItem::with_box("text", "パラメータ+9", [0.3148, 0.426, 0.2667, 0.0302]),
        SceneItem::with_box("text", "好調4ターン", [0.3648, 0.4542, 0.2593, 0.0312]),
        SceneItem::with_box("text", "集中+2", [0.4185, 0.4854, 0.1296, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3593, 0.7719, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.187, 0.8104, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0222, 0.0115]),
        SceneItem::with_box("tile", "アドリブ+", [0.0778, 0.4042, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    let r = reason(&quote);
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Base card label on tile still passes.
    let mut base_tile = items.clone();
    base_tile
        .iter_mut()
        .find(|i| i.kind == "tile")
        .unwrap()
        .text = "アドリブ".into();
    assert!(check_training_tap(&base_tile, "実行する", &r, &cat, &quote).allowed);

    // Wrong card tile or double-plus tile must still reject.
    for bad_tile in ["スリリング+", "アドリブ++"] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.kind == "tile").unwrap().text = bad_tile.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "{bad_tile}"
        );
    }
}

#[test]
fn training_debit_accepts_wrapped_effect_line_and_preview_icon() {
    let cat = catalog();
    let card_id = cat.get("オトメゴコロ+").unwrap().id.clone();
    let quote = TrainingDebit {
        name: "オトメゴコロ+".into(),
        card_id,
        previous: vec![0, 0],
        option: "好印象+".into(),
        next: vec![0, 1],
        cost: 70,
        balance: 340,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-70", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "好印象+", [0.4315, 0.2792, 0.1352, 0.026]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("icon", "@", [0.3685, 0.424, 0.0981, 0.0854]),
        SceneItem::with_box("button", "340", [0.0741, 0.6604, 0.4167, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4907, 0.6604, 0.1426, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "270", [0.6333, 0.6604, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4574, 0.0531, 0.137, 0.0271]),
        SceneItem::with_box("text", "P", [0.4074, 0.0927, 0.0333, 0.0167]),
        SceneItem::with_box("text", "340", [0.5056, 0.0844, 0.1019, 0.0302]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "オトメゴコロ+", [0.2944, 0.4042, 0.2648, 0.025]),
        SceneItem::with_box("text", "やる気消費3", [0.3593, 0.4292, 0.1981, 0.025]),
        SceneItem::with_box("text", "好印象+7", [0.4167, 0.4552, 0.163, 0.0281]),
        SceneItem::with_box(
            "text",
            "スキルカード使用数追加+1",
            [0.413, 0.4854, 0.4315, 0.024],
        ),
        SceneItem::with_box(
            "text",
            "好印象が10以上の場合、",
            [0.4185, 0.5125, 0.3722, 0.0271],
        ),
        SceneItem::with_box("text", "好", [0.8648, 0.5125, 0.0481, 0.0271]),
        SceneItem::with_box("text", "印象+4", [0.287, 0.5396, 0.1296, 0.0292]),
        SceneItem::with_box("text", "重複不可", [0.2926, 0.5698, 0.1426, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュ>設定」からいつでも変更できます。",
            [0.187, 0.8094, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "オトメゴコロ", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.0889, 0.0552])
            .with_tile_class("drink"),
    ];
    let r = reason(&quote);
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Wrong wrapped digit must still be rejected.
    let mut bad_digit = items.clone();
    bad_digit
        .iter_mut()
        .find(|i| i.text == "印象+4")
        .unwrap()
        .text = "印象+2".into();
    assert!(!check_training_tap(&bad_digit, "実行する", &r, &cat, &quote).allowed);

    // Wrong post-debit balance must still be rejected.
    let mut bad_balance = items.clone();
    bad_balance
        .iter_mut()
        .find(|i| i.text == "270")
        .unwrap()
        .text = "280".into();
    assert!(!check_training_tap(&bad_balance, "実行する", &r, &cat, &quote).allowed);

    // Icon containing text/digits or outside the preview box must be rejected.
    let mut text_icon = items.clone();
    text_icon
        .iter_mut()
        .find(|i| i.kind == "icon")
        .unwrap()
        .text = "P70".into();
    assert!(!check_training_tap(&text_icon, "実行する", &r, &cat, &quote).allowed);

    let mut outside_icon = items.clone();
    outside_icon
        .iter_mut()
        .find(|i| i.kind == "icon")
        .unwrap()
        .box_xywh = Some([0.1, 0.7, 0.05, 0.05]);
    assert!(!check_training_tap(&outside_icon, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn training_debit_accepts_wrapped_option_badge() {
    let cat = catalog();
    let card_id = cat.get("ラブリーウインク+").unwrap().id.clone();
    let quote = TrainingDebit {
        name: "ラブリーウインク+".into(),
        card_id,
        previous: vec![0, 0, 0],
        option: "好印象分パラメータ+".into(),
        next: vec![0, 1, 0],
        cost: 40,
        balance: 270,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "好印象分パラメー", [0.3796, 0.2708, 0.237, 0.025]),
        SceneItem::with_box("text", "タ+", [0.4685, 0.2885, 0.0648, 0.0229]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "270", [0.0741, 0.6604, 0.4185, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4926, 0.6604, 0.1389, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "230", [0.6315, 0.6604, 0.2944, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4556, 0.0521, 0.1389, 0.0281]),
        SceneItem::with_box("text", "270", [0.5056, 0.0844, 0.1019, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "ラブリーウインク+", [0.2944, 0.4021, 0.3426, 0.0281]),
        SceneItem::with_box("text", "好印象+5", [0.4148, 0.426, 0.1667, 0.0312]),
        SceneItem::with_box(
            "text",
            "好印象の115%分パラメータ上",
            [0.4222, 0.4573, 0.4759, 0.024],
        ),
        SceneItem::with_box("text", "昇", [0.2926, 0.4854, 0.0444, 0.024]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1852, 0.8094, 0.6296, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "ラブリーウインク", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.0889, 0.0552])
            .with_tile_class("drink"),
    ];
    let r = reason(&quote);
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Wrong wrapped option suffix must be rejected.
    let mut bad_opt = items.clone();
    bad_opt.iter_mut().find(|i| i.text == "タ+").unwrap().text = "タ-".into();
    assert!(!check_training_tap(&bad_opt, "実行する", &r, &cat, &quote).allowed);

    // Extra stray text in the option-badge area must be rejected.
    let mut extra_opt = items.clone();
    extra_opt.push(SceneItem::with_box("text", "追加", [0.55, 0.2885, 0.06, 0.0229]));
    assert!(!check_training_tap(&extra_opt, "実行する", &r, &cat, &quote).allowed);

    // Option fragment sitting below the fee must be rejected.
    let mut below_fee = items.clone();
    below_fee
        .iter_mut()
        .find(|i| i.text == "タ+")
        .unwrap()
        .box_xywh = Some([0.4685, 0.335, 0.0648, 0.0229]);
    assert!(!check_training_tap(&below_fee, "実行する", &r, &cat, &quote).allowed);

    // Wrong card tile, wrong balance, wrong cost, or drink tile inside modal must reject.
    let mut bad_card = items.clone();
    bad_card
        .iter_mut()
        .find(|i| i.tile_class == "card")
        .unwrap()
        .text = "オトメゴコロ".into();
    assert!(!check_training_tap(&bad_card, "実行する", &r, &cat, &quote).allowed);

    let mut bad_balance = items.clone();
    bad_balance
        .iter_mut()
        .find(|i| i.text == "230")
        .unwrap()
        .text = "240".into();
    assert!(!check_training_tap(&bad_balance, "実行する", &r, &cat, &quote).allowed);

    let mut bad_cost = items.clone();
    bad_cost.iter_mut().find(|i| i.text == "40").unwrap().text = "50".into();
    assert!(!check_training_tap(&bad_cost, "実行する", &r, &cat, &quote).allowed);

    let mut drink_in_modal = items.clone();
    drink_in_modal
        .iter_mut()
        .find(|i| i.tile_class == "drink")
        .unwrap()
        .box_xywh = Some([0.0778, 0.55, 0.0889, 0.0552]);
    assert!(!check_training_tap(&drink_in_modal, "実行する", &r, &cat, &quote).allowed);

    // Blurred top-left HUD debit ('*40 P', '*40') or missing blurred debit is
    // accepted when the unblurred modal verifies cost, balance, and delta.
    for blurred_text in ["*40 P", "*40"] {
        let mut blurred = items.clone();
        blurred[0].text = blurred_text.into();
        assert!(
            check_training_tap(&blurred, "実行する", &r, &cat, &quote).allowed,
            "blurred {blurred_text}"
        );
    }
    let mut missing_hud_debit = items.clone();
    missing_hud_debit.remove(0);
    assert!(check_training_tap(&missing_hud_debit, "実行する", &r, &cat, &quote).allowed);

    // Conflicting/wrong signed or blurred debit, duplicate debit, or modal-placed debit must reject.
    for wrong_text in ["-80", "-80 P", "*80", "*80 P"] {
        let mut wrong = items.clone();
        wrong[0].text = wrong_text.into();
        assert!(
            !check_training_tap(&wrong, "実行する", &r, &cat, &quote).allowed,
            "wrong {wrong_text}"
        );
    }
    let mut dup_blurred = items.clone();
    dup_blurred.push(
        SceneItem::with_box("button", "*40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
    );
    assert!(!check_training_tap(&dup_blurred, "実行する", &r, &cat, &quote).allowed);

    let mut below_header = items.clone();
    below_header[0].text = "*40".into();
    below_header[0].box_xywh = Some([0.0556, 0.25, 0.1, 0.03]);
    assert!(!check_training_tap(&below_header, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn training_debit_accepts_adjacent_balance_buttons_without_arrow() {
    let cat = catalog();
    let Some(entry) = cat.get("止められない想い+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "止められない想い+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0],
        option: "好印象+".into(),
        next: vec![0, 1],
        cost: 70,
        balance: 270,
        automatic_preview: false,
        zero_tile: None,
    };
    let items = vec![
        SceneItem::with_box("button", "-70 P", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "好印象+", [0.4315, 0.2792, 0.1352, 0.026]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "270", [0.0741, 0.6604, 0.4852, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "200", [0.5593, 0.6604, 0.3667, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "36/45", [0.45, 0.051, 0.1463, 0.0302]),
        SceneItem::with_box("text", "270", [0.5056, 0.0844, 0.1019, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "止められない想い+", [0.2907, 0.4021, 0.3463, 0.0271]),
        SceneItem::with_box("text", "体力消費4", [0.3574, 0.4271, 0.1685, 0.0292]),
        SceneItem::with_box("text", "やる気+4", [0.3648, 0.4531, 0.2185, 0.0312]),
        SceneItem::with_box("text", "好印象+8", [0.4185, 0.4854, 0.1611, 0.025]),
        SceneItem::with_box(
            "text",
            "スキルカード使用数追加+1",
            [0.363, 0.5115, 0.4815, 0.0281],
        ),
        SceneItem::with_box("text", "重複不可", [0.2944, 0.5417, 0.14, 0.024]),
        SceneItem::with_box("text", "レッスン中1回", [0.45, 0.5417, 0.21, 0.024]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.187, 0.8094, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "止められない想い", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    let r = reason(&quote);
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Wrong balances or wrong cost must be rejected.
    for (idx, bad_text) in [(4, "280"), (5, "210"), (3, "60")] {
        let mut bad = items.clone();
        bad[idx].text = bad_text.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "idx={idx} text={bad_text}"
        );
    }

    // Reversed order (200 left of 270) must be rejected.
    let mut swapped = items.clone();
    swapped[4].text = "200".into();
    swapped[5].text = "270".into();
    assert!(!check_training_tap(&swapped, "実行する", &r, &cat, &quote).allowed);

    // Missing `from` or missing `to` must be rejected.
    for idx in [4, 5] {
        let mut missing = items.clone();
        missing.remove(idx);
        assert!(
            !check_training_tap(&missing, "実行する", &r, &cat, &quote).allowed,
            "missing idx={idx}"
        );
    }

    // Non-adjacent gap, misaligned y, or non-button kind must be rejected without `→`.
    let mut gapped = items.clone();
    gapped[5].box_xywh = Some([0.6333, 0.6604, 0.2926, 0.075]);
    assert!(!check_training_tap(&gapped, "実行する", &r, &cat, &quote).allowed);

    let mut shifted_y = items.clone();
    shifted_y[5].box_xywh = Some([0.5593, 0.6904, 0.3667, 0.075]);
    assert!(!check_training_tap(&shifted_y, "実行する", &r, &cat, &quote).allowed);

    let mut text_kind = items.clone();
    text_kind[5].kind = "text".into();
    assert!(!check_training_tap(&text_kind, "実行する", &r, &cat, &quote).allowed);
}

fn split_chars(s: &str, parts: usize, min_len: usize) -> Vec<String> {
    let chars: Vec<char> = s.chars().collect();
    if parts <= 1 || chars.len() < min_len {
        return vec![s.to_string()];
    }
    let mut out = Vec::with_capacity(parts);
    let mut start = 0;
    for i in 0..parts {
        let end = if i + 1 == parts {
            chars.len()
        } else {
            ((i + 1) * chars.len()) / parts
        };
        let chunk: String = chars[start..end].iter().collect();
        if chunk.is_empty() || chunk.bytes().all(|b| b.is_ascii_digit()) {
            return vec![s.to_string()];
        }
        out.push(chunk);
        start = end;
    }
    out
}

#[test]
fn masterdata_fuzz_all_provable_cards_under_ocr_perturbations() {
    let cat = catalog();
    let mut cards_checked = 0usize;
    let mut transitions_checked = 0usize;
    let mut negative_checks = 0usize;

    let mut names: Vec<&String> = cat.entries.keys().collect();
    names.sort();

    for name in names {
        let entry = &cat.entries[name];
        let Some(base) = name.strip_suffix('+') else {
            continue;
        };
        if base.is_empty() || entry.upgrade != 1 || entry.id.is_empty() {
            continue;
        }
        cards_checked += 1;
        let n_opts = entry.options.len();
        let prev = vec![0usize; n_opts];
        for (oi, opt) in entry.options.iter().enumerate() {
            if opt.label.is_empty() || opt.points.is_empty() || opt.grow.is_empty() {
                continue;
            }
            if entry
                .options
                .iter()
                .filter(|o| o.label == opt.label)
                .count()
                != 1
            {
                continue;
            }
            let cost = opt.points[0];
            if cost <= 0 || opt.grow[0].is_empty() {
                continue;
            }
            let mut next = prev.clone();
            next[oi] = 1;
            let mut vars = entry.variants.iter().filter(|v| v.picks == next);
            let Some(var) = vars.next() else { continue };
            if vars.next().is_some() {
                continue;
            }
            if var.lines.is_empty()
                || var.lines == entry.lines
                || var.lines.first().map(String::as_str) == Some("好調消費0ターン")
            {
                continue;
            }
            if entry.variants.iter().any(|v| {
                v.picks != next
                    && v.lines == var.lines
                    && (v.picks[oi] != next[oi]
                        || v.picks.iter().sum::<usize>() == 1
                        || (v.stamina == var.stamina
                            && v.force_stamina == var.force_stamina
                            && v.cost == var.cost
                            && v.flags == var.flags))
            }) {
                continue;
            }

            let balance = cost + 200;
            let quote = TrainingDebit {
                name: name.clone(),
                card_id: entry.id.clone(),
                previous: prev.clone(),
                next: next.clone(),
                option: opt.label.clone(),
                cost,
                balance,
                automatic_preview: false,
                zero_tile: None,
            };
            let r = reason(&quote);
            let idx = transitions_checked;
            let wrap_opt_parts = match idx % 3 {
                1 => 2,
                2 => 3,
                _ => 1,
            };
            let wrap_line_parts = match idx % 3 {
                0 => 2,
                1 => 3,
                _ => 1,
            };
            let hud_mode = idx % 4;
            let drop_arrow = idx % 3 == 0;
            let upgraded_tile = idx % 2 == 0;
            let add_icon = idx % 2 == 1;

            let mut items: Vec<SceneItem> = Vec::new();
            match hud_mode {
                0 => items.push(
                    SceneItem::with_box("button", &format!("-{cost} P"), [0.0556, 0.025, 0.3963, 0.099])
                        .with_state("secondary"),
                ),
                1 => items.push(
                    SceneItem::with_box("button", &format!("*{cost}"), [0.0556, 0.025, 0.3963, 0.099])
                        .with_state("secondary"),
                ),
                2 => items.push(
                    SceneItem::with_box("button", &format!("*{cost} P"), [0.0556, 0.025, 0.3963, 0.099])
                        .with_state("secondary"),
                ),
                _ => {} // omitted blurred HUD debit
            }
            items.push(
                SceneItem::with_box(
                    "button",
                    "カスタマイズ実行確認",
                    [0.037, 0.1417, 0.7667, 0.049],
                )
                .with_state("secondary"),
            );
            items.push(SceneItem::with_box("text", "45/45", [0.4556, 0.0521, 0.1389, 0.0281]));
            items.push(SceneItem::with_box(
                "text",
                &balance.to_string(),
                [0.5056, 0.0844, 0.1019, 0.0312],
            ));
            items.push(SceneItem::with_box(
                "text",
                "Pポイントを消費して以下のカスタマイズを実行します",
                [0.0852, 0.2188, 0.8204, 0.0208],
            ));

            let opt_frags = split_chars(&opt.label, wrap_opt_parts, wrap_opt_parts * 2);
            let opt_step = 0.018f32;
            for (fi, frag) in opt_frags.iter().enumerate() {
                items.push(SceneItem::with_box(
                    "text",
                    frag,
                    [0.38, 0.252 + (fi as f32) * opt_step, 0.24, 0.016],
                ));
            }
            items.push(SceneItem::with_box(
                "text",
                &cost.to_string(),
                [0.4889, 0.3167, 0.0593, 0.025],
            ));
            items.push(SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]));
            items.push(
                SceneItem::with_box(
                    "tile",
                    if upgraded_tile { name.as_str() } else { base },
                    [0.0778, 0.4031, 0.2, 0.1125],
                )
                .with_tile_class("card"),
            );
            items.push(SceneItem::with_box(
                "text",
                name,
                [0.2944, 0.4021, 0.34, 0.024],
            ));
            if add_icon {
                items.push(SceneItem::with_box("icon", "@", [0.3685, 0.424, 0.0981, 0.0854]));
            }

            let line_chunks: Vec<Vec<String>> = var
                .lines
                .iter()
                .map(|l| split_chars(l, wrap_line_parts, if wrap_line_parts == 3 { 15 } else { 10 }))
                .collect();
            let total_rows: usize = line_chunks.iter().map(Vec::len).sum();
            let step_y = (0.19f32 / (total_rows.max(1) as f32)).min(0.022);
            let line_h = step_y * 0.82;
            let mut y = 0.432f32;
            for chunks in &line_chunks {
                for (ci, chunk) in chunks.iter().enumerate() {
                    let x0 = if ci == 0 { 0.360 } else { 0.295 };
                    items.push(SceneItem::with_box("text", chunk, [x0, y, 0.48, line_h]));
                    y += step_y;
                }
            }
            if entry.flags.iter().any(|f| f == "unique") && var.flags.iter().any(|f| f == "unique") {
                items.push(SceneItem::with_box("text", "重複不可", [0.2944, y + 0.002, 0.14, 0.016]));
            }
            if entry.flags.iter().any(|f| f == "once") && var.flags.iter().any(|f| f == "once") {
                items.push(SceneItem::with_box("text", "レッスン中1回", [0.45, y + 0.002, 0.21, 0.016]));
            }

            let row_y = 0.6604f32;
            if drop_arrow {
                items.push(
                    SceneItem::with_box("button", &balance.to_string(), [0.0741, row_y, 0.4852, 0.075])
                        .with_state("secondary"),
                );
                items.push(
                    SceneItem::with_box(
                        "button",
                        &(balance - cost).to_string(),
                        [0.5593, row_y, 0.3667, 0.075],
                    )
                    .with_state("secondary"),
                );
            } else {
                items.push(
                    SceneItem::with_box("button", &balance.to_string(), [0.0741, row_y, 0.4148, 0.075])
                        .with_state("secondary"),
                );
                items.push(
                    SceneItem::with_box("button", "→", [0.4889, row_y, 0.1463, 0.075])
                        .with_state("secondary"),
                );
                items.push(
                    SceneItem::with_box(
                        "button",
                        &(balance - cost).to_string(),
                        [0.6352, row_y, 0.2926, 0.075],
                    )
                    .with_state("secondary"),
                );
            }
            items.push(SceneItem::with_box(
                "text",
                "次回以降表示しない",
                [0.3574, 0.7708, 0.3148, 0.024],
            ));
            items.push(SceneItem::with_box(
                "text",
                "「メニュー>設定」からいつでも変更できます。",
                [0.187, 0.8094, 0.6278, 0.025],
            ));
            items.push(
                SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
                    .with_state("secondary"),
            );
            items.push(
                SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
                    .with_state("primary"),
            );

            assert!(
                check_training_tap(&items, "実行する", &r, &cat, &quote).allowed,
                "masterdata fuzz failed on {name} / {} (wrap_opt={wrap_opt_parts}, wrap_line={wrap_line_parts}, hud={hud_mode}, drop_arrow={drop_arrow}, upg_tile={upgraded_tile})",
                opt.label
            );
            transitions_checked += 1;

            // Negative safety checks on a stratified subset (every 10th transition).
            if idx % 10 == 0 {
                // 1. Wrong post-debit balance
                let mut bad_bal = items.clone();
                bad_bal
                    .iter_mut()
                    .find(|i| i.kind == "button" && i.text == (balance - cost).to_string())
                    .unwrap()
                    .text = (balance - cost + 10).to_string();
                assert!(!check_training_tap(&bad_bal, "実行する", &r, &cat, &quote).allowed);

                // 2. Wrong fee cost
                let mut bad_cost = items.clone();
                bad_cost
                    .iter_mut()
                    .find(|i| i.kind == "text" && i.text == cost.to_string())
                    .unwrap()
                    .text = (cost + 10).to_string();
                assert!(!check_training_tap(&bad_cost, "実行する", &r, &cat, &quote).allowed);

                // 3. Wrong card tile
                let mut bad_card = items.clone();
                bad_card
                    .iter_mut()
                    .find(|i| i.kind == "tile")
                    .unwrap()
                    .text = "存在しないカード".into();
                assert!(!check_training_tap(&bad_card, "実行する", &r, &cat, &quote).allowed);

                // 4. Extra debit item
                let mut extra_debit = items.clone();
                extra_debit.push(SceneItem::with_box("text", "-99", [0.20, 0.05, 0.08, 0.02]));
                assert!(!check_training_tap(&extra_debit, "実行する", &r, &cat, &quote).allowed);

                // 5. Wrong effect text
                let mut bad_eff = items.clone();
                let first_chunk = &line_chunks[0][0];
                bad_eff
                    .iter_mut()
                    .find(|i| i.kind == "text" && &i.text == first_chunk)
                    .unwrap()
                    .text = format!("{first_chunk}9");
                assert!(!check_training_tap(&bad_eff, "実行する", &r, &cat, &quote).allowed);

                negative_checks += 5;
            }
        }
    }

    assert!(cards_checked > 0 && transitions_checked > 0 && negative_checks > 0);
    eprintln!(
        "masterdata_fuzz: cards_checked={cards_checked}, transitions_checked={transitions_checked}, negative_checks={negative_checks}"
    );
}

#[test]
fn w9_otomegokoro_missing_blurred_hud_balance_and_split_balance_row() {
    // Live W9 特別指導 modal (`20261221-201058`): blurred top HUD balance `75` dropped by OCR,
    // `75 -> 5` split into two horizontally adjacent buttons without `→`, wrapped effect line,
    // blurred `-70` header button, and top-center `P` glyph.
    let cat = catalog();
    let Some(entry) = cat.get("オトメゴコロ+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "オトメゴコロ+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0],
        next: vec![0, 1],
        option: "好印象+".into(),
        cost: 70,
        balance: 75,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);
    let items = vec![
        SceneItem::with_box("button", "-70", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box("text", "32/36", [0.45, 0.051, 0.1463, 0.0302]),
        SceneItem::with_box("text", "P", [0.413, 0.0948, 0.0241, 0.0135]),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "好印象+", [0.4315, 0.2792, 0.1352, 0.026]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("tile", "オトメゴコロ", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("text", "オトメゴコロ+", [0.2944, 0.4042, 0.2648, 0.025]),
        SceneItem::with_box("icon", "@", [0.3685, 0.424, 0.0981, 0.0854]),
        SceneItem::with_box("text", "やる気消費3", [0.3593, 0.4292, 0.1981, 0.025]),
        SceneItem::with_box("text", "好印象+7", [0.4167, 0.4552, 0.163, 0.0281]),
        SceneItem::with_box(
            "text",
            "スキルカード使用数追加+1",
            [0.4148, 0.4875, 0.4278, 0.0208],
        ),
        SceneItem::with_box(
            "text",
            "好印象が10以上の場合、",
            [0.4185, 0.5125, 0.3722, 0.0271],
        ),
        SceneItem::with_box("text", "好", [0.8648, 0.5125, 0.0481, 0.0271]),
        SceneItem::with_box("text", "印象+4", [0.287, 0.5396, 0.1296, 0.0292]),
        SceneItem::with_box("text", "重複不可", [0.2926, 0.5698, 0.1426, 0.025]),
        SceneItem::with_box("button", "75", [0.0741, 0.6604, 0.4963, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "5", [0.5704, 0.6604, 0.3556, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メ二ュ>設定」からいつでも変更できます。",
            [0.1852, 0.8094, 0.6296, 0.025],
        ),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
    ];

    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Also passes when `P` is dropped along with the blurred HUD balance.
    let mut no_p = items.clone();
    no_p.retain(|i| i.text != "P");
    assert!(check_training_tap(&no_p, "実行する", &r, &cat, &quote).allowed);

    // Negative 1: wrong arithmetic `75 -> 0` must be blocked.
    let mut wrong_after = items.clone();
    wrong_after
        .iter_mut()
        .find(|i| i.kind == "button" && i.text == "5")
        .unwrap()
        .text = "0".into();
    assert!(!check_training_tap(&wrong_after, "実行する", &r, &cat, &quote).allowed);

    // Negative 2: wrong card must be blocked.
    let mut wrong_card = items.clone();
    wrong_card
        .iter_mut()
        .find(|i| i.kind == "tile")
        .unwrap()
        .text = "楽観的".into();
    assert!(!check_training_tap(&wrong_card, "実行する", &r, &cat, &quote).allowed);

    // Negative 3: off-center or non-numeric HUD token above header must be blocked.
    let mut wrong_hud = items.clone();
    wrong_hud.push(SceneItem::with_box(
        "text",
        "80",
        [0.80, 0.0708, 0.0778, 0.0333],
    ));
    assert!(!check_training_tap(&wrong_hud, "実行する", &r, &cat, &quote).allowed);

    // Negative 4: stray `P` inside the modal body must be blocked when HUD balance is missing.
    let mut stray_p = no_p.clone();
    stray_p.push(SceneItem::with_box(
        "text",
        "P",
        [0.413, 0.30, 0.0241, 0.0135],
    ));
    assert!(!check_training_tap(&stray_p, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn training_receipt_folds_kanji_yu_for_katakana_ta_in_option_label() {
    let cat = catalog();
    let name = "楽観的+";
    let entry = cat.get(name).unwrap();
    let base_items: Vec<SceneItem> = serde_json::from_str(include_str!(
        "../../gk-produce/tests/fixtures/training-debit.json"
    ))
    .unwrap();
    let quote = TrainingDebit {
        name: name.into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![0, 0, 1],
        option: "パラメータ追加".into(),
        balance: 270,
        cost: 70,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);

    // Kanji `夕` (U+5915) misread for katakana `タ` (U+30BF) in option button.
    let mut yu_btn = base_items.clone();
    yu_btn
        .iter_mut()
        .find(|i| i.text == "パラメータ追加")
        .unwrap()
        .text = "パラメー夕追加".into();
    assert!(check_training_tap(&yu_btn, "実行する", &r, &cat, &quote).allowed);

    // Wrapped two-line option text fragments with kanji `夕`.
    let mut yu_wrapped = base_items.clone();
    let idx = yu_wrapped
        .iter()
        .position(|i| i.text == "パラメータ追加")
        .unwrap();
    let [ox, oy, ow, oh] = yu_wrapped[idx].box_or_default();
    yu_wrapped.splice(
        idx..=idx,
        [
            SceneItem::with_box("text", "パラメー", [ox, oy, ow, oh * 0.45]),
            SceneItem::with_box("text", "夕追加", [ox, oy + oh * 0.50, ow, oh * 0.45]),
        ],
    );
    assert!(check_training_tap(&yu_wrapped, "実行する", &r, &cat, &quote).allowed);

    // Negative: a different option label must still be blocked.
    let mut wrong_opt = base_items.clone();
    wrong_opt
        .iter_mut()
        .find(|i| i.text == "パラメータ追加")
        .unwrap()
        .text = "集中追加".into();
    assert!(!check_training_tap(&wrong_opt, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn training_receipt_allows_inline_icon_noise_and_single_kana_wrap_drop() {
    let cat = catalog();
    let name = "思い出し笑い+";
    let entry = cat.get(name).unwrap();
    let quote = TrainingDebit {
        name: name.into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![1, 0, 0],
        option: "好印象+".into(),
        balance: 270,
        cost: 40,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);

    // Exact live Run #2 W9 `カスタマイズ実行確認` modal on `思い出し笑い+`:
    // `'に'` icon noise left of `'好印象が3以上の場合、'` and dropped `'や'` on wrapped `'る気+3'`.
    let items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box("text", "45/45", [0.4556, 0.051, 0.1389, 0.0302]),
        SceneItem::with_box("text", "270", [0.5019, 0.0823, 0.1074, 0.0344]),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "好印象+", [0.4315, 0.2781, 0.1352, 0.026]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("text", "実行後", [0.0741, 0.3573, 0.1222, 0.0302]),
        SceneItem::with_box("tile", "思い出し笑い", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("text", "思い出し笑い+", [0.2889, 0.4, 0.2759, 0.0323]),
        SceneItem::with_box("text", "好印象+5", [0.4167, 0.4271, 0.1648, 0.0292]),
        SceneItem::with_box("text", "に", [0.3648, 0.45, 0.063, 0.0365]),
        SceneItem::with_box(
            "text",
            "好印象が3以上の場合、",
            [0.4185, 0.4562, 0.3519, 0.0271],
        ),
        SceneItem::with_box("text", "る気+3", [0.2926, 0.4854, 0.1204, 0.026]),
        SceneItem::with_box("button", "270", [0.0741, 0.6604, 0.4185, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4926, 0.6604, 0.1389, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "230", [0.6315, 0.6604, 0.2944, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1852, 0.8083, 0.6296, 0.026],
        ),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.087, 0.0552])
            .with_tile_class("drink"),
    ];

    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Negative 1: wrong number on wrapped line (`+2` vs `+3`) must be blocked.
    let mut wrong_num = items.clone();
    wrong_num
        .iter_mut()
        .find(|i| i.text == "る気+3")
        .unwrap()
        .text = "る気+2".into();
    assert!(!check_training_tap(&wrong_num, "実行する", &r, &cat, &quote).allowed);

    // Negative 2: wrong condition threshold (`4以上` vs `3以上`) must be blocked.
    let mut wrong_cond = items.clone();
    wrong_cond
        .iter_mut()
        .find(|i| i.text == "好印象が3以上の場合、")
        .unwrap()
        .text = "好印象が4以上の場合、".into();
    assert!(!check_training_tap(&wrong_cond, "実行する", &r, &cat, &quote).allowed);

    // Negative 3: two missing characters (`気+3`) must be blocked.
    let mut two_dropped = items.clone();
    two_dropped
        .iter_mut()
        .find(|i| i.text == "る気+3")
        .unwrap()
        .text = "気+3".into();
    assert!(!check_training_tap(&two_dropped, "実行する", &r, &cat, &quote).allowed);

    // Negative 4: wrong cost (`50` vs `40`) must be blocked.
    let mut wrong_cost = items.clone();
    wrong_cost
        .iter_mut()
        .find(|i| i.kind == "text" && i.text == "40")
        .unwrap()
        .text = "50".into();
    assert!(!check_training_tap(&wrong_cost, "実行する", &r, &cat, &quote).allowed);

    // Negative 5: wrong card must be blocked.
    let mut wrong_card = items.clone();
    wrong_card
        .iter_mut()
        .find(|i| i.kind == "tile" && i.tile_class == "card")
        .unwrap()
        .text = "楽観的".into();
    assert!(!check_training_tap(&wrong_card, "実行する", &r, &cat, &quote).allowed);

    // Negative 6: wrong after-balance (`220` vs `230`) must be blocked.
    let mut wrong_bal = items.clone();
    wrong_bal
        .iter_mut()
        .find(|i| i.kind == "button" && i.text == "230")
        .unwrap()
        .text = "220".into();
    assert!(!check_training_tap(&wrong_bal, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn inline_kana_button_on_wrapped_effect_tail_is_verified_strictly() {
    let cat = catalog();
    let name = "思い出し笑い+";
    let entry = cat.get(name).unwrap();
    let quote = TrainingDebit {
        name: name.into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![0, 0, 1],
        option: "好印象分パラメータ追加".into(),
        balance: 270,
        cost: 70,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);

    // Exact live Run #2 W9 seq=33 (`20261221-235935-初-legend-葛城リーリヤ_白線_/events.jsonl`):
    // `[やる気icon] や` at the wrap tail of `好印象が3以上の場合、やる気+3` detected as a tiny
    // primary button (`box=[0.8259, 0.4594, 0.0593, 0.0229]`), alongside wrapped option
    // `好印象分パラメー` + `夕追加` and `-70 P` header.
    let items = vec![
        SceneItem::with_box("button", "-70 P", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "好印象分パラメー", [0.3796, 0.2708, 0.237, 0.025]),
        SceneItem::with_box("text", "夕追加", [0.45, 0.2875, 0.1019, 0.025]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "や", [0.8259, 0.4594, 0.0593, 0.0229])
            .with_state("primary"),
        SceneItem::with_box("button", "270", [0.0741, 0.6604, 0.4148, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4889, 0.6604, 0.1444, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "200", [0.6333, 0.6604, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4556, 0.0521, 0.1389, 0.0292]),
        SceneItem::with_box("text", "270", [0.5056, 0.0844, 0.1019, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0833, 0.2167, 0.8241, 0.024],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "思い出し笑い+", [0.2889, 0.4, 0.2778, 0.0323]),
        SceneItem::with_box("text", "好印象+4", [0.4167, 0.4271, 0.1648, 0.0292]),
        SceneItem::with_box(
            "text",
            "好印象が3以上の場合、",
            [0.4185, 0.4562, 0.3537, 0.0271],
        ),
        SceneItem::with_box("text", "る気+3", [0.2907, 0.4823, 0.1241, 0.0312]),
        SceneItem::with_box(
            "text",
            "好印象の60%分パラメータ上昇",
            [0.4167, 0.5125, 0.4926, 0.0271],
        ),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1852, 0.8083, 0.6296, 0.026],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "思い出し笑い", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.087, 0.0552])
            .with_tile_class("drink"),
    ];

    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Also verify post-`receipt_lines` merged form where option + effect are pre-merged
    // while the inline `button 'や'` remains in the scene.
    let mut merged = items.clone();
    merged.retain(|i| i.text != "夕追加" && i.text != "る気+3");
    merged
        .iter_mut()
        .find(|i| i.text == "好印象分パラメー")
        .unwrap()
        .text = "好印象分パラメータ追加".into();
    merged
        .iter_mut()
        .find(|i| i.text == "好印象が3以上の場合、")
        .unwrap()
        .text = "好印象が3以上の場合、やる気+3".into();
    assert!(check_training_tap(&merged, "実行する", &r, &cat, &quote).allowed);

    // Negative 1: wrong kana on the inline button (`あ` vs `や`) must be blocked in both forms.
    for base in [&items, &merged] {
        let mut wrong_kana = base.clone();
        wrong_kana
            .iter_mut()
            .find(|i| i.kind == "button" && i.text == "や")
            .unwrap()
            .text = "あ".into();
        assert!(!check_training_tap(&wrong_kana, "実行する", &r, &cat, &quote).allowed);
    }

    // Negative 2: non-kana or real action label on that button must be blocked.
    for bad_label in ["買", "1", "+", "OK", "決定", "実行する"] {
        let mut bad = items.clone();
        bad.iter_mut()
            .find(|i| i.kind == "button" && i.text == "や")
            .unwrap()
            .text = bad_label.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_label={bad_label}"
        );
    }

    // Negative 3: moving the kana button outside the card preview must be blocked.
    for bad_box in [
        [0.8259, 0.72, 0.0593, 0.0229],   // below balance row
        [0.8259, 0.25, 0.0593, 0.0229],   // above card title
        [0.10, 0.4594, 0.0593, 0.0229],   // over card tile
        [0.8259, 0.4594, 0.20, 0.05],     // real-button size
    ] {
        let mut moved = items.clone();
        moved
            .iter_mut()
            .find(|i| i.kind == "button" && i.text == "や")
            .unwrap()
            .box_xywh = Some(bad_box);
        assert!(!check_training_tap(&moved, "実行する", &r, &cat, &quote).allowed);
    }

    // Negative 4: duplicating the inline kana button must be blocked.
    let mut dup_btn = items.clone();
    dup_btn.push(
        SceneItem::with_box("button", "や", [0.85, 0.4594, 0.04, 0.0229]).with_state("primary"),
    );
    assert!(!check_training_tap(&dup_btn, "実行する", &r, &cat, &quote).allowed);

    // Negative 5: wrong effect digit, cost, or after-balance must still be blocked.
    for (from, to) in [
        ("る気+3", "る気+2"),
        ("好印象の60%分パラメータ上昇", "好印象の50%分パラメータ上昇"),
        ("70", "60"),
        ("200", "201"),
        ("-70 P", "-60 P"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "{from} -> {to}"
        );
    }
}

#[test]
fn w17_tebyoshi_blurred_hud_s30_and_tile_stamina_cost_verified_strictly() {
    let cat = catalog();
    let name = "手拍子+";
    let entry = cat.get(name).unwrap();
    let quote = TrainingDebit {
        name: name.into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![1, 0, 0],
        option: "好印象分パラメータ+".into(),
        balance: 530,
        cost: 40,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);

    // Exact live Run #3 W17 seq=3321 (`20261222-032410-初-legend-葛城リーリヤ_白線_/events.jsonl`,
    // post-`receipt_lines` view): blurred top-center P-balance `530` OCR'd as `'S30'`,
    // `530 → 490` as two adjacent buttons without `→`, and bottom-right card stamina cost `'5'`.
    let items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "好印象分パラメータ+", [0.3796, 0.2708, 0.237, 0.0406]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "530", [0.0741, 0.6604, 0.4852, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "490", [0.5593, 0.6604, 0.3667, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4574, 0.0531, 0.137, 0.0271]),
        SceneItem::with_box("text", "P", [0.413, 0.0938, 0.0259, 0.0146]),
        SceneItem::with_box("text", "S30", [0.5056, 0.0844, 0.1019, 0.0302]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "手拍子+", [0.287, 0.399, 0.1611, 0.0333]),
        SceneItem::with_box(
            "text",
            "好印象の235%分パラメータ上昇",
            [0.4185, 0.4281, 0.4815, 0.0271],
        ),
        SceneItem::with_box("text", "5", [0.237, 0.4896, 0.0259, 0.0135]),
        SceneItem::with_box("text", "レッスン中1回", [0.2963, 0.4854, 0.2259, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1852, 0.8083, 0.6296, 0.026],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "手拍子", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];

    // Positive: exact seq=3321 allows.
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Positive: other classic confusables for 530 (e.g. `53O`, `S3O`) in the top-center HUD band also allow.
    for hud_tok in ["53O", "S3O", "530"] {
        let mut ok_hud = items.clone();
        ok_hud
            .iter_mut()
            .find(|i| i.text == "S30")
            .unwrap()
            .text = hud_tok.into();
        assert!(
            check_training_tap(&ok_hud, "実行する", &r, &cat, &quote).allowed,
            "hud_tok={hud_tok}"
        );
    }

    // Negative 1: single pure letters, leading zeros, and non-numeric HUD tokens must be rejected.
    for bad_hud in ["S", "O", "OO", "O5", "M", "S?0", "P530"] {
        let mut bad = items.clone();
        bad.iter_mut()
            .find(|i| i.text == "S30")
            .unwrap()
            .text = bad_hud.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_hud={bad_hud}"
        );
    }

    // Negative 2: moving `'S30'` outside the top-center HUD band (x < 0.28, x > 0.72, or below header) must be rejected.
    for bad_box in [
        [0.10, 0.0844, 0.1019, 0.0302],
        [0.75, 0.0844, 0.1019, 0.0302],
        [0.5056, 0.20, 0.1019, 0.0302],
    ] {
        let mut moved = items.clone();
        moved
            .iter_mut()
            .find(|i| i.text == "S30")
            .unwrap()
            .box_xywh = Some(bad_box);
        assert!(!check_training_tap(&moved, "実行する", &r, &cat, &quote).allowed);
    }

    // Negative 3: modal balance/cost/projection/effect mismatches must stay strictly rejected.
    for (from, to) in [
        ("530", "S30"),
        ("530", "520"),
        ("490", "480"),
        ("40", "50"),
        ("-40", "-50"),
        ("好印象の235%分パラメータ上昇", "好印象の270%分パラメータ上昇"),
        ("5", "4"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "{from} -> {to}"
        );
    }
}

#[test]
fn w9_hagemashi_lv2_retained_preview_below_max_allows_and_keeps_guards() {
    // Exact Run #5 W9 `特別指導` seq=213 (`20261223-043336-初-legend-葛城リーリヤ_白線_/events.jsonl`,
    // post-`receipt_lines` view): `励まし+` has `entry.max == 3`, upgrading `やる気+` Lv1 -> Lv2
    // (`previous=[1,0,0]`, `next=[2,0,0]`, `total=2 < max=3`) with `automatic_preview: true`.
    let cat = catalog();
    let Some(entry) = cat.get("励まし+") else {
        return;
    };
    assert_eq!(entry.max, 3);
    let quote = TrainingDebit {
        name: "励まし+".into(),
        card_id: entry.id.clone(),
        previous: vec![1, 0, 0],
        next: vec![2, 0, 0],
        option: "やる気+".into(),
        cost: 40,
        balance: 390,
        automatic_preview: true,
        zero_tile: None,
    };
    let r = reason(&quote);
    let items = vec![
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "やる気+", [0.4315, 0.2792, 0.1352, 0.026]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "390", [0.0741, 0.6604, 0.4185, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4926, 0.6604, 0.1407, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "350", [0.6333, 0.6604, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "43/45", [0.463, 0.0531, 0.1315, 0.0271]),
        SceneItem::with_box("text", "390", [0.5037, 0.0833, 0.1037, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0741, 0.3573, 0.1222, 0.0302]),
        SceneItem::with_box("text", "励まし+", [0.287, 0.4, 0.163, 0.0323]),
        SceneItem::with_box("text", "やる気+6", [0.4148, 0.4271, 0.1685, 0.0292]),
        SceneItem::with_box(
            "text",
            "やる気が6以上の場合、好印象+5",
            [0.4148, 0.4542, 0.3574, 0.0302],
        ),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.187, 0.8083, 0.6278, 0.026],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "励まし", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.087, 0.0552])
            .with_tile_class("drink"),
    ];

    // Positive: automatic_preview on Lv1 -> Lv2 (total=2 < max=3) allows.
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // Negative 1: automatic_preview on first level (level == 0) must still be rejected.
    let lv1_auto = TrainingDebit {
        previous: vec![0, 0, 0],
        next: vec![1, 0, 0],
        automatic_preview: true,
        ..quote.clone()
    };
    let mut lv1_items = items.clone();
    lv1_items
        .iter_mut()
        .find(|i| i.text == "やる気+6")
        .unwrap()
        .text = "やる気+5".into();
    assert!(!check_training_tap(&lv1_items, "実行する", &reason(&lv1_auto), &cat, &lv1_auto).allowed);
    // Same Lv1 receipt with automatic_preview=false is valid.
    let lv1_manual = TrainingDebit {
        automatic_preview: false,
        ..lv1_auto
    };
    assert!(check_training_tap(&lv1_items, "実行する", &reason(&lv1_manual), &cat, &lv1_manual).allowed);

    // Negative 2: balance/cost/effect/currency tamper must remain rejected.
    for (from, to) in [
        ("390", "380"),
        ("350", "340"),
        ("40", "50"),
        ("やる気+6", "やる気+5"),
        ("やる気が6以上の場合、好印象+5", "やる気が6以上の場合、好印象+6"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "{from} -> {to}"
        );
    }
    let mut extra_currency = items.clone();
    extra_currency.push(SceneItem::with_box("text", "有償ジュエル", [0.5, 0.5, 0.1, 0.02]));
    assert!(!check_training_tap(&extra_currency, "実行する", &r, &cat, &quote).allowed);
}

#[test]
fn w9_hitokokyu_blurred_hud_so_for_50_verified_strictly() {
    // Exact live Run #8 W9 `特別指導` (`20261223-161559-初-legend-葛城リーリヤ_Agitato_`,
    // seq=68731, post-`receipt_lines` view): blurred top-center HUD P-balance `50` OCR'd as `'SO'`
    // (both digits confusable: `S→5`, `O→0`).
    let cat = catalog();
    let Some(entry) = cat.get("ひと呼吸+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "ひと呼吸+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        next: vec![0, 0, 1],
        option: "集中+".into(),
        cost: 40,
        balance: 50,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);
    let items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "集中+", [0.4463, 0.2792, 0.1056, 0.026]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "50", [0.0741, 0.6604, 0.4111, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4852, 0.6604, 0.1537, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "10", [0.6389, 0.6604, 0.287, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "29/45", [0.463, 0.0521, 0.1296, 0.0281]),
        SceneItem::with_box("text", "SO", [0.537, 0.0854, 0.0685, 0.0281]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8222, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "ひと呼吸+", [0.2907, 0.401, 0.1944, 0.0292]),
        SceneItem::with_box("text", "好調4ターン", [0.363, 0.424, 0.2611, 0.0344]),
        SceneItem::with_box("text", "集中+6", [0.4185, 0.4552, 0.1315, 0.0292]),
        SceneItem::with_box("text", "重複不可", [0.2926, 0.4865, 0.3704, 0.024]),
        SceneItem::with_box("text", "レッスン中1回", [0.2926, 0.4865, 0.3704, 0.024]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メ二ュ>設定」からいつでも変更できます。",
            [0.1852, 0.8083, 0.6296, 0.026],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "ひと呼吸", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];

    // Positive: exact seq=68731 ('SO') as well as '5O', 'S0', '50' allow.
    for hud_tok in ["SO", "5O", "S0", "50"] {
        let mut ok_hud = items.clone();
        ok_hud
            .iter_mut()
            .find(|i| i.text == "SO")
            .unwrap()
            .text = hud_tok.into();
        assert!(
            check_training_tap(&ok_hud, "実行する", &r, &cat, &quote).allowed,
            "hud_tok={hud_tok}"
        );
    }

    // Negative 1: single-char pure letters, leading zeros, and non-numeric tokens must be rejected.
    for bad_hud in ["S", "O", "OO", "O5", "O50", "M", "5?"] {
        let mut bad = items.clone();
        bad.iter_mut()
            .find(|i| i.text == "SO")
            .unwrap()
            .text = bad_hud.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_hud={bad_hud}"
        );
    }

    // Negative 2: moving 'SO' outside top-center HUD band or below header must be rejected.
    for bad_box in [
        [0.10, 0.0854, 0.0685, 0.0281],
        [0.75, 0.0854, 0.0685, 0.0281],
        [0.537, 0.20, 0.0685, 0.0281],
    ] {
        let mut moved = items.clone();
        moved
            .iter_mut()
            .find(|i| i.text == "SO")
            .unwrap()
            .box_xywh = Some(bad_box);
        assert!(!check_training_tap(&moved, "実行する", &r, &cat, &quote).allowed);
    }

    // Negative 3: modal balance/cost/effect tamper must stay strictly rejected.
    for (from, to) in [
        ("50", "SO"),
        ("50", "60"),
        ("10", "20"),
        ("40", "50"),
        ("-40", "-50"),
        ("集中+6", "集中+5"),
        ("好調4ターン", "好調5ターン"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "{from} -> {to}"
        );
    }
}

#[test]
fn w9_narikiri_devil_blurred_hud_153_and_tall_icon_genki9_verified_strictly() {
    use gk_produce_ui::{ElementInput, group_preview_rows};

    let cat = catalog();
    let Some(entry) = cat.get("なりきりデビル+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "なりきりデビル+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0],
        option: "元気追加".into(),
        next: vec![0, 1],
        cost: 70,
        balance: 133,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = "confirm verified training at 70P なりきりデビル+ 元気追加 0,1";

    // 1. Live Run #9 W9 (`20261223-212628-初-legend-auto`) tall `icon "元気+9"` spanning
    //    `y=0.4646..0.5688` across preceding rows must sort AFTER `次のターン、好調4ターン`.
    let raw_preview = vec![
        ElementInput::with_box("text", "集中消費2", [0.3556, 0.4281, 0.1704, 0.0281]),
        ElementInput::with_box("text", "3夕ーン目以降の場合、使用可", [0.2907, 0.4573, 0.463, 0.024]),
        ElementInput::with_box("text", "好調增加量追加+2(3夕一)", [0.3667, 0.4854, 0.5093, 0.024]),
        ElementInput::with_box("text", "次のターン、", [0.3241, 0.5135, 0.2333, 0.025]),
        ElementInput::with_box("text", "好調4ターン", [0.6148, 0.5135, 0.1981, 0.025]),
        ElementInput::with_box("icon", "元気+9", [0.3648, 0.4646, 0.1833, 0.1042]),
    ];
    let grouped = group_preview_rows(&raw_preview);
    let ordered_rows: Vec<String> = grouped
        .iter()
        .map(|row| row.iter().map(|&i| raw_preview[i].text.as_str()).collect())
        .collect();
    assert_eq!(
        ordered_rows,
        vec![
            "集中消費2",
            "3夕ーン目以降の場合、使用可",
            "好調增加量追加+2(3夕一)",
            "次のターン、好調4ターン",
            "元気+9",
        ]
    );

    // 2. Post-`receipt_lines` modal view: blurred top-center HUD reads `153` instead of `133`,
    //    while foreground modal proves `70`, `133 -> 63`, `-70`, `なりきりデビル+`, `元気追加`,
    //    and all 4 ordered effect lines including trimmed `元気+9`.
    let items = vec![
        SceneItem::with_box("button", "-70", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "元気追加", [0.4241, 0.2781, 0.1519, 0.0281]),
        SceneItem::with_box("text", "70", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("text", "元気+9", [0.3648, 0.5385, 0.1833, 0.0303]),
        SceneItem::with_box("button", "133", [0.0741, 0.6604, 0.4148, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4889, 0.6604, 0.1519, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "63", [0.6407, 0.6604, 0.2852, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4574, 0.0521, 0.137, 0.0281]),
        SceneItem::with_box("text", "P", [0.413, 0.0938, 0.0259, 0.0146]),
        SceneItem::with_box("text", "153", [0.5074, 0.0844, 0.0981, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "9", [0.2278, 0.4125, 0.0278, 0.0135]),
        SceneItem::with_box("text", "なりきりデビル+", [0.2926, 0.4031, 0.3074, 0.0271]),
        SceneItem::with_box(
            "text",
            "集中消費23ターン目以降の場合、使用可",
            [0.3556, 0.4281, 0.1704, 0.0281],
        ),
        SceneItem::with_box(
            "text",
            "好調増加量追加+2(3ターン)",
            [0.3667, 0.4854, 0.5093, 0.024],
        ),
        SceneItem::with_box(
            "text",
            "次のターン、好調4ターン",
            [0.3241, 0.5135, 0.2333, 0.025],
        ),
        SceneItem::with_box("text", "重複不可", [0.2944, 0.5698, 0.3685, 0.024]),
        SceneItem::with_box("text", "レッスン中1回", [0.2944, 0.5698, 0.3685, 0.024]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3593, 0.7729, 0.3111, 0.0208]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1889, 0.8104, 0.6241, 0.0229],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "なりきりデビル", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0519, 0.9062, 0.0889, 0.0552])
            .with_tile_class("drink"),
    ];

    assert!(check_training_tap(&items, "実行する", r, &cat, &quote).allowed);

    // Negative 1: foreground modal tamper (balance, cost, projection, option, card, effect) must be rejected.
    for (from, to) in [
        ("133", "153"),
        ("63", "83"),
        ("70", "40"),
        ("-70", "-40"),
        ("元気追加", "集中コスト値-"),
        ("元気+9", "元気+8"),
        ("なりきりデビル", "楽観的"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", r, &cat, &quote).allowed,
            "foreground tamper {from} -> {to} must be rejected"
        );
    }

    // Negative 2: moving `153` outside top-center HUD band or below header, or replacing with non-numeric noise, must be rejected.
    for bad_box in [
        [0.10, 0.0844, 0.0981, 0.0312],
        [0.80, 0.0844, 0.0981, 0.0312],
        [0.5074, 0.20, 0.0981, 0.0312],
    ] {
        let mut moved = items.clone();
        moved.iter_mut().find(|i| i.text == "153").unwrap().box_xywh = Some(bad_box);
        assert!(!check_training_tap(&moved, "実行する", r, &cat, &quote).allowed);
    }
    for bad_hud in ["S", "O", "OO", "0153", "1?3", "M"] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == "153").unwrap().text = bad_hud.into();
        assert!(
            !check_training_tap(&bad, "実行する", r, &cat, &quote).allowed,
            "bad_hud={bad_hud} must be rejected"
        );
    }
}

#[test]
fn in_tile_multi_hit_badge_and_arrowless_debit_on_tachiichi_check_w17() {
    let cat = catalog();
    let Some(entry) = cat.get("立ち位置チェック+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "立ち位置チェック+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 0, 0],
        option: "パラメータ上昇回数+".into(),
        next: vec![0, 1, 0],
        cost: 100,
        balance: 223,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);
    // Live Run #9 W17 post-`receipt_lines` modal view:
    // - `40×2` multi-hit artwork stat badge anchored in the upper-left corner of the tile
    // - `→` arrow dropped between adjacent `223` and `123` debit buttons (`223 - 123 == 100`)
    // - `パラメータ+40(好調効果を2倍適用)(2回)` + `元気增加無効2ターン` (OCR `增` -> `増`)
    let items = vec![
        SceneItem::with_box("button", "-100", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "パラメータ上昇回数+", [0.4222, 0.2719, 0.1519, 0.0406]),
        SceneItem::with_box("text", "100", [0.4815, 0.3167, 0.0759, 0.024]),
        SceneItem::with_box(
            "text",
            "パラメータ+40(好調効果を2倍適用)(2回)",
            [0.3204, 0.4854, 0.5444, 0.025],
        ),
        SceneItem::with_box("button", "223", [0.0741, 0.6604, 0.4852, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "123", [0.5593, 0.6604, 0.3667, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4556, 0.0521, 0.1389, 0.0281]),
        SceneItem::with_box("text", "223", [0.5074, 0.0844, 0.0963, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "40×2", [0.0759, 0.4031, 0.1222, 0.0281]),
        SceneItem::with_box("text", "立ち位置チェック+", [0.2907, 0.4021, 0.3463, 0.0281]),
        SceneItem::with_box("text", "集中消費3", [0.3574, 0.4271, 0.1704, 0.0281]),
        SceneItem::with_box("text", "元気+15", [0.3667, 0.4552, 0.2019, 0.0281]),
        SceneItem::with_box("text", "元気增加無効2ターン", [0.3648, 0.5396, 0.387, 0.0271]),
        SceneItem::with_box("text", "レッスン中1回", [0.2944, 0.5698, 0.2296, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.187, 0.8094, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "立ち位置チェック", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // ASCII `x` / `X` OCR variant of `×` in the same top-left corner is also accepted.
    for mul in ["40x2", "40X2"] {
        let mut ok = items.clone();
        ok.iter_mut().find(|i| i.text == "40×2").unwrap().text = mul.into();
        assert!(
            check_training_tap(&ok, "実行する", &r, &cat, &quote).allowed,
            "mul={mul}"
        );
    }

    // Negative 1: moving `40×2` outside the tile or into the bottom-right cost zone must reject.
    for bad_box in [
        [0.30, 0.4031, 0.1222, 0.0281],
        [0.16, 0.48, 0.10, 0.0281],
        [0.0759, 0.54, 0.1222, 0.0281],
    ] {
        let mut moved = items.clone();
        moved.iter_mut().find(|i| i.text == "40×2").unwrap().box_xywh = Some(bad_box);
        assert!(!check_training_tap(&moved, "実行する", &r, &cat, &quote).allowed);
    }

    // Negative 2: invalid multiplier tokens, duplicate badge, or button kind must reject.
    for bad_badge in ["0×2", "40×0", "40×1", "040×2", "40×02", "40×2P", "ジュエル×2"] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == "40×2").unwrap().text = bad_badge.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_badge={bad_badge}"
        );
    }
    let mut dup_badge = items.clone();
    dup_badge.push(SceneItem::with_box("text", "40×2", [0.08, 0.43, 0.11, 0.025]));
    assert!(!check_training_tap(&dup_badge, "実行する", &r, &cat, &quote).allowed);

    let mut btn_badge = items.clone();
    btn_badge.iter_mut().find(|i| i.text == "40×2").unwrap().kind = "button".into();
    assert!(!check_training_tap(&btn_badge, "実行する", &r, &cat, &quote).allowed);

    // Negative 3: tampered balance, cost, projection, card, option, or effect must reject.
    for (from, to) in [
        ("223", "224"),
        ("123", "122"),
        ("100", "70"),
        ("-100", "-70"),
        ("パラメータ上昇回数+", "パラメータ+"),
        ("立ち位置チェック", "楽観的"),
        ("パラメータ+40(好調効果を2倍適用)(2回)", "パラメータ+40(好調効果を2倍適用)"),
    ] {
        let mut bad = items.clone();
        // Mutate the foreground debit button `223` (first match is button `223`).
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "tamper {from} -> {to}"
        );
    }
}

#[test]
fn split_in_tile_multiplier_suffix_on_tachiichi_check_w17_step8() {
    let cat = catalog();
    let Some(entry) = cat.get("立ち位置チェック+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "立ち位置チェック+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 1, 0],
        option: "元気+".into(),
        next: vec![0, 1, 1],
        cost: 40,
        balance: 123,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);
    // Live Run #9 W17 step 8 (`seq=76731`, post-`receipt_lines` modal view):
    // - `40×2` multi-hit artwork badge split into `"40"` + `"×2"` inside the card tile
    // - `→` arrow dropped between adjacent `123` and `83` debit buttons (`123 - 83 == 40`)
    // - `元気+19`, `パラメータ+40(好調効果を2倍適用)(2回)`, `元気増加無効2ターン`
    let items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3963, 0.099])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "元気+", [0.4463, 0.2771, 0.1074, 0.0302]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("button", "123", [0.0741, 0.6604, 0.4926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "83", [0.5667, 0.6604, 0.3593, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.4593, 0.0521, 0.1352, 0.0281]),
        SceneItem::with_box("text", "123", [0.5074, 0.0844, 0.0963, 0.0312]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0852, 0.2188, 0.8204, 0.0208],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "40", [0.0778, 0.4042, 0.0759, 0.025]),
        SceneItem::with_box("text", "×2", [0.1352, 0.4073, 0.0574, 0.0187]),
        SceneItem::with_box("text", "立ち位置チェック+", [0.2907, 0.4021, 0.3463, 0.0281]),
        SceneItem::with_box("text", "集中消費3", [0.3574, 0.4271, 0.1704, 0.0281]),
        SceneItem::with_box("text", "元気+19", [0.363, 0.4542, 0.2074, 0.0312]),
        SceneItem::with_box(
            "text",
            "パラメータ+40(好調効果を2倍適用)(2回)",
            [0.3204, 0.4854, 0.2852, 0.024],
        ),
        SceneItem::with_box("text", "元気増加無効2ターン", [0.363, 0.5396, 0.3889, 0.0271]),
        SceneItem::with_box("text", "レッスン中1回", [0.2944, 0.5698, 0.2296, 0.025]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.187, 0.8094, 0.6278, 0.025],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "立ち位置チェック", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    assert!(check_training_tap(&items, "実行する", &r, &cat, &quote).allowed);

    // ASCII `x2` / `X2` OCR variants of `×2` are also accepted alongside `"40"`.
    for mul in ["x2", "X2"] {
        let mut ok = items.clone();
        ok.iter_mut().find(|i| i.text == "×2").unwrap().text = mul.into();
        assert!(
            check_training_tap(&ok, "実行する", &r, &cat, &quote).allowed,
            "mul={mul}"
        );
    }

    // Negative 1: dropping the paired in-tile numeric stat badge `"40"` must reject orphan `"×2"`.
    let mut orphan = items.clone();
    orphan.retain(|i| !(i.text == "40" && i.box_xywh == Some([0.0778, 0.4042, 0.0759, 0.025])));
    assert!(!check_training_tap(&orphan, "実行する", &r, &cat, &quote).allowed);

    // Negative 2: moving `"×2"` outside the tile, into the lower-right cost corner,
    // or vertically misaligned from `"40"` must reject.
    for bad_box in [
        [0.30, 0.4073, 0.0574, 0.0187],
        [0.21, 0.48, 0.0574, 0.0187],
        [0.1352, 0.45, 0.0574, 0.0187],
        [0.24, 0.4073, 0.0574, 0.0187],
    ] {
        let mut moved = items.clone();
        moved.iter_mut().find(|i| i.text == "×2").unwrap().box_xywh = Some(bad_box);
        assert!(
            !check_training_tap(&moved, "実行する", &r, &cat, &quote).allowed,
            "bad_box={bad_box:?}"
        );
    }

    // Negative 3: invalid multiplier suffixes, duplicates, or button kind must reject.
    for bad_suffix in ["×0", "×1", "×02", "×2P", "×", "×100", "2×"] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == "×2").unwrap().text = bad_suffix.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_suffix={bad_suffix}"
        );
    }
    let mut dup_suffix = items.clone();
    dup_suffix.push(SceneItem::with_box("text", "×2", [0.15, 0.4073, 0.05, 0.0187]));
    assert!(!check_training_tap(&dup_suffix, "実行する", &r, &cat, &quote).allowed);

    let mut btn_suffix = items.clone();
    btn_suffix.iter_mut().find(|i| i.text == "×2").unwrap().kind = "button".into();
    assert!(!check_training_tap(&btn_suffix, "実行する", &r, &cat, &quote).allowed);

    // Negative 4: tampered foreground balance, cost, projection, option, card, or effect must reject.
    for (from, to) in [
        ("123", "124"),
        ("83", "82"),
        ("40", "70"),
        ("-40", "-70"),
        ("元気+", "パラメータ+"),
        ("立ち位置チェック", "楽観的"),
        ("元気+19", "元気+15"),
        ("元気増加無効2ターン", "元気増加無効3ターン"),
    ] {
        let mut bad = items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "tamper {from} -> {to}"
        );
    }
}

#[test]
fn run15_w9_yurufuwa_oshaberi_wrapped_sign_and_in_tile_custom_count_icon() {
    let cat = catalog();
    let Some(entry) = cat.get("ゆるふわおしゃべり+") else {
        return;
    };
    let quote = TrainingDebit {
        name: "ゆるふわおしゃべり+".into(),
        card_id: entry.id.clone(),
        previous: vec![0, 2, 0],
        option: "元気分パラメータ+".into(),
        next: vec![0, 2, 1],
        cost: 40,
        balance: 510,
        automatic_preview: false,
        zero_tile: None,
    };
    let r = reason(&quote);
    // Exact Live Run #15 W9 scene (`seq=178355`, raw 1x OCR before `receipt_lines`):
    // - Option pill wraps `"元気分パラメータ"` + `"+"` across two lines, with `"P"` + `"40"` below
    // - Blurred top HUD P-balance reads as `"S10"` (folded to 510)
    // - Card tile displays green customization-count icon `"3"` (`0 + 2 + 1 == 3`)
    let raw_items = vec![
        SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3296, 0.099])
            .with_state("secondary"),
        SceneItem::with_box("button", "P", [0.3852, 0.025, 0.0667, 0.099]).with_state("secondary"),
        SceneItem::with_box(
            "button",
            "カスタマイズ実行確認",
            [0.037, 0.1417, 0.7667, 0.049],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "元気分パラメータ", [0.3796, 0.2698, 0.237, 0.025]),
        SceneItem::with_box("text", "P", [0.4074, 0.3198, 0.0352, 0.0187]),
        SceneItem::with_box("text", "+", [0.487, 0.2938, 0.0259, 0.0146]),
        SceneItem::with_box("text", "40", [0.4889, 0.3167, 0.0593, 0.025]),
        SceneItem::with_box("icon", "3", [0.1185, 0.4344, 0.0778, 0.0594]),
        SceneItem::with_box("button", "510", [0.0741, 0.6604, 0.4148, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "→", [0.4889, 0.6604, 0.1444, 0.075]).with_state("secondary"),
        SceneItem::with_box("button", "470", [0.6333, 0.6604, 0.2926, 0.075])
            .with_state("secondary"),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "S10", [0.5056, 0.0844, 0.1037, 0.0302]),
        SceneItem::with_box(
            "text",
            "Pポイントを消費して以下のカスタマイズを実行します",
            [0.0833, 0.2167, 0.8259, 0.024],
        ),
        SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
        SceneItem::with_box("text", "ゆるふわおしゃべり+", [0.2926, 0.4021, 0.387, 0.0271]),
        SceneItem::with_box("text", "体力消費4", [0.3593, 0.4271, 0.1685, 0.0281]),
        SceneItem::with_box("text", "やる気+6", [0.3648, 0.4531, 0.2204, 0.0312]),
        SceneItem::with_box(
            "text",
            "元気の100%分パラメータ上昇",
            [0.4111, 0.4844, 0.4852, 0.0271],
        ),
        SceneItem::with_box("text", "レッスン中1回", [0.2963, 0.5135, 0.2278, 0.024]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
        SceneItem::with_box(
            "text",
            "「メニュー>設定」からいつでも変更できます。",
            [0.1852, 0.8083, 0.6296, 0.026],
        ),
        SceneItem::with_box("badge", "", [0.237, 0.45, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "ゆるふわおしゃべり", [0.0778, 0.4031, 0.2, 0.1125])
            .with_tile_class("card"),
    ];
    // Raw 1x scene must allow.
    assert!(check_training_tap(&raw_items, "実行する", &r, &cat, &quote).allowed);

    // Post-`receipt_lines` scene (merged `"元気分パラメータ+"`, fee `"P"` removed, `"icon 3"` retained) must allow.
    let mut cleaned = raw_items.clone();
    cleaned.retain(|i| !(i.kind == "text" && matches!(i.text.as_str(), "P" | "+")));
    let opt = cleaned
        .iter_mut()
        .find(|i| i.text == "元気分パラメータ")
        .unwrap();
    opt.text = "元気分パラメータ+".into();
    opt.box_xywh = Some([0.3796, 0.2698, 0.237, 0.0386]);
    assert!(check_training_tap(&cleaned, "実行する", &r, &cat, &quote).allowed);

    // Negative 1: wrong option sign (`-` instead of `+`) must reject.
    let mut wrong_sign = raw_items.clone();
    wrong_sign.iter_mut().find(|i| i.text == "+").unwrap().text = "-".into();
    assert!(!check_training_tap(&wrong_sign, "実行する", &r, &cat, &quote).allowed);

    // Negative 2: wrong customization-count icon (`"2"` or `"4"` instead of `"3"`),
    // moved outside tile, oversized, duplicated, or non-empty state must reject.
    for wrong_count in ["0", "1", "2", "4", "30", "-3", "3P"] {
        let mut bad = cleaned.clone();
        bad.iter_mut().find(|i| i.kind == "icon").unwrap().text = wrong_count.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "wrong_count={wrong_count}"
        );
    }
    for bad_box in [
        [0.30, 0.4344, 0.0778, 0.0594],
        [0.1185, 0.55, 0.0778, 0.0594],
        [0.08, 0.41, 0.15, 0.0594],
        [0.1185, 0.41, 0.0778, 0.09],
    ] {
        let mut bad = cleaned.clone();
        bad.iter_mut().find(|i| i.kind == "icon").unwrap().box_xywh = Some(bad_box);
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "bad_box={bad_box:?}"
        );
    }
    let mut dup_icon = cleaned.clone();
    dup_icon.push(SceneItem::with_box("icon", "3", [0.10, 0.41, 0.05, 0.04]));
    assert!(!check_training_tap(&dup_icon, "実行する", &r, &cat, &quote).allowed);

    let mut stateful_icon = cleaned.clone();
    stateful_icon
        .iter_mut()
        .find(|i| i.kind == "icon")
        .unwrap()
        .state = "primary".into();
    assert!(!check_training_tap(&stateful_icon, "実行する", &r, &cat, &quote).allowed);

    // Negative 3: wrong cost, tampered payment row, missing `→` with non-adjacent gap,
    // stray fee `"P"` outside option pill, or unrelated modal header must reject.
    for (from, to) in [
        ("40", "70"),
        ("-40", "-70"),
        ("510", "520"),
        ("470", "460"),
        ("カスタマイズ実行確認", "購入確認"),
    ] {
        let mut bad = raw_items.clone();
        bad.iter_mut().find(|i| i.text == from).unwrap().text = to.into();
        assert!(
            !check_training_tap(&bad, "実行する", &r, &cat, &quote).allowed,
            "tamper {from} -> {to}"
        );
    }
    let mut missing_arrow = raw_items.clone();
    missing_arrow.retain(|i| i.text != "→");
    assert!(!check_training_tap(&missing_arrow, "実行する", &r, &cat, &quote).allowed);

    let mut stray_p = raw_items.clone();
    stray_p
        .iter_mut()
        .find(|i| i.kind == "text" && i.text == "P")
        .unwrap()
        .box_xywh = Some([0.56, 0.3198, 0.0352, 0.0187]);
    assert!(!check_training_tap(&stray_p, "実行する", &r, &cat, &quote).allowed);
}
