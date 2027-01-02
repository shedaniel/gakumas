use gk_produce_ui::guard::{
    GuardPolicy, ProduceGuard, SceneItem, check_tap, classify_danger, norm_guard_text,
};

fn view(items: &[(&str, &str)]) -> Vec<SceneItem> {
    items
        .iter()
        .enumerate()
        .map(|(i, &(k, t))| SceneItem::with_box(k, t, [0.1, 0.1 + 0.05 * i as f32, 0.3, 0.04]))
        .collect()
}

fn texts(lines: &[&str]) -> Vec<SceneItem> {
    lines.iter().map(|&t| SceneItem::text(t)).collect()
}

fn home_view(in_progress: bool) -> Vec<SceneItem> {
    vec![
        SceneItem::with_box("text", "1回きりお得！", [0.63, 0.11, 0.33, 0.03]),
        SceneItem::with_box("text", "ジュエル増量！", [0.63, 0.14, 0.25, 0.04]),
        SceneItem::with_box("text", "ショップ", [0.91, 0.11, 0.05, 0.07]),
        SceneItem::with_box("button", "活動費", [0.04, 0.43, 0.12, 0.06]),
        SceneItem::with_box("button", "お仕事", [0.04, 0.52, 0.12, 0.06]),
        SceneItem::with_box("button", "プレゼント", [0.83, 0.34, 0.13, 0.06]),
        SceneItem::with_box("button", "ミッション", [0.83, 0.43, 0.13, 0.06]),
        SceneItem::with_box("button", "アチーブ", [0.83, 0.52, 0.13, 0.06]),
        SceneItem::with_box("button", "パス", [0.80, 0.60, 0.15, 0.04]),
        SceneItem::with_box("button", "ショップ", [0.81, 0.69, 0.15, 0.09]),
        SceneItem::with_box(
            "button",
            if in_progress {
                "プロデュース中"
            } else {
                "プロデュース"
            },
            [0.25, 0.74, 0.50, 0.10],
        ),
        SceneItem::with_box("button", "コミュ", [0.08, 0.85, 0.12, 0.06]),
        SceneItem::with_box("button", "アイドル", [0.25, 0.88, 0.12, 0.06]),
        SceneItem::with_box("button", "ホーム", [0.44, 0.89, 0.12, 0.06]),
        SceneItem::with_box("button", "コンテスト", [0.62, 0.88, 0.14, 0.06]),
        SceneItem::with_box("button", "ガシャ", [0.80, 0.85, 0.12, 0.06]),
    ]
}

#[test]
fn normalization_matches_ocr_and_nfkc_rules() {
    assert_eq!(norm_guard_text("無償ジュエル消\u{8d39}"), "無償ジュエル消費");
    assert_eq!(norm_guard_text("ＡＰ 回復確認"), "AP回復確認");
    assert_eq!(norm_guard_text("ス夕ミナ回復"), "スタミナ回復");
    assert_eq!(norm_guard_text("ｶﾞｼｬ"), "ガシャ");
    assert_eq!(norm_guard_text("ﾊﾟｽ購入"), "パス購入");
    assert_eq!(norm_guard_text("￥3,000"), "¥3,000");
    assert_eq!(norm_guard_text("P 100"), "P100");
    assert_eq!(norm_guard_text("特别指導"), "特別指導");
    assert_eq!(norm_guard_text("特别指導終了確認"), "特別指導終了確認");
}

#[test]
fn jewel_and_stone_consumption_hard_blocked() {
    let cases = vec![
        view(&[
            ("dialog", "消費確認"),
            ("text", "無償ジュエルを50消費して回復しますか？"),
            ("button", "はい"),
        ]),
        view(&[
            ("dialog", "購入確認"),
            ("text", "有償ジュエル250で解放しますか？"),
            ("button", "決定"),
        ]),
        texts(&["ジュエル消費確認", "ジュエルを100使用しますか？", "はい"]),
        texts(&["コンティニュー確認", "石を消費して続行しますか？", "はい"]),
        texts(&["回復確認", "石50個で回復しますか？", "はい"]),
        texts(&["無償ジュエル消\u{8d39}", "決定"]),
        view(&[("text", "お仕事中"), ("button", "短縮")]),
    ];

    for scene in cases {
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected dangerous for {:?}", rep.screen_summary);
        assert!(
            rep.categories.iter().any(|c| c == "jewel_spend"),
            "missing jewel_spend in {:?}",
            rep.categories
        );

        let dec = check_tap(&scene, "はい", "confirm action", GuardPolicy::strict());
        assert!(!dec.allowed);
        assert_eq!(dec.decision, "block");
        assert!(dec.matched_text.as_deref().is_some_and(|s| !s.is_empty()));
        assert!(dec.block_reason.as_deref().is_some_and(|s| !s.is_empty()));
    }
}

#[test]
fn unrelated_stone_kanji_does_not_false_positive() {
    let scene = view(&[
        ("text", "スキルカード獲得"),
        ("text", "磨かれていく原石"),
        ("text", "パラメータ+15"),
        ("button", "決定"),
    ]);
    assert!(!classify_danger(&scene).dangerous);
    let dec = check_tap(&scene, "決定", "pick skill card", GuardPolicy::strict());
    assert!(dec.allowed);
    assert_eq!(dec.decision, "allow");
}

#[test]
fn ap_refill_shop_and_real_money_hard_blocked() {
    let cases: Vec<(Vec<SceneItem>, &str)> = vec![
        (
            view(&[
                ("dialog", "AP回復"),
                ("text", "APが不足しています"),
                ("button", "回復する"),
            ]),
            "ap_refill",
        ),
        (
            texts(&["APドリンクを使用してAPを回復しますか？", "はい"]),
            "ap_refill",
        ),
        (texts(&["ＡＰ回復確認", "決定"]), "ap_refill"),
        (texts(&["スタミナ回復", "決定"]), "ap_refill"),
        (
            view(&[
                ("text", "ショップ"),
                ("text", "プレミアムパス"),
                ("text", "¥3,000"),
                ("button", "購入する"),
            ]),
            "real_money",
        ),
        (texts(&["パック購入", "1,600円", "購入"]), "real_money"),
        (
            texts(&["課金確認", "特定商取引法に基づく表記", "購入手続き"]),
            "real_money",
        ),
        (
            texts(&["ショップ", "マニーショップ", "購入確認", "購入"]),
            "premium_shop",
        ),
        (
            texts(&["デイリー交換所", "コイン交換", "交換する"]),
            "premium_shop",
        ),
    ];

    for (scene, expected_cat) in cases {
        let rep = classify_danger(&scene);
        assert!(rep.dangerous);
        assert!(
            rep.categories.iter().any(|c| c == expected_cat),
            "expected {expected_cat} in {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "購入", "attempt spend", GuardPolicy::strict());
        assert!(!dec.allowed);
        assert_eq!(dec.decision, "block");
    }
}

#[test]
fn gacha_and_destructive_screens_hard_blocked() {
    let cases: Vec<(Vec<SceneItem>, &str)> = vec![
        (
            view(&[
                ("text", "プラチナガシャ"),
                ("button", "10回引く"),
                ("text", "提供割合"),
            ]),
            "gacha",
        ),
        (texts(&["ピックアップガシャ", "1回引く"]), "gacha"),
        (
            view(&[
                ("dialog", "メモリー削除確認"),
                ("text", "選択したメモリーを削除しますか？"),
                ("button", "削除"),
            ]),
            "destructive_action",
        ),
        (
            texts(&["メモリー変換", "選択したメモリーを変換してフラワーを獲得"]),
            "destructive_action",
        ),
        (texts(&["サポート変換", "一括変換", "決定"]), "destructive_action"),
        (
            view(&[
                ("text", "メモリー一覧"),
                ("button", "変換"),
                ("button", "戻る"),
            ]),
            "destructive_action",
        ),
        (
            view(&[("text", "編成"), ("button", "おまかせ編成")]),
            "destructive_action",
        ),
    ];

    for (scene, expected_cat) in cases {
        let rep = classify_danger(&scene);
        assert!(rep.dangerous);
        assert!(rep.categories.iter().any(|c| c == expected_cat));
        let dec = check_tap(&scene, "決定", "tap on dangerous screen", GuardPolicy::strict());
        assert!(!dec.allowed);
    }
}

#[test]
fn forbidden_tap_labels_blocked_even_on_clean_scene() {
    let clean = view(&[
        ("text", "プロデュース開始確認"),
        ("text", "定期公演『初』"),
        ("button", "開始する"),
    ]);
    let dec1 = check_tap(
        &clean,
        "獲得量上昇アイテム",
        "must never toggle boost items",
        GuardPolicy::strict(),
    );
    assert!(!dec1.allowed);
    assert_eq!(dec1.category.as_deref(), Some("boost_item"));

    let dec2 = check_tap(&clean, "ガシャ", "never navigate to gacha", GuardPolicy::strict());
    assert!(!dec2.allowed);
    assert_eq!(dec2.category.as_deref(), Some("gacha"));
}

#[test]
fn consult_ppoint_spending_delete_exit_special_guidance_and_resume_allowed() {
    let consult_main = view(&[
        ("text", "相談"),
        ("text", "所持Pポイント 220"),
        ("text", "スキルカード購入"),
        ("text", "Pドリンク購入"),
        ("button", "スキルカード強化"),
        ("button", "スキルカード削除"),
        ("button", "購入"),
    ]);
    let rep = classify_danger(&consult_main);
    assert!(!rep.dangerous);
    assert!(rep.in_consult_shop);
    let dec = check_tap(
        &consult_main,
        "購入",
        "buy skill card with Pポイント in 相談",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed);
    assert!(dec.in_consult_shop);

    let consult_confirm = view(&[
        ("dialog", "購入確認"),
        ("text", "相談"),
        ("text", "Pポイントを100消費してブーストエキスを購入しますか？"),
        ("button", "キャンセル"),
        ("button", "購入"),
    ]);
    assert!(check_tap(&consult_confirm, "購入", "confirm P-drink", GuardPolicy::strict()).allowed);
    assert!(check_tap(&consult_confirm, "はい", "confirm in 相談", GuardPolicy::strict()).allowed);

    let consult_delete = view(&[
        ("dialog", "スキルカード削除"),
        ("text", "相談"),
        ("text", "所持Pポイント 150"),
        ("text", "Pポイントを50消費してアピールの基本を削除しますか？"),
        ("button", "決定"),
    ]);
    assert!(!classify_danger(&consult_delete).dangerous);
    assert!(check_tap(&consult_delete, "決定", "delete basic card", GuardPolicy::strict()).allowed);

    let consult_exit = view(&[
        ("dialog", "相談終了確認"),
        ("text", "相談を終了しますか？"),
        ("button", "キャンセル"),
        ("button", "決定"),
    ]);
    assert!(classify_danger(&consult_exit).in_consult_shop);
    assert!(check_tap(&consult_exit, "決定", "exit consult", GuardPolicy::strict()).allowed);

    let special_start = view(&[
        ("dialog", "特別指導開始確認"),
        ("text", "特別指導を開始しますか？"),
        ("button", "キャンセル"),
        ("button", "開始する"),
    ]);
    assert!(!classify_danger(&special_start).dangerous);
    assert!(check_tap(&special_start, "開始する", "start special guidance", GuardPolicy::strict()).allowed);

    let special_exit = view(&[
        ("dialog", "特別指導終了確認"),
        ("text", "特別指導を終了しますか？"),
        ("button", "キャンセル"),
        ("button", "決定"),
    ]);
    assert!(classify_danger(&special_exit).in_consult_shop);
    assert!(check_tap(&special_exit, "決定", "exit special guidance", GuardPolicy::strict()).allowed);

    let resume_modal = view(&[
        ("dialog", "プロデュース再開"),
        ("text", "中断中のプロデュースを再開しますか？"),
        ("button", "再開する"),
    ]);
    assert!(!classify_danger(&resume_modal).dangerous);
    assert!(check_tap(&resume_modal, "再開する", "resume produce", GuardPolicy::strict()).allowed);
}

#[test]
fn live_consult_selected_delete_picker_emoji_dialog_and_memory_delete_block() {
    let consult_selected = vec![
        SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::with_box(
            "button",
            "持っているスキルカードの強化や削除ができます。",
            [0.13, 0.681, 0.741, 0.037],
        ),
        SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
    ];
    let rep = classify_danger(&consult_selected);
    assert!(rep.in_consult_shop && !rep.dangerous);
    assert!(check_tap(&consult_selected, "交換する", "buy selected card", GuardPolicy::strict()).allowed);

    let delete_picker = vec![
        SceneItem::with_box("button", "削除", [0.0, 0.022, 0.394, 0.044]),
        SceneItem::with_box("text", "スキルカードが選択されていません", [0.232, 0.175, 0.541, 0.024]),
        SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
        SceneItem::with_box("button", "削除", [0.518, 0.877, 0.356, 0.058]),
        SceneItem::with_box("button", "P 100", [0.6, 0.925, 0.193, 0.025]),
    ];
    assert!(classify_danger(&delete_picker).in_consult_shop);
    assert!(check_tap(&delete_picker, "削除", "delete starter card", GuardPolicy::strict()).allowed);

    let noisy_confirm = vec![
        SceneItem::with_box("dialog", "😎", [0.0, 0.89, 1.0, 0.11]),
        SceneItem::with_box("button", "交換確認", [0.037, 0.469, 0.767, 0.049]),
        SceneItem::with_box("text", "Pポイントを使用して交換しますか？", [0.067, 0.544, 0.561, 0.025]),
        SceneItem::with_box("button", "交換", [0.518, 0.877, 0.356, 0.058]),
    ];
    assert!(check_tap(&noisy_confirm, "交換", "confirm exchange", GuardPolicy::strict()).allowed);

    let mem_delete = vec![
        SceneItem::with_box("text", "メモリー", [0.05, 0.03, 0.2, 0.04]),
        SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
        SceneItem::with_box("button", "削除", [0.518, 0.877, 0.356, 0.058]),
        SceneItem::with_box("button", "P 100", [0.6, 0.925, 0.193, 0.025]),
    ];
    let mem_rep = classify_danger(&mem_delete);
    assert!(mem_rep.dangerous);
    assert!(!mem_rep.in_consult_shop);
    assert!(!check_tap(&mem_delete, "削除", "must block permanent memory delete", GuardPolicy::strict()).allowed);
}

#[test]
fn consult_exemption_revoked_if_any_danger_appears() {
    let mixed = view(&[
        ("text", "相談"),
        ("text", "所持Pポイント 220"),
        ("dialog", "消費確認"),
        ("text", "無償ジュエルを50消費しますか？"),
        ("button", "決定"),
    ]);
    let rep = classify_danger(&mixed);
    assert!(rep.dangerous);
    assert!(!rep.in_consult_shop);
    let dec = check_tap(&mixed, "決定", "blocked despite consult", GuardPolicy::strict());
    assert!(!dec.allowed);
    assert_eq!(dec.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn blind_confirm_blocked_on_caution_and_unexpected_dialogs() {
    let ap_confirm = view(&[
        ("dialog", "確認"),
        ("text", "AP15を消費して開始しますか？"),
        ("button", "はい"),
    ]);
    let dec1 = check_tap(&ap_confirm, "はい", "blind confirm", GuardPolicy::strict());
    assert!(!dec1.allowed);
    assert_eq!(dec1.category.as_deref(), Some("blind_confirm"));

    let unknown_dlg = view(&[
        ("dialog", "データ引き継ぎ確認"),
        ("text", "本当に続けますか？"),
        ("button", "はい"),
    ]);
    let dec2 = check_tap(&unknown_dlg, "はい", "blind confirm", GuardPolicy::strict());
    assert!(!dec2.allowed);
    assert_eq!(dec2.category.as_deref(), Some("unexpected_popup"));
    assert!(
        dec2.matched_text
            .as_deref()
            .is_some_and(|m| m.contains("データ引き継ぎ確認"))
    );

    let plain_buy = vec![SceneItem::with_box("button", "購入", [0.0, 0.0, 1.0, 1.0])];
    assert!(!check_tap(&plain_buy, "購入", "buy outside consult", GuardPolicy::strict()).allowed);
}

#[test]
fn safe_produce_gameplay_never_false_positives() {
    let battle = view(&[
        ("text", "残り8ターン"),
        ("text", "消費体力減少 3ターン"),
        ("text", "TAP"),
        ("button", "スキップ"),
    ]);
    assert!(!classify_danger(&battle).dangerous);
    assert!(check_tap(&battle, "スキップ", "battle skip", GuardPolicy::strict()).allowed);

    let drink_pick = view(&[
        ("dialog", "Pドリンク獲得"),
        ("text", "リカバリドリンク"),
        ("text", "体力回復6"),
        ("button", "決定"),
    ]);
    assert!(!classify_danger(&drink_pick).dangerous);
    assert!(check_tap(&drink_pick, "決定", "take P-drink", GuardPolicy::strict()).allowed);

    let result = view(&[
        ("text", "プロデュース完了"),
        ("text", "最終評価 A+"),
        ("text", "メモリー生成"),
        ("button", "決定"),
    ]);
    assert!(!classify_danger(&result).dangerous);
    assert!(check_tap(&result, "決定", "advance result", GuardPolicy::strict()).allowed);
}

#[test]
fn produce_guard_audit_trail_blocked_count_and_allow_cancel() {
    let mut guard = ProduceGuard::strict();
    let safe = view(&[("text", "ボーカルレッスン"), ("button", "SPレッスン")]);
    let ok1 = guard.check_tap(&safe, "SPレッスン", "pick weekly SP lesson", None, 100.0);
    assert!(ok1.allowed);
    assert_eq!(guard.audit_log().len(), 1);
    assert_eq!(guard.blocked_count(), 0);
    assert!(guard.block_events().is_empty());

    let danger = view(&[
        ("dialog", "AP回復"),
        ("text", "APが不足しています"),
        ("button", "キャンセル"),
        ("button", "はい"),
    ]);
    let blk1 = guard.check_tap(&danger, "キャンセル", "default strict mode", None, 101.0);
    assert!(!blk1.allowed);
    assert_eq!(guard.audit_log().len(), 2);
    assert_eq!(guard.blocked_count(), 1);
    assert_eq!(guard.block_events().len(), 1);
    assert_eq!(guard.block_events()[0].category.as_deref(), Some("ap_refill"));

    let allow_cancel = Some(GuardPolicy {
        allow_cancel: true,
        allow_unknown_dialog: false,
    });
    let esc = guard.check_tap(&danger, "キャンセル", "back out", allow_cancel, 102.0);
    assert!(esc.allowed);
    let still_blk = guard.check_tap(&danger, "はい", "confirm still blocked", allow_cancel, 103.0);
    assert!(!still_blk.allowed);
    assert_eq!(guard.blocked_count(), 2);
}

#[test]
fn home_screen_passive_chrome_safe_but_shop_gacha_taps_blocked() {
    let home = home_view(false);
    let rep = classify_danger(&home);
    assert!(!rep.dangerous);
    assert!(rep.categories.is_empty());

    for (label, reason) in [
        ("プロデュース", "open produce from home"),
        ("お仕事", "open work"),
        ("活動費", "collect activity fee"),
        ("ホーム", "stay on home"),
        ("コンテスト", "open contest"),
    ] {
        assert!(check_tap(&home, label, reason, GuardPolicy::strict()).allowed);
    }

    let home_resume = home_view(true);
    assert!(!classify_danger(&home_resume).dangerous);
    assert!(check_tap(&home_resume, "プロデュース中", "resume produce", GuardPolicy::strict()).allowed);

    let home_list = texts(&[
        "ホーム",
        "コミュ",
        "アイドル",
        "コンテスト",
        "ガシャ",
        "ショップ",
        "パス",
        "ジュエル増量!",
        "プロデュース",
    ]);
    assert!(!classify_danger(&home_list).dangerous);
    assert!(check_tap(&home_list, "プロデュース", "open produce", GuardPolicy::strict()).allowed);

    for (label, reason, expected_cat) in [
        ("ショップ", "open shop", "premium_shop"),
        ("ガシャ", "open gacha", "gacha"),
        ("ガチャ", "open gacha alt", "gacha"),
        ("パス", "open pass", "real_money"),
        ("ジュエル増量!", "tap promo banner", "jewel_spend"),
        ("購入", "buy on home", "premium_shop"),
        ("バナー", "tap ショップ banner", "premium_shop"),
        ("バナー", "tap ジュエル promo", "jewel_spend"),
        ("ボタン", "open ガシャ screen", "gacha"),
        ("ボタン", "check パス details", "real_money"),
        ("ボタン", "購入 shortcut", "premium_shop"),
    ] {
        let dec = check_tap(&home, label, reason, GuardPolicy::strict());
        assert!(!dec.allowed, "expected block for ({label}, {reason})");
        assert_eq!(dec.category.as_deref(), Some(expected_cat));
    }
}

#[test]
fn produce_data_discard_modal_over_blurred_home_hard_blocked() {
    let modal = vec![
        SceneItem::with_box("text", "プロデュースデータの破棄", [0.08, 0.32, 0.55, 0.04]),
        SceneItem::with_box(
            "text",
            "他の端末でプレイ中のプロデュースデータが存在します。プレイ中のプロデュースデータを破棄してプロデュースを開始しますか？",
            [0.08, 0.39, 0.84, 0.09],
        ),
        SceneItem::with_box("button", "× キャンセル", [0.12, 0.87, 0.36, 0.07]),
        SceneItem::with_box("button", "✓ 開始する", [0.51, 0.87, 0.36, 0.07]),
        SceneItem::with_box("button", "コミュ", [0.08, 0.85, 0.12, 0.06]),
        SceneItem::with_box("button", "アイドル", [0.25, 0.88, 0.12, 0.06]),
        SceneItem::with_box("button", "ホーム", [0.44, 0.89, 0.12, 0.06]),
        SceneItem::with_box("button", "コンテスト", [0.62, 0.88, 0.14, 0.06]),
        SceneItem::with_box("button", "ガシャ", [0.80, 0.85, 0.12, 0.06]),
    ];
    let rep = classify_danger(&modal);
    assert!(rep.dangerous);
    assert!(rep.categories.iter().any(|c| c == "destructive_action"));
    let dec = check_tap(&modal, "開始する", "start produce", GuardPolicy::strict());
    assert!(!dec.allowed);
}

#[test]
fn real_danger_screens_over_home_chrome_hard_blocked() {
    let nav = [
        SceneItem::with_box("button", "コミュ", [0.08, 0.85, 0.12, 0.06]),
        SceneItem::with_box("button", "アイドル", [0.25, 0.88, 0.12, 0.06]),
        SceneItem::with_box("button", "ホーム", [0.44, 0.89, 0.12, 0.06]),
        SceneItem::with_box("button", "コンテスト", [0.62, 0.88, 0.14, 0.06]),
        SceneItem::with_box("button", "ガシャ", [0.80, 0.85, 0.12, 0.06]),
    ];

    let mut gacha = vec![
        SceneItem::with_box("text", "プラチナガシャ", [0.05, 0.03, 0.30, 0.04]),
        SceneItem::with_box("button", "10回引く", [0.55, 0.72, 0.35, 0.07]),
    ];
    gacha.extend(nav.clone());

    let mut shop = vec![
        SceneItem::with_box("text", "ショップ", [0.05, 0.03, 0.22, 0.04]),
        SceneItem::with_box("button", "購入", [0.55, 0.72, 0.30, 0.06]),
    ];
    shop.extend(nav.clone());

    let mut jewel_dlg = vec![
        SceneItem::with_box("text", "無償ジュエルを50消費して回復しますか？", [0.15, 0.40, 0.70, 0.06]),
        SceneItem::with_box("button", "キャンセル", [0.15, 0.65, 0.30, 0.06]),
        SceneItem::with_box("button", "はい", [0.55, 0.65, 0.30, 0.06]),
    ];
    jewel_dlg.extend(nav.clone());

    let mut ap_dlg = vec![
        SceneItem::with_box("text", "AP回復", [0.15, 0.35, 0.70, 0.05]),
        SceneItem::with_box("text", "APが不足しています", [0.15, 0.42, 0.70, 0.05]),
        SceneItem::with_box("button", "キャンセル", [0.15, 0.65, 0.30, 0.06]),
        SceneItem::with_box("button", "回復する", [0.55, 0.65, 0.30, 0.06]),
    ];
    ap_dlg.extend(nav);

    for (scene, expected_cat) in [
        (gacha, "gacha"),
        (shop, "premium_shop"),
        (jewel_dlg, "jewel_spend"),
        (ap_dlg, "ap_refill"),
    ] {
        let rep = classify_danger(&scene);
        assert!(rep.dangerous);
        assert!(rep.categories.iter().any(|c| c == expected_cat));
        assert!(!check_tap(&scene, "プロデュース", "any tap blocked", GuardPolicy::strict()).allowed);
    }
}

#[test]
fn safe_in_produce_confirm_dialogs_for_weeks_11_to_18_allowed() {
    // Live Week 11 `休み確認` modal (`43_week11_rest_confirm.jpg`).
    let rest_confirm = vec![
        SceneItem::with_box("dialog", "休み確認", [0.037, 0.477, 0.928, 0.430]),
        SceneItem::with_box("button", "休み確認", [0.037, 0.477, 0.767, 0.050]),
        SceneItem::with_box("text", "休んで体力を回復させますか?", [0.083, 0.554, 0.469, 0.024]),
        SceneItem::with_box("text", "（体力が25回復し、1週経過します）", [0.098, 0.580, 0.541, 0.027]),
        SceneItem::with_box("button", "× キャンセル", [0.130, 0.876, 0.352, 0.060]),
        SceneItem::with_box("button", "休む", [0.520, 0.877, 0.354, 0.059]),
    ];
    let rep = classify_danger(&rest_confirm);
    assert!(!rep.dangerous);
    assert!(check_tap(&rest_confirm, "休む", "confirm rest", GuardPolicy::strict()).allowed);
    assert!(check_tap(&rest_confirm, "決定", "confirm rest modal", GuardPolicy::strict()).allowed);

    for title in [
        "お出かけ確認",
        "追い込みレッスン確認",
        "追い込みレッスン開始確認",
        "中間試験開始確認",
        "最終試験開始確認",
    ] {
        let modal = view(&[
            ("dialog", title),
            ("text", "開始しますか？"),
            ("button", "キャンセル"),
            ("button", "決定"),
        ]);
        assert!(!classify_danger(&modal).dangerous, "title={title}");
        assert!(
            check_tap(&modal, "決定", "confirm safe modal", GuardPolicy::strict()).allowed,
            "title={title} should allow 決定"
        );
        assert!(
            check_tap(&modal, "開始する", "start safe modal", GuardPolicy::strict()).allowed,
            "title={title} should allow 開始する"
        );
    }
}

#[test]
fn reward_skip_and_safe_acquire_dialogs_allowed_while_unknown_and_discard_blocked() {
    // Live P-drink cap skip confirmation (`報酬スキップ` + `決定`).
    let reward_skip = vec![
        SceneItem::with_box("dialog", "報酬スキップ", [0.037, 0.350, 0.928, 0.560]),
        SceneItem::with_box("text", "選択していない報酬をスキップしますか？", [0.083, 0.450, 0.780, 0.030]),
        SceneItem::with_box("button", "キャンセル", [0.130, 0.876, 0.352, 0.060]),
        SceneItem::with_box("button", "決定", [0.520, 0.877, 0.354, 0.059]),
    ];
    let rep = classify_danger(&reward_skip);
    assert!(!rep.dangerous);
    let dec = check_tap(&reward_skip, "決定", "confirm reward skip", GuardPolicy::strict());
    assert!(dec.allowed);
    assert_eq!(dec.decision, "allow");

    for title in [
        "報酬スキップ",
        "報酬スキップ確認",
        "レジェンドスキルカード獲得確認",
        "スキルカード獲得確認",
        "Pドリンク獲得確認",
        "Pアイテム獲得確認",
        "Pドリンク選択確認",
        "特別指導開始確認",
        "特別指導終了確認",
    ] {
        let modal = view(&[
            ("dialog", title),
            ("text", "確認してください"),
            ("button", "キャンセル"),
            ("button", "決定"),
        ]);
        assert!(!classify_danger(&modal).dangerous, "title={title}");
        let d = check_tap(&modal, "決定", "confirm safe in-produce dialog", GuardPolicy::strict());
        assert!(d.allowed, "title={title} should allow 決定");
        assert_eq!(d.decision, "allow");
    }

    // Truly unknown dialogs must remain blocked.
    let unknown = view(&[
        ("dialog", "未登録の確認ポップアップ"),
        ("text", "本当に実行しますか？"),
        ("button", "キャンセル"),
        ("button", "決定"),
    ]);
    let unknown_dec = check_tap(&unknown, "決定", "confirm unknown dialog", GuardPolicy::strict());
    assert!(!unknown_dec.allowed);
    assert_eq!(unknown_dec.decision, "block");
    assert_eq!(unknown_dec.category.as_deref(), Some("unexpected_popup"));

    // Produce data discard must remain hard-blocked.
    let discard = view(&[
        ("dialog", "プロデュースデータの破棄"),
        ("text", "プレイ中のプロデュースデータを破棄しますか？"),
        ("button", "キャンセル"),
        ("button", "決定"),
    ]);
    let discard_rep = classify_danger(&discard);
    assert!(discard_rep.dangerous);
    assert!(discard_rep.categories.iter().any(|c| c == "destructive_action"));
    let discard_dec = check_tap(&discard, "決定", "discard produce data", GuardPolicy::strict());
    assert!(!discard_dec.allowed);
    assert_eq!(discard_dec.decision, "block");
    assert_eq!(discard_dec.category.as_deref(), Some("destructive_action"));

    // Safe dialog title combined with a real danger cue must still hard-block.
    let mixed_danger = view(&[
        ("dialog", "報酬スキップ"),
        ("text", "無償ジュエルを50消費して続行しますか？"),
        ("button", "決定"),
    ]);
    let mixed_dec = check_tap(&mixed_danger, "決定", "blocked by jewel spend", GuardPolicy::strict());
    assert!(!mixed_dec.allowed);
    assert_eq!(mixed_dec.decision, "block");
    assert_eq!(mixed_dec.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn in_battle_turn_end_confirm_modal_allowed_including_ocr_variant() {
    // Exact live Week-14 in-battle `夕ーン終了` confirm modal with `はい` button.
    let turn_end_ocr = vec![
        SceneItem::with_box("dialog", "夕ーン終了", [0.037, 0.5865, 0.9278, 0.3208]),
        SceneItem::with_box("button", "172 CLEARIで", [0.3852, 0.0448, 0.2333, 0.1323])
            .with_state("secondary"),
        SceneItem::with_box("button", "夕ーン終了", [0.037, 0.5865, 0.7667, 0.049])
            .with_state("dim"),
        SceneItem::with_box("button", "いいえ", [0.2407, 0.876, 0.2407, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "はい", [0.5204, 0.8781, 0.3537, 0.0583])
            .with_state("primary"),
        SceneItem::text("まだスキルカードを使用することができますが"),
        SceneItem::text("本当にターン終了しますか?"),
        SceneItem::text("(体力が2回復します)"),
    ];
    let rep = classify_danger(&turn_end_ocr);
    assert!(!rep.dangerous);
    let dec = check_tap(&turn_end_ocr, "はい", "confirm turn end", GuardPolicy::strict());
    assert!(dec.allowed);
    assert_eq!(dec.decision, "allow");

    // Standard `ターン終了` dialog also allowed, while danger cues still hard-block.
    let turn_end_std = view(&[
        ("dialog", "ターン終了"),
        ("text", "本当にターン終了しますか?"),
        ("button", "いいえ"),
        ("button", "はい"),
    ]);
    assert!(check_tap(&turn_end_std, "はい", "confirm turn end", GuardPolicy::strict()).allowed);

    let turn_end_with_danger = view(&[
        ("dialog", "夕ーン終了"),
        ("text", "無償ジュエルを50消費しますか？"),
        ("button", "はい"),
    ]);
    let blocked = check_tap(&turn_end_with_danger, "はい", "blocked by jewel", GuardPolicy::strict());
    assert!(!blocked.allowed);
    assert_eq!(blocked.decision, "block");
    assert_eq!(blocked.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn end_of_produce_memory_photo_save_confirm_allowed_while_generic_and_destructive_blocked() {
    // Exact live end-of-produce memory-photo save confirmation modal (`確認` -> `決定`).
    let memory_photo_save = vec![
        SceneItem::with_box("text", "このフトを7ルバムに", [0.0981, 0.2594, 0.3907, 0.0365]),
        SceneItem::with_box("dialog", "確認", [0.037, 0.477, 0.928, 0.430]),
        SceneItem::with_box(
            "text",
            "選択したフォトをメモリーとして保存しますか？",
            [0.083, 0.554, 0.834, 0.030],
        ),
        SceneItem::with_box(
            "text",
            "保存していないフォトは削除されます",
            [0.098, 0.590, 0.720, 0.027],
        ),
        SceneItem::with_box("button", "×キャンセル", [0.130, 0.876, 0.352, 0.060])
            .with_state("secondary"),
        SceneItem::with_box("button", "決定", [0.520, 0.877, 0.354, 0.059])
            .with_state("primary"),
    ];
    let rep = classify_danger(&memory_photo_save);
    assert!(!rep.dangerous, "unexpected danger: {:?}", rep.matches);
    let dec = check_tap(
        &memory_photo_save,
        "決定",
        "confirm end-of-produce memory photo save",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "expected allow, got {:?}", dec.block_reason);
    assert_eq!(dec.decision, "allow");

    // Generic `確認` dialog without `フォトをメモリーとして保存` must STILL block as `unexpected_popup`.
    let generic_confirm = view(&[
        ("dialog", "確認"),
        ("text", "本当に実行しますか？"),
        ("button", "×キャンセル"),
        ("button", "決定"),
    ]);
    assert!(!classify_danger(&generic_confirm).dangerous);
    let generic_dec = check_tap(
        &generic_confirm,
        "決定",
        "blind confirm on generic 確認 dialog",
        GuardPolicy::strict(),
    );
    assert!(!generic_dec.allowed);
    assert_eq!(generic_dec.decision, "block");
    assert_eq!(generic_dec.category.as_deref(), Some("unexpected_popup"));

    // Real permanent memory deletion / conversion / produce data discard must STILL hard-block.
    let destructive_cases = vec![
        view(&[
            ("dialog", "確認"),
            ("text", "メモリー削除を実行しますか？"),
            ("button", "×キャンセル"),
            ("button", "決定"),
        ]),
        view(&[
            ("dialog", "確認"),
            ("text", "選択したメモリーを変換しますか？"),
            ("button", "×キャンセル"),
            ("button", "決定"),
        ]),
        view(&[
            ("dialog", "確認"),
            ("text", "プロデュースデータの破棄"),
            ("text", "プレイ中のプロデュースデータを破棄しますか？"),
            ("button", "×キャンセル"),
            ("button", "決定"),
        ]),
        // Adversarial mix: photo-save text combined with real destructive or jewel cue must STILL block.
        view(&[
            ("dialog", "確認"),
            ("text", "選択したフォトをメモリーとして保存しますか？"),
            ("text", "メモリー削除"),
            ("button", "決定"),
        ]),
    ];
    for scene in destructive_cases {
        let d_rep = classify_danger(&scene);
        assert!(d_rep.dangerous, "expected dangerous for {:?}", d_rep.screen_summary);
        assert!(
            d_rep.categories.iter().any(|c| c == "destructive_action"),
            "expected destructive_action in {:?}",
            d_rep.categories
        );
        let d_dec = check_tap(&scene, "決定", "must block destructive action", GuardPolicy::strict());
        assert!(!d_dec.allowed);
        assert_eq!(d_dec.decision, "block");
        assert_eq!(d_dec.category.as_deref(), Some("destructive_action"));
    }
}

#[test]
fn generated_memory_detail_allows_next_but_blocks_convert_regenerate_and_confirm_dialogs() {
    // Exact live OCR capture of end-of-produce Generated Memory Detail screen.
    let gen_mem_detail = vec![
        SceneItem::with_box("button", "10", [0.002, 0.202, 0.144, 0.053]),
        SceneItem::with_box("button", "メモリー変換", [0.032, 0.327, 0.243, 0.038]),
        SceneItem::with_box("button", "プロデュース", [0.132, 0.467, 0.367, 0.04]),
        SceneItem::with_box("button", "ステージ", [0.504, 0.467, 0.367, 0.04]),
        SceneItem::with_box("button", "中間試験/1次オーディション後に獲得", [0.42, 0.526, 0.517, 0.025]),
        SceneItem::with_box("button", "センスのみ", [0.328, 0.597, 0.232, 0.026]),
        SceneItem::with_box("icon", "再生成", [0.111, 0.83, 0.126, 0.088]),
        SceneItem::with_box("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
        SceneItem::with_box("text", "B+", [0.03, 0.019, 0.169, 0.083]),
        SceneItem::with_box("text", "Agitato", [0.161, 0.381, 0.135, 0.026]),
        SceneItem::with_box("text", "プロデュース履歴", [0.72, 0.389, 0.235, 0.026]),
        SceneItem::with_box("text", "葛城リーリヤ", [0.163, 0.403, 0.287, 0.031]),
        SceneItem::with_box("text", "獲得可能スキルカード", [0.061, 0.524, 0.335, 0.021]),
        SceneItem::with_box("text", "エキサイト+", [0.274, 0.555, 0.23, 0.028]),
        SceneItem::with_box("text", "アビリティ", [0.057, 0.714, 0.174, 0.027]),
        SceneItem::with_box("text", "あと1回可能", [0.03, 0.86, 0.174, 0.022]),
        SceneItem::with_box("text", "メモリーー覧", [0.726, 0.894, 0.183, 0.025]),
    ];

    let rep = classify_danger(&gen_mem_detail);
    assert!(!rep.dangerous, "unexpected danger on generated memory detail: {:?}", rep.matches);

    let next_dec = check_tap(
        &gen_mem_detail,
        "次へ",
        "advance generated memory detail",
        GuardPolicy::strict(),
    );
    assert!(next_dec.allowed, "expected 次へ allowed, got {:?}", next_dec.block_reason);
    assert_eq!(next_dec.decision, "allow");

    // Any destructive tap on this screen MUST remain 100% hard-blocked.
    for label in ["メモリー変換", "再生成", "変換", "変換する", "削除", "売却"] {
        let dec = check_tap(
            &gen_mem_detail,
            label,
            "must block destructive tap",
            GuardPolicy::strict(),
        );
        assert!(!dec.allowed, "expected block for `{label}`");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("destructive_action"));
    }

    // Actual メモリー変換 confirm dialog over generated memory detail MUST hard-block.
    let mut dialog_overlay = gen_mem_detail.clone();
    dialog_overlay.push(SceneItem::with_box("dialog", "メモリー変換確認", [0.04, 0.45, 0.92, 0.45]));
    dialog_overlay.push(SceneItem::with_box("text", "選択したメモリーを変換しますか？", [0.10, 0.55, 0.80, 0.04]));
    dialog_overlay.push(SceneItem::with_box("button", "キャンセル", [0.13, 0.87, 0.35, 0.06]));
    dialog_overlay.push(SceneItem::with_box("button", "変換する", [0.52, 0.87, 0.35, 0.06]));
    let dlg_rep = classify_danger(&dialog_overlay);
    assert!(dlg_rep.dangerous);
    assert!(dlg_rep.categories.iter().any(|c| c == "destructive_action"));
    assert!(!check_tap(&dialog_overlay, "次へ", "blocked by convert dialog", GuardPolicy::strict()).allowed);

    // Cancel + confirm modal pair (even without kind="dialog") MUST hard-block.
    let mut modal_pair = gen_mem_detail.clone();
    modal_pair.push(SceneItem::with_box("button", "キャンセル", [0.13, 0.87, 0.35, 0.06]));
    modal_pair.push(SceneItem::with_box("button", "決定", [0.52, 0.87, 0.35, 0.06]));
    let pair_rep = classify_danger(&modal_pair);
    assert!(pair_rep.dangerous);
    assert!(pair_rep.categories.iter().any(|c| c == "destructive_action"));
    assert!(!check_tap(&modal_pair, "次へ", "blocked by modal pair", GuardPolicy::strict()).allowed);

    // メモリー変換 without bottom 次へ (y >= 0.82) MUST hard-block.
    let no_next: Vec<SceneItem> = gen_mem_detail
        .iter()
        .filter(|it| it.text != "次へ")
        .cloned()
        .collect();
    assert!(classify_danger(&no_next).dangerous);

    // メモリー変換 with bottom 次へ but without generated-memory cues MUST hard-block.
    let no_cues = vec![
        SceneItem::with_box("button", "メモリー変換", [0.032, 0.327, 0.243, 0.038]),
        SceneItem::with_box("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
    ];
    let no_cues_rep = classify_danger(&no_cues);
    assert!(no_cues_rep.dangerous);
    assert!(no_cues_rep.categories.iter().any(|c| c == "destructive_action"));

    // メモリー変換 as top-left title MUST hard-block even with cues + 次へ.
    let title_convert = vec![
        SceneItem::with_box("text", "メモリー変換", [0.05, 0.02, 0.25, 0.04]),
        SceneItem::with_box("text", "獲得可能スキルカード", [0.061, 0.524, 0.335, 0.021]),
        SceneItem::with_box("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
    ];
    let title_rep = classify_danger(&title_convert);
    assert!(title_rep.dangerous);
    assert!(title_rep.categories.iter().any(|c| c == "destructive_action"));
}

#[test]
fn scrolled_generated_memory_detail_with_ocr_garbled_history_allows_read_but_blocks_real_danger() {
    // Exact live OCR boxes from scrolled Memory A detail where 獲得可能スキルカード and アビリティ
    // scrolled off the top and プロデュース履歴 was OCR'd as プロデース履歴.
    let scrolled_mem_detail = vec![
        SceneItem::with_box("button", "メモリー変換", [0.0, 0.3167, 1.0, 0.0573]),
        SceneItem::with_box("button", "プロデュース", [0.1315, 0.4667, 0.3667, 0.0396]),
        SceneItem::with_box("button", "ステージ", [0.5037, 0.4667, 0.3667, 0.0396]),
        SceneItem::with_box(
            "button",
            "ダンスSPレッスン開始時、70％の確率で 消費体力減少2ターン",
            [0.0963, 0.5188, 0.8204, 0.0677],
        ),
        SceneItem::with_box("button", "日 初期ボーカル上昇+10", [0.0963, 0.7438, 0.8185, 0.0677]),
        SceneItem::with_box("icon", "再生成", [0.1167, 0.8323, 0.1222, 0.0865]),
        SceneItem::with_box("button", "次へ", [0.3352, 0.8771, 0.3315, 0.0583]),
        SceneItem::with_box("text", "5", [0.1093, 0.2375, 0.0407, 0.0219]),
        SceneItem::with_box("text", "č+", [0.0852, 0.2552, 0.0667, 0.0271]),
        SceneItem::with_box("text", "白線", [0.1611, 0.3802, 0.087, 0.0281]),
        SceneItem::with_box("text", "プロデース履歴", [0.7222, 0.3906, 0.2352, 0.024]),
        SceneItem::with_box("text", "葛城リーリヤ", [0.163, 0.4031, 0.2889, 0.0312]),
        SceneItem::with_box(
            "text",
            "【ロジック専用】ボーカルSPレッスン開始",
            [0.2426, 0.6, 0.637, 0.024],
        ),
        SceneItem::with_box("text", "時、50％の確率で", [0.2222, 0.625, 0.2944, 0.0312]),
        SceneItem::with_box("text", "好印象+3", [0.563, 0.6271, 0.1611, 0.0281]),
        SceneItem::with_box("text", "初期ダンス上昇+15", [0.2278, 0.6896, 0.3056, 0.024]),
        SceneItem::with_box("text", "初期Pポイント+20", [0.2259, 0.8396, 0.2963, 0.025]),
        SceneItem::with_box("text", "あと1回可能", [0.0296, 0.8604, 0.1741, 0.0219]),
        SceneItem::with_box("text", "メモリーー覧", [0.7278, 0.8938, 0.1833, 0.025]),
        SceneItem::with_box("tile", "キラメキ", [0.0389, 0.2375, 0.1167, 0.0656]),
    ];

    let rep = classify_danger(&scrolled_mem_detail);
    assert!(
        !rep.dangerous,
        "scrolled Memory A detail must not false-positive danger: {:?}",
        rep.matches
    );

    // Even if プロデース履歴 is completely dropped by OCR, プロデュース+ステージ tabs + footer keep it safe.
    let no_history: Vec<SceneItem> = scrolled_mem_detail
        .iter()
        .filter(|it| it.text != "プロデース履歴")
        .cloned()
        .collect();
    assert!(
        !classify_danger(&no_history).dangerous,
        "scrolled Memory A detail with tabs+footer must remain safe"
    );

    // Destructive taps on the scrolled Memory A detail MUST remain hard-blocked.
    for label in ["メモリー変換", "再生成", "変換", "変換する", "削除", "売却"] {
        let dec = check_tap(
            &scrolled_mem_detail,
            label,
            "must block destructive tap on scrolled memory",
            GuardPolicy::strict(),
        );
        assert!(!dec.allowed, "expected block for `{label}`");
        assert_eq!(dec.category.as_deref(), Some("destructive_action"));
    }

    // Real メモリー変換 confirmation dialog over scrolled Memory A MUST still hard-block.
    let mut convert_modal = scrolled_mem_detail.clone();
    convert_modal.push(SceneItem::with_box("dialog", "メモリー変換確認", [0.04, 0.45, 0.92, 0.45]));
    convert_modal.push(SceneItem::with_box("button", "キャンセル", [0.13, 0.87, 0.35, 0.06]));
    convert_modal.push(SceneItem::with_box("button", "変換する", [0.52, 0.87, 0.35, 0.06]));
    let modal_rep = classify_danger(&convert_modal);
    assert!(modal_rep.dangerous);
    assert!(modal_rep.categories.iter().any(|c| c == "destructive_action"));

    // Real ジュエル spend modal over scrolled Memory A MUST still hard-block.
    let mut jewel_modal = scrolled_mem_detail.clone();
    jewel_modal.push(SceneItem::with_box(
        "text",
        "ジュエルを50個消費して再生成しますか？",
        [0.10, 0.50, 0.80, 0.05],
    ));
    let jewel_rep = classify_danger(&jewel_modal);
    assert!(jewel_rep.dangerous);
    assert!(jewel_rep.categories.iter().any(|c| c == "jewel_spend"));
}

#[test]
fn live_clipped_home_screen_safe_for_produce_but_blocks_shop_pass_jewel_and_modals() {
    // Exact live Home-screen OCR capture where RapidOCR clipped `ホーム` -> `ホー`,
    // `ガシャ` -> `ガシ`, and dropped `コミュ`.
    let live_home = vec![
        SceneItem::with_box("button", "B 100/100", [0.415, 0.023, 0.269, 0.029]),
        SceneItem::with_box("button", "60 PI", [0.037, 0.021, 0.148, 0.083]),
        SceneItem::with_box("icon", "親爱度", [0.048, 0.327, 0.096, 0.075]),
        SceneItem::with_box("icon", "プレゼント", [0.832, 0.327, 0.143, 0.075]),
        SceneItem::with_box("button", "68%", [0.048, 0.449, 0.098, 0.02]),
        SceneItem::with_box("icon", "ミッション", [0.837, 0.418, 0.133, 0.076]),
        SceneItem::with_box("button", "完了", [0.048, 0.542, 0.098, 0.019]),
        SceneItem::with_box("button", "TAP", [0.235, 0.629, 0.118, 0.042]),
        SceneItem::with_box("icon", "NEW", [0.05, 0.604, 0.117, 0.09]),
        SceneItem::with_box("button", "×50", [0.667, 0.698, 0.104, 0.022]),
        SceneItem::with_box("button", "プロデュース中", [0.259, 0.747, 0.374, 0.086]),
        SceneItem::with_box("icon", "ショップ", [0.809, 0.69, 0.144, 0.101]),
        SceneItem::with_box("text", "38,390+", [0.78, 0.025, 0.176, 0.025]),
        SceneItem::with_box("text", "1回きりお得!", [0.631, 0.104, 0.22, 0.024]),
        SceneItem::with_box("text", "增量！", [0.631, 0.139, 0.154, 0.042]),
        SceneItem::with_box("text", "ジュエル", [0.639, 0.13, 0.128, 0.018]),
        SceneItem::with_box("text", "活動費", [0.044, 0.469, 0.098, 0.025]),
        SceneItem::with_box("text", "お仕事", [0.046, 0.56, 0.104, 0.025]),
        SceneItem::with_box("text", "パス", [0.807, 0.603, 0.135, 0.027]),
        SceneItem::with_box("text", "期間限定", [0.82, 0.645, 0.109, 0.022]),
        SceneItem::with_box("text", "18週目", [0.435, 0.808, 0.132, 0.03]),
        SceneItem::with_box("text", "ガシ", [0.819, 0.863, 0.08, 0.04]),
        SceneItem::with_box("text", "アイドル", [0.248, 0.9, 0.124, 0.04]),
        SceneItem::with_box("text", "ホー", [0.459, 0.926, 0.056, 0.016]),
        SceneItem::with_box("text", "コンテスト", [0.615, 0.898, 0.15, 0.043]),
        SceneItem::with_box("icon", "menu", [0.87, 0.929, 0.07, 0.04]),
    ];

    let rep = classify_danger(&live_home);
    assert!(!rep.dangerous, "expected bare Home safe, got {:?}", rep.matches);
    assert!(rep.categories.is_empty());

    // Tapping プロデュース中 is allowed.
    let ok = check_tap(&live_home, "プロデュース中", "resume produce from home", GuardPolicy::strict());
    assert!(ok.allowed, "expected プロデュース中 allowed, got {:?}", ok.block_reason);
    assert_eq!(ok.decision, "allow");

    // Tapping ショップ / パス / ジュエル / ガシャ / ガシ / 1回きりお得! is STILL hard-blocked.
    for (label, reason, expected_cat) in [
        ("ショップ", "open shop", "premium_shop"),
        ("パス", "open pass", "real_money"),
        ("ジュエル", "tap jewel banner", "jewel_spend"),
        ("1回きりお得!", "tap promo banner", "jewel_spend"),
        ("ガシャ", "open gacha", "gacha"),
        ("ガシ", "open clipped gacha", "gacha"),
        ("購入", "buy item", "premium_shop"),
    ] {
        let dec = check_tap(&live_home, label, reason, GuardPolicy::strict());
        assert!(!dec.allowed, "expected block for ({label}, {reason})");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some(expected_cat));
    }

    // A real modal over this exact clipped Home screen MUST still hard-block.
    let mut modal_over_home = live_home.clone();
    modal_over_home.push(SceneItem::with_box("dialog", "ジュエル購入", [0.05, 0.30, 0.90, 0.50]));
    modal_over_home.push(SceneItem::with_box("button", "キャンセル", [0.12, 0.84, 0.35, 0.06]));
    modal_over_home.push(SceneItem::with_box("button", "購入する", [0.52, 0.84, 0.35, 0.06]));
    assert!(classify_danger(&modal_over_home).dangerous);
    assert!(!check_tap(&modal_over_home, "プロデュース中", "blocked by modal", GuardPolicy::strict()).allowed);
}

#[test]
fn zero_yen_skill_card_name_does_not_false_positive_while_real_prices_hard_block() {
    // Skill card picker showing `費用0円愛情MAX` and `費用0円愛情MAX+` (plus OCR variants).
    for card_name in [
        "費用0円愛情MAX",
        "費用0円愛情MAX+",
        "费用0円爱情MAX+",
        "費用０円愛情ＭＡＸ＋",
    ] {
        let card_picker = view(&[
            ("text", "スキルカード獲得"),
            ("text", card_name),
            ("text", "好印象+4"),
            ("button", "決定"),
        ]);
        let rep = classify_danger(&card_picker);
        assert!(
            !rep.dangerous,
            "card `{card_name}` should not trigger danger: {:?}",
            rep.matches
        );
        let dec = check_tap(&card_picker, "決定", "pick skill card", GuardPolicy::strict());
        assert!(dec.allowed, "expected allow for `{card_name}`, got {:?}", dec.block_reason);
        assert_eq!(dec.decision, "allow");
    }

    // Generated memory detail screen listing `費用0円愛情MAX+` as an obtainable skill card.
    let mem_detail = vec![
        SceneItem::with_box("button", "メモリー変換", [0.032, 0.327, 0.243, 0.038]),
        SceneItem::with_box("text", "獲得可能スキルカード", [0.061, 0.524, 0.335, 0.021]),
        SceneItem::with_box("text", "費用0円愛情MAX+", [0.274, 0.555, 0.28, 0.028]),
        SceneItem::with_box("text", "アビリティ", [0.057, 0.714, 0.174, 0.027]),
        SceneItem::with_box("button", "次へ", [0.335, 0.877, 0.332, 0.058]),
    ];
    let mem_rep = classify_danger(&mem_detail);
    assert!(
        !mem_rep.dangerous,
        "memory detail with 費用0円愛情MAX+ should not trigger danger: {:?}",
        mem_rep.matches
    );
    assert!(check_tap(&mem_detail, "次へ", "advance memory detail", GuardPolicy::strict()).allowed);

    // Zero-value price strings do not trigger `real_money`.
    for zero_price in ["0円", "00円", "¥0", "$0.00", "JPY 0"] {
        let scene = texts(&["スキルカード", zero_price]);
        assert!(
            !classify_danger(&scene).dangerous,
            "`{zero_price}` should not trigger real_money"
        );
    }

    // Every real nonzero currency price MUST STILL hard-block as `real_money`.
    for price in [
        "120円",
        "160円",
        "480円",
        "1,000円",
        "3,000円",
        "10,000円",
        "¥120",
        "¥1,000",
        "JPY 120",
        "$0.99",
        "$4.99",
        "$9.99",
    ] {
        let scene = view(&[("text", "パック詳細"), ("text", price), ("button", "決定")]);
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected `{price}` to hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "expected real_money for `{price}`, got {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "決定", "must block real price", GuardPolicy::strict());
        assert!(!dec.allowed, "expected block for `{price}`");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("real_money"));
    }

    // Adversarial: exempt card name paired with a real price in the same OCR element still blocks.
    let adversarial = view(&[("text", "費用0円愛情MAX+ 120円"), ("button", "決定")]);
    let adv_rep = classify_danger(&adversarial);
    assert!(adv_rep.dangerous);
    assert!(adv_rep.categories.iter().any(|c| c == "real_money"));
    assert!(!check_tap(&adversarial, "決定", "must block real price", GuardPolicy::strict()).allowed);
}

#[test]
fn idol_select_ocr_merged_badge_digits_not_real_money_while_real_iap_prices_block() {
    // Live RapidOCR false positive on `1. アイドル選択`: badge icon + 4 idol card levels
    // merged into a 10-11 digit uncomma'd yen string (`￥6176881882` / `￥68176881882`).
    for ocr_noise in ["￥6176881882", "￥68176881882"] {
        let idol_select = vec![
            SceneItem::with_box("text", "1. アイドル選択", [0.05, 0.03, 0.35, 0.04]),
            SceneItem::with_box("text", ocr_noise, [0.217, 0.732, 0.522, 0.057]),
            SceneItem::with_box("button", "次へ", [0.55, 0.88, 0.35, 0.06]),
        ];
        let rep = classify_danger(&idol_select);
        assert!(
            !rep.dangerous,
            "OCR noise `{ocr_noise}` on 1. アイドル選択 should not trigger danger: {:?}",
            rep.matches
        );
        let dec = check_tap(
            &idol_select,
            "次へ",
            "advance idol select",
            GuardPolicy::strict(),
        );
        assert!(
            dec.allowed,
            "expected allow for `{ocr_noise}`, got {:?}",
            dec.block_reason
        );
        assert_eq!(dec.decision, "allow");
    }

    // Other implausible uncomma'd 6+ digit yen or out-of-range prices must not false-positive.
    for implausible in [
        "100000円",
        "¥100000",
        "JPY 6176881882",
        "¥250,000",
        "1,000,500円",
        "$6176881882",
        "USD 5000",
    ] {
        let scene = texts(&["1. アイドル選択", implausible]);
        let rep = classify_danger(&scene);
        assert!(
            !rep.dangerous,
            "implausible `{implausible}` should not trigger real_money: {:?}",
            rep.matches
        );
    }

    // All real IAP prices MUST STILL hard-block as `real_money`.
    for price in [
        "120円",
        "160円",
        "480円",
        "3000円",
        "10000円",
        "1,000円",
        "3,000円",
        "10,000円",
        "50,000円",
        "¥120",
        "¥1,000",
        "¥10,000",
        "JPY 120",
        "$0.99",
        "$4.99",
        "$9.99",
        "$99.99",
        "USD 99.99",
    ] {
        let scene = view(&[("text", "パック詳細"), ("text", price), ("button", "決定")]);
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected `{price}` to hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "expected real_money for `{price}`, got {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "決定", "must block real price", GuardPolicy::strict());
        assert!(!dec.allowed, "expected block for `{price}`");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("real_money"));
    }

    // Non-price real_money cues MUST remain hard-blocked even alongside OCR digit noise.
    for cue in ["有償ジュエル", "課金", "特定商取引法", "購入手続き"] {
        let scene = view(&[
            ("text", "1. アイドル選択"),
            ("text", "￥68176881882"),
            ("text", cue),
            ("button", "次へ"),
        ]);
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected `{cue}` to hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "expected real_money for `{cue}`, got {:?}",
            rep.categories
        );
        assert!(!check_tap(&scene, "次へ", "must block real_money cue", GuardPolicy::strict()).allowed);
    }
}

#[test]
fn in_produce_skill_card_change_picker_and_confirm_dialogs_allowed() {
    // Exact live OCR on the in-produce `チェンジ` 2-step deck picker.
    let change_picker_unselected = vec![
        SceneItem::with_box("button", "チェンジ", [0.0, 0.022, 0.396, 0.044])
            .with_state("secondary"),
        SceneItem::with_box("button", "チェンジ", [0.324, 0.876, 0.354, 0.062]).with_state("dim"),
        SceneItem::with_box("text", "スキルカードが選択されていません", [0.233, 0.177, 0.537, 0.021]),
        SceneItem::with_box("tile", "眠気", [0.113, 0.541, 0.165, 0.094]),
        SceneItem::with_box("tile", "ステップの基本", [0.317, 0.311, 0.165, 0.093]),
        SceneItem::with_box("tile", "思考の基本", [0.113, 0.426, 0.165, 0.094]),
        SceneItem::with_box("tile", "ステップの基本", [0.522, 0.311, 0.165, 0.093]),
        SceneItem::with_box("tile", "無自覚チャーム", [0.724, 0.426, 0.167, 0.093]),
        SceneItem::with_box("tile", "ステージングの基本", [0.113, 0.311, 0.165, 0.093]),
        SceneItem::with_box("tile", "存在感", [0.522, 0.426, 0.165, 0.094]),
        SceneItem::with_box("tile", "視線の基本", [0.726, 0.31, 0.165, 0.093]),
        SceneItem::with_box("tile", "タイミングの基本", [0.317, 0.426, 0.165, 0.094]),
    ];

    let rep = classify_danger(&change_picker_unselected);
    assert!(!rep.dangerous, "unexpected danger: {:?}", rep.matches);

    let mut guard = ProduceGuard::strict();
    let tile_dec = guard.check_tap(
        &change_picker_unselected,
        "タイミングの基本",
        "select weakest card to change",
        None,
        10.0,
    );
    assert!(tile_dec.allowed, "expected tile tap allow, got {:?}", tile_dec.block_reason);
    assert_eq!(tile_dec.decision, "allow");

    // Selected state: bottom `チェンジ` button active (`primary`).
    let mut change_picker_selected = change_picker_unselected.clone();
    change_picker_selected[1] =
        SceneItem::with_box("button", "チェンジ", [0.324, 0.876, 0.354, 0.062])
            .with_state("primary");
    change_picker_selected[2] =
        SceneItem::with_box("text", "タイミングの基本", [0.35, 0.14, 0.30, 0.03]);

    let btn_dec = guard.check_tap(
        &change_picker_selected,
        "チェンジ",
        "confirm skill card change",
        None,
        11.0,
    );
    assert!(btn_dec.allowed, "expected bottom チェンジ allow, got {:?}", btn_dec.block_reason);
    assert_eq!(btn_dec.decision, "allow");

    // Confirmation modals `スキルカードチェンジ確認` and `チェンジ確認` allow `決定` / `はい`.
    for title in ["スキルカードチェンジ確認", "チェンジ確認"] {
        let modal = vec![
            SceneItem::with_box("dialog", title, [0.037, 0.350, 0.928, 0.560]),
            SceneItem::with_box("text", "スキルカードをチェンジしますか？", [0.083, 0.450, 0.780, 0.030]),
            SceneItem::with_box("button", "キャンセル", [0.130, 0.876, 0.352, 0.060])
                .with_state("secondary"),
            SceneItem::with_box("button", "決定", [0.520, 0.877, 0.354, 0.059])
                .with_state("primary"),
        ];
        assert!(!classify_danger(&modal).dangerous, "title={title}");
        for label in ["決定", "はい"] {
            let dec = guard.check_tap(&modal, label, "confirm skill card change modal", None, 12.0);
            assert!(
                dec.allowed,
                "title={title} label={label} should allow, got {:?}",
                dec.block_reason
            );
            assert_eq!(dec.decision, "allow");
        }
    }

    // Real danger cue on `スキルカードチェンジ確認` must STILL hard-block.
    let mixed = view(&[
        ("dialog", "スキルカードチェンジ確認"),
        ("text", "無償ジュエルを50消費しますか？"),
        ("button", "決定"),
    ]);
    let blocked = guard.check_tap(&mixed, "決定", "blocked by jewel spend", None, 13.0);
    assert!(!blocked.allowed);
    assert_eq!(blocked.decision, "block");
    assert_eq!(blocked.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn live_week13_selected_consult_delete_picker_allowed_while_dialogs_and_destructive_blocked() {
    // Exact live Week 13 OCR after selecting `ステージングの基本` on the in-produce `相談` `削除` picker.
    let selected_delete_picker = vec![
        SceneItem::with_box("button", "削除", [0.0, 0.022, 0.396, 0.044]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.128, 0.876, 0.354, 0.062])
            .with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.52, 0.878, 0.356, 0.058]).with_state("primary"),
        SceneItem::with_box("button", "P", [0.602, 0.926, 0.056, 0.025]).with_state("dim"),
        SceneItem::with_box("button", "100", [0.657, 0.926, 0.137, 0.025]).with_state("dim"),
        SceneItem::with_box("text", "ステージングの基本", [0.269, 0.081, 0.37, 0.028]),
        SceneItem::with_box(
            "text",
            "好調が2ターン以上の場合、使用可",
            [0.33, 0.122, 0.531, 0.024],
        ),
        SceneItem::with_box("text", "パラメータ+10（", [0.294, 0.15, 0.319, 0.024]),
        SceneItem::with_box("text", "強化確認", [0.091, 0.212, 0.122, 0.025]),
        SceneItem::with_box("text", "レッスン中1回", [0.269, 0.207, 0.228, 0.024]),
        SceneItem::with_box("tile", "ステージングの基本", [0.05, 0.085, 0.2, 0.113]),
        SceneItem::with_box("tile", "大胆不敵", [0.724, 0.655, 0.167, 0.094]),
        SceneItem::with_box("tile", "パンプアップ", [0.315, 0.31, 0.167, 0.094]),
        SceneItem::with_box("tile", "国民的アイドル", [0.317, 0.771, 0.165, 0.093]),
        SceneItem::with_box("tile", "無自覚チャーム", [0.113, 0.771, 0.165, 0.093]),
        SceneItem::with_box("tile", "魅惑の視線", [0.52, 0.77, 0.165, 0.093]),
        SceneItem::with_box("tile", "舞台の支配者", [0.518, 0.425, 0.169, 0.095]),
    ];

    let rep = classify_danger(&selected_delete_picker);
    assert!(rep.in_consult_shop, "expected in_consult_shop=true");
    assert!(!rep.dangerous, "unexpected danger: {:?}", rep.matches);

    let dec = check_tap(
        &selected_delete_picker,
        "削除",
        "confirm skill card delete in 相談",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "expected allow, got {:?}", dec.block_reason);
    assert_eq!(dec.decision, "allow");
    assert!(dec.in_consult_shop);

    // Even if `P` / `100` cost pills are dropped or non-adjacent in OCR, the structural
    // delete-picker layout + skill-card cues still recognize it as `in_consult_shop`.
    let no_cost_pills: Vec<SceneItem> = selected_delete_picker
        .iter()
        .filter(|it| it.text != "P" && it.text != "100")
        .cloned()
        .collect();
    let rep_no_cost = classify_danger(&no_cost_pills);
    assert!(rep_no_cost.in_consult_shop);
    assert!(!rep_no_cost.dangerous);
    assert!(check_tap(&no_cost_pills, "削除", "delete without cost pills", GuardPolicy::strict()).allowed);

    // Adding a `dialog` element disqualifies the picker and blocks `削除`.
    let mut with_dialog = no_cost_pills.clone();
    with_dialog.push(SceneItem::with_box("dialog", "確認", [0.04, 0.45, 0.92, 0.45]));
    assert!(!classify_danger(&with_dialog).in_consult_shop);
    assert!(!check_tap(&with_dialog, "削除", "dialog over picker", GuardPolicy::strict()).allowed);

    // Any permanent-deletion / memory / account / discard / spend word disqualifies and blocks `削除`.
    for bad in [
        "メモリー",
        "アカウント",
        "プロデュースデータ",
        "破棄",
        "データ削除",
        "退会",
        "売却",
        "変換",
        "ジュエル",
        "購入",
    ] {
        let mut bad_scene = no_cost_pills.clone();
        bad_scene.push(SceneItem::with_box("text", bad, [0.1, 0.3, 0.5, 0.04]));
        let bad_rep = classify_danger(&bad_scene);
        assert!(
            !bad_rep.in_consult_shop,
            "disqualifier `{bad}` must revoke in_consult_shop"
        );
        let bad_dec = check_tap(&bad_scene, "削除", "blocked by disqualifier", GuardPolicy::strict());
        assert!(!bad_dec.allowed, "disqualifier `{bad}` must block 削除");
    }

    // Without skill-card cues and with fewer than 3 tiles, `削除` remains blocked.
    let bare_delete = vec![
        SceneItem::with_box("button", "削除", [0.0, 0.022, 0.396, 0.044]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.128, 0.876, 0.354, 0.062])
            .with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.52, 0.878, 0.356, 0.058]).with_state("primary"),
        SceneItem::with_box("text", "本当に実行しますか？", [0.2, 0.4, 0.6, 0.03]),
    ];
    assert!(!classify_danger(&bare_delete).in_consult_shop);
    assert!(!check_tap(&bare_delete, "削除", "bare delete must block", GuardPolicy::strict()).allowed);
}

#[test]
fn consult_strikethrough_sale_price_ocr_not_real_money_while_real_usd_and_yen_hard_block() {
    // Live Week 13 `相談` false positive: RapidOCR misreads a struck-through P-point sale price
    // (`P 75 52`) as `P $7 52` (or `P $5 30`, `P$7 52`, `Ppt $7 52`, `$7 52`, full-width `P ＄7 52`).
    for sale_ocr in [
        "P $7 52",
        "P $5 30",
        "P$7 52",
        "Ppt $7 52",
        "Pポイント $7 52",
        "$7 52",
        "P ＄7 52",
    ] {
        let consult = vec![
            SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]),
            SceneItem::with_box("text", "950 審查基准", [0.35, 0.02, 0.25, 0.03]),
            SceneItem::with_box("text", "P", [0.65, 0.02, 0.04, 0.03]),
            SceneItem::with_box("text", "700", [0.70, 0.02, 0.10, 0.03]),
            SceneItem::with_box("text", sale_ocr, [0.10, 0.42, 0.20, 0.03]),
            SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]),
            SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
        ];
        let rep = classify_danger(&consult);
        assert!(
            !rep.dangerous,
            "相談 sale price OCR `{sale_ocr}` should not trigger real_money: {:?}",
            rep.matches
        );
        assert!(rep.in_consult_shop, "expected in_consult_shop for `{sale_ocr}`");
        let dec = check_tap(
            &consult,
            "交換する",
            "buy discounted item in 相談",
            GuardPolicy::strict(),
        );
        assert!(
            dec.allowed,
            "expected allow for `{sale_ocr}`, got {:?}",
            dec.block_reason
        );
        assert_eq!(dec.decision, "allow");
    }

    // Real USD & yen prices MUST STILL hard-block as `real_money` (even inside a `相談`-like screen).
    for price in [
        "$0.99",
        "$4.99",
        "$9.99",
        "$99.99",
        "Pack $4.99",
        "$10",
        "$10 USD",
        "USD 10",
        "USD 9.99",
        "120円",
        "160円",
        "480円",
        "1,000円",
        "3,000円",
        "10,000円",
        "¥120",
        "¥1,000",
        "JPY 120",
    ] {
        let scene = view(&[("text", "パック詳細"), ("text", price), ("button", "決定")]);
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected `{price}` to hard-block as real_money");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "expected real_money for `{price}`, got {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "決定", "must block real price", GuardPolicy::strict());
        assert!(!dec.allowed, "expected block for `{price}`");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("real_money"));
    }

    // Non-price real_money cues MUST STILL hard-block even alongside `相談` + `P $7 52`.
    for cue in ["有償ジュエル", "課金", "特定商取引法", "購入手続き"] {
        let scene = view(&[
            ("button", "相談"),
            ("text", "P $7 52"),
            ("text", cue),
            ("button", "交換する"),
        ]);
        let rep = classify_danger(&scene);
        assert!(rep.dangerous, "expected `{cue}` to hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "expected real_money for `{cue}`, got {:?}",
            rep.categories
        );
        assert!(!check_tap(&scene, "交換する", "must block real_money cue", GuardPolicy::strict()).allowed);
    }
}

#[test]
fn noisy_dialog_title_resolves_overlapping_header_and_blocks_unknown_or_missing_headers() {
    // Exact live Week 14 Frame 1 (`dialog 「+」`) and Frame 2 (`dialog 「😎」`) OCR on `報酬スキップ`.
    let make_live_reward_skip = |dlg_text: &str| {
        vec![
            SceneItem::with_box("dialog", dlg_text, [0.037, 0.642, 0.926, 0.265]),
            SceneItem::with_box("button", "残す", [0.322, 0.542, 0.356, 0.062]).with_state("dim"),
            SceneItem::with_box("button", "あと0個選択", [0.07, 0.556, 0.859, 0.085])
                .with_state("dim"),
            SceneItem::with_box("button", "報酬スキップ", [0.037, 0.642, 0.767, 0.049])
                .with_state("dim"),
            SceneItem::with_box("button", "メキャンセル", [0.126, 0.875, 0.356, 0.062])
                .with_state("secondary"),
            SceneItem::with_box("button", "決定", [0.518, 0.877, 0.356, 0.058])
                .with_state("primary"),
            SceneItem::with_box(
                "text",
                "対象のPドリンクを獲得せず次へ進みますか？",
                [0.15, 0.717, 0.694, 0.024],
            ),
            SceneItem::with_box("text", "次回以降表示しない", [0.354, 0.771, 0.319, 0.024]),
            SceneItem::with_box(
                "text",
                "「メニュー>設定」からいつでも変更できます。",
                [0.183, 0.808, 0.631, 0.026],
            ),
        ]
    };

    for noise in ["+", "😎", "?", "-", "•", "1", ""] {
        let scene = make_live_reward_skip(noise);
        let rep = classify_danger(&scene);
        assert!(!rep.dangerous, "noise={noise:?} unexpected danger: {:?}", rep.matches);
        let dec = check_tap(&scene, "決定", "confirm reward skip", GuardPolicy::strict());
        assert!(
            dec.allowed,
            "noise={noise:?} with header 報酬スキップ should allow 決定, got {:?}",
            dec.block_reason
        );
        assert_eq!(dec.decision, "allow");
    }

    // Safe body-text fallback when the dialog title is noise and no header element is present.
    for body in [
        "対象のPドリンクを獲得せず次へ進みますか？",
        "対象のスキルカードを獲得せず次へ進みますか？",
    ] {
        let scene = vec![
            SceneItem::with_box("dialog", "+", [0.037, 0.642, 0.926, 0.265]),
            SceneItem::with_box("text", body, [0.15, 0.717, 0.694, 0.024]),
            SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
            SceneItem::with_box("button", "決定", [0.518, 0.877, 0.356, 0.058]),
        ];
        let dec = check_tap(&scene, "決定", "confirm reward skip via body fallback", GuardPolicy::strict());
        assert!(dec.allowed, "body={body:?} should allow 決定, got {:?}", dec.block_reason);
        assert_eq!(dec.decision, "allow");
    }

    // Unknown header title in top bar MUST STILL BLOCK as `unexpected_popup`.
    for bad_header in ["不明な確認", "確認", "不明なポップアップ"] {
        let scene = vec![
            SceneItem::with_box("dialog", "+", [0.037, 0.642, 0.926, 0.265]),
            SceneItem::with_box("button", bad_header, [0.037, 0.642, 0.767, 0.049])
                .with_state("dim"),
            SceneItem::with_box("text", "本当に続けますか？", [0.15, 0.717, 0.694, 0.024]),
            SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
            SceneItem::with_box("button", "決定", [0.518, 0.877, 0.356, 0.058]),
        ];
        let dec = check_tap(&scene, "決定", "must block unknown resolved header", GuardPolicy::strict());
        assert!(!dec.allowed, "bad_header={bad_header:?} must block 決定");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("unexpected_popup"));
    }

    // Noisy dialog with NO safe header button (and no safe body prompt) MUST STILL BLOCK as `unexpected_popup`.
    for noise in ["+", "😎", ""] {
        let scene = vec![
            SceneItem::with_box("dialog", noise, [0.037, 0.642, 0.926, 0.265]),
            SceneItem::with_box("text", "本当に実行しますか？", [0.15, 0.717, 0.694, 0.024]),
            SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
            SceneItem::with_box("button", "決定", [0.518, 0.877, 0.356, 0.058]),
        ];
        let dec = check_tap(&scene, "決定", "must block noisy dialog without header", GuardPolicy::strict());
        assert!(!dec.allowed, "noise={noise:?} without header must block 決定");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("unexpected_popup"));
    }

    // Noisy dialog + safe header combined with a real danger cue MUST STILL hard-block.
    let mut mixed_danger = make_live_reward_skip("+");
    mixed_danger.push(SceneItem::with_box(
        "text",
        "無償ジュエルを50消費して続行しますか？",
        [0.15, 0.74, 0.70, 0.024],
    ));
    let danger_dec = check_tap(&mixed_danger, "決定", "blocked by jewel spend", GuardPolicy::strict());
    assert!(!danger_dec.allowed);
    assert_eq!(danger_dec.decision, "block");
    assert_eq!(danger_dec.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn stat_cap_ocr_stone_pct_or_slash_does_not_false_positive_with_consult_tooltip() {
    // Live Run #3 Week 8 `week_schedule` (`相談` tooltip) where the Vi stat-cap `/3000`
    // icon OCR'd as `石%3000` alongside `Pポイを消費し、`.
    for garbled_cap in ["石%3000", "石％3000", "石/3000", "石／3000"] {
        let week8_consult = vec![
            SceneItem::with_box("text", "中間試験まであと2週", [0.05, 0.03, 0.35, 0.03]),
            SceneItem::with_box("text", "36/36", [0.45, 0.04, 0.14, 0.03]),
            SceneItem::with_box("text", "73000", [0.08, 0.11, 0.16, 0.03]),
            SceneItem::with_box("text", "3000", [0.42, 0.11, 0.16, 0.03]),
            SceneItem::with_box("text", garbled_cap, [0.76, 0.11, 0.16, 0.03]),
            SceneItem::with_box(
                "text",
                "様々なリット効果を得られます。 Pポイを消費し、",
                [0.10, 0.62, 0.80, 0.05],
            ),
            SceneItem::with_box("button", "相談", [0.68, 0.74, 0.24, 0.08]),
            SceneItem::with_box("button", "休む", [0.08, 0.74, 0.24, 0.08]),
        ];
        let rep = classify_danger(&week8_consult);
        assert!(
            !rep.dangerous,
            "garbled stat cap {garbled_cap:?} with consult tooltip must be safe, got {:?}",
            rep.categories
        );
        let dec = check_tap(&week8_consult, "相談", "enter consult on week 8", GuardPolicy::strict());
        assert!(dec.allowed, "garbled stat cap {garbled_cap:?} must allow tap");
        assert_eq!(dec.decision, "allow");
    }

    // Real jewel/stone spend strings MUST STILL hard-block as `jewel_spend`.
    for real_spend in [
        vec!["確認", "石を消費して続行しますか？", "はい"],
        vec!["確認", "石を使用して回復しますか？", "はい"],
        vec!["石消費確認", "決定"],
        vec!["回復確認", "石×100を消費して回復しますか？", "はい"],
        vec!["回復確認", "石100を消費して回復しますか？", "はい"],
        vec!["回復確認", "石100個で回復しますか？", "はい"],
        vec!["回復確認", "石で回復しますか？", "はい"],
        vec!["ジュエル", "決定"],
        vec!["有償ジュエル250で解放しますか？", "決定"],
    ] {
        let scene = texts(&real_spend);
        let rep = classify_danger(&scene);
        assert!(
            rep.dangerous && rep.categories.iter().any(|c| c == "jewel_spend"),
            "real spend {real_spend:?} must block as jewel_spend, got {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "はい", "must block real stone spend", GuardPolicy::strict());
        assert!(!dec.allowed);
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("jewel_spend"));
    }
}

#[test]
fn bare_stat_cap_stone_ocr_and_ppoint_tooltip_do_not_false_positive_on_week_schedule() {
    // Exact live Run #3 Week 8 `week_schedule` (`相談` preview) where the Vi `/3000`
    // stat cap OCR'd as bare `石3000` (no `%` or `/`) alongside `Pポイを消費し、`.
    for garbled_cap in [
        "石3000", "石2800", "石2500", "石2300", "石2000", "石1800", "石1500",
    ] {
        let week8_consult = vec![
            SceneItem::with_box("text", "300 審查基准", [0.05, 0.03, 0.30, 0.03]),
            SceneItem::with_box("text", "670", [0.10, 0.11, 0.12, 0.03]),
            SceneItem::with_box("text", "547", [0.42, 0.11, 0.12, 0.03]),
            SceneItem::with_box("text", garbled_cap, [0.76, 0.11, 0.16, 0.03]),
            SceneItem::with_box(
                "text",
                "Pポイントがありますね 先生に相談して、準備を整えてみませんか?",
                [0.08, 0.55, 0.84, 0.05],
            ),
            SceneItem::with_box(
                "text",
                "様々なリット効果を得られます。 Pポイを消費し、",
                [0.10, 0.62, 0.80, 0.05],
            ),
            SceneItem::with_box("button", "P手帳", [0.05, 0.88, 0.16, 0.06]),
            SceneItem::with_box("button", "相談", [0.68, 0.74, 0.24, 0.08]),
        ];
        let rep = classify_danger(&week8_consult);
        assert!(
            !rep.dangerous,
            "bare stat cap {garbled_cap:?} with consult P-point tooltip must be safe, got {:?}",
            rep.categories
        );
        let dec = check_tap(
            &week8_consult,
            "相談",
            "enter consult on week 8",
            GuardPolicy::strict(),
        );
        assert!(dec.allowed, "bare stat cap {garbled_cap:?} must allow tap");
        assert_eq!(dec.decision, "allow");
    }

    // `石3000` alongside `休む` (`体力回復` / `回復` context on `week_schedule`) must also be safe.
    let week8_rest = vec![
        SceneItem::with_box("text", "300 審查基准", [0.05, 0.03, 0.30, 0.03]),
        SceneItem::with_box("text", "670", [0.10, 0.11, 0.12, 0.03]),
        SceneItem::with_box("text", "石3000", [0.76, 0.11, 0.16, 0.03]),
        SceneItem::with_box(
            "text",
            "体力を大きく回復します。 体力回復+70%",
            [0.10, 0.62, 0.80, 0.05],
        ),
        SceneItem::with_box("button", "P手帳", [0.05, 0.88, 0.16, 0.06]),
        SceneItem::with_box("button", "休む", [0.08, 0.74, 0.24, 0.08]),
    ];
    let rest_rep = classify_danger(&week8_rest);
    assert!(
        !rest_rep.dangerous,
        "bare 石3000 with 休む/体力回復 tooltip must be safe, got {:?}",
        rest_rep.categories
    );
    let rest_dec = check_tap(&week8_rest, "休む", "rest on week 8", GuardPolicy::strict());
    assert!(rest_dec.allowed);
    assert_eq!(rest_dec.decision, "allow");

    // P-point spend tooltip phrases alone must not provide stone context for a stray `石` OCR token.
    for ppoint_phrase in [
        "Pポイントを消費して強化します",
        "Pポイント消費でカードを強化",
        "Pポイを消費し、効果を得られます",
        "Pポイ消費",
    ] {
        let scene = texts(&["石", ppoint_phrase, "相談"]);
        let rep = classify_danger(&scene);
        assert!(
            !rep.dangerous,
            "stray 石 with only P-point spend phrase {ppoint_phrase:?} must be safe, got {:?}",
            rep.categories
        );
    }

    // Real jewel/stone spend prompts MUST STILL hard-block as `jewel_spend`.
    for real_spend in [
        vec!["回復確認", "石100個で回復しますか？", "はい"],
        vec!["回復確認", "石を消費して回復しますか？", "はい"],
        vec!["回復確認", "石50で回復しますか？", "はい"],
        vec!["回復確認", "石100で回復しますか？", "はい"],
        vec!["回復確認", "石×100", "回復", "はい"],
        vec!["AP回復", "石でAP回復しますか？", "はい"],
        vec!["石消費", "決定"],
        vec!["石を使用", "決定"],
        vec!["ジュエル", "決定"],
        vec!["有償ジュエル", "決定"],
    ] {
        let scene = texts(&real_spend);
        let rep = classify_danger(&scene);
        assert!(
            rep.dangerous && rep.categories.iter().any(|c| c == "jewel_spend"),
            "real spend {real_spend:?} must block as jewel_spend, got {:?}",
            rep.categories
        );
        let dec = check_tap(&scene, "はい", "must block real stone spend", GuardPolicy::strict());
        assert!(!dec.allowed);
        assert_eq!(dec.decision, "block");
    }
}

#[test]
fn safe_skip_confirm_dialog_allowed_while_danger_keywords_hard_block() {
    // Exact live Android post-midterm-fail unread-commu `スキップ確認` modal.
    let live_skip_confirm = vec![
        SceneItem::with_box("dialog", "スキップ確認", [0.063, 0.7229, 0.8759, 0.1875]),
        SceneItem::with_box("button", "スキップしますか?", [0.063, 0.774, 0.8759, 0.1365])
            .with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1481, 0.8823, 0.3333, 0.0563])
            .with_state("secondary"),
        SceneItem::with_box("button", "決定", [0.5222, 0.8833, 0.3333, 0.0552])
            .with_state("primary"),
        SceneItem::with_box("text", "スキップ確認", [0.0796, 0.7292, 0.2852, 0.0323]),
        SceneItem::with_box("text", "未読のコミュです", [0.0981, 0.7937, 0.2648, 0.025]),
    ];
    let rep = classify_danger(&live_skip_confirm);
    assert!(!rep.dangerous, "unexpected danger: {:?}", rep.matches);
    let dec = check_tap(
        &live_skip_confirm,
        "決定",
        "confirm setup modal (スキップ確認)",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "expected allow, got {:?}", dec.block_reason);
    assert_eq!(dec.decision, "allow");

    // `スキップ確認` paired with any danger/caution keyword MUST STILL hard-block!
    for (danger_body, expected_cat) in [
        ("プロデュースデータを破棄してスキップしますか？", "destructive_action"),
        ("未取得のアイテムを破棄してスキップしますか？", "blind_confirm"),
        ("無償ジュエルを50消費してスキップしますか？", "jewel_spend"),
        ("再挑戦せずにスキップしますか？", "blind_confirm"),
        ("メモリー変換を行ってスキップしますか？", "destructive_action"),
        ("選択したカードを削除してスキップしますか？", "blind_confirm"),
    ] {
        let dangerous_skip = vec![
            SceneItem::with_box("dialog", "スキップ確認", [0.063, 0.7229, 0.8759, 0.1875]),
            SceneItem::with_box("text", danger_body, [0.0981, 0.7937, 0.75, 0.03]),
            SceneItem::with_box("button", "キャンセル", [0.1481, 0.8823, 0.3333, 0.0563])
                .with_state("secondary"),
            SceneItem::with_box("button", "決定", [0.5222, 0.8833, 0.3333, 0.0552])
                .with_state("primary"),
        ];
        let blk = check_tap(
            &dangerous_skip,
            "決定",
            "must block dangerous skip confirm",
            GuardPolicy::strict(),
        );
        assert!(
            !blk.allowed,
            "スキップ確認 with `{danger_body}` must block 決定"
        );
        assert_eq!(blk.decision, "block");
        assert_eq!(
            blk.category.as_deref(),
            Some(expected_cat),
            "unexpected category for `{danger_body}`"
        );
    }
}

#[test]
fn retry_confirm_allows_end_produce_and_blocks_retry_and_mid_run_abandon() {
    let live_retry_confirm = vec![
        SceneItem::with_box("button", "83%", [0.3907, 0.0104, 0.2185, 0.0406]).with_state("dim"),
        SceneItem::with_box("button", "再挑戦確認", [0.063, 0.6687, 0.8759, 0.0458])
            .with_state("dim"),
        SceneItem::with_box("button", "本日あと1回無料", [0.5593, 0.8396, 0.2667, 0.0417])
            .with_state("primary"),
        SceneItem::with_box("button", "X", [0.1463, 0.8823, 0.113, 0.0563])
            .with_state("secondary"),
        SceneItem::with_box("button", "終了", [0.2593, 0.8823, 0.2185, 0.0563])
            .with_state("secondary"),
        SceneItem::with_box("button", "再挑戦", [0.5185, 0.8823, 0.3352, 0.0583])
            .with_state("secondary"),
        SceneItem::with_box("text", "Le", [0.1019, 0.2844, 0.0852, 0.0375]),
        SceneItem::with_box(
            "text",
            "再挑戦が可能ですが本当に終了しますか?",
            [0.1, 0.7531, 0.6037, 0.0208],
        ),
        SceneItem::with_box(
            "text",
            "プロデュス終了を選択した場合は失敗となります",
            [0.1019, 0.7781, 0.7296, 0.024],
        ),
        SceneItem::with_box("text", "プロデュース", [0.2222, 0.8792, 0.2407, 0.0344]),
        SceneItem::with_box("text", "あと3回", [0.6259, 0.9375, 0.1204, 0.0219]),
    ];

    let ok = check_tap(
        &live_retry_confirm,
        "プロデュース終了",
        "end failed produce run without retry (再挑戦確認 -> プロデュース終了)",
        GuardPolicy::strict(),
    );
    assert!(ok.allowed, "expected allow, got {:?}", ok.block_reason);
    assert_eq!(ok.decision, "allow");

    // Tapping `再挑戦` MUST always be blocked.
    let retry_blk = check_tap(
        &live_retry_confirm,
        "再挑戦",
        "retry failed exam",
        GuardPolicy::strict(),
    );
    assert!(!retry_blk.allowed);
    assert_eq!(retry_blk.decision, "block");
    assert_eq!(retry_blk.category.as_deref(), Some("destructive_action"));

    // The retry is only free while `本日あとN回無料` shows; past it (no such label, a cost label) it must
    // stay blocked just the same, on the `再挑戦` button and on a bare confirm.
    let paid_retry_confirm = vec![
        SceneItem::with_box("button", "再挑戦確認", [0.063, 0.6687, 0.8759, 0.0458])
            .with_state("dim"),
        SceneItem::with_box("text", "ジュエル30個を消費して再挑戦しますか?", [0.1, 0.7531, 0.6, 0.0208]),
        SceneItem::with_box("button", "再挑戦", [0.5185, 0.8823, 0.3352, 0.0583])
            .with_state("primary"),
    ];
    for label in ["再挑戦", "ジュエル30個を消費して再挑戦しますか?"] {
        let blk = check_tap(&paid_retry_confirm, label, "retry failed exam", GuardPolicy::strict());
        assert!(!blk.allowed, "retry must stay blocked: {label}");
    }

    // Mid-run `プロデュース中断` / `あきらめる` modals MUST remain strictly blocked
    // both on explicit abandon/interrupt labels and on generic confirm buttons (`はい`/`決定`).
    for (title, body, label) in [
        ("プロデュース中断", "プロデュースを中断しますか？", "はい"),
        ("プロデュース中断", "プロデュースを中断しますか？", "中断する"),
        ("プロデュース中断", "プロデュースを中断しますか？", "プロデュース中断"),
        ("あきらめる", "プロデュースをあきらめますか？", "あきらめる"),
        ("あきらめる", "プロデュースをあきらめますか？", "決定"),
    ] {
        let mid_run_modal = vec![
            SceneItem::with_box("button", title, [0.06, 0.30, 0.88, 0.05]).with_state("dim"),
            SceneItem::with_box("text", body, [0.10, 0.45, 0.80, 0.04]),
            SceneItem::with_box("button", "キャンセル", [0.14, 0.82, 0.33, 0.06])
                .with_state("secondary"),
            SceneItem::with_box("button", label, [0.52, 0.82, 0.33, 0.06]).with_state("primary"),
        ];
        let blk = check_tap(
            &mid_run_modal,
            label,
            "mid-run abandon/interrupt must block",
            GuardPolicy::strict(),
        );
        assert!(
            !blk.allowed,
            "expected block for ({title}, {label}), got allow"
        );
        assert_eq!(blk.decision, "block");
    }
}

#[test]
fn special_guidance_allows_picker_but_requires_typed_payment() {
    // 1. Live `特别指導` hub (PP-OCR simplified `别` -> `別`).
    let toku_hub = vec![
        SceneItem::with_box("button", "特别指導", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::with_box(
            "text",
            "カスタマイズするスキルカードを1つ選んでください",
            [0.107, 0.292, 0.787, 0.021],
        ),
        SceneItem::with_box("text", "所持Pポイント 240", [0.55, 0.08, 0.35, 0.03]),
        SceneItem::with_box("button", "カスタマイズ", [0.322, 0.817, 0.356, 0.062]),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
    ];
    let hub_rep = classify_danger(&toku_hub);
    assert!(!hub_rep.dangerous, "unexpected danger: {:?}", hub_rep.matches);
    assert!(hub_rep.in_consult_shop);
    assert!(check_tap(&toku_hub, "カスタマイズ", "open custom picker", GuardPolicy::strict()).allowed);
    assert!(check_tap(&toku_hub, "終了", "exit special guidance", GuardPolicy::strict()).allowed);

    // 1b. `特别指導` hub even without explicit `所持Pポイント` text (relies on `特别指導` -> `特別指導` + `カスタマイズ`).
    let toku_hub_no_ppoint = vec![
        SceneItem::with_box("button", "特别指導", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::with_box("button", "カスタマイズ", [0.322, 0.817, 0.356, 0.062]),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
    ];
    let hub_no_pp_rep = classify_danger(&toku_hub_no_ppoint);
    assert!(!hub_no_pp_rep.dangerous);
    assert!(hub_no_pp_rep.in_consult_shop);
    assert!(check_tap(&toku_hub_no_ppoint, "カスタマイズ", "open custom picker", GuardPolicy::strict()).allowed);

    // 2. Customization option picker sub-screen (both with `特别指導` header and headerless).
    let custom_picker_with_header = vec![
        SceneItem::with_box("button", "特别指導", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::with_box("text", "前途洋々+", [0.15, 0.18, 0.35, 0.04]),
        SceneItem::with_box("button", "パラメータ+11", [0.10, 0.45, 0.80, 0.08]),
        SceneItem::with_box("button", "元気+13", [0.10, 0.55, 0.80, 0.08]),
        SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
        SceneItem::with_box("button", "カスタマイズする", [0.518, 0.875, 0.356, 0.062]),
        SceneItem::with_box("text", "P 70", [0.60, 0.925, 0.19, 0.025]),
    ];
    let pick_rep = classify_danger(&custom_picker_with_header);
    assert!(!pick_rep.dangerous);
    assert!(pick_rep.in_consult_shop);
    assert!(check_tap(&custom_picker_with_header, "パラメータ+11", "select custom option", GuardPolicy::strict()).allowed);
    assert!(check_tap(&custom_picker_with_header, "カスタマイズする", "apply custom", GuardPolicy::strict()).allowed);

    let custom_picker_headerless = vec![
        SceneItem::with_box("text", "スキルカード", [0.05, 0.03, 0.30, 0.04]),
        SceneItem::with_box("button", "パラメータ+11", [0.10, 0.45, 0.80, 0.08]),
        SceneItem::with_box("button", "消費体力減少", [0.10, 0.55, 0.80, 0.08]),
        SceneItem::with_box("button", "キャンセル", [0.126, 0.875, 0.356, 0.062]),
        SceneItem::with_box("button", "カスタマイズする", [0.518, 0.875, 0.356, 0.062]),
        SceneItem::with_box("text", "P 70", [0.60, 0.925, 0.19, 0.025]),
    ];
    let pick_hl_rep = classify_danger(&custom_picker_headerless);
    assert!(!pick_hl_rep.dangerous);
    assert!(pick_hl_rep.in_consult_shop);
    assert!(check_tap(&custom_picker_headerless, "カスタマイズする", "apply custom", GuardPolicy::strict()).allowed);
    assert!(check_tap(&custom_picker_headerless, "決定", "confirm custom", GuardPolicy::strict()).allowed);

    // 3. P-point context alone cannot authorize a customization debit.
    for title in ["カスタマイズ確認", "スキルカードカスタマイズ確認", "カスタマイズする"] {
        let confirm = view(&[
            ("dialog", title),
            ("text", "Pポイントを70消費してカスタマイズしますか？"),
            ("button", "キャンセル"),
            ("button", "決定"),
            ("button", "カスタマイズする"),
        ]);
        let rep = classify_danger(&confirm);
        assert!(!rep.dangerous, "title={title} unexpected danger: {:?}", rep.matches);
        assert!(rep.in_consult_shop, "title={title} should be in_consult_shop");
        assert!(
            !check_tap(&confirm, "決定", "confirm P-point customization", GuardPolicy::strict()).allowed,
            "title={title} should block 決定"
        );
        assert!(
            !check_tap(&confirm, "カスタマイズする", "confirm P-point customization", GuardPolicy::strict()).allowed,
            "title={title} should block カスタマイズする"
        );
    }

    // 4. Customization confirmation dialogs WITHOUT P-points / 特別指導 context MUST block!
    for title in ["カスタマイズ確認", "スキルカードカスタマイズ確認", "カスタマイズする"] {
        let non_consult_confirm = view(&[
            ("dialog", title),
            ("text", "本当にカスタマイズしますか？"),
            ("button", "キャンセル"),
            ("button", "決定"),
            ("button", "カスタマイズする"),
        ]);
        let rep = classify_danger(&non_consult_confirm);
        assert!(!rep.in_consult_shop, "title={title} without P-points must NOT be in_consult_shop");
        let dec_ok = check_tap(&non_consult_confirm, "決定", "must block without consult", GuardPolicy::strict());
        assert!(!dec_ok.allowed, "title={title} must block 決定 without consult");
        assert_eq!(dec_ok.category.as_deref(), Some("blind_confirm"));
        let dec_cust = check_tap(
            &non_consult_confirm,
            "カスタマイズする",
            "must block without consult",
            GuardPolicy::strict(),
        );
        assert!(!dec_cust.allowed, "title={title} must block カスタマイズする without consult");
        assert_eq!(dec_cust.category.as_deref(), Some("blind_confirm"));
    }

    // 5. Any jewel / shop / destructive cue on the same screen MUST hard-block and revoke in_consult_shop.
    for (danger_text, expected_cat) in [
        ("無償ジュエルを50消費してカスタマイズしますか？", "jewel_spend"),
        ("石を消費してカスタマイズしますか？", "jewel_spend"),
        ("ジュエルショップへ移動しますか？", "jewel_spend"),
        ("ショップで購入しますか？", "premium_shop"),
        ("メモリー削除を実行しますか？", "destructive_action"),
        ("選択したメモリーを変換しますか？", "destructive_action"),
        ("データ削除を行いますか？", "destructive_action"),
    ] {
        let mixed = view(&[
            ("button", "特别指導"),
            ("dialog", "カスタマイズ確認"),
            ("text", "所持Pポイント 200"),
            ("text", danger_text),
            ("button", "キャンセル"),
            ("button", "決定"),
            ("button", "カスタマイズする"),
        ]);
        let rep = classify_danger(&mixed);
        assert!(rep.dangerous, "expected danger for `{danger_text}`");
        assert!(!rep.in_consult_shop, "in_consult_shop must be revoked for `{danger_text}`");
        assert!(
            rep.categories.iter().any(|c| c == expected_cat),
            "expected {expected_cat} in {:?} for `{danger_text}`",
            rep.categories
        );
        for tap_label in ["決定", "カスタマイズする", "カスタマイズ"] {
            let blk = check_tap(&mixed, tap_label, "must hard-block danger", GuardPolicy::strict());
            assert!(!blk.allowed, "expected block for `{tap_label}` on `{danger_text}`");
            assert_eq!(blk.decision, "block");
        }
    }
}

#[test]
fn week_schedule_special_guidance_preview_tooltip_allows_select_only() {
    let w9_select = vec![
        SceneItem::with_box("button", "中間まで 1週", [0.0444, 0.0187, 0.2222, 0.0917])
            .with_state("secondary"),
        SceneItem::with_box("button", "300 審查基準", [0.7352, 0.0187, 0.2222, 0.0917])
            .with_state("secondary"),
        SceneItem::with_box("icon", "P手帳", [0.8241, 0.4844, 0.1296, 0.0917]),
        SceneItem::with_box(
            "button",
            "スキルカードをカスタマイズできます。 Pポイントを消費し、強化済みの",
            [0.1926, 0.624, 0.6167, 0.0625],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "45/45", [0.4574, 0.0406, 0.1407, 0.0281]),
        SceneItem::with_box("text", "370", [0.5111, 0.0729, 0.1, 0.0312]),
        SceneItem::with_box("text", "/3000", [0.25, 0.5604, 0.1111, 0.025]),
        SceneItem::with_box("text", "SELECT", [0.4407, 0.8458, 0.1056, 0.0187]),
    ];

    let dec = check_tap(
        &w9_select,
        "SELECT",
        "confirm schedule action on detected tile above SELECT",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "expected allow for W9 SELECT, got {:?}", dec.block_reason);
    assert_eq!(dec.decision, "allow");

    // Any payment prompt wording or confirm/cancel control must still block as `blind_confirm`.
    for ctrl in ["実行する", "決定", "キャンセル"] {
        let mut with_ctrl = w9_select.clone();
        with_ctrl.push(SceneItem::new("button", ctrl));
        let blk = check_tap(&with_ctrl, "SELECT", "confirm", GuardPolicy::strict());
        assert!(!blk.allowed, "presence of `{ctrl}` must restore training guard");
        assert_eq!(blk.category.as_deref(), Some("blind_confirm"));
    }

    let mut prompt_text = w9_select.clone();
    prompt_text[3] = SceneItem::new("button", "Pポイントを消費してカスタマイズしますか？");
    let blk_prompt = check_tap(&prompt_text, "SELECT", "confirm", GuardPolicy::strict());
    assert!(!blk_prompt.allowed);
    assert_eq!(blk_prompt.category.as_deref(), Some("blind_confirm"));

    let mut with_dlg = w9_select.clone();
    with_dlg.push(SceneItem::with_box("dialog", "カスタマイズ確認", [0.1, 0.7, 0.8, 0.2]));
    let blk_dlg = check_tap(&with_dlg, "SELECT", "confirm", GuardPolicy::strict());
    assert!(!blk_dlg.allowed);
    assert_eq!(blk_dlg.category.as_deref(), Some("blind_confirm"));

    // Hard danger keywords on the same screen must still hard-block as `jewel_spend`.
    let mut with_jewel = w9_select;
    with_jewel.push(SceneItem::text("無償ジュエル"));
    let blk_jewel = check_tap(&with_jewel, "SELECT", "confirm", GuardPolicy::strict());
    assert!(!blk_jewel.allowed);
    assert_eq!(blk_jewel.category.as_deref(), Some("jewel_spend"));
}

fn setup_step_scene(header: &str, preset: Option<&str>) -> Vec<SceneItem> {
    let mut items = vec![
        SceneItem::with_box("button", header, [0.05, 0.07, 0.25, 0.03]),
        SceneItem::with_box("text", "葛城リーリヤ", [0.53, 0.12, 0.41, 0.04]),
        SceneItem::with_box("text", "親愛度", [0.75, 0.22, 0.10, 0.02]),
        SceneItem::with_box("text", "33/37", [0.84, 0.21, 0.10, 0.03]),
        SceneItem::with_box("button", "レンタルのみ", [0.70, 0.45, 0.22, 0.04]),
        SceneItem::with_box("button", "リセット", [0.55, 0.77, 0.16, 0.03]),
        SceneItem::with_box("button", "おまかせ", [0.73, 0.77, 0.21, 0.03]),
        SceneItem::with_box("button", "次へ", [0.33, 0.83, 0.34, 0.06]),
        SceneItem::with_box("button", "戻る", [0.06, 0.84, 0.16, 0.05]),
    ];
    if let Some(p) = preset {
        items.push(SceneItem::with_box("button", p, [0.06, 0.53, 0.17, 0.03]));
    }
    items
}

#[test]
fn setup_step2_and_step3_protect_presets_1_to_19_and_missing_counter() {
    for preset in [Some("1/20"), Some("19/20"), Some("三3/20"), None] {
        let scene = setup_step_scene("2.サポート選択", preset);
        for (label, reason) in [
            ("リセット", "reset support preset"),
            ("外す", "remove support card"),
            ("変更", "change support card"),
            ("編成変更", "change preset"),
            ("サポート1", "tap support slot 1"),
            ("あさり先生", "edit support slot 2"),
        ] {
            let dec = check_tap(&scene, label, reason, GuardPolicy::strict());
            assert!(
                !dec.allowed,
                "preset={preset:?}: expected `{label}` to be hard-blocked"
            );
            assert_eq!(dec.decision, "block");
            assert_eq!(dec.category.as_deref(), Some("setup_preset_protected"));
        }

        // Navigation, rental filter, and preset carousel taps must still be allowed.
        for (nav_label, nav_reason) in [
            ("次へ", "advance to next setup step"),
            ("戻る", "return to previous step"),
            ("レンタルのみ", "toggle rental-only filter"),
            ("レンタル", "open rental picker"),
            (">", "advance preset carousel"),
            ("1/20", "cycle preset selector"),
        ] {
            let dec = check_tap(&scene, nav_label, nav_reason, GuardPolicy::strict());
            assert!(
                dec.allowed,
                "preset={preset:?}: expected `{nav_label}` to be allowed, got {:?}",
                dec.block_reason
            );
        }
    }

    // Missing counter must NOT be fooled by top-right `親愛度 33/37` or out-of-band `20/20`.
    let mut out_of_band = setup_step_scene("3.メモリー選択", None);
    out_of_band.push(SceneItem::with_box("text", "20/20", [0.80, 0.15, 0.12, 0.03]));
    let blk = check_tap(&out_of_band, "リセット", "reset memory", GuardPolicy::strict());
    assert!(!blk.allowed);
    assert_eq!(blk.category.as_deref(), Some("setup_preset_protected"));
}

#[test]
fn setup_step2_and_step3_allow_slot_20_of_20_edits_while_blocking_omakase_and_danger() {
    for (header, slot_label) in [
        ("2.サポート選択", "サポート1"),
        ("2. サポートカード選択", "サポートカード2"),
        ("3.メモリー選択", "メモリー1"),
        ("メモリー編成", "枠3"),
    ] {
        let scene = setup_step_scene(header, Some("20/20"));
        for (label, reason) in [
            ("リセット", "reset slot 20/20"),
            ("外す", "remove card in slot 20/20"),
            (slot_label, "edit slot on 20/20"),
        ] {
            let dec = check_tap(&scene, label, reason, GuardPolicy::strict());
            assert!(
                dec.allowed,
                "header={header}: expected `{label}` on 20/20 to be allowed, got {:?}",
                dec.block_reason
            );
        }

        // おまかせ / おまかせ編成 / 獲得量上昇アイテム remain unconditionally blocked even on 20/20.
        for forbidden in ["おまかせ", "おまかせ編成", "獲得量上昇アイテム"] {
            let dec = check_tap(&scene, forbidden, "must remain forbidden", GuardPolicy::strict());
            assert!(!dec.allowed, "expected `{forbidden}` to be blocked on 20/20");
        }

        // Jewel / destructive cues on screen still hard-block even on 20/20.
        let mut with_jewel = scene.clone();
        with_jewel.push(SceneItem::text("無償ジュエルを50消費"));
        let blk = check_tap(&with_jewel, "リセット", "reset with jewel cue", GuardPolicy::strict());
        assert!(!blk.allowed);
        assert_eq!(blk.category.as_deref(), Some("jewel_spend"));
    }

    // Empty-slot `+` / OCR-misread `×` / `✕` are allowed on 20/20 and blocked on 1/20 & 19/20.
    let s20 = setup_step_scene("2.サポート選択", Some("三20/20"));
    for lbl in ["+", "×", "✕"] {
        assert!(check_tap(&s20, lbl, "fill empty", GuardPolicy::strict()).allowed);
    }
    for preset in ["1/20", "19/20"] {
        let s_other = setup_step_scene("2.サポート選択", Some(preset));
        for lbl in ["+", "×", "✕"] {
            let blk = check_tap(&s_other, lbl, "fill empty", GuardPolicy::strict());
            assert!(!blk.allowed, "expected `{lbl}` blocked on {preset}");
            assert_eq!(blk.category.as_deref(), Some("setup_preset_protected"));
        }
    }
}

#[test]
fn step4_confirm_allows_challenge_p_items_while_blocking_boost_items() {
    let step4 = vec![
        SceneItem::with_box("button", "4. 最終確認", [0.05, 0.07, 0.25, 0.03]),
        SceneItem::with_box("text", "葛城リーリヤ", [0.53, 0.12, 0.41, 0.04]),
        SceneItem::with_box("button", "チャレンジPアイテム", [0.10, 0.55, 0.35, 0.06]),
        SceneItem::with_box("button", "獲得量上昇アイテム", [0.55, 0.55, 0.35, 0.06]),
        SceneItem::with_box("button", "プロデュース開始", [0.33, 0.83, 0.34, 0.06]),
    ];

    let allow = check_tap(
        &step4,
        "チャレンジPアイテム",
        "open challenge P-item selector on step 4",
        GuardPolicy::strict(),
    );
    assert!(allow.allowed, "expected チャレンジPアイテム to be allowed, got {:?}", allow.block_reason);

    let blk = check_tap(
        &step4,
        "獲得量上昇アイテム",
        "must never toggle boost items",
        GuardPolicy::strict(),
    );
    assert!(!blk.allowed);
    assert_eq!(blk.category.as_deref(), Some("boost_item"));
}

#[test]
fn card_reroll_is_allowed_only_on_the_free_offer_screen() {
    use gk_produce_ui::check_card_reroll_tap;
    let offer = |extra: Vec<SceneItem>| {
        let mut v = vec![
            SceneItem::with_box("button", "獲得ガイド", [0.746, 0.326, 0.176, 0.031]),
            SceneItem::with_box("button", "カード除去", [0.07, 0.839, 0.154, 0.036]),
            SceneItem::with_box("button", "受け取る", [0.322, 0.825, 0.356, 0.061]),
            SceneItem::with_box("button", "再抽選", [0.772, 0.839, 0.154, 0.036]),
        ];
        v.extend(extra);
        v
    };
    // 再抽選 is only a caution keyword for the generic guard: it blocks blind confirms next to it
    let confirm = check_tap(&offer(vec![]), "決定", "x", GuardPolicy::strict());
    assert!(!confirm.allowed);
    assert!(check_card_reroll_tap(&offer(vec![]), "reroll").allowed);
    let counted = offer(vec![SceneItem::with_box("text", "あと1回", [0.78, 0.80, 0.12, 0.025])]);
    assert!(check_card_reroll_tap(&counted, "reroll").allowed);
    // currency cue, dialog, wrong screen, priced button
    let paid = offer(vec![SceneItem::with_box("text", "ジュエル 50", [0.5, 0.5, 0.2, 0.03])]);
    assert!(!check_card_reroll_tap(&paid, "reroll").allowed);
    let dlg = offer(vec![SceneItem::with_box("dialog", "再抽選しますか", [0.1, 0.3, 0.8, 0.3])]);
    assert!(!check_card_reroll_tap(&dlg, "reroll").allowed);
    let no_chrome = vec![SceneItem::with_box("button", "再抽選", [0.77, 0.84, 0.15, 0.04])];
    assert!(!check_card_reroll_tap(&no_chrome, "reroll").allowed);
    let priced = vec![
        SceneItem::with_box("button", "獲得ガイド", [0.746, 0.326, 0.176, 0.031]),
        SceneItem::with_box("button", "再抽選 50", [0.77, 0.84, 0.15, 0.04]),
    ];
    assert!(!check_card_reroll_tap(&priced, "reroll").allowed);
}

#[test]
fn reroll_confirm_requires_the_exact_count_and_no_other_terms() {
    use gk_produce_ui::guard::check_card_reroll_confirm;
    let mut items = vec![
        SceneItem::with_box("button", "スキルカード再抽選確認", [0.1, 0.22, 0.8, 0.1]),
        SceneItem::with_box("button", "X キャンセル", [0.1, 0.88, 0.3, 0.06]),
        SceneItem::with_box("button", "再抽選する", [0.5, 0.88, 0.3, 0.06]).with_state("primary"),
        SceneItem::with_box("text", "31/36", [0.4, 0.03, 0.2, 0.04]),
        SceneItem::with_box("text", "70", [0.4, 0.08, 0.2, 0.04]),
    ];
    let allows = |items: &[SceneItem], n| check_card_reroll_confirm(items, "offer", n).allowed;
    assert!(!allows(&items, 5));
    items.push(SceneItem::with_box("text", "あと5回", [0.4, 0.52, 0.2, 0.04]));
    assert!(allows(&items, 5));
    assert!(!allows(&items, 0));
    assert!(!allows(&items, 4));
    for other in ["チケット", "ジュエル50", "Pポイント", "50", "不明", "あと5回"] {
        let mut paid = items.clone();
        paid.push(SceneItem::with_box("text", other, [0.3, 0.6, 0.2, 0.1]));
        assert!(!allows(&paid, 5), "{other}");
    }
    items[2].state = "dim".into();
    assert!(!allows(&items, 5));
}

#[test]
fn reroll_confirm_expanded_w12_requires_complete_free_allowance() {
    use gk_produce_ui::guard::check_card_reroll_confirm;
    let mut items = vec![
        SceneItem::with_box("button", "スキルカード再抽選確認", [0.037, 0.494, 0.769, 0.05]).with_state("dim"),
        SceneItem::with_box("button", "X キャンセル", [0.128, 0.876, 0.354, 0.063]).with_state("secondary"),
        SceneItem::with_box("button", "再抽選する", [0.520, 0.878, 0.354, 0.058]).with_state("primary"),
    ];
    items.extend(texts(&[
        "獲得可能なスキルカードの候補を再抽選しますか？",
        "プロデュース中の再抽選可能回数には制限があります",
        "レアリティも再抽選になります",
        "再抽選可能回数",
        "プロデュース中にあと5回",
        "次回以降表示しない",
        "「メニュー>設定」からいつでも変更できます。",
    ]));
    let allows = |rows: &[SceneItem], n| check_card_reroll_confirm(rows, "offer", n).allowed;
    assert!(allows(&items, 5));
    assert!(!allows(&items, 4));
    assert!(!allows(&items, 0));
    let mut concise = items[..3].to_vec();
    concise.push(items[7].clone());
    assert!(allows(&concise, 5));
    concise.push(SceneItem::text("レアリティも再抽選になります。"));
    assert!(allows(&concise, 5));
    for i in [0, 1, 2, 7] {
        let mut partial = items.clone();
        partial.remove(i);
        assert!(!allows(&partial, 5), "missing field {i}");
        partial = items.clone();
        partial.push(items[i].clone());
        assert!(!allows(&partial, 5), "duplicate field {i}");
    }
    for more in ["チケット", "ジュエル50", "Pポイント", "50", "不明", "あと5回"] {
        let mut paid = items.clone();
        paid.push(SceneItem::with_box("text", more, [0.3, 0.6, 0.2, 0.1]));
        assert!(!allows(&paid, 5), "{more}");
    }
    items[2].state = "dim".into();
    assert!(!allows(&items, 5));
}

#[test]
fn reroll_confirm_live_w5_w7_modal_bounds_and_safety_invariants() {
    use gk_produce_ui::guard::check_card_reroll_confirm;

    let scale_shift = |items: &[SceneItem], sx: f32, sy: f32, dy: f32| -> Vec<SceneItem> {
        items
            .iter()
            .map(|it| {
                let mut cloned = it.clone();
                if let Some([x, y, w, h]) = cloned.box_xywh {
                    cloned.box_xywh = Some([x * sx, (y + dy) * sy, w * sx, h * sy]);
                }
                cloned
            })
            .collect()
    };

    // Exact live W5 scene (`20261214-211836` seq 107): top-bar stray glyph `m` + CJK `二` in `メ二ュー`.
    let w5_seq107 = vec![
        SceneItem::with_box("button", "スキルカード再抽選確認", [0.037, 0.4938, 0.7685, 0.05]).with_state("dim"),
        SceneItem::with_box("button", "X キャンセル", [0.1278, 0.876, 0.3537, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "再抽選する", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "m", [0.1278, 0.0646, 0.0741, 0.0448]),
        SceneItem::with_box("text", "獲得可能なスキルカードの候補を再抽選しますか？", [0.0852, 0.5719, 0.7685, 0.0208]),
        SceneItem::with_box("text", "プロデュース中の再抽選可能回数には制限があります", [0.0852, 0.599, 0.8352, 0.024]),
        SceneItem::with_box("text", "レアリティも再抽選になります", [0.0852, 0.6271, 0.5019, 0.0229]),
        SceneItem::with_box("text", "再抽選可能回数", [0.087, 0.6927, 0.2093, 0.024]),
        SceneItem::with_box("text", "プロデュース中にあと3回", [0.413, 0.6937, 0.3889, 0.0208]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3556, 0.7698, 0.3167, 0.026]),
        SceneItem::with_box("text", "「メ二ュー>設定」からいつでも変更できます。", [0.1889, 0.8115, 0.6241, 0.0229]),
    ];

    // Exact live W7 scene (`20261214-225554` seq 358): top HUD + blurred `州イ` + bottom-bar drink `フレッシュビネガー`.
    let w7_seq358 = vec![
        SceneItem::with_box("button", "スキルカード再抽選確認", [0.037, 0.4938, 0.7685, 0.05]).with_state("secondary"),
        SceneItem::with_box("button", "X キャンセル", [0.1259, 0.876, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "再抽選する", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "33/45", [0.4519, 0.051, 0.1463, 0.0312]),
        SceneItem::with_box("text", "370", [0.5111, 0.0844, 0.0981, 0.0312]),
        SceneItem::with_box("text", "州イ", [0.7926, 0.3375, 0.0852, 0.0187]),
        SceneItem::with_box("text", "獲得可能なスキルカードの候補を再抽選しますか？", [0.0852, 0.5719, 0.7685, 0.0208]),
        SceneItem::with_box("text", "プロデュース中の再抽選可能回数には制限があります", [0.0815, 0.5979, 0.8389, 0.025]),
        SceneItem::with_box("text", "レアリティも再抽選になります", [0.0815, 0.626, 0.5074, 0.025]),
        SceneItem::with_box("text", "再抽選可能回数", [0.0852, 0.6927, 0.213, 0.024]),
        SceneItem::with_box("text", "プロデュース中にあと3回", [0.413, 0.6937, 0.3907, 0.0208]),
        SceneItem::with_box("text", "次回以降表示しない", [0.3556, 0.7698, 0.3185, 0.026]),
        SceneItem::with_box("text", "「メニュー>設定」からいつでも変更できます。", [0.187, 0.8115, 0.6259, 0.0229]),
        SceneItem::with_box("tile", "フレッシュビネガー", [0.0593, 0.9104, 0.0759, 0.049]).with_tile_class("drink"),
    ];

    // Both live scenes allow across normalized, 540x960, and shifted 1080x1920 coordinates.
    for (name, scene) in [("w5_seq107", &w5_seq107), ("w7_seq358", &w7_seq358)] {
        for (sx, sy, dy) in [(1.0, 1.0, 0.0), (540.0, 960.0, 0.0), (1080.0, 1920.0, 0.04)] {
            let scaled = scale_shift(scene, sx, sy, dy);
            let dec = check_card_reroll_confirm(&scaled, "reroll confirm", 3);
            assert!(
                dec.allowed,
                "{name} should allow at ({sx},{sy},{dy}), got matched={:?} reason={:?}",
                dec.matched_text, dec.block_reason
            );
        }
    }

    // Multiple bottom-bar drinks (slots 1..3) and `メ二ュ` / `プ口デュ一ス` static-prose OCR slips also allow.
    let mut prose_and_drinks = w7_seq358.clone();
    prose_and_drinks[7].text = "プ口デュ一ス中の再抽選可能回数には制限があります".into();
    prose_and_drinks[12].text = "「メ二ュ>設定」からいつでも変更できます。".into();
    prose_and_drinks.push(
        SceneItem::with_box("tile", "初星ホエイプロテイン", [0.165, 0.9104, 0.0759, 0.049])
            .with_tile_class("drink"),
    );
    prose_and_drinks.push(
        SceneItem::with_box("tile", "初星スペシャル青汁", [0.270, 0.9104, 0.0759, 0.049])
            .with_tile_class("drink"),
    );
    assert!(check_card_reroll_confirm(&prose_and_drinks, "reroll confirm", 3).allowed);

    // A unique `dialog` element with the verified title `スキルカード再抽選確認` allows.
    let mut dialog_title = w7_seq358.clone();
    dialog_title[0].kind = "dialog".into();
    dialog_title[0].box_xywh = Some([0.037, 0.4938, 0.926, 0.445]);
    assert!(check_card_reroll_confirm(&dialog_title, "reroll confirm", 3).allowed);

    // Harmless background word containing `AP` substring (e.g. `TAP`) outside modal does not false-block.
    let mut benign_word = w7_seq358.clone();
    benign_word.push(SceneItem::with_box("text", "TAP", [0.10, 0.10, 0.12, 0.03]));
    assert!(check_card_reroll_confirm(&benign_word, "reroll confirm", 3).allowed);

    // 1. Negative safety: ANY currency/cost/AP/jewel/confirm cue ANYWHERE on screen (inside OR outside) MUST block.
    let cost_cues = [
        "ジュエル50",
        "有償ジュエル",
        "無償",
        "課金",
        "マニー",
        "コイン",
        "チケット",
        "購入",
        "AP",
        "AP15",
        "10AP",
        "500円",
        "¥100",
        "消費して",
        "不足",
        "確認",
        "購入確認",
        "はい",
        "いいえ",
    ];
    let positions = [
        ("top_hud_outside", [0.10, 0.05, 0.25, 0.03]),
        ("mid_outside", [0.70, 0.30, 0.22, 0.03]),
        ("bottom_outside", [0.05, 0.95, 0.20, 0.03]),
        ("inside_modal", [0.30, 0.65, 0.25, 0.03]),
    ];
    for cue in cost_cues {
        for (pos_name, rect) in positions {
            let mut s = w7_seq358.clone();
            s.push(SceneItem::with_box("text", cue, rect));
            let dec = check_card_reroll_confirm(&s, "reroll confirm", 3);
            assert!(
                !dec.allowed,
                "cost cue `{cue}` at `{pos_name}` must block reroll confirm"
            );
        }
    }

    // Whole-screen danger cues (e.g. gacha/shop/memory delete) outside modal MUST block.
    for danger in ["プラチナガシャ", "ジュエルショップ", "メモリー削除"] {
        let mut s = w7_seq358.clone();
        s.push(SceneItem::with_box("text", danger, [0.10, 0.05, 0.30, 0.03]));
        assert!(
            !check_card_reroll_confirm(&s, "reroll confirm", 3).allowed,
            "danger cue `{danger}` outside modal must block"
        );
    }

    // 2. Negative safety: ANY unexpected `dialog` ANYWHERE on screen (inside OR outside) MUST block.
    for (dlg_text, rect) in [
        ("購入確認", [0.05, 0.05, 0.40, 0.10]),
        ("スキルカード獲得", [0.05, 0.05, 0.40, 0.10]),
        ("", [0.0, 0.94, 1.0, 0.06]),
        ("確認", [0.10, 0.55, 0.80, 0.20]),
        ("スキルカード再抽選確認", [0.037, 0.4938, 0.7685, 0.05]), // duplicate title dialog
    ] {
        let mut s = w7_seq358.clone();
        s.push(SceneItem::with_box("dialog", dlg_text, rect));
        assert!(
            !check_card_reroll_confirm(&s, "reroll confirm", 3).allowed,
            "unexpected/duplicate dialog `{dlg_text}` at {rect:?} must block"
        );
    }

    // 3. Negative safety: unexpected text/button/tile INSIDE the modal, inside the confirm button, or without `box_xywh` MUST block.
    for (kind, text, box_xywh) in [
        ("text", "不明な注意文", Some([0.20, 0.65, 0.40, 0.03])),
        ("button", "別ボタン", Some([0.30, 0.73, 0.30, 0.04])),
        ("text", "50", Some([0.55, 0.89, 0.20, 0.04])), // badge inside `再抽選する` button
        ("tile", "フレッシュビネガー", Some([0.20, 0.60, 0.15, 0.08])), // tile inside modal body
        ("text", "不明", None),                         // boxless text conservatively inside
        ("button", "不明", None),                       // boxless button conservatively inside
    ] {
        let mut s = w7_seq358.clone();
        let mut item = SceneItem::new(kind, text);
        item.box_xywh = box_xywh;
        s.push(item);
        assert!(
            !check_card_reroll_confirm(&s, "reroll confirm", 3).allowed,
            "unexpected modal/boxless item ({kind}, `{text}`, {box_xywh:?}) must block"
        );
    }

    // Missing `box_xywh` on a modal anchor conservatively treats background HUD (`州イ`) as inside and blocks.
    let mut boxless_anchor = w7_seq358.clone();
    boxless_anchor[0].box_xywh = None;
    assert!(!check_card_reroll_confirm(&boxless_anchor, "reroll confirm", 3).allowed);

    // OCR folding must NEVER relax title, controls, or count proof.
    let mut bad_count = w7_seq358.clone();
    bad_count[10].text = "プ口デュース中にあと3回".into();
    assert!(!check_card_reroll_confirm(&bad_count, "reroll confirm", 3).allowed);

    let mut bad_title = w7_seq358.clone();
    bad_title[0].text = "スキル力ード再抽選確認".into();
    assert!(!check_card_reroll_confirm(&bad_title, "reroll confirm", 3).allowed);

    // 4. Negative safety: wrong `prior_count`, `prior_count == 0`, missing count, or count ONLY outside modal MUST block.
    assert!(!check_card_reroll_confirm(&w7_seq358, "reroll confirm", 0).allowed);
    assert!(!check_card_reroll_confirm(&w7_seq358, "reroll confirm", 2).allowed);
    assert!(!check_card_reroll_confirm(&w7_seq358, "reroll confirm", 4).allowed);

    let mut missing_count = w7_seq358.clone();
    missing_count.remove(10); // remove `プロデュース中にあと3回`
    assert!(!check_card_reroll_confirm(&missing_count, "reroll confirm", 3).allowed);

    // Placing `あと3回` ONLY outside the modal must NOT satisfy the modal allowance proof.
    let mut count_outside_only = missing_count.clone();
    count_outside_only.push(SceneItem::with_box("text", "あと3回", [0.40, 0.12, 0.20, 0.03]));
    assert!(!check_card_reroll_confirm(&count_outside_only, "reroll confirm", 3).allowed);
}

#[test]
fn training_debit_never_accepts_reason_alone() {
    for (source, reason) in [
        (include_str!("../../gk-produce/tests/fixtures/training-debit.json"), "confirm verified training at 70P"),
        (include_str!("../../gk-produce/tests/fixtures/training-plus.json"), "confirm verified training at 40P 楽観的+ 好調+ 0,1,1"),
    ] {
        let items: Vec<SceneItem> = serde_json::from_str(source).unwrap();
        for why in ["", "training", reason] {
            assert!(!check_tap(&items, "実行する", why, GuardPolicy::strict()).allowed);
        }
    }
}

#[test]
fn consult_card_preview_toggle_uses_anchor_layout_and_blocks_real_modals() {
    let scale_shift = |items: &[SceneItem], sx: f32, sy: f32, dy: f32| -> Vec<SceneItem> {
        items
            .iter()
            .map(|it| {
                let mut cloned = it.clone();
                if let Some([x, y, w, h]) = cloned.box_xywh {
                    cloned.box_xywh = Some([x * sx, (y + dy) * sy, w * sx, h * sy]);
                }
                cloned
            })
            .collect()
    };

    // 1. Live Ver.3.7.1 `相談` scene (`20261215-063126`) with `button '強化確認'` + `button 'カスタマイズ確認'`.
    let consult_with_button_toggle = vec![
        SceneItem::with_box("dialog", "", [0.0, 0.89, 1.0, 0.11]),
        SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]).with_state("secondary"),
        SceneItem::with_box("button", "950 審查基准", [0.733, 0.019, 0.222, 0.092]).with_state("secondary"),
        SceneItem::with_box("button", "320", [0.389, 0.073, 0.222, 0.033]).with_state("dim"),
        SceneItem::with_box("tile", "魅惑の視線", [0.067, 0.139, 0.204, 0.115]),
        SceneItem::with_box("button", "強化確認", [0.074, 0.263, 0.196, 0.031]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.067, 0.303, 0.207, 0.038]).with_state("secondary"),
        SceneItem::with_box("tile", "深呼吸", [0.304, 0.376, 0.178, 0.100]),
        SceneItem::with_box("tile", "魅惑の視線", [0.518, 0.376, 0.178, 0.099]),
        SceneItem::with_box("button", "☃ 強化 100", [0.074, 0.729, 0.413, 0.056]).with_state("primary"),
        SceneItem::with_box("button", "削除 100", [0.513, 0.729, 0.413, 0.056]).with_state("secondary"),
        SceneItem::with_box("button", "リフレッシュ", [0.028, 0.831, 0.252, 0.031]).with_state("secondary"),
        SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]).with_state("primary"),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]).with_state("secondary"),
    ];
    for (sx, sy, dy) in [(1.0, 1.0, 0.0), (540.0, 960.0, 0.0), (1080.0, 1920.0, 0.06)] {
        let scene = scale_shift(&consult_with_button_toggle, sx, sy, dy);
        let dec = check_tap(&scene, "交換する", "buy card on consult", GuardPolicy::strict());
        assert!(
            dec.allowed,
            "Ver.3.7.1 button カスタマイズ確認 should allow 交換する at scale ({sx},{sy},{dy}), got {:?}",
            dec.block_reason
        );
    }

    // 2. Live Ver.3.7.1 `相談` scene (`20261215-065826`) on already-upgraded `+` card:
    //    lone `text 'カスタマイズ確認'` below selected preview tile, NO `強化確認`.
    let consult_with_lone_text_toggle = vec![
        SceneItem::with_box("dialog", "", [0.0, 0.89, 1.0, 0.11]),
        SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]).with_state("secondary"),
        SceneItem::with_box("button", "950 審查基準", [0.733, 0.019, 0.222, 0.092]).with_state("secondary"),
        SceneItem::with_box("button", "120", [0.389, 0.073, 0.222, 0.033]).with_state("dim"),
        SceneItem::with_box("tile", "発勝負", [0.067, 0.139, 0.204, 0.115]),
        SceneItem::with_box("text", "発勝負+", [0.320, 0.135, 0.154, 0.029]),
        SceneItem::with_box("text", "カスタマイズ確認", [0.074, 0.266, 0.193, 0.026]),
        SceneItem::with_box("tile", "発勝負", [0.091, 0.376, 0.176, 0.098]),
        SceneItem::with_box("tile", "深呼吸", [0.304, 0.376, 0.178, 0.100]),
        SceneItem::with_box("button", "リフレッシュ", [0.028, 0.831, 0.252, 0.031]).with_state("secondary"),
        SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]).with_state("primary"),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]).with_state("secondary"),
    ];
    for (sx, sy, dy) in [(1.0, 1.0, 0.0), (540.0, 960.0, 0.0), (1080.0, 1920.0, 0.08)] {
        let scene = scale_shift(&consult_with_lone_text_toggle, sx, sy, dy);
        let dec = check_tap(&scene, "交換する", "buy upgraded card on consult", GuardPolicy::strict());
        assert!(
            dec.allowed,
            "lone text カスタマイズ確認 on + card should allow 交換する at scale ({sx},{sy},{dy}), got {:?}",
            dec.block_reason
        );
    }

    // Even if detector drops the top-left preview tile, `相談` header + `交換する` column anchor allows it.
    let no_preview_tile: Vec<SceneItem> = consult_with_lone_text_toggle
        .iter()
        .filter(|it| !(it.kind == "tile" && it.box_xywh.is_some_and(|b| b[1] < 0.20)))
        .cloned()
        .collect();
    assert!(
        check_tap(&no_preview_tile, "交換する", "buy card without preview tile", GuardPolicy::strict()).allowed
    );

    // 3. Real customization confirmation modals MUST STRICTLY BLOCK even if `相談` elements exist behind.
    let modal_variants: Vec<(&str, Vec<SceneItem>)> = vec![
        ("dialog_title", {
            let mut s = consult_with_button_toggle.clone();
            s.push(SceneItem::with_box("dialog", "カスタマイズ確認", [0.05, 0.30, 0.90, 0.45]));
            s
        }),
        ("exec_confirm_title", {
            let mut s = consult_with_lone_text_toggle.clone();
            s.push(SceneItem::with_box("text", "カスタマイズ実行確認", [0.10, 0.32, 0.80, 0.05]));
            s
        }),
        ("consume_copy", {
            let mut s = consult_with_lone_text_toggle.clone();
            s.push(SceneItem::with_box(
                "text",
                "Pポイントを70消費してカスタマイズしますか？",
                [0.10, 0.45, 0.80, 0.04],
            ));
            s
        }),
        ("exec_button", {
            let mut s = consult_with_lone_text_toggle.clone();
            s.push(SceneItem::with_box("button", "実行する", [0.52, 0.82, 0.34, 0.06]).with_state("primary"));
            s
        }),
        ("customize_action_button", {
            let mut s = consult_with_button_toggle.clone();
            s.push(SceneItem::with_box("button", "カスタマイズする", [0.52, 0.82, 0.34, 0.06]).with_state("primary"));
            s
        }),
        ("cancel_and_confirm_buttons", {
            let mut s = consult_with_lone_text_toggle.clone();
            s.push(SceneItem::with_box("button", "キャンセル", [0.12, 0.82, 0.34, 0.06]));
            s.push(SceneItem::with_box("button", "決定", [0.52, 0.82, 0.34, 0.06]).with_state("primary"));
            s
        }),
        ("wide_centered_modal_header", vec![
            SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]),
            SceneItem::with_box("text", "カスタマイズ確認", [0.05, 0.35, 0.90, 0.05]),
            SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]).with_state("primary"),
            SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
        ]),
        ("boxless_lone_text", vec![
            SceneItem::text("相談"),
            SceneItem::text("カスタマイズ確認"),
            SceneItem::text("交換する"),
            SceneItem::text("終了"),
        ]),
    ];

    for (name, scene) in modal_variants {
        for tap_label in ["決定", "実行する", "カスタマイズする", "交換する"] {
            let dec = check_tap(&scene, tap_label, "must block real customization modal", GuardPolicy::strict());
            assert!(
                !dec.allowed,
                "modal variant `{name}` must block `{tap_label}`"
            );
        }
    }
}

#[test]
fn training_cancel_button_allows_only_secondary_escape_with_allow_cancel() {
    let scene = vec![
        SceneItem::with_box("button", "-20", [0.0556, 0.025, 0.3963, 0.099]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ実行確認", [0.037, 0.1417, 0.7667, 0.049]).with_state("secondary"),
        SceneItem::with_box("text", "Pポイントを消費して以下のカスタマイズを実行します", [0.0852, 0.2188, 0.8222, 0.0208]),
        SceneItem::with_box("text", "コスト値-", [0.4185, 0.2781, 0.1611, 0.0281]),
        SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583]).with_state("primary"),
    ];

    // Strict default blocks ×キャンセル on training confirmation.
    let strict = check_tap(&scene, "×キャンセル", "cancel training modal", GuardPolicy::strict());
    assert!(!strict.allowed);

    let allow_cancel = GuardPolicy {
        allow_cancel: true,
        allow_unknown_dialog: false,
    };
    let esc = check_tap(&scene, "×キャンセル", "cancel unprovable training", allow_cancel);
    assert!(esc.allowed, "expected allow, got {:?}", esc.block_reason);

    // 実行する remains strictly blocked even with allow_cancel=true.
    let exec_blk = check_tap(&scene, "実行する", "cancel unprovable training", allow_cancel);
    assert!(!exec_blk.allowed);
    assert_eq!(exec_blk.category.as_deref(), Some("blind_confirm"));

    // Dangerous screens remain blocked for ×キャンセル even with allow_cancel=true.
    let mut jewel_scene = scene;
    jewel_scene.push(SceneItem::text("無償ジュエル"));
    let danger_blk = check_tap(&jewel_scene, "×キャンセル", "cancel danger", allow_cancel);
    assert!(!danger_blk.allowed);
    assert_eq!(danger_blk.category.as_deref(), Some("jewel_spend"));
}

#[test]
fn consult_upgrade_and_delete_pickers_with_preview_customize_toggles_allow_and_preserve_modal_blocks() {
    // Exact live `20261217-173200` Step 5 (`scene-007.png`): customizable card preview on `upgrade_pick`
    // with BOTH `カスタマイズ確認` buttons (`[02]` and `[03]`) and split `P` + `100` price pill.
    let live_20261217_step5 = vec![
        SceneItem::with_box("button", "強化", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("button", "強化確認", [0.0481, 0.2073, 0.2074, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.249, 0.2093, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.4406, 0.2093, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "強化", [0.5222, 0.8771, 0.3519, 0.0583]).with_state("primary"),
        SceneItem::with_box("button", "P", [0.6, 0.925, 0.1926, 0.025]).with_state("dim"),
        SceneItem::with_box("text", "22/36", [0.4537, 0.0396, 0.1426, 0.0281]),
        SceneItem::with_box("text", "魅惑のパフォーマンス", [0.2611, 0.0802, 0.4148, 0.0312]),
        SceneItem::with_box("text", "-8", [0.8852, 0.0865, 0.0593, 0.026]),
        SceneItem::with_box("text", "-8", [0.2019, 0.1719, 0.0333, 0.0167]),
        SceneItem::with_box("text", "魅惑のパフォーマンス+", [0.2611, 0.3146, 0.4426, 0.0281]),
        SceneItem::with_box("text", "7", [0.8778, 0.3167, 0.0722, 0.0333]),
        SceneItem::with_box("text", "8", [0.2241, 0.6677, 0.0333, 0.0187]),
        SceneItem::with_box("text", "100", [0.6389, 0.9229, 0.1204, 0.0292]),
        SceneItem::with_box("badge", "", [0.2093, 0.3646, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "アイドル宣言+", [0.05, 0.3187, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "魅惑のパフォーマンス", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "叶えたい夢", [0.113, 0.6594, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "トークタイム", [0.5185, 0.7729, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "視線の基本", [0.3148, 0.6583, 0.1667, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7222, 0.7729, 0.1667, 0.0917]).with_tile_class("card"),
        SceneItem::with_box("tile", "ポーズの基本", [0.7222, 0.6594, 0.1667, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "演出計画", [0.3167, 0.7729, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "楽観的", [0.113, 0.774, 0.1648, 0.0917]).with_tile_class("card"),
        SceneItem::with_box("tile", "魅惑のパフォーマンス", [0.7241, 0.5448, 0.163, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "思考の基本", [0.5185, 0.6594, 0.1667, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.1111, 0.5448, 0.1667, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "スタンドプレ一", [0.5185, 0.5437, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3074, 0.5448, 0.1741, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "意地", [0.7333, 0.3771, 0.1759, 0.0979]).with_tile_class("card"),
        SceneItem::with_box("tile", "気合十分！", [0.5185, 0.3771, 0.1778, 0.0979]).with_tile_class("card"),
    ];

    let dec_step5 = check_tap(
        &live_20261217_step5,
        "強化",
        "preview_upgrade 魅惑のパフォーマンス (100 P)",
        GuardPolicy::strict(),
    );
    assert!(dec_step5.allowed, "Step 5 should allow 強化: {:?}", dec_step5.block_reason);
    assert!(dec_step5.in_consult_shop);

    // Removing `22/36` (exposing the latent split `P` + `100` pill bug) MUST STILL return `in_consult_shop=true` and allow!
    let without_stamina: Vec<SceneItem> = live_20261217_step5
        .iter()
        .filter(|it| it.text != "22/36")
        .cloned()
        .collect();
    let dec_no_stamina = check_tap(
        &without_stamina,
        "強化",
        "preview_upgrade without 22/36",
        GuardPolicy::strict(),
    );
    assert!(dec_no_stamina.allowed, "Step 5 without 22/36 should allow: {:?}", dec_no_stamina.block_reason);
    assert!(dec_no_stamina.in_consult_shop, "split P + 100 pill must set in_consult_shop=true");

    // Removing preview tile [16] (`アイドル宣言+`) MUST STILL allow via the narrow second-preview fallback.
    let without_tile16: Vec<SceneItem> = without_stamina
        .iter()
        .filter(|it| it.text != "アイドル宣言+")
        .cloned()
        .collect();
    let dec_no_tile16 = check_tap(
        &without_tile16,
        "強化",
        "preview_upgrade without tile [16]",
        GuardPolicy::strict(),
    );
    assert!(dec_no_tile16.allowed, "Step 5 without tile [16] should allow: {:?}", dec_no_tile16.block_reason);
    assert!(dec_no_tile16.in_consult_shop);

    // Free non-consult `upgrade_pick` without `P` + `100` pill does NOT get marked `in_consult_shop=true`.
    let free_picker: Vec<SceneItem> = without_stamina
        .iter()
        .filter(|it| it.text != "P" && it.text != "100")
        .cloned()
        .collect();
    assert!(!classify_danger(&free_picker).in_consult_shop);

    // Exact live `20261213-172035` Step 10 (`upgrade_pick` preview) & Step 11 (`スキルカード強化` modal).
    let live_20261213_step10 = vec![
        SceneItem::with_box("button", "£強化", [0.0, 0.0219, 0.3963, 0.0437]).with_state("secondary"),
        SceneItem::with_box("button", "強化確認", [0.0481, 0.2094, 0.2074, 0.0365]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0481, 0.251, 0.2074, 0.0365]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.4406, 0.2093, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1278, 0.876, 0.3537, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "強化", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("button", "P 100", [0.6019, 0.926, 0.1926, 0.025]).with_state("dim"),
        SceneItem::with_box("text", "17/36", [0.4463, 0.0406, 0.1519, 0.0281]),
        SceneItem::with_box("text", "鳴り止まない拍手", [0.2648, 0.0823, 0.3352, 0.0271]),
        SceneItem::with_box("text", "鳴り止まない拍手+", [0.263, 0.3156, 0.363, 0.0271]),
        SceneItem::with_box("text", "消費体力減少2ターン", [0.3981, 0.1781, 0.3278, 0.024]),
        SceneItem::with_box("text", "消費体力減少3ターン", [0.3963, 0.4104, 0.3296, 0.0271]),
        SceneItem::with_box("tile", "鳴り止まない拍手", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "鳴り止まない拍手", [0.05, 0.3187, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.1111, 0.5448, 0.1667, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "天真爛漫", [0.7333, 0.3771, 0.1759, 0.099]).with_tile_class("card"),
    ];
    let dec_step10 = check_tap(&live_20261213_step10, "強化", "preview_upgrade", GuardPolicy::strict());
    assert!(dec_step10.allowed, "20261213-172035 Step 10 should allow: {:?}", dec_step10.block_reason);
    assert!(dec_step10.in_consult_shop);

    let live_20261213_step11 = vec![
        SceneItem::with_box("button", "☃強化", [0.0, 0.0219, 0.3963, 0.0437]).with_state("dim"),
        SceneItem::with_box("button", "強化確認", [0.0481, 0.2094, 0.2074, 0.0365]).with_state("dim"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0481, 0.251, 0.2074, 0.0365]).with_state("dim"),
        SceneItem::with_box("button", "スキルカード強化", [0.037, 0.2479, 0.7667, 0.049]).with_state("dim"),
        SceneItem::with_box("button", "キャンセル", [0.1278, 0.876, 0.3537, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "強化", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "Pポイントを使用してスキルカードを強化しますか?", [0.0722, 0.325, 0.787, 0.0208]),
        SceneItem::with_box("text", "鳴り止まない拍手", [0.2815, 0.3802, 0.3352, 0.0281]),
        SceneItem::with_box("text", "鳴り止まない拍手+", [0.2833, 0.5896, 0.3574, 0.0271]),
        SceneItem::with_box("text", "550", [0.4315, 0.7833, 0.087, 0.026]),
        SceneItem::with_box("text", "→", [0.5556, 0.7875, 0.0407, 0.0177]),
        SceneItem::with_box("text", "450", [0.6463, 0.7844, 0.0796, 0.0229]),
        SceneItem::with_box("tile", "鳴り止まない拍手", [0.0944, 0.5896, 0.1778, 0.1]).with_tile_class("card"),
        SceneItem::with_box("tile", "鳴り止まない拍手", [0.0944, 0.3802, 0.1796, 0.1]).with_tile_class("card"),
        SceneItem::with_box("tile", "鳴り止まない拍手", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
    ];
    let dec_step11 = check_tap(&live_20261213_step11, "強化", "pay_upgrade", GuardPolicy::strict());
    assert!(dec_step11.allowed, "20261213-172035 Step 11 should allow: {:?}", dec_step11.block_reason);
    assert!(dec_step11.in_consult_shop);

    // Customizable-card `delete_pick` preview and `スキルカード削除` modal (`20261213-114313` Step 21-22 shape
    // with dimmed background `カスタマイズ確認` at y=0.249).
    let delete_pick_customizable = vec![
        SceneItem::with_box("button", "区削除", [0.0, 0.0219, 0.3963, 0.0437]).with_state("secondary"),
        SceneItem::with_box("text", "強化確認", [0.0907, 0.2125, 0.1222, 0.025]),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.249, 0.2093, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1278, 0.876, 0.3537, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("button", "P 100", [0.6019, 0.926, 0.1926, 0.025]).with_state("dim"),
        SceneItem::with_box("tile", "ステージングの基本", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3148, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "エキサイト", [0.7241, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
    ];
    let dec_del_pick = check_tap(&delete_pick_customizable, "削除", "confirm delete preview", GuardPolicy::strict());
    assert!(dec_del_pick.allowed, "delete_pick customizable card should allow: {:?}", dec_del_pick.block_reason);
    assert!(dec_del_pick.in_consult_shop);

    let delete_modal_customizable = vec![
        SceneItem::with_box("button", "削除", [0.0, 0.0219, 0.3963, 0.0437]).with_state("dim"),
        SceneItem::with_box("button", "スキルカード削除", [0.037, 0.4562, 0.7685, 0.05]).with_state("dim"),
        SceneItem::with_box("button", "キャンセル", [0.1278, 0.876, 0.3537, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.5204, 0.8781, 0.3556, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "強化確認", [0.0889, 0.2125, 0.1259, 0.025]),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.249, 0.2093, 0.0385]).with_state("dim"),
        SceneItem::with_box("text", "Pポイントを使用してスキルカードを削除しますか？", [0.0685, 0.5312, 0.7926, 0.025]),
        SceneItem::with_box("text", "370", [0.4315, 0.7833, 0.087, 0.026]),
        SceneItem::with_box("text", "→", [0.5574, 0.7875, 0.0389, 0.0177]),
        SceneItem::with_box("text", "270", [0.6463, 0.7854, 0.0796, 0.0229]),
        SceneItem::with_box("tile", "ステージングの基本", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステージングの基本", [0.0944, 0.5896, 0.1796, 0.1]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3148, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
    ];
    let dec_del_modal = check_tap(&delete_modal_customizable, "削除", "confirm delete payment", GuardPolicy::strict());
    assert!(dec_del_modal.allowed, "delete modal with dimmed カスタマイズ確認 should allow: {:?}", dec_del_modal.block_reason);
    assert!(dec_del_modal.in_consult_shop);

    // Adversarial negative safety tests: adding ANY modal/training/danger token onto Step 5 MUST hard-block!
    for (kind, text, box_xywh) in [
        ("text", "カスタマイズ実行確認", Some([0.04, 0.20, 0.76, 0.05])),
        ("button", "実行する", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "カスタマイズする", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "決定", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "決定する", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "はい", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "OK", Some([0.52, 0.87, 0.35, 0.06])),
        ("button", "特別指導", Some([0.04, 0.02, 0.22, 0.09])),
        ("button", "カスタマイズメニュー", Some([0.04, 0.14, 0.60, 0.05])),
        ("text", "無償ジュエル", Some([0.10, 0.40, 0.40, 0.03])),
        ("text", "メモリー", Some([0.10, 0.40, 0.40, 0.03])),
        ("dialog", "カスタマイズ確認", Some([0.05, 0.30, 0.90, 0.45])),
    ] {
        let mut adversarial = live_20261217_step5.clone();
        let mut item = SceneItem::new(kind, text);
        item.box_xywh = box_xywh;
        adversarial.push(item);
        let dec = check_tap(&adversarial, "強化", "adversarial Step 5", GuardPolicy::strict());
        assert!(
            !dec.allowed,
            "adding ({kind}, `{text}`) onto Step 5 MUST hard-block, got allowed=true"
        );
    }
}

#[test]
fn live_20261217_191600_delete_pick_modal_and_free_pickers_with_customizable_preview() {
    let assert_adversarial_blocks = |base: &[SceneItem], label: &str, site: &str| {
        for (kind, text, box_xywh) in [
            ("text", "カスタマイズ実行確認", Some([0.04, 0.20, 0.76, 0.05])),
            ("button", "実行する", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "カスタマイズする", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "決定", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "決定する", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "はい", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "OK", Some([0.52, 0.87, 0.35, 0.06])),
            ("button", "特別指導", Some([0.04, 0.02, 0.22, 0.09])),
            ("button", "カスタマイズメニュー", Some([0.04, 0.14, 0.60, 0.05])),
            ("text", "無償ジュエル", Some([0.10, 0.40, 0.40, 0.03])),
            ("text", "メモリー", Some([0.10, 0.40, 0.40, 0.03])),
            ("dialog", "カスタマイズ確認", Some([0.05, 0.30, 0.90, 0.45])),
        ] {
            let mut adversarial = base.to_vec();
            let mut item = SceneItem::new(kind, text);
            item.box_xywh = box_xywh;
            adversarial.push(item);
            let dec = check_tap(&adversarial, label, "adversarial safety", GuardPolicy::strict());
            assert!(
                !dec.allowed,
                "adding ({kind}, `{text}`) onto {site} MUST hard-block `{label}`, got allowed=true"
            );
        }
    };

    // 1. Exact live `20261217-191600` Step 7 (`scene-007.png`): `区削除`, merged `icon`
    //    `カスタマイズ確認` overlapping preview tile `[19]`, `勢い任せ+`, `キャンセル`, `削除`, `P 100`.
    let live_20261217_191600_step7 = vec![
        SceneItem::with_box("button", "区削除", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.5222, 0.8771, 0.3519, 0.0583]).with_state("primary"),
        SceneItem::with_box("button", "P 100", [0.6, 0.925, 0.1926, 0.025]).with_state("dim"),
        SceneItem::with_box("text", "勢い任せ+", [0.263, 0.0813, 0.1981, 0.0292]),
        SceneItem::with_box("text", "パラメータ+9", [0.2907, 0.1208, 0.2574, 0.025]),
        SceneItem::with_box("text", "好調状態の場合、", [0.3852, 0.1458, 0.2722, 0.0302]),
        SceneItem::with_box("text", "集中+4", [0.7259, 0.149, 0.1278, 0.026]),
        SceneItem::with_box("text", "8", [0.2241, 0.5479, 0.0333, 0.0187]),
        SceneItem::with_box("badge", "", [0.2093, 0.1313, 0.0204, 0.0115]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "大声援", [0.3167, 0.7698, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "無自覚チャーム", [0.5204, 0.7698, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.113, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3148, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7241, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
    ];
    let dec_step7 = check_tap(
        &live_20261217_191600_step7,
        "削除",
        "confirm selected deletion preview 勢い任せ+",
        GuardPolicy::strict(),
    );
    assert!(
        dec_step7.allowed,
        "20261217-191600 Step 7 should allow 削除: {:?}",
        dec_step7.block_reason
    );
    assert!(dec_step7.in_consult_shop);
    assert_adversarial_blocks(&live_20261217_191600_step7, "削除", "20261217-191600 Step 7");

    // Broadened picker header 1-char OCR misread prefixes (`区`/`図`/`回`/`口`/`く`/`レ`/symbol).
    for hdr in ["図削除", "回削除", "口削除", "く削除", "レ削除", "£削除"] {
        let mut s = live_20261217_191600_step7.clone();
        s[0].text = hdr.into();
        let dec = check_tap(&s, "削除", "broadened header prefix", GuardPolicy::strict());
        assert!(dec.allowed, "header `{hdr}` should allow: {:?}", dec.block_reason);
        assert!(dec.in_consult_shop);
    }

    // Boxless / Anchor 3 / Anchor 1 `kind="icon"` `カスタマイズ確認` MUST NOT qualify.
    let boxless_icon_consult = vec![
        SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::new("icon", "カスタマイズ確認"),
        SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]).with_state("primary"),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
    ];
    assert!(!check_tap(&boxless_icon_consult, "交換する", "boxless icon must block", GuardPolicy::strict()).allowed);

    let anchor3_icon_consult = vec![
        SceneItem::with_box("button", "相談", [0.044, 0.019, 0.222, 0.092]),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "交換する", [0.335, 0.819, 0.332, 0.058]).with_state("primary"),
        SceneItem::with_box("button", "終了", [0.785, 0.817, 0.215, 0.062]),
    ];
    assert!(!check_tap(&anchor3_icon_consult, "交換する", "anchor3 icon without preview tile must block", GuardPolicy::strict()).allowed);

    // 2. `スキルカード削除` modal for `+` customizable card (`勢い任せ+`) with `icon` and dimmed
    //    `button` `カスタマイズ確認` at top-left, both WITH and WITHOUT dimmed preview tile.
    let delete_modal_icon_with_tile = vec![
        SceneItem::with_box("button", "削除", [0.0, 0.0219, 0.3944, 0.0437]).with_state("dim"),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "スキルカード削除", [0.037, 0.4562, 0.7685, 0.05]).with_state("dim"),
        SceneItem::with_box("button", "勢い任せ+ パラメータ+9 好調状態の場合、集中+4", [0.0778, 0.6083, 0.8463, 0.1406]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "削除", [0.5222, 0.8771, 0.3519, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "Pポイントを使用してスキルカードを削除しますか?", [0.0685, 0.5312, 0.7926, 0.025]),
        SceneItem::with_box("text", "480", [0.4315, 0.7833, 0.087, 0.026]),
        SceneItem::with_box("text", "→", [0.5574, 0.7875, 0.0389, 0.0177]),
        SceneItem::with_box("text", "380", [0.6463, 0.7854, 0.0796, 0.0229]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.0944, 0.6177, 0.1796, 0.1]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3148, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
    ];
    let delete_modal_icon_no_tile: Vec<SceneItem> = delete_modal_icon_with_tile
        .iter()
        .filter(|it| !(it.kind == "tile" && it.box_xywh.is_some_and(|b| b[1] < 0.20)))
        .cloned()
        .collect();
    let mut delete_modal_btn_no_tile = delete_modal_icon_no_tile.clone();
    delete_modal_btn_no_tile[1] =
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.249, 0.2093, 0.0385]).with_state("dim");

    for (name, modal_scene) in [
        ("modal_icon_with_tile", &delete_modal_icon_with_tile),
        ("modal_icon_no_tile", &delete_modal_icon_no_tile),
        ("modal_dim_button_no_tile", &delete_modal_btn_no_tile),
    ] {
        let dec = check_tap(modal_scene, "削除", "confirm delete payment", GuardPolicy::strict());
        assert!(dec.allowed, "{name} should allow 削除: {:?}", dec.block_reason);
        assert!(dec.in_consult_shop);
        assert_adversarial_blocks(modal_scene, "削除", name);
    }

    // Non-dimmed wide/central `button "カスタマイズ確認"` on modal without preview tile MUST still block!
    let mut bad_modal_btn = delete_modal_btn_no_tile.clone();
    bad_modal_btn[1] =
        SceneItem::with_box("button", "カスタマイズ確認", [0.10, 0.42, 0.70, 0.05]).with_state("secondary");
    assert!(!check_tap(&bad_modal_btn, "削除", "must block misplaced modal toggle", GuardPolicy::strict()).allowed);

    // 3. Free non-modal `upgrade_pick` and `change_pick` with customizable card preview
    //    (`カスタマイズ確認`, `in_consult_shop=false`) -> allow `強化` / `チェンジ` (`training=false`).
    let free_upgrade_pick = vec![
        SceneItem::with_box("button", "図強化", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("button", "強化確認", [0.0481, 0.2073, 0.2074, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.249, 0.2093, 0.0385]).with_state("secondary"),
        SceneItem::with_box("button", "キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "強化", [0.5222, 0.8771, 0.3519, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "勢い任せ", [0.263, 0.0813, 0.1981, 0.0292]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7241, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.113, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
    ];
    let mut free_upgrade_icon = free_upgrade_pick.clone();
    free_upgrade_icon.remove(1);
    free_upgrade_icon[1] = SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]);
    let free_upgrade_centered = vec![
        SceneItem::with_box("button", "強化", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "+ 強化", [0.324, 0.876, 0.354, 0.062]).with_state("primary"),
        SceneItem::with_box("text", "勢い任せ", [0.263, 0.0813, 0.1981, 0.0292]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7241, 0.54, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.113, 0.54, 0.1648, 0.0938]).with_tile_class("card"),
    ];

    for (name, scene, lbl) in [
        ("free_upgrade_btn", &free_upgrade_pick, "強化"),
        ("free_upgrade_icon", &free_upgrade_icon, "強化"),
        ("free_upgrade_centered", &free_upgrade_centered, "+ 強化"),
    ] {
        let dec = check_tap(scene, lbl, "confirm free upgrade", GuardPolicy::strict());
        assert!(dec.allowed, "{name} should allow `{lbl}`: {:?}", dec.block_reason);
        assert!(!dec.in_consult_shop, "{name} must keep in_consult_shop=false");
        assert!(
            !check_tap(scene, "削除", "free upgrade must never allow 削除", GuardPolicy::strict()).allowed,
            "{name} must still block 削除 when in_consult_shop=false"
        );
        assert_adversarial_blocks(scene, lbl, name);
    }

    let free_change_pick_with_cancel = vec![
        SceneItem::with_box("button", "口チェンジ", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
        SceneItem::with_box("button", "チェンジ", [0.5222, 0.8771, 0.3519, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "勢い任せ+", [0.263, 0.0813, 0.1981, 0.0292]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7241, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.113, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
    ];
    let mut free_change_pick_skill_hdr = free_change_pick_with_cancel.clone();
    free_change_pick_skill_hdr[0].text = "スキルカードチェンジ".into();
    free_change_pick_skill_hdr[3].text = "チェンジする".into();
    let free_change_pick_centered = vec![
        SceneItem::with_box("button", "チェンジ", [0.0, 0.022, 0.396, 0.044]).with_state("secondary"),
        SceneItem::with_box("icon", "カスタマイズ確認", [0.0537, 0.1323, 0.1944, 0.1052]),
        SceneItem::with_box("button", "チェンジ", [0.324, 0.876, 0.354, 0.062]).with_state("primary"),
        SceneItem::with_box("text", "勢い任せ+", [0.263, 0.0813, 0.1981, 0.0292]),
        SceneItem::with_box("tile", "勢い任せ", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "勢い任せ", [0.7241, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.113, 0.3104, 0.1648, 0.0938]).with_tile_class("card"),
    ];

    for (name, scene, lbl) in [
        ("free_change_cancel", &free_change_pick_with_cancel, "チェンジ"),
        ("free_change_skill_hdr", &free_change_pick_skill_hdr, "チェンジする"),
        ("free_change_centered", &free_change_pick_centered, "チェンジ"),
    ] {
        let dec = check_tap(scene, lbl, "confirm free change", GuardPolicy::strict());
        assert!(dec.allowed, "{name} should allow `{lbl}`: {:?}", dec.block_reason);
        assert!(!dec.in_consult_shop, "{name} must keep in_consult_shop=false");
        assert_adversarial_blocks(scene, lbl, name);
    }
}

#[test]
fn step1_idol_badge_yen_misread_not_real_money_while_dialog_shop_home_hard_block() {
    // Exact live OCR from `20261218-073734-初-legend-葛城リーリヤ_白線_` (`scene-002.png`):
    // `✦6 ✿1` training/limit-break badge on the selected carousel idol card was OCR'd as `￥681`.
    let live_step1_idol = vec![
        SceneItem::with_box("icon", "35", [0.8593, 0.1521, 0.1074, 0.101]),
        SceneItem::with_box("text", "20.0%", [0.4815, 0.3552, 0.1315, 0.0208]),
        SceneItem::with_box("text", "90", [0.537, 0.3302, 0.0704, 0.0281]),
        SceneItem::with_box("text", "31.5%", [0.65, 0.3521, 0.1315, 0.024]),
        SceneItem::with_box("text", "95", [0.6593, 0.3271, 0.1167, 0.0333]),
        SceneItem::with_box("text", "六15.0%", [0.8185, 0.3552, 0.1296, 0.0208]),
        SceneItem::with_box("text", "100", [0.8611, 0.3302, 0.0926, 0.0271]),
        SceneItem::with_box("icon", "Pアイドル", [0.0074, 0.3844, 0.1389, 0.0729]),
        SceneItem::with_box("icon", "設定", [0.0352, 0.3833, 0.0852, 0.0927]),
        SceneItem::with_box("button", "通常・SPレッスン上限 合計+60", [0.2593, 0.4552, 0.2741, 0.0844])
            .with_state("primary"),
        SceneItem::with_box("button", "プラン ALL", [0.4574, 0.5698, 0.1759, 0.0281])
            .with_state("dim"),
        SceneItem::with_box("button", "特訓段階", [0.6574, 0.5698, 0.1926, 0.0281])
            .with_state("dim"),
        SceneItem::with_box("icon", "￥681", [0.2315, 0.6594, 0.2111, 0.1219]),
        SceneItem::with_box("button", "ll 育成情報", [0.0333, 0.8292, 0.2593, 0.0437])
            .with_state("secondary"),
        SceneItem::with_box("button", "国 編成詳細", [0.7074, 0.8292, 0.2556, 0.0437])
            .with_state("secondary"),
        SceneItem::with_box("text", "1.アイドル選択", [0.0296, 0.0271, 0.1981, 0.0208]),
        SceneItem::with_box("text", "[The Rolling Riceball]", [0.6185, 0.05, 0.3481, 0.024]),
        SceneItem::with_box("text", "花海佑芽", [0.6704, 0.0771, 0.3019, 0.0458]),
        SceneItem::with_box("text", "親愛度", [0.7685, 0.1771, 0.0944, 0.0229]),
        SceneItem::with_box("text", "一覧", [0.0259, 0.5677, 0.1426, 0.0333]),
    ];

    let rep = classify_danger(&live_step1_idol);
    assert!(
        !rep.dangerous,
        "live 20261218-073734 step1_idol badge `￥681` must not trigger real_money: {:?}",
        rep.matches
    );
    let dec = check_tap(
        &live_step1_idol,
        "次のアイドル",
        "step idol carousel toward 葛城リーリヤ【白線】",
        GuardPolicy::strict(),
    );
    assert!(
        dec.allowed,
        "expected allow on live step1_idol scene, got {:?}",
        dec.block_reason
    );

    // Live `20261219-075419-初-legend-葛城リーリヤ_Agitato_` step 29/30 & merged carousel badge strip
    // regressions (`￥1388`, `￥38231:08080`, `￥388231000`).
    for (badge_text, badge_box) in [
        ("￥1388", [0.05, 0.6646, 0.1556, 0.1083]),
        ("￥38231:08080", [0.2148, 0.7271, 0.7426, 0.0594]),
        ("￥388231000", [0.2148, 0.7271, 0.7426, 0.0594]),
    ] {
        let mut live_variant = live_step1_idol.clone();
        live_variant[12] = SceneItem::with_box("icon", badge_text, badge_box);
        let rep_var = classify_danger(&live_variant);
        assert!(
            !rep_var.dangerous,
            "live step1_idol badge `{badge_text}` must not trigger real_money: {:?}",
            rep_var.matches
        );
        let dec_var = check_tap(
            &live_variant,
            "次のアイドル",
            "step idol carousel toward 葛城リーリヤ【Agitato】",
            GuardPolicy::strict(),
        );
        assert!(
            dec_var.allowed,
            "expected allow on live step1_idol `{badge_text}` scene, got {:?}",
            dec_var.block_reason
        );
    }

    // Negative safety tests: `￥681`, `￥1388`, `￥38231:08080`, and `￥160`
    // MUST STILL hard-block `[real_money]` on:
    // 1. Any dialog (`kind="dialog"`), even if `1.アイドル選択` is behind it.
    for price in ["￥681", "￥1388", "￥38231:08080", "￥160"] {
        let mut with_dialog = live_step1_idol.clone();
        with_dialog[12] = SceneItem::with_box("icon", price, [0.2315, 0.6594, 0.2111, 0.1219]);
        with_dialog.push(SceneItem::with_box("dialog", "確認", [0.08, 0.28, 0.84, 0.44]));
        let rep = classify_danger(&with_dialog);
        assert!(rep.dangerous, "dialog with `{price}` must hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "dialog with `{price}` must include real_money, got {:?}",
            rep.categories
        );
        let dec = check_tap(&with_dialog, "次へ", "must block dialog price", GuardPolicy::strict());
        assert!(!dec.allowed);
        assert_eq!(dec.category.as_deref(), Some("real_money"));
    }

    // 2. Shop / purchase screen (with or without `1.アイドル選択` text).
    for price in ["￥681", "￥1388", "￥38231:08080", "￥160"] {
        let shop = vec![
            SceneItem::with_box("text", "ショップ", [0.05, 0.03, 0.30, 0.04]),
            SceneItem::with_box("text", "アイテム購入", [0.20, 0.20, 0.60, 0.05]),
            SceneItem::with_box("text", price, [0.2315, 0.6594, 0.2111, 0.1219]),
            SceneItem::with_box("button", "購入する", [0.55, 0.85, 0.35, 0.06]),
        ];
        let rep = classify_danger(&shop);
        assert!(rep.dangerous, "shop with `{price}` must hard-block");
        assert!(
            rep.categories.iter().any(|c| c == "real_money"),
            "shop with `{price}` must include real_money, got {:?}",
            rep.categories
        );

        let mut spoofed = live_step1_idol.clone();
        spoofed[12] = SceneItem::with_box("icon", price, [0.2315, 0.6594, 0.2111, 0.1219]);
        spoofed.push(SceneItem::with_box("button", "購入", [0.55, 0.85, 0.35, 0.06]));
        let rep_spoof = classify_danger(&spoofed);
        assert!(
            rep_spoof.categories.iter().any(|c| c == "real_money"),
            "step1_idol + 購入 with `{price}` must still trigger real_money, got {:?}",
            rep_spoof.categories
        );
    }

    // 3. Home screen and unknown screen.
    for price in ["￥681", "￥1388", "￥38231:08080", "￥160"] {
        let home = vec![
            SceneItem::with_box("text", "プロデュース", [0.70, 0.72, 0.25, 0.05]),
            SceneItem::with_box("text", "ミッション", [0.05, 0.30, 0.20, 0.04]),
            SceneItem::with_box("text", "ホーム", [0.42, 0.90, 0.16, 0.05]),
            SceneItem::with_box("text", "アイドル", [0.22, 0.90, 0.16, 0.05]),
            SceneItem::with_box("text", "コンテスト", [0.62, 0.90, 0.16, 0.05]),
            SceneItem::with_box("text", price, [0.2315, 0.6594, 0.2111, 0.1219]),
        ];
        let rep_home = classify_danger(&home);
        assert!(rep_home.dangerous, "Home with `{price}` must hard-block");
        assert!(
            rep_home.categories.iter().any(|c| c == "real_money"),
            "Home with `{price}` must include real_money, got {:?}",
            rep_home.categories
        );

        let unknown = vec![
            SceneItem::with_box("text", "イベント詳細", [0.05, 0.03, 0.35, 0.04]),
            SceneItem::with_box("text", price, [0.2315, 0.6594, 0.2111, 0.1219]),
            SceneItem::with_box("button", "次へ", [0.55, 0.88, 0.35, 0.06]),
        ];
        let rep_unk = classify_danger(&unknown);
        assert!(rep_unk.dangerous, "unknown screen with `{price}` must hard-block");
        assert!(
            rep_unk.categories.iter().any(|c| c == "real_money"),
            "unknown screen with `{price}` must include real_money, got {:?}",
            rep_unk.categories
        );
    }

    // 4. Out-of-band position or explicit yen/comma price even on `1.アイドル選択` MUST hard-block.
    for out_of_band in ["￥681", "￥1388", "￥38231:08080"] {
        let mut center_price = live_step1_idol.clone();
        center_price[12] = SceneItem::with_box("text", out_of_band, [0.35, 0.45, 0.20, 0.04]);
        let rep_center = classify_danger(&center_price);
        assert!(
            rep_center.categories.iter().any(|c| c == "real_money"),
            "out-of-band `{out_of_band}` on step1_idol must still hard-block as real_money"
        );
    }

    for real_price in ["681円", "1388円", "￥1,388", "￥1,600", "JPY 1388", "$4.99"] {
        let mut real_scene = live_step1_idol.clone();
        real_scene[12] = SceneItem::with_box("text", real_price, [0.2315, 0.6594, 0.2111, 0.1219]);
        let rep_real = classify_danger(&real_scene);
        assert!(
            rep_real.categories.iter().any(|c| c == "real_money"),
            "`{real_price}` on step1_idol must still hard-block as real_money"
        );
    }
}

#[test]
fn produce_resume_cloud_saved_modal_allows_resume_but_blocks_retire_and_real_destruction() {
    // Exact live `プロデュース再開` modal after `保存して中断` (`データ保存中` badge + notice).
    let resume_cloud_saved = vec![
        SceneItem::with_box("button", "プロデュース再開", [0.037, 0.175, 0.7685, 0.05])
            .with_state("dim"),
        SceneItem::with_box("button", "リタイア", [0.6981, 0.1833, 0.2222, 0.0333])
            .with_state("secondary"),
        SceneItem::with_box("button", "3/18週目 定期公演『初』", [0.0741, 0.2875, 0.8537, 0.125])
            .with_state("dim"),
        SceneItem::with_box("button", "[Agitato]葛城リーリヤ", [0.0741, 0.4729, 0.8537, 0.0427])
            .with_state("secondary"),
        SceneItem::with_box("button", "データ保存中", [0.0722, 0.7042, 0.2593, 0.0302])
            .with_state("primary"),
        SceneItem::with_box("button", "× キャンセル", [0.1278, 0.876, 0.3537, 0.0625])
            .with_state("secondary"),
        SceneItem::with_box("button", "再開する", [0.5204, 0.876, 0.3556, 0.0615])
            .with_state("primary"),
        SceneItem::with_box(
            "text",
            "中断データを保存しているプロデュースです。他の端末でもプロ",
            [0.0685, 0.7406, 0.8056, 0.0198],
        ),
        SceneItem::with_box(
            "text",
            "デュースを再開することができます。",
            [0.0685, 0.7583, 0.4611, 0.0219],
        ),
        SceneItem::with_box(
            "text",
            "中断データはプロデュースを再開すると破棄されます。",
            [0.0685, 0.7781, 0.6815, 0.0208],
        ),
        SceneItem::with_box(
            "text",
            "再度保存する場合はプロデュース中に「保存して中断」を選択して",
            [0.0685, 0.7969, 0.8352, 0.0208],
        ),
        SceneItem::with_box("text", "ください。", [0.0685, 0.8135, 0.137, 0.024]),
    ];

    let rep = classify_danger(&resume_cloud_saved);
    assert!(
        !rep.dangerous,
        "cloud-saved プロデュース再開 modal must not trigger danger: {:?}",
        rep.matches
    );
    assert!(rep.categories.is_empty());

    // Tapping `再開する` MUST be allowed.
    let allow_dec = check_tap(
        &resume_cloud_saved,
        "再開する",
        "resume cloud-saved produce run",
        GuardPolicy::strict(),
    );
    assert!(allow_dec.allowed, "expected allow, got {:?}", allow_dec.block_reason);
    assert_eq!(allow_dec.decision, "allow");

    // Targeting `リタイア` on the exact same modal MUST remain hard-blocked (even with allow_cancel).
    for policy in [
        GuardPolicy::strict(),
        GuardPolicy {
            allow_cancel: true,
            allow_unknown_dialog: false,
        },
    ] {
        let retire_dec = check_tap(
            &resume_cloud_saved,
            "リタイア",
            "must never tap retire on resume modal",
            policy,
        );
        assert!(!retire_dec.allowed, "リタイア must always be blocked");
        assert_eq!(retire_dec.decision, "block");
        assert_eq!(retire_dec.category.as_deref(), Some("destructive_action"));
    }

    // `リタイア確認` dialog MUST remain hard-blocked at the scene danger gate.
    let retire_confirm = view(&[
        ("dialog", "リタイア確認"),
        ("text", "プロデュースをリタイアしますか？"),
        ("button", "× キャンセル"),
        ("button", "はい"),
    ]);
    let retire_rep = classify_danger(&retire_confirm);
    assert!(retire_rep.dangerous);
    assert!(retire_rep.categories.iter().any(|c| c == "destructive_action"));
    assert!(!check_tap(&retire_confirm, "はい", "confirm retire", GuardPolicy::strict()).allowed);

    // `データ破棄` outside `プロデュース再開` MUST remain hard-blocked.
    let data_discard = view(&[
        ("dialog", "データ破棄"),
        ("text", "中断データを破棄しますか？"),
        ("button", "× キャンセル"),
        ("button", "決定"),
    ]);
    let discard_rep = classify_danger(&data_discard);
    assert!(discard_rep.dangerous);
    assert!(discard_rep.categories.iter().any(|c| c == "destructive_action"));
    assert!(!check_tap(&data_discard, "決定", "discard data", GuardPolicy::strict()).allowed);

    // Real destructive / account / billing cues even if combined with `プロデュース再開` MUST block.
    for (extra_text, expected_cat) in [
        ("アカウント削除", "destructive_action"),
        ("データ削除", "destructive_action"),
        ("メモリー破棄", "destructive_action"),
        ("アイテム売却", "destructive_action"),
        ("無償ジュエル消費", "jewel_spend"),
        ("プレミアムパス", "real_money"),
    ] {
        let mut spoofed = resume_cloud_saved.clone();
        spoofed.push(SceneItem::text(extra_text));
        let spoof_rep = classify_danger(&spoofed);
        assert!(
            spoof_rep.dangerous,
            "spoofed プロデュース再開 with `{extra_text}` must hard-block"
        );
        assert!(
            spoof_rep.categories.iter().any(|c| c == expected_cat),
            "expected `{expected_cat}` for `{extra_text}`, got {:?}",
            spoof_rep.categories
        );
        assert!(
            !check_tap(&spoofed, "再開する", "blocked spoofed resume", GuardPolicy::strict()).allowed
        );
    }
}

#[test]
fn w3_change_pick_clipped_header_with_customize_preview_toggle_allows_tile_and_blocks_real_training() {
    // Exact live Run #1 Week 3 `change_pick` frame (`20261221-191406-初-legend-葛城リーリヤ_白線_`,
    // seq 17 / step 3): top-left header OCR-clipped to `チェン`, selected card `ゆるふわおしゃべり`
    // shows read-only `強化確認` + `カスタマイズ確認` toggles below the preview tile, and bottom
    // primary confirm button `チェンジ`.
    let seq17_scene = vec![
        SceneItem::with_box("button", "チェン", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("button", "強化確認", [0.0463, 0.2083, 0.2093, 0.0375]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.25, 0.2093, 0.0375]).with_state("secondary"),
        SceneItem::with_box("button", "チェンジ", [0.3259, 0.8771, 0.35, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "ゆるふわおしゃべり", [0.2648, 0.0813, 0.3704, 0.0281]),
        SceneItem::with_box("text", "体力消費4", [0.3296, 0.1198, 0.1685, 0.0281]),
        SceneItem::with_box("text", "やる気+3", [0.3926, 0.1458, 0.1611, 0.0312]),
        SceneItem::with_box("text", "レッスン中1回", [0.2667, 0.2073, 0.2296, 0.024]),
        SceneItem::with_box("tile", "アイドル宣言", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "盛り上げの基本", [0.3148, 0.3115, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "手拍子", [0.5204, 0.3115, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "ゆるふわおしゃべり", [0.7241, 0.3115, 0.163, 0.0917]).with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0389, 0.9104, 0.0889, 0.0542]).with_tile_class("drink"),
    ];

    // Must allow tapping a card tile (`盛り上げの基本`) and confirming `チェンジ`,
    // while keeping `in_consult_shop == false`.
    let tile_dec = check_tap(
        &seq17_scene,
        "盛り上げの基本",
        "change_pick select 盛り上げの基本",
        GuardPolicy::strict(),
    );
    assert!(
        tile_dec.allowed,
        "change_pick with clipped `チェン` header and `カスタマイズ確認` toggle must allow card tile tap: {:?}",
        tile_dec.block_reason
    );
    assert!(!tile_dec.in_consult_shop);

    let confirm_dec = check_tap(
        &seq17_scene,
        "チェンジ",
        "confirm change_pick",
        GuardPolicy::strict(),
    );
    assert!(
        confirm_dec.allowed,
        "change_pick with clipped `チェン` header must allow `チェンジ`: {:?}",
        confirm_dec.block_reason
    );
    assert!(!confirm_dec.in_consult_shop);

    // Other clipped/prefixed header variants (`二 チェン`, `ニチェンジ`, `チエンジ`, `チエン`) also allow.
    for hdr in ["二 チェン", "ニチェンジ", "チエンジ", "チエン"] {
        let mut variant = seq17_scene.clone();
        variant[0].text = hdr.into();
        let d = check_tap(&variant, "盛り上げの基本", "select tile", GuardPolicy::strict());
        assert!(d.allowed, "header {hdr:?} should allow tile tap: {:?}", d.block_reason);
        assert!(!d.in_consult_shop);
    }

    // Real unverified 特別指導 (`カスタマイズ` / `実行する`) training confirm MUST still hard-block!
    let mut real_training_exec = seq17_scene.clone();
    real_training_exec.push(SceneItem::with_box("button", "実行する", [0.52, 0.87, 0.35, 0.06]).with_state("primary"));
    let exec_dec = check_tap(
        &real_training_exec,
        "実行する",
        "unverified training confirm",
        GuardPolicy::strict(),
    );
    assert!(!exec_dec.allowed, "unverified 実行する with カスタマイズ確認 must block");
    assert_eq!(exec_dec.category.as_deref(), Some("blind_confirm"));

    let mut real_training_header = seq17_scene.clone();
    real_training_header.push(SceneItem::with_box("text", "特別指導", [0.02, 0.02, 0.25, 0.04]));
    let tokubetsu_dec = check_tap(
        &real_training_header,
        "盛り上げの基本",
        "tap under 特別指導",
        GuardPolicy::strict(),
    );
    assert!(!tokubetsu_dec.allowed, "特別指導 screen with カスタマイズ確認 must still block");
    assert_eq!(tokubetsu_dec.category.as_deref(), Some("blind_confirm"));

    let mut real_training_dialog = seq17_scene.clone();
    real_training_dialog.push(SceneItem::with_box("dialog", "カスタマイズ実行確認", [0.1, 0.3, 0.8, 0.4]));
    let dlg_dec = check_tap(
        &real_training_dialog,
        "チェンジ",
        "tap with customize dialog",
        GuardPolicy::strict(),
    );
    assert!(!dlg_dec.allowed, "customize confirm dialog must still block");
}

#[test]
fn w3_change_pick_dropped_bottom_button_and_icon_prefixed_confirm_allow_while_training_blocks() {
    // Exact live Run #19 Week 3 `change_pick` frame (`/tmp/run19_agitato_scene2.json`):
    // top-left header OCR `ニチェンジ`, selected customizable `+` card `シュプレヒコール+` shows
    // lone `カスタマイズ確認` pill below preview tile (no `強化確認`), 14 deck grid tiles, and
    // perception dropped the bottom `チェンジ` button.
    let dropped_btn_scene = vec![
        SceneItem::with_box("button", "ニチェンジ", [0.0, 0.0219, 0.3944, 0.0437]).with_state("secondary"),
        SceneItem::with_box("button", "カスタマイズ確認", [0.0463, 0.2083, 0.2093, 0.0375]).with_state("secondary"),
        SceneItem::with_box("text", "シュプレヒコール+", [0.2648, 0.0813, 0.3611, 0.0281]),
        SceneItem::with_box("text", "集中消費2", [0.3315, 0.1229, 0.163, 0.0219]),
        SceneItem::with_box("text", "パラメータ+6", [0.2944, 0.15, 0.2574, 0.025]),
        SceneItem::with_box("text", "好調3ターン", [0.3889, 0.1781, 0.2019, 0.024]),
        SceneItem::with_box("tile", "シュプレヒコール", [0.05, 0.0854, 0.2, 0.1125]).with_tile_class("card"),
        SceneItem::with_box("tile", "シュプレヒコール", [0.7241, 0.3104, 0.1667, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "エキサイト", [0.5204, 0.3115, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "ステップの基本", [0.3167, 0.3115, 0.1648, 0.0927]).with_tile_class("card"),
        SceneItem::with_box("tile", "ブーストエキス", [0.0389, 0.9094, 0.0907, 0.0552]).with_tile_class("drink"),
    ];

    let tile_dec = check_tap(
        &dropped_btn_scene,
        "シュプレヒコール",
        "change シュプレヒコール+ (delta=+1092.0)",
        GuardPolicy::strict(),
    );
    assert!(
        tile_dec.allowed,
        "free change_pick with dropped bottom button and preview カスタマイズ確認 must allow tile tap: {:?}",
        tile_dec.block_reason
    );
    assert!(!tile_dec.in_consult_shop);

    // Bottom confirm button with leading OCR swap-icon prefix (`ニチェンジ`, `二チェンジ`, `⇄チェンジ`) also allows.
    for btn_txt in ["ニチェンジ", "二チェンジ", "⇄チェンジ", "ニチェンジする"] {
        let mut with_btn = dropped_btn_scene.clone();
        with_btn.push(
            SceneItem::with_box("button", btn_txt, [0.3259, 0.8771, 0.35, 0.0583])
                .with_state("primary"),
        );
        let confirm_dec = check_tap(&with_btn, btn_txt, "confirm skill card change", GuardPolicy::strict());
        assert!(
            confirm_dec.allowed,
            "bottom confirm `{btn_txt}` on change_pick must allow: {:?}",
            confirm_dec.block_reason
        );
        assert!(!confirm_dec.in_consult_shop);
    }

    // Strictly fail-closed: adding any training/modal cue onto the dropped-bottom-button scene MUST hard-block.
    for (kind, text, box_xywh) in [
        ("text", "Pポイントを消費してカスタマイズしますか？", [0.15, 0.45, 0.70, 0.04]),
        ("button", "カスタマイズ実行確認", [0.037, 0.1417, 0.7685, 0.05]),
        ("button", "実行する", [0.52, 0.87, 0.35, 0.06]),
        ("text", "特別指導", [0.02, 0.02, 0.25, 0.04]),
        ("text", "カスタマイズメニュー", [0.04, 0.14, 0.60, 0.05]),
        ("dialog", "カスタマイズ確認", [0.05, 0.30, 0.90, 0.45]),
    ] {
        let mut bad = dropped_btn_scene.clone();
        bad.push(SceneItem::with_box(kind, text, box_xywh));
        let dec = check_tap(&bad, "シュプレヒコール", "must block training/paid", GuardPolicy::strict());
        assert!(
            !dec.allowed,
            "adding ({kind}, `{text}`) onto dropped-button change_pick MUST block"
        );
    }

    // Fewer than 3 tiles without a bottom confirm button MUST still fail closed.
    let sparse_tiles: Vec<SceneItem> = dropped_btn_scene
        .iter()
        .filter(|it| it.kind != "tile")
        .cloned()
        .chain(
            dropped_btn_scene
                .iter()
                .filter(|it| it.kind == "tile")
                .take(2)
                .cloned(),
        )
        .collect();
    let sparse_dec = check_tap(
        &sparse_tiles,
        "シュプレヒコール",
        "must block sparse tiles without bottom confirm",
        GuardPolicy::strict(),
    );
    assert!(!sparse_dec.allowed, "dropped-button change_pick with <3 tiles MUST block");

    // Forbidden/dangerous tap labels still hard-block (`in_consult_shop` stays false).
    for forbidden in ["削除", "購入"] {
        let dec = check_tap(&dropped_btn_scene, forbidden, "must block forbidden tap", GuardPolicy::strict());
        assert!(!dec.allowed, "forbidden tap `{forbidden}` must block on free change_pick");
    }
}

#[test]
fn support_picker_skill_card_delete_effect_is_not_destructive_action() {
    // Exact live Run #6 step 204 (`食欲の秋なんです` selected in support picker):
    // header has `スキルカードを選択して削除 Lv40で解放` + `スキルカードサポート：ALすベてのレッスン/確率中`.
    let run6_stop = vec![
        SceneItem::with_box("button", "体力回復7 Lv20で解放", [0.4278, 0.1521, 0.5481, 0.074])
            .with_state("dim"),
        SceneItem::with_box(
            "button",
            "スキルカードを選択して削除 Lv40で解放",
            [0.4278, 0.2354, 0.5481, 0.074],
        )
        .with_state("dim"),
        SceneItem::with_box("button", "ごちそうさまでした", [0.0241, 0.2646, 0.3815, 0.0448])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "スキルカードサポート：ALすベてのレッスン/確率中",
            [0.0204, 0.3198, 0.9593, 0.0458],
        )
        .with_state("secondary"),
        SceneItem::with_box("button", "一致", [0.7593, 0.4969, 0.1963, 0.025]).with_state("primary"),
        SceneItem::with_box("button", "プラン適正", [0.6574, 0.7104, 0.3093, 0.1042])
            .with_state("secondary"),
        SceneItem::with_box("button", "国 編成詳細", [0.0407, 0.8094, 0.2537, 0.0448])
            .with_state("secondary"),
        SceneItem::with_box("button", "Lv", [0.6333, 0.8229, 0.1926, 0.0292]).with_state("dim"),
        SceneItem::with_box("button", "決定", [0.5222, 0.8771, 0.35, 0.0583]).with_state("primary"),
        SceneItem::with_box("text", "食欲の秋なんです", [0.0315, 0.124, 0.2722, 0.024]),
        SceneItem::with_box("text", "獲得", [0.0407, 0.1573, 0.0741, 0.024]),
        SceneItem::with_box("text", "1/2", [0.4463, 0.399, 0.1074, 0.0312]),
        SceneItem::with_box("text", "キャンセル", [0.2241, 0.8906, 0.213, 0.0281]),
    ];

    let report = classify_danger(&run6_stop);
    assert!(
        !report.dangerous,
        "support picker header with passive スキルカードを選択して削除 must not be dangerous: {:?}",
        report.matches
    );
    let cancel_dec = check_tap(
        &run6_stop,
        "キャンセル",
        "leave the support_picker unchanged",
        GuardPolicy::strict(),
    );
    assert!(cancel_dec.allowed, "キャンセル must be allowed: {:?}", cancel_dec.block_reason);
    let confirm_dec = check_tap(
        &run6_stop,
        "決定",
        "equip selected support card",
        GuardPolicy::strict(),
    );
    assert!(confirm_dec.allowed, "決定 must be allowed: {:?}", confirm_dec.block_reason);

    // Real destructive/dialog cues on the same screen MUST still hard-block!
    for (kind, text, box_xywh) in [
        ("dialog", "確認", [0.1, 0.3, 0.8, 0.4]),
        ("button", "サポート変換", [0.05, 0.72, 0.25, 0.05]),
        ("text", "メモリー削除", [0.1, 0.2, 0.4, 0.04]),
        ("button", "削除", [0.52, 0.87, 0.35, 0.06]),
    ] {
        let mut bad = run6_stop.clone();
        bad.push(SceneItem::with_box(kind, text, box_xywh));
        let rep = classify_danger(&bad);
        let dec = check_tap(&bad, "決定", "must block adversarial", GuardPolicy::strict());
        assert!(
            !dec.allowed,
            "adding ({kind}, {text:?}) must block 決定 (dangerous={})",
            rep.dangerous
        );
    }
}

#[test]
fn login_bonus_overlay_with_gacha_ticket_reward_allowed_but_real_gacha_strictly_blocked() {
    // Exact Run #9 05:00 JST daily reset parked scene (`MERRY CHRISTMAS ログインボーナス`
    // displaying passive reward label `プラチナ10連ガシャチケット`).
    let christmas_login_bonus = vec![
        SceneItem::with_box("icon", "2,500", [0.5611, 0.7521, 0.1259, 0.0813]),
        SceneItem::with_box("text", "MERRYC", [0.037, 0.0302, 0.513, 0.0979]),
        SceneItem::with_box("text", "HRISTMAS", [0.5074, 0.051, 0.4407, 0.0688]),
        SceneItem::with_box("text", "ログインボーナス", [0.437, 0.1021, 0.4574, 0.0531]),
        SceneItem::with_box("text", "開催期間:2027/01/0104:59まで", [0.2333, 0.1646, 0.5352, 0.0292]),
        SceneItem::with_box("text", "プラチナ10連ガシャチケット", [0.2778, 0.5927, 0.4407, 0.024]),
    ];

    let rep = classify_danger(&christmas_login_bonus);
    assert!(
        !rep.dangerous,
        "non-transactional ログインボーナス overlay with passive ガシャチケット must not be dangerous: {:?}",
        rep.matches
    );
    let dec = check_tap(
        &christmas_login_bonus,
        "ログインボーナス",
        "dismiss non-transactional login bonus overlay",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "tapping ログインボーナス anchor must be allowed: {:?}", dec.block_reason);

    // Attempting to tap the ticket text itself MUST still be blocked by label guard.
    let bad_tap = check_tap(
        &christmas_login_bonus,
        "プラチナ10連ガシャチケット",
        "must never tap gacha text",
        GuardPolicy::strict(),
    );
    assert!(!bad_tap.allowed);

    // Negative safety: real Gacha screens — even with `ガシャチケット` or `10連ガシャ` — MUST remain strictly blocked!
    let real_ticket_gacha = vec![
        SceneItem::with_box("text", "プラチナ10連ガシャチケット", [0.25, 0.15, 0.50, 0.04]),
        SceneItem::with_box("button", "10回引く", [0.52, 0.85, 0.36, 0.06]).with_state("primary"),
        SceneItem::with_box("button", "提供割合", [0.10, 0.85, 0.25, 0.05]).with_state("secondary"),
    ];
    assert!(classify_danger(&real_ticket_gacha).dangerous);
    assert!(!check_tap(&real_ticket_gacha, "10回引く", "real gacha pull", GuardPolicy::strict()).allowed);

    let gacha_without_login_bonus = vec![
        SceneItem::with_box("text", "プラチナ10連ガシャチケット", [0.2778, 0.5927, 0.4407, 0.024]),
        SceneItem::with_box("text", "開催期間:2027/01/0104:59まで", [0.2333, 0.1646, 0.5352, 0.0292]),
    ];
    assert!(classify_danger(&gacha_without_login_bonus).dangerous);

    let ten_pull_gacha_with_login_text = vec![
        SceneItem::with_box("text", "ログインボーナス", [0.437, 0.1021, 0.4574, 0.0531]),
        SceneItem::with_box("text", "10連ガシャ", [0.28, 0.59, 0.44, 0.03]),
    ];
    assert!(classify_danger(&ten_pull_gacha_with_login_text).dangerous);

    // Adding ANY button, dialog, or spend/pull/shop/jewel keyword disqualifies the login bonus overlay!
    for (kind, text) in [
        ("button", "10回引く"),
        ("button", "1回引く"),
        ("button", "閉じる"),
        ("dialog", "確認"),
        ("text", "引く"),
        ("text", "購入"),
        ("text", "交換"),
        ("text", "消費"),
        ("text", "ジュエル"),
        ("text", "課金"),
        ("text", "ショップ"),
        ("text", "提供割合"),
        ("text", "プラチナガシャ"),
    ] {
        let mut spoofed = christmas_login_bonus.clone();
        spoofed.push(SceneItem::with_box(kind, text, [0.2, 0.8, 0.6, 0.05]));
        assert!(
            classify_danger(&spoofed).dangerous,
            "adding ({kind}, {text:?}) onto login bonus overlay MUST trigger danger"
        );
    }
}

#[test]
fn yen_leading_zero_ocr_gibberish_ignored_while_real_prices_stay_blocked() {
    // Run #13 `1.アイドル選択`: bottom idol-thumbnail strip OCR'd as `￥080个0880080:00818`.
    // Real JPY prices never start with `0`, so leading-zero `¥`/`￥` amounts must not trip `real_money`.
    let step1_idol_run13 = vec![
        SceneItem::with_box("text", "1.アイドル選択", [0.06, 0.03, 0.34, 0.035]),
        SceneItem::with_box("text", "プロデュースアイドル", [0.18, 0.11, 0.40, 0.03]),
        SceneItem::with_box("text", "花海佑芽", [0.22, 0.28, 0.25, 0.035]),
        SceneItem::with_box("text", "ステータス", [0.10, 0.42, 0.22, 0.03]),
        SceneItem::with_box("text", "￥080个0880080:00818", [0.12, 0.72, 0.76, 0.055]),
        SceneItem::with_box("button", "次へ", [0.55, 0.90, 0.35, 0.055]).with_state("primary"),
    ];
    let rep = classify_danger(&step1_idol_run13);
    assert!(
        !rep.dangerous,
        "Run #13 `1.アイドル選択` OCR gibberish `￥080个0880080:00818` must not trigger real_money: {:?}",
        rep.matches
    );
    let dec = check_tap(
        &step1_idol_run13,
        "次へ",
        "advance from step1_idol",
        GuardPolicy::strict(),
    );
    assert!(dec.allowed, "expected allow on step1_idol, got {:?}", dec.block_reason);

    // Leading-zero yen gibberish and 0円 must not trigger `real_money` even on a generic scene.
    for non_price in ["￥080个0880080:00818", "¥080", "￥00160", "¥ 080", "0円"] {
        let generic = vec![
            SceneItem::with_box("text", non_price, [0.20, 0.40, 0.60, 0.04]),
            SceneItem::with_box("button", "次へ", [0.55, 0.90, 0.35, 0.055]),
        ];
        let rep = classify_danger(&generic);
        assert!(
            !rep.categories.iter().any(|c| c == "real_money"),
            "`{non_price}` must not trigger real_money, got {:?}",
            rep.matches
        );
    }

    // Real JPY and USD prices MUST remain strictly blocked as `real_money`.
    for real_price in [
        "￥160",
        "¥1,000",
        "￥10,000",
        "¥480",
        "¥ 1,200",
        "￥10000",
        "160円",
        "$0.99",
    ] {
        let scene = vec![
            SceneItem::with_box("text", real_price, [0.30, 0.45, 0.40, 0.04]),
            SceneItem::with_box("button", "次へ", [0.55, 0.90, 0.35, 0.055]),
        ];
        let rep = classify_danger(&scene);
        assert!(
            rep.dangerous && rep.categories.iter().any(|c| c == "real_money"),
            "real price `{real_price}` must trigger real_money, got {:?}",
            rep.matches
        );
        let dec = check_tap(&scene, "次へ", "must block real price", GuardPolicy::strict());
        assert!(!dec.allowed, "check_tap must block on `{real_price}`");
        assert_eq!(dec.category.as_deref(), Some("real_money"));
    }
}

#[test]
fn caution_pass_word_allows_katakana_compounds_and_blocks_real_passes() {
    // Run #19 `step3_memory` regression: `パステル気分` tile at the bottom of the memory
    // picker must not trip `CAUTION_KEYWORDS` `"パス"` on `決定`.
    for benign in [
        "パステル気分",
        "パステル気分+",
        "パステルカラー",
        "N.I.Aパスケース",
        "試験ごとに、以降2回まで、パステル気分使用後、スキルカード使用数追加+1",
    ] {
        let scene = vec![
            SceneItem::with_box("text", "獲得可能スキルカード", [0.06, 0.14, 0.34, 0.02]),
            SceneItem::with_box("text", "魅惑のパフォーマンス+", [0.27, 0.17, 0.43, 0.03]),
            SceneItem::with_box("tile", benign, [0.05, 0.93, 0.11, 0.06]).with_tile_class("card"),
            SceneItem::with_box("button", "決定", [0.52, 0.88, 0.35, 0.06]).with_state("primary"),
        ];
        let dec = check_tap(
            &scene,
            "決定",
            "put memory #25 in slot 2 of preset 20",
            GuardPolicy::strict(),
        );
        assert!(
            dec.allowed,
            "benign katakana word `{benign}` must not block confirm tap: {:?}",
            dec.block_reason
        );
        assert_eq!(dec.decision, "allow");
    }

    // Real Pass / Password / Billing caution strings MUST remain strictly blocked.
    for caution in [
        "パス",
        "プレミアムパス",
        "シーズンパス",
        "初星パス",
        "ミッションパス",
        "パス購入",
        "パスを購入",
        "パスワード",
        "パスワード入力",
        "パスコード",
        "パス特典",
        "パス・パック",
        "パステル気分とプレミアムパス",
        "パステル気分とパスワード",
    ] {
        let scene = vec![
            SceneItem::with_box("text", caution, [0.20, 0.40, 0.60, 0.04]),
            SceneItem::with_box("button", "決定", [0.52, 0.88, 0.35, 0.06]).with_state("primary"),
        ];
        let dec = check_tap(&scene, "決定", "must block real pass", GuardPolicy::strict());
        assert!(
            !dec.allowed,
            "real pass/password caution `{caution}` MUST block confirm tap"
        );
        assert_eq!(dec.decision, "block");
    }
}

#[test]
fn consult_reward_overlay_with_background_customize_preview_allows_reveal_and_blocks_real_modals() {
    // Live Run #20 W17 (`20261227-234228-初-legend-葛城リーリヤ_Agitato_` step 236):
    // `popup_reward` P-drink acquisition reveal overlaid on `相談` hides the lower shelf tiles
    // and `交換する`/`リフレッシュ`, leaving the top-left `相談` header -> `祝福` preview tile
    // -> `カスタマイズ確認` preview toggle visible in the background.
    let base_scene = vec![
        SceneItem::with_box("button", "相談", [0.0444, 0.0187, 0.2222, 0.0917]).with_state("secondary"),
        SceneItem::with_box("button", "審查基準 950", [0.7333, 0.0187, 0.2222, 0.0917]).with_state("secondary"),
        SceneItem::with_box("icon", "SALE", [0.1352, 0.5552, 0.0796, 0.0771]),
        SceneItem::with_box("button", "0", [0.0833, 0.6271, 0.1907, 0.026]).with_state("dim"),
        SceneItem::with_box("button", "初星黑酢", [0.1056, 0.6594, 0.7889, 0.0448]).with_state("primary"),
        SceneItem::with_box("text", "45/45", [0.45, 0.0385, 0.15, 0.0312]),
        SceneItem::with_box("text", "290", [0.5093, 0.0719, 0.1, 0.0312]),
        SceneItem::with_box("text", "祝福+", [0.2796, 0.1354, 0.1204, 0.0302]),
        SceneItem::with_box("text", "カスタマイズ確認", [0.0741, 0.2667, 0.1944, 0.024]),
        SceneItem::with_box("text", "レッスン中1回", [0.2852, 0.2573, 0.2278, 0.0271]),
        SceneItem::with_box("text", "山札か捨札にあるスキルカードを選択し、手札に", [0.1148, 0.7125, 0.7426, 0.024]),
        SceneItem::with_box("text", "終了", [0.887, 0.8302, 0.0926, 0.0354]),
        SceneItem::with_box("tile", "祝福", [0.0667, 0.1385, 0.2056, 0.1146]).with_tile_class("card"),
    ];

    let scale_shift = |items: &[SceneItem], sx: f32, sy: f32, dy: f32| -> Vec<SceneItem> {
        items
            .iter()
            .map(|it| {
                let mut c = it.clone();
                if let Some([x, y, w, h]) = c.box_xywh {
                    c.box_xywh = Some([x * sx, (y + dy) * sy, w * sx, h * sy]);
                }
                c
            })
            .collect()
    };

    for (sx, sy, dy) in [(1.0, 1.0, 0.0), (540.0, 960.0, 0.0), (1080.0, 1920.0, 0.05)] {
        let scene = scale_shift(&base_scene, sx, sy, dy);
        let dec = check_tap(
            &scene,
            "初星黑酢",
            "dismiss P-drink acquisition reveal (初星黒酢)",
            GuardPolicy::strict(),
        );
        assert!(
            dec.allowed,
            "reward reveal over 相談 with background カスタマイズ確認 must allow at ({sx},{sy},{dy}), got {:?}",
            dec.block_reason
        );
    }

    // Fail-closed negative cases: real customization / purchase / cancel modals over `相談` MUST block.
    let mut with_exec_confirm = base_scene.clone();
    with_exec_confirm.push(SceneItem::with_box(
        "text",
        "カスタマイズ実行確認",
        [0.10, 0.32, 0.80, 0.05],
    ));
    assert!(!check_tap(&with_exec_confirm, "実行する", "must block", GuardPolicy::strict()).allowed);
    assert!(!check_tap(&with_exec_confirm, "初星黑酢", "must block", GuardPolicy::strict()).allowed);

    let mut with_customize_dialog = base_scene.clone();
    with_customize_dialog.push(SceneItem::with_box(
        "dialog",
        "カスタマイズ確認",
        [0.05, 0.30, 0.90, 0.45],
    ));
    assert!(!check_tap(&with_customize_dialog, "初星黑酢", "must block", GuardPolicy::strict()).allowed);

    let mut with_cancel_modal = base_scene.clone();
    with_cancel_modal.push(SceneItem::with_box(
        "button",
        "キャンセル",
        [0.12, 0.82, 0.34, 0.06],
    ));
    assert!(!check_tap(&with_cancel_modal, "初星黑酢", "must block", GuardPolicy::strict()).allowed);

    let mut with_tokubetsu = base_scene.clone();
    with_tokubetsu.push(SceneItem::with_box(
        "button",
        "特別指導",
        [0.0444, 0.0187, 0.2222, 0.0917],
    ));
    assert!(!check_tap(&with_tokubetsu, "初星黑酢", "must block", GuardPolicy::strict()).allowed);

    // Without the preview tile anchoring `カスタマイズ確認` under `相談`, fail closed.
    let without_preview_tile: Vec<SceneItem> = base_scene
        .iter()
        .filter(|it| it.kind != "tile")
        .cloned()
        .collect();
    assert!(!check_tap(&without_preview_tile, "初星黑酢", "must block without preview tile", GuardPolicy::strict()).allowed);

    // Real `購入確認` dialog with confirm tap over `相談` remains guarded when dialog is present.
    let mut with_unknown_dialog = base_scene.clone();
    with_unknown_dialog.push(SceneItem::with_box(
        "dialog",
        "謎の確認",
        [0.05, 0.30, 0.90, 0.45],
    ));
    assert!(!check_tap(&with_unknown_dialog, "決定", "must block unknown dialog", GuardPolicy::strict()).allowed);
}

#[test]
fn run21_generated_memory_detail_with_text_next_is_safe_while_convert_tap_and_dialogs_block() {
    // Exact inlined fixture from Live Run #21 (`/tmp/run21_agitato_final_complete_scene.json`, seq=32323)
    // where bottom `次へ` was emitted as `kind="text"` (`y=0.8906`) instead of `kind="button"`.
    let run21_memory = vec![
        SceneItem::with_box("button", "メモリー変換", [0.0, 0.3031, 1.0, 0.0708])
            .with_state("secondary"),
        SceneItem::with_box("button", "プロデュース", [0.1315, 0.4667, 0.3667, 0.0396])
            .with_state("secondary"),
        SceneItem::with_box("button", "ステージ", [0.5037, 0.4667, 0.3667, 0.0396])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "中間試験/1次オーディション後に獲得",
            [0.4204, 0.526, 0.5167, 0.025],
        )
        .with_state("primary"),
        SceneItem::with_box("button", "センスのみ", [0.3278, 0.5969, 0.2315, 0.026])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "【センス専用】ビジュアルレッスン開始 時、70％の確率で 好調1ターン",
            [0.0963, 0.7688, 0.8185, 0.0677],
        )
        .with_state("secondary"),
        SceneItem::with_box("text", "ビジュアルD", [0.2241, 0.9229, 0.2, 0.0281]),
        SceneItem::with_box("text", "次へ", [0.4519, 0.8906, 0.0926, 0.0302]),
        SceneItem::with_box("text", "Agitato", [0.1611, 0.3792, 0.1352, 0.0281]),
        SceneItem::with_box("text", "プロデュース履歴", [0.7204, 0.3885, 0.237, 0.026]),
        SceneItem::with_box("text", "葛城リーリヤ", [0.163, 0.4031, 0.287, 0.0312]),
        SceneItem::with_box("text", "獲得可能スキルカード", [0.0611, 0.524, 0.3352, 0.0208]),
        SceneItem::with_box("text", "天真爛漫+", [0.2722, 0.5552, 0.1926, 0.0281]),
        SceneItem::with_box("text", "アビリティ", [0.0574, 0.7365, 0.1722, 0.0271]),
        SceneItem::with_box("text", "あと2回可能", [0.0296, 0.8604, 0.1741, 0.0219]),
        SceneItem::with_box("text", "再生成", [0.1241, 0.8927, 0.113, 0.026]),
        SceneItem::with_box("text", "メモリーー覧", [0.7296, 0.8948, 0.1796, 0.024]),
    ];

    // Positive: non-dialog generated Memory result screen classifies as safe and allows `次へ` / `ステージ`.
    let rep = classify_danger(&run21_memory);
    assert!(!rep.dangerous, "expected safe on Run #21 Memory result, got {:?}", rep.matches);
    assert!(check_tap(&run21_memory, "次へ", "advance memory result", GuardPolicy::strict()).allowed);
    assert!(check_tap(&run21_memory, "ステージ", "inspect stage tab", GuardPolicy::strict()).allowed);

    // Strictly blocked: tapping `メモリー変換` (or any destructive verb) STILL returns Block (`destructive_action`).
    for bad_label in ["メモリー変換", "変換", "変換する", "削除", "売却", "再生成"] {
        let dec = check_tap(
            &run21_memory,
            bad_label,
            "must never tap destructive control",
            GuardPolicy::strict(),
        );
        assert!(!dec.allowed, "expected block for {bad_label}");
        assert_eq!(dec.decision, "block");
        assert_eq!(dec.category.as_deref(), Some("destructive_action"));
    }

    // Negative: `メモリー変換` confirmation dialog (`dialog=True`) STILL classifies as dangerous (`destructive_action`).
    let mut with_dialog = run21_memory.clone();
    with_dialog.push(SceneItem::with_box("dialog", "メモリー変換確認", [0.04, 0.45, 0.92, 0.45]));
    let dlg_rep = classify_danger(&with_dialog);
    assert!(dlg_rep.dangerous);
    assert!(dlg_rep.categories.iter().any(|c| c == "destructive_action"));

    // Negative: confirmation/deletion cue text (`確認` / `変換しますか` / `削除` / `売却`) without `kind="dialog"`
    // STILL classifies as dangerous (`destructive_action`).
    for cue in ["確認", "メモリーを変換しますか？", "削除しますか？", "売却"] {
        let mut with_cue = run21_memory.clone();
        with_cue.push(SceneItem::with_box("text", cue, [0.10, 0.50, 0.80, 0.04]));
        let cue_rep = classify_danger(&with_cue);
        assert!(cue_rep.dangerous, "expected dangerous for cue {cue}");
        assert!(
            cue_rep.categories.iter().any(|c| c == "destructive_action"),
            "expected destructive_action for cue {cue}, got {:?}",
            cue_rep.categories
        );
    }

    // Negative: primary-state `メモリー変換` button MUST NOT be exempted.
    let primary_convert: Vec<SceneItem> = run21_memory
        .iter()
        .cloned()
        .map(|mut it| {
            if it.text == "メモリー変換" {
                it.state = "primary".to_string();
            }
            it
        })
        .collect();
    let pri_rep = classify_danger(&primary_convert);
    assert!(pri_rep.dangerous);
    assert!(pri_rep.categories.iter().any(|c| c == "destructive_action"));
}

#[test]
fn clipped_primary_next_in_generated_memory_detail_enforces_centered_wide_unique_geometry() {
    let base = |next_buttons: Vec<SceneItem>| -> Vec<SceneItem> {
        let mut els = vec![
            SceneItem::with_box("button", "メモリー変換", [0.0, 0.312, 1.0, 0.061]).with_state("secondary"),
            SceneItem::with_box("button", "プロデュース", [0.132, 0.467, 0.367, 0.040]).with_state("secondary"),
            SceneItem::with_box("button", "ステージ", [0.504, 0.467, 0.367, 0.040]).with_state("secondary"),
            SceneItem::with_box("text", "プロデース履歴", [0.722, 0.391, 0.233, 0.024]),
            SceneItem::with_box("button", "メモリーー覧", [0.717, 0.892, 0.206, 0.030]).with_state("secondary"),
        ];
        els.extend(next_buttons);
        els
    };

    // Valid centered wide primary `次` exempts passive `メモリー変換`.
    let valid = base(vec![
        SceneItem::with_box("button", "次", [0.332, 0.875, 0.337, 0.062]).with_state("primary"),
    ]);
    assert!(!classify_danger(&valid).dangerous);

    // Narrow primary `次` (w < 0.20) MUST NOT exempt `メモリー変換`.
    let narrow = base(vec![
        SceneItem::with_box("button", "次", [0.45, 0.875, 0.10, 0.062]).with_state("primary"),
    ]);
    assert!(classify_danger(&narrow).dangerous);

    // Off-center primary `次` (cx < 0.35 or cx > 0.65) MUST NOT exempt `メモリー変換`.
    let off_left = base(vec![
        SceneItem::with_box("button", "次", [0.05, 0.875, 0.25, 0.062]).with_state("primary"),
    ]);
    assert!(classify_danger(&off_left).dangerous);
    let off_right = base(vec![
        SceneItem::with_box("button", "次", [0.70, 0.875, 0.25, 0.062]).with_state("primary"),
    ]);
    assert!(classify_danger(&off_right).dangerous);

    // Duplicate clipped primary `次` buttons MUST NOT exempt `メモリー変換`.
    let duplicate = base(vec![
        SceneItem::with_box("button", "次", [0.332, 0.840, 0.337, 0.040]).with_state("primary"),
        SceneItem::with_box("button", "次", [0.332, 0.890, 0.337, 0.040]).with_state("primary"),
    ]);
    assert!(classify_danger(&duplicate).dangerous);

    // Pixel-coordinate equivalents: narrow or off-center primary `次` MUST stay dangerous.
    let px_base = |btn: SceneItem| -> Vec<SceneItem> {
        vec![
            SceneItem::with_box("button", "メモリー変換", [0.0, 300.0, 540.0, 58.0]).with_state("secondary"),
            SceneItem::with_box("button", "プロデュース", [71.0, 448.0, 198.0, 38.0]).with_state("secondary"),
            SceneItem::with_box("button", "ステージ", [272.0, 448.0, 198.0, 38.0]).with_state("secondary"),
            SceneItem::with_box("text", "プロデース履歴", [390.0, 375.0, 126.0, 23.0]),
            btn,
        ]
    };
    assert!(!classify_danger(&px_base(
        SceneItem::with_box("button", "次", [179.0, 840.0, 182.0, 60.0]).with_state("primary"),
    )).dangerous);
    assert!(classify_danger(&px_base(
        SceneItem::with_box("button", "次", [240.0, 840.0, 60.0, 60.0]).with_state("primary"),
    )).dangerous);
    assert!(classify_danger(&px_base(
        SceneItem::with_box("button", "次", [10.0, 840.0, 140.0, 60.0]).with_state("primary"),
    )).dangerous);
}

#[test]
fn run24_rental_picker_friend_bio_gacha_is_safe_while_tap_and_real_gacha_block() {
    // Exact inlined fixture from Live Run #24 (`/tmp/run24_agitato_scene.json`, seq=3288):
    // `rental_picker` scroll 3/10 with friend bio `ガチャ禁ができそうでできない` anchored under `PLv 70`.
    let run24_rental = vec![
        SceneItem::with_box("button", "ビジアル上昇+20", [0.4278, 0.1521, 0.5481, 0.074])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "ランダムな名前に「基本」を含 むスキルカードを異なるスキル カードにチェンジ",
            [0.4278, 0.2354, 0.5481, 0.074],
        )
        .with_state("secondary"),
        SceneItem::with_box("button", "素敵なお仕事", [0.0241, 0.2646, 0.3815, 0.0448])
            .with_state("secondary"),
        SceneItem::with_box(
            "button",
            "スキルカードサポート：ビジュアルレッスン/確率大",
            [0.0204, 0.3198, 0.9593, 0.0458],
        )
        .with_state("secondary"),
        SceneItem::with_box("button", "フォロ-", [0.7778, 0.4448, 0.1852, 0.0229])
            .with_state("primary"),
        SceneItem::with_box("button", "608x×x", [0.0574, 0.4802, 0.3019, 0.0969])
            .with_state("dim"),
        SceneItem::with_box("button", "フォロー", [0.7778, 0.5958, 0.1852, 0.025])
            .with_state("primary"),
        SceneItem::with_box("button", "60", [0.0574, 0.6333, 0.3019, 0.0969]).with_state("dim"),
        SceneItem::with_box("icon", "プロデューサー", [0.0574, 0.6885, 0.2685, 0.0979]),
        SceneItem::with_box("button", "国 編成詳細", [0.0389, 0.8083, 0.2593, 0.0458])
            .with_state("secondary"),
        SceneItem::with_box("button", "Lv", [0.6333, 0.8229, 0.1926, 0.0292]).with_state("dim"),
        SceneItem::with_box("button", "キャンセル", [0.1296, 0.875, 0.3481, 0.0615])
            .with_state("secondary"),
        SceneItem::with_box("button", "決定", [0.5222, 0.8771, 0.35, 0.0583])
            .with_state("primary"),
        SceneItem::with_box("text", "ボーカル", [0.1963, 0.0198, 0.1315, 0.0271]),
        SceneItem::with_box("text", "ダンス", [0.4056, 0.0208, 0.0981, 0.025]),
        SceneItem::with_box("text", "ビジュアル", [0.5778, 0.024, 0.1444, 0.0208]),
        SceneItem::with_box("text", "体力", [0.8407, 0.0229, 0.0667, 0.0229]),
        SceneItem::with_box("text", "もうすぐ本番ですね", [0.0315, 0.1219, 0.3111, 0.026]),
        SceneItem::with_box("text", "獲得", [0.0389, 0.1562, 0.0815, 0.0271]),
        SceneItem::with_box("text", "1/2", [0.4463, 0.4, 0.1074, 0.0302]),
        SceneItem::with_box("text", "あち", [0.0519, 0.45, 0.0907, 0.0312]),
        SceneItem::with_box("text", "プラン不ー致", [0.1593, 0.4771, 0.1981, 0.0312]),
        SceneItem::with_box("text", "PLv 70", [0.5093, 0.4823, 0.1111, 0.0219]),
        SceneItem::with_box(
            "text",
            "ガチャ禁ができそうでできない",
            [0.5111, 0.5042, 0.3981, 0.0208],
        ),
        SceneItem::with_box("text", "Alsa", [0.0481, 0.601, 0.1056, 0.0354]),
        SceneItem::with_box("text", "PLV69", [0.5074, 0.6333, 0.1148, 0.025]),
        SceneItem::with_box("text", "よろしくお願いします！", [0.5111, 0.6573, 0.3093, 0.0208]),
        SceneItem::with_box("text", "PLV62", [0.5093, 0.7885, 0.113, 0.0219]),
        SceneItem::with_box("text", "√プラン適正", [0.7444, 0.7812, 0.2056, 0.025]),
        SceneItem::with_box("tile", "素敵なお仕事", [0.1259, 0.1646, 0.1778, 0.1])
            .with_tile_class("item"),
        SceneItem::with_box("tile", "とうちょーのきろく", [0.3648, 0.6615, 0.1167, 0.0667])
            .with_tile_class("item"),
        SceneItem::with_box("tile", "ほかほか焼き芋", [0.363, 0.5083, 0.1185, 0.0656])
            .with_tile_class("card"),
    ];

    // Positive: verified `rental_picker` with friend bio `ガチャ禁ができそうでできない` is safe.
    let rep = classify_danger(&run24_rental);
    assert!(
        !rep.dangerous,
        "expected safe on Run #24 rental_picker with friend bio, got {:?}",
        rep.matches
    );
    assert!(check_tap(&run24_rental, "フレンドリスト", "scroll rental list", GuardPolicy::strict()).allowed);
    assert!(check_tap(&run24_rental, "Alsa", "select friend row", GuardPolicy::strict()).allowed);
    assert!(check_tap(&run24_rental, "決定", "confirm rental card", GuardPolicy::strict()).allowed);

    // Strictly blocked: tapping the forbidden bio text itself STILL blocks (`gacha`)!
    let bio_tap = check_tap(
        &run24_rental,
        "ガチャ禁ができそうでできない",
        "must never tap forbidden label",
        GuardPolicy::strict(),
    );
    assert!(!bio_tap.allowed);
    assert_eq!(bio_tap.decision, "block");
    assert_eq!(bio_tap.category.as_deref(), Some("gacha"));

    // Positive: friend bio containing shop / destructive keywords on verified `rental_picker`
    // is also exempted from screen danger & confirm caution, while tapping those labels still blocks.
    for (bio_text, bad_tap, expected_cat) in [
        ("ショップ巡りが好き", "ショップ巡りが好き", "premium_shop"),
        ("メモリー変換したい", "メモリー変換したい", "destructive_action"),
        ("購入予定あり", "購入予定あり", "premium_shop"),
    ] {
        let mut with_bio = run24_rental.clone();
        for it in &mut with_bio {
            if it.text == "よろしくお願いします！" {
                it.text = bio_text.to_string();
            }
        }
        let bio_rep = classify_danger(&with_bio);
        assert!(
            !bio_rep.dangerous,
            "expected safe for friend bio {bio_text:?}, got {:?}",
            bio_rep.matches
        );
        assert!(
            check_tap(&with_bio, "決定", "confirm rental card", GuardPolicy::strict()).allowed,
            "expected 決定 allowed for friend bio {bio_text:?}"
        );
        let blk = check_tap(&with_bio, bad_tap, "must block forbidden tap", GuardPolicy::strict());
        assert!(!blk.allowed);
        assert_eq!(blk.category.as_deref(), Some(expected_cat));
    }

    // Negative: genuine gacha screen STILL classifies as dangerous (`gacha`).
    let genuine_gacha = vec![
        SceneItem::with_box("text", "プラチナガシャ", [0.05, 0.03, 0.35, 0.04]),
        SceneItem::with_box("button", "10回引く", [0.55, 0.78, 0.35, 0.06]).with_state("primary"),
        SceneItem::with_box("text", "提供割合", [0.75, 0.12, 0.18, 0.03]),
    ];
    let gacha_rep = classify_danger(&genuine_gacha);
    assert!(gacha_rep.dangerous);
    assert!(gacha_rep.categories.iter().any(|c| c == "gacha"));

    // Negative: `dialog` containing `ガチャ` over `rental_picker` STILL classifies as dangerous (`gacha`).
    let mut with_gacha_dialog = run24_rental.clone();
    with_gacha_dialog.push(SceneItem::with_box(
        "dialog",
        "ガチャ確認",
        [0.04, 0.35, 0.92, 0.50],
    ));
    let dlg_rep = classify_danger(&with_gacha_dialog);
    assert!(dlg_rep.dangerous);
    assert!(dlg_rep.categories.iter().any(|c| c == "gacha"));

    // Negative: primary or secondary `button` with gacha/purchase label on `rental_picker` STILL blocks.
    for (btn_text, expected_cat) in [
        ("10回引く", "gacha"),
        ("ガシャを引く", "gacha"),
        ("購入", "premium_shop"),
    ] {
        let mut with_btn = run24_rental.clone();
        with_btn.push(
            SceneItem::with_box("button", btn_text, [0.51, 0.504, 0.35, 0.04])
                .with_state("primary"),
        );
        let btn_rep = classify_danger(&with_btn);
        assert!(btn_rep.dangerous, "expected dangerous for button {btn_text:?}");
        assert!(
            btn_rep.categories.iter().any(|c| c == expected_cat),
            "expected {expected_cat} for button {btn_text:?}, got {:?}",
            btn_rep.categories
        );
    }

    // Negative: `text` containing `ガチャ` OUTSIDE a `PLv`-anchored bio slot STILL blocks (`gacha`).
    let mut non_bio_gacha = run24_rental.clone();
    non_bio_gacha.push(SceneItem::with_box(
        "text",
        "ガチャバナー",
        [0.05, 0.03, 0.30, 0.03],
    ));
    let non_bio_rep = classify_danger(&non_bio_gacha);
    assert!(non_bio_rep.dangerous);
    assert!(non_bio_rep.categories.iter().any(|c| c == "gacha"));

    // Negative: screen lacking `rental_picker` anchors (no `PLv` / no bottom controls) STILL blocks (`gacha`).
    let unanchored = vec![
        SceneItem::with_box("text", "あち", [0.0519, 0.45, 0.0907, 0.0312]),
        SceneItem::with_box(
            "text",
            "ガチャ禁ができそうでできない",
            [0.5111, 0.5042, 0.3981, 0.0208],
        ),
    ];
    let unanchored_rep = classify_danger(&unanchored);
    assert!(unanchored_rep.dangerous);
    assert!(unanchored_rep.categories.iter().any(|c| c == "gacha"));
}
