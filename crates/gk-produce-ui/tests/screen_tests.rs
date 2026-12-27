use gk_produce_ui::{
    InspectOptions, SCREEN_TYPES, SceneItem, ScreenCatalog, ScreenKind, base_card_name,
    classify_produce_screen, extract_bottom_bar_drinks, find_consult_exit, find_supply_gift_target,
    inspect_produce_screen, is_trouble_card, name_key, parse_battle_hud, parse_card_offers,
    parse_consult_shop, parse_deck_picker, parse_drink_offers, parse_event_choices,
    parse_result_screen, parse_week_status, score_overflow_row_text,
};

fn el(kind: &str, text: &str, x: f32, y: f32, w: f32, h: f32) -> SceneItem {
    SceneItem::with_box(kind, text, [x, y, w, h])
}

fn el_state(kind: &str, text: &str, x: f32, y: f32, w: f32, h: f32, state: &str) -> SceneItem {
    SceneItem::with_box(kind, text, [x, y, w, h]).with_state(state)
}

fn sample_catalog() -> ScreenCatalog {
    let cards: Vec<String> = [
        "国民的アイドル",
        "国民的アイドル+",
        "魅惑の視線",
        "魅惑の視線+",
        "アピールの基本",
        "ポーズの基本",
        "表情の基本",
        "タイミングの基本",
        "タイミングの基本+",
        "ステップの基本",
        "思考の基本",
        "ステージングの基本",
        "視線の基本",
        "無自覚チャーム",
        "存在感",
        "静かな意志",
        "静かな意志+",
        "至高のエンタメ",
        "眠気",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let drinks: Vec<String> = [
        "ブーストエキス",
        "センブリソーダ",
        "初星水",
        "初星ホエイプロテイン",
        "アイスコーヒ一",
        "アイスコーヒー",
        "烏龍茶",
        "特製ハブドリンク",
        "ミックススムージー",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let items: Vec<String> = [
        "美鈴からの贈り物",
        "はつぼしメダル(橙)",
        "初星ブレス",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    ScreenCatalog::from_names(&cards, &drinks, &items)
}

// ───────────────────────────── all 18 screen types ─────────────────────────────

#[test]
fn test_all_18_screen_types_classified_in_pure_rust() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    let cases: Vec<(ScreenKind, Vec<SceneItem>)> = vec![
        (
            ScreenKind::Danger,
            vec![
                el("dialog", "AP回復", 0.1, 0.25, 0.8, 0.06),
                el("text", "APが不足しています", 0.15, 0.40, 0.7, 0.04),
                el("button", "回復する", 0.55, 0.68, 0.3, 0.05),
            ],
        ),
        (
            ScreenKind::Lobby,
            vec![
                el("button", "プロデュース", 0.5, 0.78, 0.3, 0.06),
                el("button", "ミッション", 0.8, 0.12, 0.15, 0.05),
                el("button", "プレゼント", 0.8, 0.20, 0.15, 0.05),
            ],
        ),
        (
            ScreenKind::ScenarioSelect,
            vec![
                el("text", "シナリオ選択", 0.1, 0.04, 0.3, 0.04),
                el("button", "定期公演『初』", 0.2, 0.35, 0.5, 0.08),
                el("button", "レジェンド", 0.6, 0.55, 0.3, 0.06),
            ],
        ),
        (
            ScreenKind::SetupWizard,
            vec![
                el("text", "1. アイドル選択", 0.05, 0.03, 0.4, 0.04),
                el("button", "次へ", 0.35, 0.82, 0.3, 0.06),
            ],
        ),
        (
            ScreenKind::SetupModal,
            vec![
                el("dialog", "ボイス再生確認", 0.1, 0.30, 0.8, 0.40),
                el("button", "はい", 0.55, 0.65, 0.3, 0.06),
            ],
        ),
        (
            ScreenKind::PopupReward,
            vec![
                el("text", "メモリー効果", 0.2, 0.35, 0.6, 0.05),
                el("text", "Vo+20", 0.3, 0.45, 0.3, 0.04),
            ],
        ),
        (
            ScreenKind::WeekSchedule,
            vec![
                el("text", "中間試験まであと4週", 0.05, 0.05, 0.35, 0.04),
                el("text", "体力 32/40", 0.65, 0.05, 0.25, 0.04),
                el("button", "ボーカルレッスン", 0.1, 0.72, 0.3, 0.05),
                el("button", "休む", 0.7, 0.72, 0.2, 0.05),
            ],
        ),
        (
            ScreenKind::CardPick,
            vec![
                el("dialog", "スキルカード獲得", 0.1, 0.10, 0.8, 0.05),
                el("button", "国民的アイドル+", 0.1, 0.45, 0.25, 0.05),
                el("button", "魅惑の視線+", 0.4, 0.45, 0.25, 0.05),
                el("button", "スキップ", 0.2, 0.84, 0.25, 0.05),
                el("button", "再抽選", 0.6, 0.84, 0.25, 0.05),
            ],
        ),
        (
            ScreenKind::DrinkPick,
            vec![
                el("dialog", "Pドリンク獲得", 0.1, 0.10, 0.8, 0.05),
                el("button", "ブーストエキス", 0.1, 0.45, 0.25, 0.05),
                el("button", "センブリソーダ", 0.4, 0.45, 0.25, 0.05),
                el("button", "スキップ", 0.4, 0.84, 0.25, 0.05),
            ],
        ),
        (
            ScreenKind::Consult,
            vec![
                el("text", "相談", 0.05, 0.04, 0.2, 0.04),
                el("text", "所持Pポイント 240", 0.6, 0.04, 0.3, 0.04),
                el("button", "スキルカード強化", 0.1, 0.60, 0.35, 0.05),
                el("button", "スキルカード削除", 0.5, 0.60, 0.35, 0.05),
                el("button", "相談を終了", 0.6, 0.88, 0.3, 0.05),
            ],
        ),
        (
            ScreenKind::UpgradePick,
            vec![
                el("text", "スキルカード強化", 0.1, 0.05, 0.35, 0.04),
                el("text", "強化するスキルカードを選択", 0.1, 0.12, 0.6, 0.04),
                el("button", "アピールの基本", 0.1, 0.40, 0.25, 0.05),
                el("button", "強化する", 0.4, 0.85, 0.3, 0.05),
            ],
        ),
        (
            ScreenKind::DeletePick,
            vec![
                el("text", "スキルカード削除", 0.1, 0.05, 0.35, 0.04),
                el("text", "削除するスキルカードを選択", 0.1, 0.12, 0.6, 0.04),
                el("button", "アピールの基本", 0.1, 0.40, 0.25, 0.05),
                el("button", "削除する", 0.4, 0.85, 0.3, 0.05),
            ],
        ),
        (
            ScreenKind::ChangePick,
            vec![
                el("button", "チェンジ", 0.0, 0.02, 0.39, 0.04),
                el("text", "スキルカードが選択されていません", 0.23, 0.17, 0.54, 0.02),
                el("tile", "タイミングの基本", 0.31, 0.42, 0.16, 0.09),
                el_state("button", "チェンジ", 0.32, 0.87, 0.35, 0.06, "dim"),
            ],
        ),
        (
            ScreenKind::EventChoice,
            vec![
                el("button", "スキップ", 0.82, 0.04, 0.15, 0.04),
                el("button", "早送り", 0.66, 0.04, 0.15, 0.04),
                el("button", "体力+10 休んで整える", 0.10, 0.52, 0.80, 0.06),
                el("button", "Vo+30 自主練習する", 0.10, 0.62, 0.80, 0.06),
            ],
        ),
        (
            ScreenKind::LessonOrExam,
            vec![
                el("text", "残りターン 8", 0.05, 0.05, 0.25, 0.04),
                el("text", "CLEARまで 120", 0.35, 0.06, 0.30, 0.04),
                el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
            ],
        ),
        (
            ScreenKind::ExamRanking,
            vec![
                el("text", "1st 18200 Pt", 0.15, 0.30, 0.70, 0.05),
                el("text", "2nd 15100 Pt", 0.15, 0.38, 0.70, 0.05),
                el("text", "4th 9800 Pt", 0.15, 0.54, 0.70, 0.05),
                el("text", "不合格", 0.35, 0.16, 0.30, 0.06),
                el("button", "次へ", 0.52, 0.86, 0.35, 0.06),
            ],
        ),
        (
            ScreenKind::Result,
            vec![
                el("text", "プロデュース完了", 0.2, 0.08, 0.6, 0.05),
                el("text", "最終評価 S+", 0.2, 0.30, 0.4, 0.05),
                el("text", "総合評価 18420", 0.2, 0.40, 0.4, 0.05),
                el("button", "完了", 0.35, 0.86, 0.3, 0.06),
            ],
        ),
        (
            ScreenKind::Unknown,
            vec![el("text", "NOW LOADING...", 0.3, 0.5, 0.4, 0.04)],
        ),
    ];

    assert_eq!(SCREEN_TYPES.len(), 18);
    assert_eq!(cases.len(), 18);
    for (expected, items) in cases {
        let info = inspect_produce_screen(&items, &cat, opts);
        assert_eq!(info.kind, expected, "expected {expected:?}, got {info:?}");
        assert!(SCREEN_TYPES.contains(&info.kind.as_str()));
    }
}

// ───────────────────────────── live calibration edge cases ─────────────────────────────

#[test]
fn test_clipped_home_and_scenario_p_eval_rank_exclusion() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Clipped Home with `プロデュース中` + `ホー` bottom nav (guard must allow, classifier -> lobby)
    let clipped_home = vec![
        el("button", "活動費", 0.04, 0.43, 0.12, 0.06),
        el("button", "お仕事", 0.04, 0.52, 0.12, 0.06),
        el("button", "プレゼント", 0.83, 0.34, 0.13, 0.06),
        el("button", "ミッション", 0.83, 0.43, 0.13, 0.06),
        el("button", "ショップ", 0.81, 0.69, 0.15, 0.09),
        el("button", "プロデュース中", 0.36, 0.78, 0.28, 0.07),
        el("text", "アイドル", 0.25, 0.90, 0.12, 0.04),
        el("text", "ホー", 0.46, 0.92, 0.06, 0.02),
        el("text", "コンテスト", 0.62, 0.90, 0.14, 0.04),
    ];
    let info = inspect_produce_screen(&clipped_home, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Lobby);
    assert!(!info.dangerous);

    // 定期公演『初』 lobby carrying `P評価ランク実績` must classify as scenario_select, never result.
    let hajime_rpm = vec![
        el("text", "定期公演『初』", 0.15, 0.06, 0.5, 0.05),
        el("text", "P評価ランク実績", 0.15, 0.22, 0.4, 0.04),
        el("button", "レギュラー", 0.20, 0.50, 0.2, 0.05),
        el("button", "プロ", 0.45, 0.50, 0.2, 0.05),
        el("button", "マスター", 0.70, 0.50, 0.2, 0.05),
    ];
    let info2 = inspect_produce_screen(&hajime_rpm, &cat, opts);
    assert_eq!(info2.kind, ScreenKind::ScenarioSelect);
}

#[test]
fn test_setup_wizard_steps_and_rental_picker() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    for (title, expected_step) in [
        ("1. アイドル選択", "step1_idol"),
        ("2. サポート選択", "step2_support"),
        ("3. メモリー選択", "step3_memory"),
        ("4. 開始確認", "step4_confirm"),
    ] {
        let items = vec![
            el("text", title, 0.05, 0.03, 0.4, 0.04),
            el("button", "次へ", 0.35, 0.83, 0.3, 0.06),
        ];
        let info = inspect_produce_screen(&items, &cat, opts);
        assert_eq!(info.kind, ScreenKind::SetupWizard);
        assert_eq!(info.setup_step.as_deref(), Some(expected_step));
    }

    let rental = vec![
        el("text", "レンタルサポート選択", 0.10, 0.03, 0.45, 0.04),
        el("button", "フォロー", 0.10, 0.12, 0.20, 0.04),
        el("button", "決定", 0.55, 0.86, 0.30, 0.06),
    ];
    let info = inspect_produce_screen(&rental, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupWizard);
    assert_eq!(info.setup_step.as_deref(), Some("rental_picker"));
}

#[test]
fn test_step2_support_with_shinai_do_and_rental_badge_never_misclassifies() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Live ADB regression (`adb_step2_support.jpg`): `2.サポート選択` with idol header `親愛度 33/37`,
    // filled `レンタル` badge on slot 6, red `プラ不一致` (`プラン不一致`) badge, and dimmed `次へ`.
    let live_with_pill = vec![
        el_state("button", "2.サポート選択", 0.0537, 0.0708, 0.2519, 0.0312, "dim"),
        el_state("button", "3", 0.2963, 0.0708, 0.0611, 0.0312, "dim"),
        el_state("button", "4", 0.3500, 0.0708, 0.0593, 0.0323, "dim"),
        el("text", "[Agitato]", 0.7981, 0.0958, 0.1500, 0.0292),
        el("text", "葛城リーリヤ", 0.5333, 0.1229, 0.4130, 0.0448),
        el("text", "↑61", 0.5481, 0.2146, 0.1741, 0.0292),
        el("text", "親愛度", 0.7537, 0.2177, 0.0963, 0.0229),
        el("text", "33137", 0.8407, 0.2125, 0.0963, 0.0333),
        el("icon", "Pアイドル 設定", 0.0315, 0.4156, 0.1389, 0.0719),
        el_state("button", "通常・SPレッスン上限 合計+0", 0.2741, 0.4833, 0.2574, 0.0792, "primary"),
        el_state("button", "三3/20", 0.0556, 0.5333, 0.1685, 0.0271, "dim"),
        el_state("button", "プラ不一致", 0.1556, 0.6771, 0.1870, 0.0229, "primary"),
        el("text", "レンタル", 0.8370, 0.6760, 0.1000, 0.0177),
        el_state("button", "リセット", 0.5481, 0.7729, 0.1574, 0.0302, "secondary"),
        el_state("button", "おまかせ", 0.7296, 0.7729, 0.2074, 0.0302, "secondary"),
        el_state("button", "育成情報", 0.0574, 0.8375, 0.2463, 0.0448, "secondary"),
        el_state("button", "次へ", 0.3296, 0.8292, 0.3407, 0.0615, "dim"),
        el_state("button", "国 編成詳細", 0.7000, 0.8385, 0.2407, 0.0417, "secondary"),
    ];
    let info_full = inspect_produce_screen(&live_with_pill, &cat, opts);
    assert_eq!(info_full.kind, ScreenKind::SetupWizard);
    assert_eq!(info_full.setup_step.as_deref(), Some("step2_support"));

    // Even when OCR drops the top-left `2.サポート選択` pill on a flickering frame,
    // setup-wizard chrome must still classify as `SetupWizard` (`step2_support`), NEVER
    // `PopupReward` (`親愛度`) and NEVER `rental_picker`!
    let live_without_pill: Vec<_> = live_with_pill
        .iter()
        .filter(|e| e.text != "2.サポート選択")
        .cloned()
        .collect();
    let info_dropped = inspect_produce_screen(&live_without_pill, &cat, opts);
    assert_eq!(info_dropped.kind, ScreenKind::SetupWizard);
    assert_eq!(info_dropped.setup_step.as_deref(), Some("step2_support"));

    // Even if OCR drops both `2.サポート選択` AND `通常・SPレッスン上限` while keeping
    // `育成情報`/`編成詳細`/`おまかせ`/`親愛度`/`レンタル`, still `SetupWizard` (`step2_support`).
    let live_minimal: Vec<_> = live_without_pill
        .iter()
        .filter(|e| !e.text.contains("通常・SPレッスン上限"))
        .cloned()
        .collect();
    let info_min = inspect_produce_screen(&live_minimal, &cat, opts);
    assert_eq!(info_min.kind, ScreenKind::SetupWizard);
    assert_eq!(info_min.setup_step.as_deref(), Some("step2_support"));
}

#[test]
fn test_live_friend_rental_support_picker_never_misclassifies_as_card_or_upgrade_pick() {
    let mut cat = ScreenCatalog::from_names(
        &[
            "夏夜に咲く思い出".to_string(),
            "放課後おしゃべり".to_string(),
            "わずかずつの歩み".to_string(),
            "湧き上がる気持ち".to_string(),
            "らしさ".to_string(),
            "眠気".to_string(),
        ],
        &[],
        &["ピークタイムフラッグ".to_string()],
    );
    let opts = InspectOptions::default();

    // Exact live ADB capture of the Friend Rental Support Card Picker (no literal `レンタル` header,
    // with `夏夜に咲く思い出` tooltip + `眠気`, `獲得`, `ランダムなスキルカードを強化`, `編成詳細`,
    // `フォロー`/`フォロ-`, `PLv 84`/`PLV 90`, `プ適正`, `× キャンセル`, and active `決定`).
    let live_with_tooltip = vec![
        el_state("button", "87%", 0.3907, 0.0104, 0.2185, 0.0406, "dim"),
        el_state("button", "ダス上昇+20", 0.4333, 0.1708, 0.5185, 0.0688, "dim"),
        el_state("button", "★", 0.4426, 0.2635, 0.0648, 0.0417, "primary"),
        el_state("button", "ランダなスカード強化", 0.5074, 0.2635, 0.0093, 0.0417, "primary"),
        el_state("button", "スドポ：ダスッス確率大", 0.0463, 0.3292, 0.9093, 0.0437, "secondary"),
        el_state("button", "フォロ-", 0.7667, 0.6021, 0.1722, 0.0229, "primary"),
        el_state("button", "フォロー", 0.7667, 0.7479, 0.1722, 0.0229, "primary"),
        el_state("button", "編成詳細", 0.0630, 0.8083, 0.2444, 0.0531, "secondary"),
        el_state("button", "Lv", 0.6296, 0.8333, 0.1778, 0.0271, "dim"),
        el_state("button", "× キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, "secondary"),
        el_state("button", "決定", 0.5222, 0.8833, 0.3333, 0.0552, "primary"),
        el("text", "ボーカル", 0.2148, 0.0469, 0.1185, 0.0219),
        el("text", "ダンス", 0.4130, 0.0490, 0.0852, 0.0177),
        el("text", "ビジュアル", 0.5722, 0.0458, 0.1389, 0.0240),
        el("text", "体力", 0.8204, 0.0458, 0.0667, 0.0240),
        el("text", "80", 0.2389, 0.0615, 0.0741, 0.0292),
        el("text", "217+65", 0.4093, 0.0615, 0.1722, 0.0281),
        el("text", "167", 0.5611, 0.0625, 0.1241, 0.0260),
        el("text", "36", 0.8204, 0.0688, 0.0685, 0.0292),
        el("text", "おい、来てやったぞ!", 0.0574, 0.1437, 0.3148, 0.0208),
        el("text", "獲得", 0.0537, 0.1708, 0.0852, 0.0292),
        el("text", "ピークタイムフラッグ", 0.0704, 0.2885, 0.3204, 0.0240),
        el("text", "1/2", 0.4481, 0.4042, 0.1037, 0.0302),
        el("text", "夏夜に咲く思い出", 0.2093, 0.4479, 0.2593, 0.0240),
        el("text", "しょぼ", 0.0778, 0.4656, 0.1222, 0.0260),
        el("text", "ラダな山札か捨札の眠気を", 0.2241, 0.4729, 0.4111, 0.0219),
        el("text", "除外に移動", 0.2074, 0.4958, 0.1444, 0.0219),
        el("text", "以降、スカードを5回使用", 0.2278, 0.5646, 0.3981, 0.0177),
        el("text", "するごとに、パラメータ+4", 0.2074, 0.5844, 0.3352, 0.0219),
        el("text", "みくじ", 0.0759, 0.6104, 0.1222, 0.0260),
        el("text", "重複不可レスン中1回", 0.2074, 0.6094, 0.2944, 0.0177),
        el("text", "PLv 84", 0.5074, 0.6385, 0.1093, 0.0219),
        el("text", "SyngUp!P", 0.5056, 0.6562, 0.1630, 0.0281),
        el("text", "デ・ブイイネ", 0.0778, 0.7531, 0.2259, 0.0302),
        el("text", "PLV 90", 0.5056, 0.7823, 0.1111, 0.0250),
        el("text", "プ適正", 0.7648, 0.7917, 0.1593, 0.0250),
        el("tile", "ピークタイムフラッグ", 0.1444, 0.1823, 0.1704, 0.0948).with_tile_class("item"),
        el("tile", "夏夜に咲く思い出", 0.3704, 0.6646, 0.1111, 0.0625).with_tile_class("card"),
        el("tile", "夏夜に咲く思い出", 0.3704, 0.8104, 0.1111, 0.0563).with_tile_class("card"),
        el("tile", "湧き上がる気持ち", 0.0815, 0.4938, 0.1500, 0.0875).with_tile_class("card"),
    ];
    let info = inspect_produce_screen(&live_with_tooltip, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupWizard);
    assert_eq!(info.setup_step.as_deref(), Some("rental_picker"));

    // Clean OCR variant (`ランダムなスキルカードを強化`, `スキルカードサポート`, dimmed `決定`,
    // and without `編成詳細`) must STILL classify as `SetupWizard` (`rental_picker`), never `CardPick` or `UpgradePick`!
    let mut live_clean_unselected: Vec<_> = live_with_tooltip
        .iter()
        .filter(|e| e.text != "編成詳細")
        .cloned()
        .collect();
    for e in &mut live_clean_unselected {
        if e.text == "ランダなスカード強化" {
            e.text = "ランダムなスキルカードを強化".to_string();
        } else if e.text == "スドポ：ダスッス確率大" {
            e.text = "スキルカードサポート：ダンスレッスン / 確率大".to_string();
        } else if e.text == "決定" {
            e.state = "dim".to_string();
        }
    }
    let info_unselected = inspect_produce_screen(&live_clean_unselected, &cat, opts);
    assert_eq!(info_unselected.kind, ScreenKind::SetupWizard);
    assert_eq!(info_unselected.setup_step.as_deref(), Some("rental_picker"));

    // If `スキルカード詳細` modal is opened on top, it must still classify as `SetupModal` so `閉じる` dismisses it.
    let mut with_detail_modal = live_with_tooltip.clone();
    with_detail_modal.push(el("dialog", "スキルカード詳細", 0.15, 0.20, 0.70, 0.05));
    with_detail_modal.push(el_state("button", "閉じる", 0.35, 0.88, 0.30, 0.06, "secondary"));
    let info_modal = inspect_produce_screen(&with_detail_modal, &cat, opts);
    assert_eq!(info_modal.kind, ScreenKind::SetupModal);
    assert_eq!(info_modal.modal_title.as_deref(), Some("スキルカード詳細"));
    let _ = &mut cat;
}

#[test]
fn test_setup_modal_allowlist_and_turn_end_effect_exclusion() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // `ターン終了` inside a card effect text must NOT trigger setup_modal!
    let card_effect_not_modal = vec![
        el("text", "スキルカード獲得", 0.10, 0.08, 0.45, 0.04),
        el("text", "以降、ターン終了時、集中+1", 0.15, 0.40, 0.70, 0.04),
        el("button", "受け取る", 0.35, 0.84, 0.30, 0.06),
    ];
    assert_eq!(
        classify_produce_screen(&card_effect_not_modal, &cat, opts),
        ScreenKind::CardPick
    );

    // Real `夕ーン終了` modal title (OCR `夕` confusion) -> setup_modal!
    let turn_end_modal = vec![
        el("dialog", "夕ーン終了", 0.10, 0.35, 0.80, 0.06),
        el("text", "本当にターン終了しますか？", 0.12, 0.46, 0.76, 0.04),
        el("button", "キャンセル", 0.12, 0.82, 0.35, 0.06),
        el_state("button", "はい", 0.52, 0.82, 0.35, 0.06, "primary"),
    ];
    let info = inspect_produce_screen(&turn_end_modal, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupModal);
    assert_eq!(info.modal_title.as_deref(), Some("ターン終了"));

    // Memory photo save confirm modal
    let mem_save = vec![
        el("dialog", "確認", 0.10, 0.35, 0.80, 0.06),
        el("text", "選択したフォトをメモリーとして保存しますか？", 0.10, 0.46, 0.80, 0.05),
        el("button", "キャンセル", 0.12, 0.82, 0.35, 0.06),
        el_state("button", "決定", 0.52, 0.82, 0.35, 0.06, "primary"),
    ];
    let info2 = inspect_produce_screen(&mem_save, &cat, opts);
    assert_eq!(info2.kind, ScreenKind::SetupModal);
    assert_eq!(info2.modal_title.as_deref(), Some("メモリーフォト保存確認"));
}

#[test]
fn test_pitem_and_card_popups_and_hud_only_not_week_schedule() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Live Week 1 P-item reveal (`?美鈴からの贈り物` + effect mentioning `SPレッスン`!)
    let pitem_reveal = vec![
        el("text", "中間まで 8週", 0.05, 0.04, 0.25, 0.03),
        el("text", "審査基準", 0.35, 0.04, 0.18, 0.03),
        el("text", "30/35", 0.65, 0.04, 0.15, 0.03),
        el("text", "?美鈴からの贈り物", 0.25, 0.62, 0.50, 0.04),
        el("text", "SPレッスン終了時、パラメータ+15", 0.12, 0.70, 0.76, 0.04),
    ];
    let info = inspect_produce_screen(&pitem_reveal, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.contains(&"pitem_popup".to_string()));
    assert_eq!(info.acquired_item.as_deref(), Some("美鈴からの贈り物"));

    // Live Week 1 trouble-card reveal (`眠気`)
    let trouble_reveal = vec![
        el("text", "授業", 0.05, 0.04, 0.15, 0.03),
        el("text", "30/35", 0.65, 0.04, 0.15, 0.03),
        el("tile", "眠気", 0.40, 0.45, 0.20, 0.12),
        el("text", "眠気", 0.42, 0.62, 0.16, 0.04),
        el("text", "レッスン中、使用不可。消去", 0.18, 0.70, 0.64, 0.04),
    ];
    let info2 = inspect_produce_screen(&trouble_reveal, &cat, opts);
    assert_eq!(info2.kind, ScreenKind::PopupReward);
    assert!(info2.cues.contains(&"card_popup".to_string()));
    assert_eq!(info2.acquired_card.as_deref(), Some("眠気"));

    // HUD-only screen without y >= 0.20 schedule actions must NOT be week_schedule
    let hud_only = vec![
        el("text", "中間まで 7週", 0.05, 0.04, 0.25, 0.03),
        el("text", "審査基準", 0.35, 0.04, 0.18, 0.03),
        el("text", "30/35", 0.65, 0.04, 0.15, 0.03),
        el("text", "ダンスレッスンがおすすめです", 0.55, 0.14, 0.40, 0.04),
    ];
    assert_ne!(
        classify_produce_screen(&hud_only, &cat, opts),
        ScreenKind::WeekSchedule
    );
}

#[test]
fn test_parse_week_status_counters_stats_and_actions() {
    let items = vec![
        el("text", "最終試験まであと5週", 0.05, 0.04, 0.35, 0.04),
        el("text", "体力 34/42", 0.62, 0.04, 0.25, 0.04),
        el("text", "所持Pポイント 210", 0.62, 0.10, 0.28, 0.04),
        el("text", "Vo 520", 0.12, 0.20, 0.18, 0.04),
        el("text", "Da 480", 0.42, 0.20, 0.18, 0.04),
        el("text", "Vi 610", 0.72, 0.20, 0.18, 0.04),
        el("text", "SP", 0.14, 0.66, 0.08, 0.03),
        el("button", "ボーカルレッスン", 0.10, 0.72, 0.25, 0.06),
        el("button", "特別指導", 0.40, 0.72, 0.22, 0.06),
        el("button", "休む", 0.70, 0.72, 0.20, 0.06),
    ];
    let ws = parse_week_status(&items, 18, 10);
    assert_eq!(ws.phase, "final");
    assert_eq!(ws.week, Some(13));
    assert_eq!(ws.weeks_to_exam, Some(5));
    assert_eq!(ws.weeks_remaining, Some(5));
    assert_eq!(ws.stamina, Some(34));
    assert_eq!(ws.max_stamina, Some(42));
    assert_eq!(ws.p_points, Some(210));
    assert_eq!(ws.stats.vo, Some(520));
    assert_eq!(ws.stats.da, Some(480));
    assert_eq!(ws.stats.vi, Some(610));
    assert_eq!(ws.options.len(), 3);
    assert_eq!(ws.options[0].kind, "lesson");
    assert_eq!(ws.options[0].stat.as_deref(), Some("vo"));
    assert!(ws.options[0].sp);
    assert_eq!(ws.options[1].kind, "special_guidance");
    assert_eq!(ws.options[2].kind, "rest");

    // "明日は最終試験" & "明日は中間試験"
    let tomorrow_final = vec![el("text", "明日は最終試験", 0.05, 0.04, 0.35, 0.04)];
    let ws_tf = parse_week_status(&tomorrow_final, 18, 10);
    assert_eq!(ws_tf.phase, "final");
    assert_eq!(ws_tf.week, Some(17));
    assert_eq!(ws_tf.weeks_to_exam, Some(1));
    assert!(ws_tf.next_is_exam);

    let tomorrow_mid = vec![el("text", "明日は中間試験", 0.05, 0.04, 0.35, 0.04)];
    let ws_tm = parse_week_status(&tomorrow_mid, 18, 10);
    assert_eq!(ws_tm.phase, "midterm");
    assert_eq!(ws_tm.week, Some(9));
    assert_eq!(ws_tm.weeks_to_exam, Some(1));
}

#[test]
fn test_card_offers_select_acquire_preview_split_and_skip_exclusion() {
    let cat = sample_catalog();
    let items = vec![
        el("button", "SELECT 獲得", 0.02, 0.02, 0.30, 0.04),
        el("text", "静かな意志+", 0.25, 0.14, 0.35, 0.03),
        el("text", "以降、ターンスキップ時、好調+2", 0.15, 0.20, 0.70, 0.03),
        el("tile", "静かな意志+", 0.10, 0.38, 0.20, 0.10),
        el("tile", "至高のエンタメ", 0.40, 0.38, 0.20, 0.10),
        el("tile", "国民的アイドル", 0.70, 0.38, 0.20, 0.10),
        el_state("button", "獲得", 0.35, 0.85, 0.30, 0.06, "primary"),
    ];
    let info = inspect_produce_screen(&items, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::CardPick);

    let offers = parse_card_offers(&items, &cat);
    assert!(offers.is_select_acquire);
    assert_eq!(offers.selected_name.as_deref(), Some("静かな意志+"));
    assert_eq!(offers.preview_candidates.len(), 1);
    assert_eq!(offers.candidates.len(), 3);
    assert!(offers.confirm_enabled);
    // `以降、ターンスキップ時、` must NEVER be parsed as skip_el!
    assert!(offers.skip_el.is_none());
}

#[test]
fn test_drink_offers_overflow_and_cap_blocked() {
    let cat = sample_catalog();

    // 4-row Pドリンク所持上限 overflow modal
    let overflow = vec![
        el("text", "Pドリンク所持上限", 0.25, 0.06, 0.50, 0.04),
        el("text", "あと2個選択", 0.35, 0.18, 0.30, 0.04),
        el("text", "受け取ったドリンク", 0.08, 0.26, 0.35, 0.03),
        el("text", "スキルカード使用数追加+1", 0.24, 0.34, 0.55, 0.05),
        el("text", "手持ちのドリンク", 0.08, 0.44, 0.35, 0.03),
        el("button", "ブーストエキス パラメータ上昇量増加", 0.08, 0.50, 0.82, 0.08),
        el("text", "センブリソーダ 体力消費", 0.24, 0.64, 0.55, 0.05),
        el("text", "烏龍茶 好調+2", 0.24, 0.76, 0.55, 0.05),
        el_state("button", "残す", 0.35, 0.87, 0.30, 0.06, "dim"),
    ];
    assert_eq!(
        classify_produce_screen(&overflow, &cat, InspectOptions::default()),
        ScreenKind::DrinkPick
    );
    let dp = parse_drink_offers(&overflow, &cat);
    assert!(dp.is_overflow);
    assert_eq!(dp.remaining_select, Some(2));
    assert_eq!(dp.overflow_rows.len(), 4);
    assert!(dp.overflow_rows[1].selected);
    assert!((dp.overflow_rows[0].point[0] - 0.875).abs() < 1e-6);
    assert!(
        score_overflow_row_text(&dp.overflow_rows[0].text)
            > score_overflow_row_text(&dp.overflow_rows[3].text)
    );

    // 2-step picker blocked by cap (red warning pill at bottom + dim 受け取る)
    let cap_blocked = vec![
        el("text", "受け取るPドリンクを選んでください", 0.15, 0.22, 0.70, 0.04),
        el("text", "ブーストエキス", 0.32, 0.38, 0.36, 0.04),
        el("text", "受け取らない", 0.42, 0.77, 0.20, 0.03),
        el_state("button", "受け取る", 0.35, 0.84, 0.30, 0.05, "dim"),
        el("text", "Pドリンク所持上限", 0.35, 0.90, 0.30, 0.03),
    ];
    let dp2 = parse_drink_offers(&cap_blocked, &cat);
    assert!(!dp2.is_overflow);
    assert!(dp2.receive_blocked_by_cap);
    assert_eq!(dp2.selected_name.as_deref(), Some("ブーストエキス"));
    assert!(dp2.can_skip);

    // Overflow modal where `残す` is emitted as `text` (no button box) and Row 0's
    // two same-line fragments have slight y-jitter (`集中+1` 0.001 above `以降、夕ーン終了時、`).
    let text_confirm_overflow = vec![
        el_state("button", "Pドリンク所持上限", 0.037, 0.0958, 0.7667, 0.049, "dim"),
        el("text", "受け取ったドリンク", 0.0815, 0.2667, 0.3907, 0.0271),
        el("text", "以降、夕ーン終了時、", 0.2222, 0.3479, 0.3278, 0.0271),
        el("text", "集中+1", 0.6185, 0.3469, 0.1259, 0.0292),
        el("text", "手持ちのドリンク", 0.0815, 0.4344, 0.3481, 0.0281),
        el("text", "パラメータ上昇量増加", 0.2944, 0.4948, 0.337, 0.024),
        el("text", "30％ (3夕ーン)", 0.2222, 0.5229, 0.2537, 0.024),
        el("text", "消費体力減少3ターン", 0.2852, 0.549, 0.3352, 0.0271),
        el("text", "固定体力消費2", 0.2907, 0.5781, 0.2296, 0.024),
        el_state(
            "button",
            "山札か捨札にあるアイドル固有スキル カード1枚を手札に移動 G 消費体力減少3ターン",
            0.0741,
            0.6292,
            0.8519,
            0.0938,
            "dim",
        ),
        el_state("button", "絶好調1ターン 元気+9", 0.0741, 0.7417, 0.8519, 0.0833, "dim"),
        el("text", "→", 0.3667, 0.8896, 0.0352, 0.0292),
        el("text", "残す", 0.4833, 0.8896, 0.0963, 0.0323),
        el("text", "あと0個選択", 0.4056, 0.9323, 0.1907, 0.025),
    ];
    let dp3 = parse_drink_offers(&text_confirm_overflow, &cat);
    assert!(dp3.is_overflow);
    assert_eq!(dp3.remaining_select, Some(0));
    assert_eq!(dp3.confirm_el.as_ref().map(|c| c.text.as_str()), Some("残す"));
    assert!(dp3.confirm_enabled);
    assert_eq!(dp3.overflow_rows.len(), 4);
    assert!(
        dp3.overflow_rows[0].text.starts_with("以降、"),
        "expected left-to-right order on same line, got: {:?}",
        dp3.overflow_rows[0].text
    );

    let mut text_confirm_disabled = text_confirm_overflow;
    text_confirm_disabled.last_mut().unwrap().text = "あと1個選択".to_string();
    let dp4 = parse_drink_offers(&text_confirm_disabled, &cat);
    assert!(dp4.confirm_el.is_some());
    assert!(!dp4.confirm_enabled);
}

#[test]
fn test_deck_picker_change_pick_trouble_and_plus_base_name() {
    let cat = sample_catalog();
    let items = vec![
        el("button", "チェンジ", 0.0, 0.02, 0.39, 0.04),
        el("text", "タイミングの基本+", 0.35, 0.14, 0.30, 0.03),
        el_state("tile", "眠気", 0.11, 0.54, 0.16, 0.09, "dim"),
        el("tile", "タイミングの基本", 0.31, 0.42, 0.16, 0.09),
        el("tile", "ステップの基本", 0.52, 0.31, 0.16, 0.09),
        el_state("button", "チェンジ", 0.32, 0.87, 0.35, 0.06, "primary"),
    ];
    assert_eq!(
        classify_produce_screen(&items, &cat, InspectOptions::default()),
        ScreenKind::ChangePick
    );
    let dp = parse_deck_picker(&items, &cat, "change_pick");
    assert_eq!(dp.selected_name.as_deref(), Some("タイミングの基本+"));
    assert_eq!(dp.selected_base_name.as_deref(), Some("タイミングの基本"));
    assert_eq!(dp.candidates.len(), 3);
    assert_eq!(dp.selectable_candidates.len(), 2);
    assert_eq!(dp.trouble_candidates, vec!["眠気".to_string()]);
    assert!(dp.confirm_enabled);
    assert!(is_trouble_card("眠気", &cat));
    assert_eq!(base_card_name("国民的アイドル+"), "国民的アイドル");
    assert_eq!(name_key("アイスコーヒ一", false), name_key("アイスコーヒー", false));
}

#[test]
fn test_consult_shop_prices_sold_out_and_preview() {
    let cat = sample_catalog();
    let items = vec![
        el("button", "相談", 0.04, 0.02, 0.22, 0.05),
        el("text", "所持Pポイント 220", 0.60, 0.03, 0.30, 0.04),
        // Top preview pane (y < 0.27) -> selected_name, NOT in shop grid
        el("text", "国民的アイドル+", 0.25, 0.14, 0.35, 0.03),
        // Shop grid items (y >= 0.27) with live 2-element sale price (`100` -> `70`)
        el("button", "魅惑の視線", 0.10, 0.35, 0.22, 0.06),
        el("text", "100", 0.12, 0.43, 0.08, 0.03),
        el("text", "70", 0.19, 0.43, 0.06, 0.03),
        el_state("button", "アピールの基本", 0.40, 0.35, 0.22, 0.06, "dim"),
        el("button", "ブーストエキス", 0.70, 0.35, 0.22, 0.06),
        el("text", "50P", 0.72, 0.43, 0.14, 0.03),
        el("button", "スキルカード強化 100", 0.10, 0.70, 0.35, 0.06),
        el("button", "スキルカード削除 75", 0.55, 0.70, 0.35, 0.06),
        el_state("button", "交換する", 0.33, 0.82, 0.33, 0.06, "primary"),
        el("button", "相談終了", 0.75, 0.82, 0.22, 0.06),
    ];
    let info = inspect_produce_screen(&items, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::Consult);
    assert!(info.in_consult_shop);

    let cs = parse_consult_shop(&items, &cat, None, 0, 0);
    assert_eq!(cs.p_points, Some(220));
    assert_eq!(cs.selected_name.as_deref(), Some("国民的アイドル+"));
    assert_eq!(cs.cards.len(), 1);
    assert_eq!(cs.cards[0].name, "魅惑の視線");
    assert_eq!(cs.cards[0].price, Some(70));
    assert_eq!(cs.drinks.len(), 1);
    assert_eq!(cs.drinks[0].name, "ブーストエキス");
    assert_eq!(cs.drinks[0].price, Some(50));
    assert_eq!(cs.upgrade_cost, Some(100));
    assert_eq!(cs.delete_cost, Some(75));
    assert!(cs.confirm_enabled);
    assert!(cs.can_exit);
}

#[test]
fn test_event_choices_speaker_filter_and_two_tap_preview() {
    // Dialogue with speaker pill `リーリヤ` at y ≈ 0.72 -> 0 choices!
    let dialogue = vec![
        el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
        el("button", "スキップ", 0.82, 0.04, 0.14, 0.04),
        el("button", "リーリヤ", 0.06, 0.71, 0.22, 0.04),
        el("text", "プロデューサーさん、ありがとうございます！", 0.08, 0.78, 0.84, 0.06),
    ];
    let ev = parse_event_choices(&dialogue);
    assert!(ev.choices.is_empty());
    assert!(ev.has_skip);
    assert!(ev.has_fast_forward);

    // Event with 2 choices, 1st selected (primary), plus preview tooltip
    let event = vec![
        el("button", "早送り", 0.66, 0.04, 0.14, 0.04),
        el("button", "特定のPドリンクを選択して獲得", 0.30, 0.45, 0.60, 0.04),
        el_state("button", "体力を回復する", 0.08, 0.52, 0.84, 0.06, "primary"),
        el("button", "ボーカルを伸ばす", 0.08, 0.62, 0.84, 0.06),
    ];
    let ev2 = parse_event_choices(&event);
    assert_eq!(ev2.choices.len(), 2);
    assert_eq!(ev2.selected_index, Some(0));
    assert_eq!(
        ev2.choice_tooltips.get(&0).map(String::as_str),
        Some("特定のPドリンクを選択して獲得")
    );

    // Exact live Week 6 commu dialogue snapshot: primary-colored speaker nameplate `ことね`
    // and merged bottom-bar control text `SKIPDD AUTO` (must NOT select `ことね`, and
    // `skip_el` must target the left `SKIP` pill around x ≈ 0.30, not `ログ` at x ≈ 0.49).
    let live_commu = vec![
        el_state("button", "怒りの理由一手毬の場合 こいつらめんどくさ", 0.0222, 0.075, 0.4019, 0.0542, "dim"),
        el_state("button", "ことね", 0.0556, 0.7073, 0.3926, 0.0344, "primary"),
        el("text", "ヘビって、あのヘビ?", 0.1019, 0.7625, 0.3685, 0.0271),
        el("text", "SKIPDD AUTO", 0.2222, 0.9167, 0.5278, 0.0365),
        el("text", "早送り", 0.8056, 0.925, 0.1278, 0.025),
    ];
    let ev_commu = parse_event_choices(&live_commu);
    assert!(ev_commu.choices.is_empty());
    assert!(ev_commu.selected_choice.is_none());
    assert!(ev_commu.has_skip);
    let skip_target = ev_commu.skip_el.as_ref().expect("skip_el present");
    assert_eq!(skip_target.text, "SKIP");
    assert!(
        skip_target.point[0] < 0.36,
        "skip_el point[0]={} should target SKIP pill, not ログ",
        skip_target.point[0]
    );
    assert_eq!(
        classify_produce_screen(&live_commu, &sample_catalog(), InspectOptions::default()),
        ScreenKind::EventChoice
    );
}

#[test]
fn final_grade_artwork_can_be_recovered_from_one_displayed_score() {
    // Exact text from the Agitato final frame, where the visible S is artwork.
    let mut items = vec![
        el("text", "最終プロデュース評価", 0.2, 0.12, 0.6, 0.05),
        el("text", "13607", 0.37, 0.62, 0.25, 0.04),
        el("text", "TAPで次へ", 0.33, 0.9, 0.34, 0.05),
    ];
    let result = parse_result_screen(&items);
    assert_eq!(result.score, Some(13_607));
    assert_eq!(result.rank.as_deref(), Some("S"));
    items.push(el("text", "18,999", 0.4, 0.71, 0.2, 0.04));
    assert!(parse_result_screen(&items).rank.is_none());
    items.remove(0);
    items.remove(2);
    assert!(parse_result_screen(&items).rank.is_none());
}

#[test]
fn test_result_screens_and_bottom_bar_drinks() {
    let cat = sample_catalog();

    // 1. Final evaluation screen
    let final_eval = vec![
        el("text", "最終プロデュース評価", 0.20, 0.12, 0.60, 0.05),
        el("text", "A+", 0.45, 0.28, 0.12, 0.08),
        el("text", "12,840", 0.35, 0.40, 0.30, 0.05),
        el("button", "次へ", 0.35, 0.86, 0.30, 0.06),
    ];
    let res = parse_result_screen(&final_eval);
    assert_eq!(res.rank.as_deref(), Some("A+"));
    assert_eq!(res.score, Some(12840));
    assert!(!res.memory_generated);
    assert_eq!(res.done_el.as_ref().map(|d| d.text.as_str()), Some("次へ"));

    // 2. Generated Memory Detail screen (with passive メモリー変換 button that guard allows)
    let gen_detail = vec![
        el("button", "メモリー変換", 0.03, 0.33, 0.24, 0.04),
        el("text", "獲得可能スキルカード", 0.06, 0.52, 0.34, 0.02),
        el("text", "アビリティ", 0.06, 0.71, 0.17, 0.03),
        el("button", "次へ", 0.34, 0.88, 0.33, 0.06),
    ];
    let info_gd = inspect_produce_screen(&gen_detail, &cat, InspectOptions::default());
    assert_eq!(info_gd.kind, ScreenKind::Result);
    assert!(info_gd.is_generated_memory_detail);
    let res_gd = parse_result_screen(&gen_detail);
    assert!(res_gd.is_generated_memory_detail);
    assert!(res_gd.memory_generated);
    assert_eq!(res_gd.done_el.as_ref().map(|d| d.text.as_str()), Some("次へ"));

    // 3. Split header `プロデュース` / `完了` + `PLv` / `獲得アイテム`
    let prod_complete = vec![
        el("text", "プロデュース", 0.55, 0.08, 0.25, 0.04),
        el("text", "完了", 0.80, 0.08, 0.12, 0.04),
        el("text", "PLv 34", 0.10, 0.30, 0.20, 0.04),
        el("text", "獲得アイテム", 0.10, 0.45, 0.30, 0.04),
    ];
    let info_pc = inspect_produce_screen(&prod_complete, &cat, InspectOptions::default());
    assert_eq!(info_pc.kind, ScreenKind::Result);
    assert!(info_pc.is_produce_complete);

    // 4. Battle HUD target parsing
    let battle = vec![
        el("text", "残り 8 ターン", 0.04, 0.05, 0.22, 0.04),
        el("text", "CLEARまで 140", 0.35, 0.05, 0.28, 0.04),
        el("text", "PERFECTまで 280", 0.35, 0.10, 0.30, 0.04),
        el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
    ];
    let hud = parse_battle_hud(&battle);
    assert_eq!(hud.clear_score, Some(140.0));
    assert_eq!(hud.perfect_score, Some(280.0));
    assert_eq!(hud.turns_left, Some(8));

    // 5. Bottom-bar held P-drinks extraction
    let bar = vec![
        SceneItem::with_box("tile", "初星水", [0.04, 0.91, 0.08, 0.07]).with_tile_class("drink"),
        SceneItem::with_box("tile", "ブーストエキス", [0.16, 0.91, 0.08, 0.07])
            .with_tile_class("drink"),
        // Card tile in bottom bar should be ignored when tile_class != "drink"
        SceneItem::with_box("tile", "ブーストエキス", [0.28, 0.91, 0.08, 0.07])
            .with_tile_class("card"),
        // Drink outside bottom-left corner should be ignored
        SceneItem::with_box("tile", "センブリソーダ", [0.50, 0.40, 0.10, 0.10])
            .with_tile_class("drink"),
    ];
    assert_eq!(
        extract_bottom_bar_drinks(&bar, &cat),
        vec!["初星水".to_string(), "ブーストエキス".to_string()]
    );
}

#[test]
fn test_tokubetsu_shido_exit_confirm_modal_and_find_consult_exit() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Live `特別指導終了確認` modal with dimmed `button` header and bottom-right `終了する`.
    let live_btn_header = vec![
        el_state("button", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049, "dim"),
        el_state("button", "メキャンセル", 0.128, 0.876, 0.354, 0.062, "secondary"),
        el_state("button", "終了する", 0.520, 0.878, 0.354, 0.058, "primary"),
        el("text", "670", 0.518, 0.086, 0.080, 0.022),
        el("text", "まだカスタマイズ可能なスキルカードがあります", 0.083, 0.784, 0.737, 0.024),
        el("text", "特別指導を終了してよろしいですか？", 0.080, 0.812, 0.569, 0.024),
    ];
    let info = inspect_produce_screen(&live_btn_header, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Consult);
    assert!(!info.dangerous);
    assert_eq!(info.cues, vec!["特別指導終了確認".to_string()]);

    let cs = parse_consult_shop(&live_btn_header, &cat, None, 0, 0);
    assert!(cs.is_exit_confirm);
    let conf = cs.confirm_el.expect("expected bottom-right 終了する confirm_el");
    assert_eq!(conf.text, "終了する");
    assert!((conf.point[0] - 0.697).abs() < 1e-3);
    assert!((conf.point[1] - 0.907).abs() < 1e-3);

    // Dialog-kind header variant also classifies as Consult and targets bottom-right `終了する`.
    let dialog_header = vec![
        el("dialog", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049),
        el_state("button", "キャンセル", 0.128, 0.876, 0.354, 0.062, "secondary"),
        el_state("button", "終了する", 0.520, 0.878, 0.354, 0.058, "primary"),
        el("text", "特別指導を終了してよろしいですか？", 0.080, 0.812, 0.569, 0.024),
    ];
    let info_dlg = inspect_produce_screen(&dialog_header, &cat, opts);
    assert_eq!(info_dlg.kind, ScreenKind::Consult);
    assert_eq!(info_dlg.cues, vec!["特別指導終了確認".to_string()]);
    let cs_dlg = parse_consult_shop(&dialog_header, &cat, None, 0, 0);
    assert!(cs_dlg.is_exit_confirm);
    assert_eq!(cs_dlg.confirm_el.as_ref().map(|c| c.text.as_str()), Some("終了する"));

    // Dimmed `…終了確認` modal headers must never match as consult exit buttons.
    let headers_only = vec![
        el_state("button", "特別指導終了確認", 0.037, 0.708, 0.767, 0.049, "dim"),
        el_state("button", "相談終了確認", 0.037, 0.588, 0.767, 0.049, "dim"),
    ];
    assert!(find_consult_exit(&headers_only, &["相談を終了", "相談終了", "終了", "戻る"]).is_none());
}

#[test]
fn test_katsudo_shikyu_center_gift_banner_never_targets_top_header() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    let live_supply = vec![
        el_state("button", "300 審查基準", 0.735, 0.019, 0.224, 0.108, "secondary"),
        el("text", "活動支給", 0.094, 0.028, 0.120, 0.021),
        el("text", "35/36", 0.452, 0.040, 0.161, 0.031),
        el("text", "590", 0.509, 0.071, 0.102, 0.034),
        el("text", "Pドリンク獲得", 0.306, 0.553, 0.382, 0.042),
        el("tile", "ミックススムージー", 0.181, 0.929, 0.067, 0.044),
    ];
    let info = inspect_produce_screen(&live_supply, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.cues, vec!["活動支給".to_string()]);
    let target = info
        .supply_gift_target
        .expect("expected center Pドリンク獲得 banner target");
    assert_eq!(target.text, "Pドリンク獲得");
    assert!(target.point[1] >= 0.15);
    assert!((target.point[0] - 0.497).abs() < 1e-3);
    assert!((target.point[1] - 0.574).abs() < 1e-3);

    // Without a center banner, supply_gift_target must be None (never the top-left cy < 0.15 header).
    let no_banner = vec![
        el_state("button", "300 審查基準", 0.735, 0.019, 0.224, 0.108, "secondary"),
        el("text", "活動支給", 0.094, 0.028, 0.120, 0.021),
        el("text", "35/36", 0.452, 0.040, 0.161, 0.031),
        el("text", "590", 0.509, 0.071, 0.102, 0.034),
    ];
    let info_nb = inspect_produce_screen(&no_banner, &cat, opts);
    assert_eq!(info_nb.kind, ScreenKind::PopupReward);
    assert!(info_nb.supply_gift_target.is_none());

    // Header-band banner text (`cy < 0.15`) and `受け取らない` must also be excluded.
    let top_header_only = vec![
        el("text", "Pドリンク獲得", 0.08, 0.03, 0.30, 0.04),
        el("text", "受け取らない", 0.35, 0.60, 0.30, 0.04),
    ];
    assert!(find_supply_gift_target(&top_header_only).is_none());
}

#[test]
fn test_bare_home_missing_produce_btn_and_oshigoto_subscreen_never_popup_reward() {
    let cat = sample_catalog();

    // Live regression: bare Home where `プロデュース中` was missed by OCR on one frame, while
    // `親愛度`, `プレゼント`, `ミッション`, `活動費`, `お仕事`, `完了`, `アイドル`, `コンテスト`
    // are visible. Must classify as `lobby`, NEVER `popup_reward` (`親愛度`)!
    let bare_home_no_produce = vec![
        el("button", "B 100/100", 0.415, 0.023, 0.269, 0.029),
        el("icon", "親爱度", 0.048, 0.327, 0.096, 0.075),
        el("icon", "プレゼント", 0.832, 0.327, 0.143, 0.075),
        el("icon", "ミッション", 0.837, 0.418, 0.133, 0.076),
        el("button", "完了", 0.048, 0.542, 0.098, 0.019),
        el("text", "活動費", 0.044, 0.469, 0.098, 0.025),
        el("text", "お仕事", 0.046, 0.560, 0.104, 0.025),
        el("text", "アイドル", 0.248, 0.900, 0.124, 0.040),
        el("text", "コンテスト", 0.615, 0.898, 0.150, 0.043),
    ];
    let info_home = inspect_produce_screen(&bare_home_no_produce, &cat, InspectOptions::default());
    assert_eq!(info_home.kind, ScreenKind::Lobby);
    assert!(!info_home.dangerous);

    let info_home_post = inspect_produce_screen(
        &bare_home_no_produce,
        &cat,
        InspectOptions {
            post_produce: true,
            in_consult: false,
        },
    );
    assert_eq!(info_home_post.kind, ScreenKind::Lobby);

    // `お仕事` sub-screen (top-left `お仕事` header y < 0.10 + `home`/`back` bottom nav)
    // must classify as `unknown` (NEVER `popup_reward` even if `親愛度`/`完了` appear).
    let oshigoto_subscreen = vec![
        el("text", "お仕事", 0.050, 0.025, 0.180, 0.035),
        el("text", "親愛度", 0.120, 0.380, 0.160, 0.030),
        el("button", "完了", 0.650, 0.520, 0.220, 0.050),
        el("icon", "home", 0.082, 0.925, 0.078, 0.046),
        el("icon", "back", 0.374, 0.925, 0.082, 0.046),
    ];
    let info_work = inspect_produce_screen(&oshigoto_subscreen, &cat, InspectOptions::default());
    assert_eq!(info_work.kind, ScreenKind::Unknown);
    assert!(!info_work.dangerous);

    // Genuine post-produce `親愛度` banner (no Home widgets/nav, no `お仕事` header) still -> PopupReward.
    let real_affection_banner = vec![
        el("text", "親愛度 Lv.8 → Lv.9", 0.20, 0.42, 0.60, 0.05),
        el("button", "次へ", 0.35, 0.86, 0.30, 0.06),
    ];
    let info_aff = inspect_produce_screen(&real_affection_banner, &cat, InspectOptions::default());
    assert_eq!(info_aff.kind, ScreenKind::PopupReward);
    assert!(info_aff.cues.contains(&"親愛度".to_string()));
}

#[test]
fn test_week15_live_nemuke_card_popup_and_ocr_icon_prefix_variant() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact live Week 15 `眠気` reveal overlay (dialogue mentions `授業` and card box is split
    // into `レッスン中1回` + `眠気` secondary buttons paired with a centered starburst tile).
    let live_w15 = vec![
        el_state("button", "授業", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.735, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "眠気", 0.370, 0.606, 0.261, 0.027, "dim"),
        el_state("button", "レッスン中1回", 0.102, 0.658, 0.294, 0.092, "secondary"),
        el_state("button", "眠気", 0.396, 0.658, 0.504, 0.092, "secondary"),
        el("text", "36/36", 0.450, 0.050, 0.152, 0.029),
        el("text", "400", 0.511, 0.083, 0.102, 0.030),
        el("text", "日本の授業って", 0.104, 0.762, 0.267, 0.028),
        el("text", "こういうのも聞かれるんだなあ……。", 0.100, 0.786, 0.631, 0.040),
        el("tile", "", 0.367, 0.438, 0.270, 0.171),
    ];
    assert!(parse_event_choices(&live_w15).choices.is_empty());
    let info = inspect_produce_screen(&live_w15, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.contains(&"card_popup".to_string()));
    assert_eq!(info.acquired_card.as_deref(), Some("眠気"));

    // Alternate frame where RapidOCR reads the trouble icon before `眠気` as `因眠気`,
    // even without the upper `dim` label or subtitle dialogue below.
    let live_w15_ocr_prefix = vec![
        el_state("button", "授業", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.735, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "レッスン中1回", 0.102, 0.658, 0.294, 0.092, "secondary"),
        el_state("button", "因眠気", 0.396, 0.658, 0.504, 0.092, "secondary"),
        el("text", "36/36", 0.450, 0.050, 0.152, 0.029),
        el("text", "400", 0.511, 0.083, 0.102, 0.030),
        el("tile", "", 0.367, 0.438, 0.270, 0.171),
    ];
    assert!(parse_event_choices(&live_w15_ocr_prefix).choices.is_empty());
    let info_prefix = inspect_produce_screen(&live_w15_ocr_prefix, &cat, opts);
    assert_eq!(info_prefix.kind, ScreenKind::PopupReward);
    assert!(info_prefix.cues.contains(&"card_popup".to_string()));
    assert_eq!(info_prefix.acquired_card.as_deref(), Some("眠気"));

    // Empty catalog fallback still resolves `因眠気` -> `眠気`.
    let empty_cat = ScreenCatalog::from_names(&[], &[], &[]);
    let info_empty_cat = inspect_produce_screen(&live_w15_ocr_prefix, &empty_cat, opts);
    assert_eq!(info_empty_cat.kind, ScreenKind::PopupReward);
    assert_eq!(info_empty_cat.acquired_card.as_deref(), Some("眠気"));

    // Real `event_choice` screens must NEVER be stolen by `card_popup`.
    let real_event_choices = vec![
        el_state("button", "授業", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.735, 0.029, 0.222, 0.092, "secondary"),
        el("text", "36/36", 0.450, 0.050, 0.152, 0.029),
        el_state("button", "楽しい戦国時代を", 0.10, 0.50, 0.80, 0.06, "secondary"),
        el_state("button", "携帯電話投げ", 0.10, 0.59, 0.80, 0.06, "secondary"),
        el_state("button", "水分補給もお忘れなく", 0.10, 0.68, 0.80, 0.06, "secondary"),
    ];
    let ev = parse_event_choices(&real_event_choices);
    assert_eq!(ev.choices.len(), 3);
    assert_eq!(
        classify_produce_screen(&real_event_choices, &cat, opts),
        ScreenKind::EventChoice
    );
}

#[test]
fn test_change_pick_clipped_ocr_headers_and_bottom_button() {
    let mut cat = sample_catalog();
    cat = cat.with_card_names(&[
        "無自覚チャーム".to_string(),
        "花萌ゆ季節".to_string(),
        "タイミングの基本".to_string(),
        "タイミングの基本+".to_string(),
        "ステップの基本".to_string(),
    ]);
    let opts = InspectOptions::default();

    // Exact live Week 2 OCR that fell through to `unknown`:
    // clipped top-left `二 チェン` header + `スキルカードが選択されていません` + deck tiles,
    // with the dimmed bottom `チェンジ` button missed by OCR.
    let live_week2 = vec![
        el_state("button", "二 チェン", 0.0, 0.022, 0.396, 0.044, "secondary"),
        el("text", "スキルカードが選択されていません", 0.23, 0.17, 0.54, 0.02),
        el("text", "をよく見ていますね", 0.18, 0.21, 0.40, 0.02),
        el("tile", "無自覚チャーム", 0.11, 0.35, 0.18, 0.10),
        el("tile", "花萌ゆ季節", 0.34, 0.35, 0.18, 0.10),
    ];
    let info = inspect_produce_screen(&live_week2, &cat, opts);
    assert_eq!(info.kind, ScreenKind::ChangePick);
    assert_eq!(info.kind.as_str(), "change_pick");

    let dp = parse_deck_picker(&live_week2, &cat, "change_pick");
    assert_eq!(dp.selected_name, None);
    assert_eq!(dp.selected_base_name, None);
    assert!(!dp.confirm_enabled);
    assert!(dp.confirm_el.is_none());
    assert_eq!(dp.selectable_candidates.len(), 2);

    // Other clipped/variant headers (`チェン`, `チエンジ`, `チエン`) also classify as `change_pick`.
    for hdr in ["チェン", "チエンジ", "チエン"] {
        let items = vec![
            el_state("button", hdr, 0.0, 0.022, 0.396, 0.044, "secondary"),
            el("tile", "タイミングの基本", 0.31, 0.42, 0.16, 0.09),
        ];
        assert_eq!(
            classify_produce_screen(&items, &cat, opts),
            ScreenKind::ChangePick,
            "header {hdr:?} should classify as change_pick"
        );
    }

    // Step 2: once a card is selected, a clipped primary bottom button (`チェン` / `チエンジ`)
    // is still parsed as the active confirm button.
    for btn_label in ["チェン", "チエンジ", "チエン"] {
        let selected_items = vec![
            el_state("button", "二 チェン", 0.0, 0.022, 0.396, 0.044, "secondary"),
            el("text", "タイミングの基本+", 0.35, 0.14, 0.30, 0.03),
            el("tile", "タイミングの基本", 0.31, 0.42, 0.16, 0.09),
            el("tile", "ステップの基本", 0.52, 0.31, 0.16, 0.09),
            el_state("button", btn_label, 0.32, 0.87, 0.35, 0.06, "primary"),
        ];
        assert_eq!(
            classify_produce_screen(&selected_items, &cat, opts),
            ScreenKind::ChangePick
        );
        let dp_sel = parse_deck_picker(&selected_items, &cat, "change_pick");
        assert_eq!(dp_sel.selected_name.as_deref(), Some("タイミングの基本+"));
        assert_eq!(dp_sel.selected_base_name.as_deref(), Some("タイミングの基本"));
        assert!(dp_sel.confirm_enabled);
        assert_eq!(
            dp_sel.confirm_el.as_ref().map(|c| c.text.as_str()),
            Some(btn_label)
        );
    }

    // Consult context (`in_consult: true` or top-left `相談`) must NOT classify as `change_pick`.
    let consult_opts = InspectOptions {
        post_produce: false,
        in_consult: true,
    };
    assert_ne!(
        classify_produce_screen(&live_week2, &cat, consult_opts),
        ScreenKind::ChangePick
    );
}

#[test]
fn test_lesson_target_score_rejects_stamina_fractions_and_percentages() {
    // Live Run #3 Week 4 / Week 7: RapidOCR missed the clear target number next to `クリア`,
    // leaving stamina (`36/36` / `31/36`) or percentages (`31.4%`) right after `クリア`.
    for bad_token in ["36/36", "31/36", "36／36", "31.4%", "50%", "50％"] {
        let items = vec![
            el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
            el("text", "クリア", 0.38, 0.04, 0.14, 0.04),
            el("text", bad_token, 0.54, 0.04, 0.14, 0.04),
            el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
        ];
        let hud = parse_battle_hud(&items);
        assert_eq!(
            hud.clear_score, None,
            "stamina/percent token {bad_token:?} must not parse as clear_score"
        );
        assert_eq!(hud.perfect_score, None);
    }

    // Reverse/prefix form with a stamina fraction must also be rejected.
    let prefix_stamina = vec![
        el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
        el("text", "36/36 CLEARで", 0.35, 0.05, 0.30, 0.04),
        el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
    ];
    assert_eq!(parse_battle_hud(&prefix_stamina).clear_score, None);

    // Real lesson clear / perfect targets continue to parse accurately.
    let real_jp = vec![
        el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
        el("text", "クリア目標 60", 0.35, 0.05, 0.25, 0.04),
        el("text", "パーフェクト目標 160", 0.35, 0.10, 0.30, 0.04),
        el("text", "36/36", 0.45, 0.15, 0.14, 0.03),
        el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
    ];
    let hud_jp = parse_battle_hud(&real_jp);
    assert_eq!(hud_jp.clear_score, Some(60.0));
    assert_eq!(hud_jp.perfect_score, Some(160.0));

    let real_en = vec![
        el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
        el("text", "CLEARで 85", 0.35, 0.05, 0.25, 0.04),
        el("text", "PERFECT 210", 0.35, 0.10, 0.25, 0.04),
        el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
    ];
    let hud_en = parse_battle_hud(&real_en);
    assert_eq!(hud_en.clear_score, Some(85.0));
    assert_eq!(hud_en.perfect_score, Some(210.0));

    // When `クリア 36/36` appears before a real `CLEARで 85`, the rejected fraction
    // does not prevent parsing the real target later in the HUD.
    let mixed = vec![
        el("text", "残りターン 8", 0.05, 0.04, 0.25, 0.04),
        el("text", "クリア", 0.28, 0.04, 0.10, 0.04),
        el("text", "36/36", 0.40, 0.04, 0.14, 0.04),
        el("text", "CLEARで 85", 0.56, 0.04, 0.20, 0.04),
        el("button", "SKIP", 0.84, 0.58, 0.12, 0.05),
    ];
    let hud_mixed = parse_battle_hud(&mixed);
    assert_eq!(hud_mixed.clear_score, Some(85.0));
}

#[test]
fn test_post_consult_card_change_reveal_popup_and_non_regression() {
    let mut cat = sample_catalog();
    cat = cat.with_card_names(&[
        "思考の基本".to_string(),
        "思考の基本+".to_string(),
        "ひと呼吸".to_string(),
        "ひと呼吸+".to_string(),
        "タイミングの基本".to_string(),
        "ステップの基本".to_string(),
    ]);
    let opts = InspectOptions::default();

    // Exact live Run #3 Week 8 post-consult card-change reveal popup:
    // `思考の基本+をひと呼吸+にチェジ` + `ました` split across two lines.
    let live_w8_change_reveal = vec![
        el_state("button", "2週 中間まで", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "300 審查基准", 0.733, 0.029, 0.222, 0.092, "secondary"),
        el("text", "36/36", 0.448, 0.050, 0.152, 0.030),
        el("text", "285", 0.507, 0.083, 0.102, 0.030),
        el_state(
            "button",
            "ひと呼吸+ 重複不可レスン中1回 好調4ター 集中+5",
            0.100,
            0.320,
            0.800,
            0.102,
            "secondary",
        ),
        el_state("button", "戻す", 0.757, 0.348, 0.120, 0.040, "dim"),
        el("text", "M", 0.353, 0.585, 0.040, 0.030),
        el_state("button", "ひと呼吸+", 0.370, 0.606, 0.260, 0.040, "secondary"),
        el("text", "思考の基本+をひと呼吸+にチェジ", 0.146, 0.757, 0.680, 0.030),
        el("text", "ました", 0.148, 0.789, 0.150, 0.030),
    ];
    let info = inspect_produce_screen(&live_w8_change_reveal, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.acquired_card.as_deref(), Some("ひと呼吸+"));

    // Must still classify as PopupReward when caller has `in_consult: true` right after consult.
    let info_consult = inspect_produce_screen(
        &live_w8_change_reveal,
        &cat,
        InspectOptions {
            post_produce: false,
            in_consult: true,
        },
    );
    assert_eq!(info_consult.kind, ScreenKind::PopupReward);
    assert_eq!(info_consult.acquired_card.as_deref(), Some("ひと呼吸+"));

    // OCR variants (`にチェンジ` / `にチエンジ`) and delete announcements (`を削除しました` / split).
    for (line1, line2, expected_card) in [
        ("思考の基本+をひと呼吸+にチェンジ", "しました", Some("ひと呼吸+")),
        ("思考の基本+をひと呼吸+にチエンジ", "ました", Some("ひと呼吸+")),
        ("思考の基本を削除しました", "", None),
        ("思考の基本を削除", "しました", None),
    ] {
        let mut items = vec![
            el_state("button", "2週 中間まで", 0.044, 0.029, 0.222, 0.092, "secondary"),
            el("text", "36/36", 0.448, 0.050, 0.152, 0.030),
            el("text", line1, 0.146, 0.757, 0.680, 0.030),
        ];
        if !line2.is_empty() {
            items.push(el("text", line2, 0.148, 0.789, 0.150, 0.030));
        }
        let res = inspect_produce_screen(&items, &cat, opts);
        assert_eq!(
            res.kind,
            ScreenKind::PopupReward,
            "announcement {line1:?} + {line2:?} should classify as PopupReward"
        );
        assert_eq!(res.acquired_card.as_deref(), expected_card);
    }

    // Actual event choice offering `スキルカードをチェンジ` (without `...を...にチェ...ました`)
    // must still classify as EventChoice!
    let event_change_offer = vec![
        el_state("button", "早送り", 0.66, 0.04, 0.14, 0.04, "secondary"),
        el_state("button", "スキップ", 0.82, 0.04, 0.14, 0.04, "secondary"),
        el_state("button", "スキルカードをチェンジ", 0.10, 0.52, 0.80, 0.06, "secondary"),
        el_state("button", "スキルカードを強化", 0.10, 0.62, 0.80, 0.06, "secondary"),
    ];
    assert_eq!(
        classify_produce_screen(&event_change_offer, &cat, opts),
        ScreenKind::EventChoice
    );
    assert_eq!(parse_event_choices(&event_change_offer).choices.len(), 2);

    // Actual `change_pick` picker (`スキルカードチェンジ` + deck grid) must still classify as ChangePick!
    let change_picker = vec![
        el_state("button", "スキルカードチェンジ", 0.02, 0.02, 0.40, 0.04, "secondary"),
        el("text", "スキルカードが選択されていません", 0.23, 0.17, 0.54, 0.02),
        el("tile", "タイミングの基本", 0.31, 0.42, 0.16, 0.09),
        el("tile", "ステップの基本", 0.52, 0.42, 0.16, 0.09),
        el_state("button", "チェンジ", 0.32, 0.87, 0.35, 0.06, "dim"),
    ];
    assert_eq!(
        classify_produce_screen(&change_picker, &cat, opts),
        ScreenKind::ChangePick
    );
}

#[test]
fn test_memory_reveal_ability_rows_excluded_from_event_choices() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // End-of-produce MEMORY 生成 reveal before bottom `TAP` appears:
    // ability rows (`【センス専用】` / `【ロジック専用】` / `【アノマリー専用】` / `パラメータボーナス`)
    // must NOT be parsed as event choices or classified as `EventChoice`.
    let memory_reveal_pre_tap = vec![
        el("text", "MEMORY", 0.35, 0.10, 0.30, 0.05),
        el_state(
            "button",
            "【センス専用】レッスン開始時、好調+3",
            0.10,
            0.52,
            0.80,
            0.05,
            "secondary",
        ),
        el_state(
            "button",
            "パラメータボーナス +4.5%",
            0.10,
            0.60,
            0.80,
            0.05,
            "secondary",
        ),
        el_state(
            "button",
            "【ロジック専用】初期ボーカル+15",
            0.10,
            0.68,
            0.80,
            0.05,
            "secondary",
        ),
        el_state(
            "button",
            "【アノマリー専用】初期体力+4",
            0.10,
            0.75,
            0.80,
            0.05,
            "secondary",
        ),
    ];
    let ev = parse_event_choices(&memory_reveal_pre_tap);
    assert!(
        ev.choices.is_empty(),
        "memory ability rows must not be parsed as event choices: {:?}",
        ev.choices
    );
    let info = inspect_produce_screen(&memory_reveal_pre_tap, &cat, opts);
    assert_ne!(info.kind, ScreenKind::EventChoice);
}

fn desc_catalog() -> ScreenCatalog {
    let cards: Vec<String> = [
        "一発勝負",
        "一発勝負+",
        "アピールの基本",
        "アピールの基本+",
        "国民的アイドル",
        "国民的アイドル+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let drinks: Vec<String> = [
        "ブーストエキス",
        "初星ホエイプロテイン",
        "烏龍茶",
        "ミックススムージー",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let items: Vec<String> = [
        "ばくおんライオン",
        "ばくおんライオン+",
        "美鈴からの贈り物",
    ]
    .into_iter()
    .map(String::from)
    .collect();

    ScreenCatalog::from_names(&cards, &drinks, &items)
        .with_card_descs([
            (
                "一発勝負".to_string(),
                vec![
                    "集中+7",
                    "スキルカード使用数追加+1",
                    "スキルカードを引く",
                    "眠気を山札のランダムな位置に生成",
                ],
            ),
            (
                "一発勝負+".to_string(),
                vec![
                    "集中+8",
                    "スキルカード使用数追加+1",
                    "スキルカードを引く",
                    "眠気を山札のランダムな位置に生成",
                ],
            ),
            ("アピールの基本".to_string(), vec!["パラメータ+9"]),
            ("アピールの基本+".to_string(), vec!["パラメータ+14"]),
            (
                "国民的アイドル".to_string(),
                vec!["次に使用するスキルカードの効果を追加で発動", "スキルカード使用数追加+1"],
            ),
            (
                "国民的アイドル+".to_string(),
                vec![
                    "消費体力削減1ターン",
                    "次に使用するスキルカードの効果を追加で発動",
                    "スキルカード使用数追加+1",
                ],
            ),
        ])
        .with_drink_descs([
            ("烏龍茶".to_string(), vec!["元気+7"]),
            (
                "ミックススムージー".to_string(),
                vec!["手札をすべて入れ替える", "体力回復2"],
            ),
            (
                "初星ホエイプロテイン".to_string(),
                vec!["元気+5", "スキルカード使用数追加+1"],
            ),
        ])
        .with_item_descs([
            (
                "ばくおんライオン".to_string(),
                vec!["ターン開始時、好調状態の場合、", "パラメータ+6", "（レッスン内1回）"],
            ),
            (
                "ばくおんライオン+".to_string(),
                vec!["ターン開始時、好調状態の場合、", "パラメータ+11", "（レッスン内1回）"],
            ),
            (
                "美鈴からの贈り物".to_string(),
                vec!["ボーカルSPレッスン終了時、ボーカルが400以上の場合、", "ランダムなスキルカードを強化"],
            ),
        ])
}

#[test]
fn test_clipped_title_and_desc_disambiguates_base_vs_plus() {
    let cat = desc_catalog();

    // Clipped prefix `発勝負` + `一発勝負+` description (`集中+8`) -> resolves `一発勝負+`.
    let plus_preview = vec![
        el("text", "スキルカード選択", 0.05, 0.04, 0.35, 0.04),
        el("text", "発勝負", 0.30, 0.14, 0.35, 0.04),
        el(
            "text",
            "集中+8 スキルカード使用数追加+1 スキルカードを引く 眠気を山札のランダムな位置に生成",
            0.25,
            0.21,
            0.68,
            0.06,
        ),
        el_state("button", "獲得する", 0.35, 0.85, 0.30, 0.06, "primary"),
    ];
    let parsed_plus = parse_card_offers(&plus_preview, &cat);
    assert_eq!(parsed_plus.selected_name.as_deref(), Some("一発勝負+"));

    // Clipped prefix `発勝負` + `一発勝負` base description (`集中+7`) -> resolves `一発勝負`.
    let base_preview = vec![
        el("text", "スキルカード選択", 0.05, 0.04, 0.35, 0.04),
        el("text", "発勝負", 0.30, 0.14, 0.35, 0.04),
        el(
            "text",
            "集中+7 スキルカード使用数追加+1 スキルカードを引く 眠気を山札のランダムな位置に生成",
            0.25,
            0.21,
            0.68,
            0.06,
        ),
        el_state("button", "獲得する", 0.35, 0.85, 0.30, 0.06, "primary"),
    ];
    let parsed_base = parse_card_offers(&base_preview, &cat);
    assert_eq!(parsed_base.selected_name.as_deref(), Some("一発勝負"));
}

#[test]
fn test_dropped_plus_suffix_disambiguated_by_desc_across_parsers() {
    let cat = desc_catalog();

    // Exact base title OCR `一発勝負` (dropped `+`) with upgraded description (`集中+8`) in deck picker.
    let deck_picker = vec![
        el("text", "スキルカードチェンジ", 0.05, 0.04, 0.40, 0.04),
        el("text", "一発勝負", 0.30, 0.14, 0.35, 0.04),
        el(
            "text",
            "集中+8 スキルカード使用数追加+1 スキルカードを引く 眠気を山札のランダムな位置に生成",
            0.25,
            0.21,
            0.68,
            0.06,
        ),
        el("text", "アピールの基本", 0.12, 0.48, 0.24, 0.04),
        el_state("button", "チェンジする", 0.35, 0.85, 0.30, 0.06, "primary"),
    ];
    let dp = parse_deck_picker(&deck_picker, &cat, "change_pick");
    assert_eq!(dp.selected_name.as_deref(), Some("一発勝負+"));

    // Exact clean title `アピールの基本` with base description (`パラメータ+9`) must NOT remap to `+` or another card.
    let consult = vec![
        el("text", "相談", 0.05, 0.04, 0.20, 0.04),
        el("text", "アピールの基本", 0.30, 0.13, 0.35, 0.04),
        el("text", "パラメータ+9", 0.30, 0.20, 0.40, 0.04),
        el("button", "相談を終了", 0.10, 0.88, 0.25, 0.06),
    ];
    let shop = parse_consult_shop(&consult, &cat, None, 0, 0);
    assert_eq!(shop.selected_name.as_deref(), Some("アピールの基本"));

    // Popup reward single card reveal with dropped `+` (`アピールの基本` + `パラメータ+14`) -> `アピールの基本+`.
    let popup_card = vec![
        el("button", "中間まで 9 週", 0.04, 0.03, 0.22, 0.09),
        el("button", "300 審査基準", 0.74, 0.03, 0.22, 0.09),
        el("text", "36/36", 0.45, 0.05, 0.15, 0.03),
        el("tile", "", 0.34, 0.42, 0.32, 0.21),
        el("text", "NEW", 0.10, 0.63, 0.11, 0.03),
        el("text", "アピールの基本", 0.35, 0.62, 0.30, 0.04),
        el("text", "パラメータ+14", 0.12, 0.70, 0.76, 0.05),
    ];
    let info = inspect_produce_screen(&popup_card, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.acquired_card.as_deref(), Some("アピールの基本+"));
}

#[test]
fn test_drink_and_pitem_description_assisted_matching() {
    let cat = desc_catalog();

    // Clipped drink title `スムージー` + `ミックススムージー` description in drink_pick preview.
    let drink_pick = vec![
        el("text", "受け取るPドリンクを選択してください", 0.10, 0.26, 0.80, 0.04),
        el("text", "スムージー", 0.30, 0.38, 0.40, 0.04),
        el("text", "手札をすべて入れ替える 体力回復2", 0.20, 0.45, 0.60, 0.05),
        el_state("button", "受け取る", 0.35, 0.85, 0.30, 0.06, "primary"),
    ];
    let offers = parse_drink_offers(&drink_pick, &cat);
    assert_eq!(offers.selected_name.as_deref(), Some("ミックススムージー"));

    // P-item popup reward with dropped `+` (`ばくおんライオン` + `パラメータ+11`) -> `ばくおんライオン+`.
    let pitem_popup = vec![
        el("button", "中間まで 9 週", 0.04, 0.03, 0.22, 0.09),
        el("button", "ばくおんライオン", 0.25, 0.64, 0.50, 0.05),
        el("text", "ターン開始時、好調状態の場合、", 0.12, 0.71, 0.75, 0.03),
        el("text", "パラメータ+11（レッスン内1回）", 0.12, 0.76, 0.75, 0.03),
    ];
    let info = inspect_produce_screen(&pitem_popup, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.acquired_item.as_deref(), Some("ばくおんライオン+"));
}

#[test]
fn test_data_update_modal_not_classified_as_event_choice() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    let modal_clean = vec![
        el("dialog", "データ更新", 0.10, 0.25, 0.80, 0.45),
        el("text", "データ更新があります。タイトル画面に戻ります。", 0.15, 0.44, 0.70, 0.06),
        el_state("button", "× タイトルへ", 0.30, 0.62, 0.40, 0.06, "primary"),
    ];
    let info_clean = inspect_produce_screen(&modal_clean, &cat, opts);
    assert_eq!(info_clean.kind, ScreenKind::Unknown);
    assert_ne!(info_clean.kind, ScreenKind::EventChoice);
    assert!(info_clean.cues.iter().any(|c| c == "データ更新"));

    // OCR-garbled variant (`デタ更新があります。` + `× タイトルへ`) without `dialog` wrapper.
    let modal_ocr = vec![
        el("text", "デタ更新があります。", 0.20, 0.45, 0.60, 0.05),
        el_state("button", "× タイトルへ", 0.30, 0.62, 0.40, 0.06, "secondary"),
    ];
    let info_ocr = inspect_produce_screen(&modal_ocr, &cat, opts);
    assert_eq!(info_ocr.kind, ScreenKind::Unknown);
    assert_ne!(info_ocr.kind, ScreenKind::EventChoice);
    assert!(info_ocr.cues.iter().any(|c| c == "データ更新"));
}

#[test]
fn test_hif_and_nia_scenario_carousel_classified_as_scenario_select_not_lobby() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Live Android ADB capture of the H.I.F (`初星アイドルフェスティバル`) Produce scenario carousel:
    // top-left `プロデュース` header + `初星アイドル` (containing `アイドル`) must NEVER classify
    // as `ScreenKind::Lobby`!
    let live_hif = vec![
        el_state("button", "プロデュース", 0.0, 0.0729, 0.3741, 0.0417, "dim"),
        el_state("button", "B", 0.4204, 0.0729, 0.0796, 0.0271, "dim"),
        el_state("button", "遊び方", 0.8167, 0.2292, 0.1315, 0.0281, "dim"),
        el("icon", "初星アイドル", 0.5148, 0.2771, 0.2259, 0.0979),
        el("icon", "フェステイ", 0.5185, 0.3083, 0.1704, 0.0979),
        el("icon", "H.I.F", 0.0611, 0.5677, 0.1296, 0.0719),
        el_state("button", "イベントモード OFF", 0.363, 0.601, 0.3426, 0.0312, "dim"),
        el("icon", "ーナス", 0.0796, 0.5729, 0.1296, 0.0802),
        el_state("button", "20 選抜試験", 0.1222, 0.6813, 0.2852, 0.0833, "primary"),
        el_state("button", "20 本戦", 0.5926, 0.6813, 0.287, 0.0833, "primary"),
        el("text", "ロテュースセ", 0.7241, 0.1437, 0.1593, 0.0281),
        el("text", "HATSUBOSHI IDOLFESTIVAL", 0.5148, 0.4031, 0.2519, 0.0187),
        el("text", "スキルカードP評価ランク", 0.1556, 0.8698, 0.2574, 0.0177),
    ];
    let info_hif = inspect_produce_screen(&live_hif, &cat, opts);
    assert_eq!(info_hif.kind, ScreenKind::ScenarioSelect);
    assert_ne!(info_hif.kind, ScreenKind::Lobby);
    assert!(!info_hif.dangerous);
    assert!(info_hif.cues.iter().any(|c| c == "H.I.F"));

    // N.I.A (`NEXT IDOL AUDITION`) scenario carousel must also classify as `ScenarioSelect`.
    let nia_carousel = vec![
        el_state("button", "プロデュース", 0.0, 0.0729, 0.3741, 0.0417, "dim"),
        el_state("button", "遊び方", 0.8167, 0.2292, 0.1315, 0.0281, "dim"),
        el("text", "N.I.A", 0.38, 0.28, 0.24, 0.08),
        el("text", "NEXT IDOL AUDITION", 0.25, 0.40, 0.50, 0.03),
        el_state("button", "イベントモード OFF", 0.363, 0.601, 0.3426, 0.0312, "dim"),
        el_state("button", "プロ PRO 20", 0.15, 0.68, 0.30, 0.08, "primary"),
        el_state("button", "マスター MASTER 20", 0.55, 0.68, 0.30, 0.08, "primary"),
    ];
    let info_nia = inspect_produce_screen(&nia_carousel, &cat, opts);
    assert_eq!(info_nia.kind, ScreenKind::ScenarioSelect);
    assert_ne!(info_nia.kind, ScreenKind::Lobby);
    assert!(info_nia.cues.iter().any(|c| c == "N.I.A"));
}

#[test]
fn test_pitem_3pick_desc_clauses_not_misclassified_as_card_pick() {
    // Regression: post-midterm P-item 3-pick (`はつぼしメダル(橙)` with description lines
    // `レッスン開始時、スド（R以上）が` / `21枚以上の場合、` / `好調5ターン`) must NOT
    // match `21枚以上の場合、` against card `始まりの合図` (`["好調5ターン"]`) via
    // description-assisted matching, and must preserve `はつぼしメダル(橙)` as `selected_name`.
    let cat = ScreenCatalog::from_names(
        &["始まりの合図".to_string(), "始まりの合図+".to_string()],
        &[],
        &["はつぼしメダル（橙）".to_string()],
    )
    .with_card_descs([
        ("始まりの合図".to_string(), vec!["好調5ターン"]),
        ("始まりの合図+".to_string(), vec!["好調7ターン"]),
    ])
    .with_item_descs([(
        "はつぼしメダル（橙）".to_string(),
        vec![
            "レッスン開始時、スキルカード（R以上）が21枚以上の場合、",
            "好調5ターン",
            "名前に「基本」を含むスキルカードを除外に移動",
        ],
    )]);

    let pitem_selected = vec![
        el_state("button", "中間試験 888", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "受け取る", 0.324, 0.826, 0.354, 0.059, "primary"),
        el("text", "3/36", 0.463, 0.050, 0.126, 0.030),
        el("text", "10", 0.539, 0.083, 0.070, 0.029),
        el("text", "はつぼしメダル(橙)", 0.298, 0.389, 0.385, 0.028),
        el("text", "レッスン開始時、スド（R以上）が", 0.157, 0.430, 0.668, 0.028),
        el("text", "21枚以上の場合、", 0.152, 0.458, 0.272, 0.029),
        el("text", "好調5ターン", 0.285, 0.488, 0.202, 0.025),
    ];

    let card_offers = parse_card_offers(&pitem_selected, &cat);
    assert!(card_offers.candidates.is_empty());
    assert_eq!(card_offers.selected_name, None);

    let info = inspect_produce_screen(&pitem_selected, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::DrinkPick);

    let drink_offers = parse_drink_offers(&pitem_selected, &cat);
    assert!(drink_offers.is_pitem);
    assert_eq!(
        drink_offers.selected_name.as_deref(),
        Some("はつぼしメダル(橙)")
    );
}

#[test]
fn test_android_katsudo_pdrink_banner_and_ocr_flicker_variants() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact live Android ADB `/api/scene` from Week 3 `活動支給` `Pドリンク獲得` reveal banner.
    let live_android = vec![
        el_state("button", "300 審查基準", 0.6278, 0.0688, 0.3056, 0.0875, "secondary"),
        el("text", "活動支給", 0.1148, 0.0760, 0.1148, 0.0219),
        el("text", "31/36", 0.4500, 0.0823, 0.1481, 0.0396),
        el("text", "Y", 0.1481, 0.1031, 0.0519, 0.0375),
        el("text", "3601", 0.5056, 0.1198, 0.1481, 0.0281),
        el("text", "Pドリンク獲得", 0.3130, 0.5500, 0.3685, 0.0406),
        el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
    ];
    let info = inspect_produce_screen(&live_android, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.cues, vec!["活動支給".to_string()]);
    let target = info
        .supply_gift_target
        .expect("expected Pドリンク獲得 target");
    assert_eq!(target.text, "Pドリンク獲得");
    assert!((target.point[0] - 0.49725).abs() < 1e-3);
    assert!((target.point[1] - 0.5703).abs() < 1e-3);

    // Variant 1: `活動支給` top-left header missed by OCR (or non-活動支給 P-drink splash banner).
    let no_header: Vec<SceneItem> = live_android
        .iter()
        .filter(|e| e.text != "活動支給")
        .cloned()
        .collect();
    let info_nh = inspect_produce_screen(&no_header, &cat, opts);
    assert_eq!(info_nh.kind, ScreenKind::PopupReward);
    assert_eq!(info_nh.cues, vec!["Pドリンク獲得".to_string()]);
    assert_eq!(
        info_nh.supply_gift_target.as_ref().map(|t| t.text.as_str()),
        Some("Pドリンク獲得")
    );

    // Variant 2: `31/36` stamina missed by OCR.
    let no_stamina: Vec<SceneItem> = live_android
        .iter()
        .filter(|e| e.text != "31/36")
        .cloned()
        .collect();
    let info_ns = inspect_produce_screen(&no_stamina, &cat, opts);
    assert_eq!(info_ns.kind, ScreenKind::PopupReward);
    assert_eq!(info_ns.cues, vec!["活動支給".to_string()]);
    assert_eq!(
        info_ns.supply_gift_target.as_ref().map(|t| t.text.as_str()),
        Some("Pドリンク獲得")
    );

    // Variant 3: `300 審查基準` missed by OCR.
    let no_criteria: Vec<SceneItem> = live_android
        .iter()
        .filter(|e| !e.text.contains("審查基準"))
        .cloned()
        .collect();
    let info_nc = inspect_produce_screen(&no_criteria, &cat, opts);
    assert_eq!(info_nc.kind, ScreenKind::PopupReward);
    assert_eq!(info_nc.cues, vec!["活動支給".to_string()]);
    assert_eq!(
        info_nc.supply_gift_target.as_ref().map(|t| t.text.as_str()),
        Some("Pドリンク獲得")
    );

    // Variant 4: `Pドリンク獲得` banner boxed as `button` (and/or unlabeled gift-box `button`).
    let mut btn_banner = live_android.clone();
    btn_banner[5].kind = "button".to_string();
    btn_banner.push(el("button", "", 0.52, 0.72, 0.18, 0.10));
    let info_bb = inspect_produce_screen(&btn_banner, &cat, opts);
    assert_eq!(info_bb.kind, ScreenKind::PopupReward);
    assert_eq!(info_bb.cues, vec!["活動支給".to_string()]);
    assert_eq!(
        info_bb.supply_gift_target.as_ref().map(|t| t.text.as_str()),
        Some("Pドリンク獲得")
    );

    // Real P-drink picker with `Pドリンク獲得` header + drink choices + `スキップ` still classifies as DrinkPick.
    let real_picker = vec![
        el("dialog", "Pドリンク獲得", 0.10, 0.10, 0.80, 0.05),
        el("button", "ブーストエキス", 0.10, 0.45, 0.25, 0.05),
        el("button", "センブリソーダ", 0.40, 0.45, 0.25, 0.05),
        el("button", "スキップ", 0.40, 0.84, 0.25, 0.05),
    ];
    assert_eq!(
        inspect_produce_screen(&real_picker, &cat, opts).kind,
        ScreenKind::DrinkPick
    );
}

#[test]
fn retry_confirm_split_ocr_and_dropped_title_classifies_as_setup_modal() {
    let cat = desc_catalog();
    let opts = InspectOptions::default();

    let live_android = vec![
        el_state("button", "83%", 0.3907, 0.0104, 0.2185, 0.0406, "dim"),
        el_state("button", "再挑戦確認", 0.063, 0.6687, 0.8759, 0.0458, "dim"),
        el_state(
            "button",
            "本日あと1回無料",
            0.5593,
            0.8396,
            0.2667,
            0.0417,
            "primary",
        ),
        el_state("button", "X", 0.1463, 0.8823, 0.113, 0.0563, "secondary"),
        el_state("button", "終了", 0.2593, 0.8823, 0.2185, 0.0563, "secondary"),
        el_state("button", "再挑戦", 0.5185, 0.8823, 0.3352, 0.0583, "secondary"),
        el("text", "Le", 0.1019, 0.2844, 0.0852, 0.0375),
        el(
            "text",
            "再挑戦が可能ですが本当に終了しますか?",
            0.1,
            0.7531,
            0.6037,
            0.0208,
        ),
        el(
            "text",
            "プロデュス終了を選択した場合は失敗となります",
            0.1019,
            0.7781,
            0.7296,
            0.024,
        ),
        el("text", "プロデュース", 0.2222, 0.8792, 0.2407, 0.0344),
        el("text", "あと3回", 0.6259, 0.9375, 0.1204, 0.0219),
    ];

    let info = inspect_produce_screen(&live_android, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupModal);
    assert_eq!(info.modal_title.as_deref(), Some("再挑戦確認"));

    // Dropped-title fallback: even when OCR drops `再挑戦確認`, `プロデュス終了` (missing `ー`)
    // and split `プロデュース` + `終了` still classify as `SetupModal("再挑戦確認")`.
    let no_title: Vec<SceneItem> = live_android
        .into_iter()
        .filter(|e| e.text != "再挑戦確認")
        .collect();
    let info_nt = inspect_produce_screen(&no_title, &cat, opts);
    assert_eq!(info_nt.kind, ScreenKind::SetupModal);
    assert_eq!(info_nt.modal_title.as_deref(), Some("再挑戦確認"));

    // Live Week 17 `/api/scene` where OCR reads `プロデース` (missing both `ュ` and `ー`),
    // even when title `再挑戦確認` and body `プロデュス終了...` are dropped.
    let w17_live = vec![
        el_state("button", "再挑戦確認", 0.063, 0.6687, 0.8759, 0.0458, "dim"),
        el_state("button", "本日あと1回無料", 0.5593, 0.8396, 0.2667, 0.0417, "primary"),
        el_state("button", "X", 0.1463, 0.8823, 0.113, 0.0563, "secondary"),
        el_state("button", "終了", 0.2593, 0.8823, 0.2185, 0.0563, "secondary"),
        el_state("button", "再挑戦", 0.5185, 0.8823, 0.3352, 0.0573, "secondary"),
        el("text", "43%", 0.5481, 0.0177, 0.0519, 0.026),
        el("text", "再挑戦が可能ですが本当に終了しますか?", 0.0981, 0.751, 0.6056, 0.0229),
        el("text", "プロデュス終了を選択した場合は失敗となります", 0.1019, 0.7781, 0.7296, 0.024),
        el("text", "プロデース", 0.2222, 0.8792, 0.2407, 0.0344),
        el("text", "あと3回", 0.6241, 0.9365, 0.1259, 0.025),
    ];
    let info_w17 = inspect_produce_screen(&w17_live, &cat, opts);
    assert_eq!(info_w17.kind, ScreenKind::SetupModal);
    assert_eq!(info_w17.modal_title.as_deref(), Some("再挑戦確認"));

    let w17_dropped: Vec<SceneItem> = w17_live
        .into_iter()
        .filter(|e| e.text != "再挑戦確認" && !e.text.contains("失敗となります"))
        .collect();
    let info_w17_dropped = inspect_produce_screen(&w17_dropped, &cat, opts);
    assert_eq!(info_w17_dropped.kind, ScreenKind::SetupModal);
    assert_eq!(info_w17_dropped.modal_title.as_deref(), Some("再挑戦確認"));
}

#[test]
fn test_android_safe_area_ppoints_and_dmm_pc_hud_parsing() {
    // 1. DMM PC HUD: stamina at cy=0.0535, P-points `360` at cy=0.0875.
    let dmm_pc = vec![
        el("text", "中間まで 6週", 0.044, 0.019, 0.222, 0.092),
        el("text", "28/36", 0.446, 0.036, 0.156, 0.035),
        el("text", "360", 0.511, 0.072, 0.098, 0.031), // cy = 0.0875
        el("text", "Vo.レッスン", 0.176, 0.831, 0.193, 0.025),
    ];
    let ws_pc = parse_week_status(&dmm_pc, 18, 10);
    assert_eq!(ws_pc.p_points, Some(360));
    assert_eq!(ws_pc.stamina, Some(28));
    assert_eq!(ws_pc.max_stamina, Some(36));

    // 2. Android ADB SafeArea-shifted HUD (cutout_top: 135): P-points `620` at cy=0.128.
    let android_128 = vec![
        el("text", "中間まで 5週", 0.044, 0.065, 0.222, 0.060),
        el("text", "30/40", 0.446, 0.075, 0.156, 0.030), // cy = 0.090
        el("text", "620", 0.500, 0.113, 0.098, 0.030),   // cy = 0.128
        el("text", "265", 0.460, 0.180, 0.080, 0.030),   // body stat below y=0.17
        el("button", "相談", 0.400, 0.740, 0.200, 0.060),
    ];
    let ws_128 = parse_week_status(&android_128, 18, 10);
    assert_eq!(ws_128.p_points, Some(620));
    assert_eq!(ws_128.stamina, Some(30));

    // 3. Android ADB SafeArea-shifted HUD: P-points `700` at cy=0.135.
    let android_135 = vec![
        el("text", "中間まで 2週", 0.044, 0.070, 0.222, 0.060),
        el("text", "18/40", 0.446, 0.080, 0.156, 0.030), // cy = 0.095
        el("text", "700", 0.490, 0.120, 0.098, 0.030),   // cy = 0.135
        el("button", "相談", 0.350, 0.740, 0.220, 0.060),
        el("button", "休む", 0.650, 0.740, 0.220, 0.060),
    ];
    let ws_135 = parse_week_status(&android_135, 18, 10);
    assert_eq!(ws_135.p_points, Some(700));
    assert_eq!(ws_135.stamina, Some(18));
    assert_eq!(ws_135.max_stamina, Some(40));

    // 4. Android HUD without stamina OCR still reads shifted P-points `360` at cy=0.128.
    let android_no_stamina = vec![
        el("text", "中間まで 5週", 0.044, 0.065, 0.222, 0.060),
        el("text", "360", 0.500, 0.113, 0.098, 0.030), // cy = 0.128
        el("button", "相談", 0.400, 0.740, 0.200, 0.060),
    ];
    assert_eq!(parse_week_status(&android_no_stamina, 18, 10).p_points, Some(360));

    // 5. Never collides with body stats (y > 0.17) or a split stamina value on the stamina row.
    let body_stat_only = vec![
        el("text", "中間まで 5週", 0.044, 0.065, 0.222, 0.060),
        el("text", "28/36", 0.446, 0.075, 0.156, 0.030), // cy = 0.090
        el("text", "28", 0.446, 0.075, 0.060, 0.030),    // split stamina cur on same row
        el("text", "420", 0.480, 0.175, 0.080, 0.030),   // cy = 0.190 (> 0.17 body stat)
        el("button", "相談", 0.400, 0.740, 0.200, 0.060),
    ];
    assert_eq!(parse_week_status(&body_stat_only, 18, 10).p_points, None);
}

#[test]
fn test_next_is_oikomi_disabled_for_legend_and_enabled_for_rpm() {
    // 初 レジェンド Week 8 (中間まで 2週, total_weeks == 18): Week 9 is 特別指導, NOT 追い込み.
    let legend_w8 = vec![
        el("text", "中間まで 2週", 0.05, 0.06, 0.25, 0.04),
        el("text", "18/40", 0.45, 0.08, 0.15, 0.03),
        el("text", "700", 0.50, 0.12, 0.10, 0.03),
        el("button", "相談", 0.35, 0.74, 0.22, 0.06),
        el("button", "休む", 0.65, 0.74, 0.22, 0.06),
    ];
    let ws_w8 = parse_week_status(&legend_w8, 18, 10);
    assert_eq!(ws_w8.week, Some(8));
    assert_eq!(ws_w8.weeks_to_exam, Some(2));
    assert!(!ws_w8.next_is_oikomi, "Legend W8 must not set next_is_oikomi");
    assert!(!ws_w8.next_is_exam);

    // 初 レジェンド Week 16 (最終まで 2週, total_weeks == 18): Week 17 is 特別指導, NOT 追い込み.
    let legend_w16 = vec![
        el("text", "最終まで 2週", 0.05, 0.06, 0.25, 0.04),
        el("text", "24/40", 0.45, 0.08, 0.15, 0.03),
        el("text", "Vo.レッスン", 0.18, 0.80, 0.19, 0.03),
        el("button", "休む", 0.70, 0.80, 0.20, 0.05),
    ];
    let ws_w16 = parse_week_status(&legend_w16, 18, 10);
    assert_eq!(ws_w16.week, Some(16));
    assert_eq!(ws_w16.weeks_to_exam, Some(2));
    assert!(!ws_w16.next_is_oikomi, "Legend W16 must not set next_is_oikomi");

    // Regular (12 weeks, midterm W6): wte == 2 precedes 追い込みレッスン -> next_is_oikomi == true.
    let rpm_w4 = vec![
        el("text", "中間まで 2週", 0.05, 0.04, 0.25, 0.04),
        el("button", "ボーカルレッスン", 0.15, 0.74, 0.25, 0.06),
        el("button", "休む", 0.65, 0.74, 0.22, 0.06),
    ];
    let ws_reg = parse_week_status(&rpm_w4, 12, 6);
    assert_eq!(ws_reg.week, Some(4));
    assert_eq!(ws_reg.weeks_to_exam, Some(2));
    assert!(ws_reg.next_is_oikomi, "Regular wte==2 must set next_is_oikomi");

    // Pro / Master (16 weeks, midterm W9): wte == 2 precedes 追い込みレッスン -> next_is_oikomi == true.
    let ws_pro = parse_week_status(&rpm_w4, 16, 9);
    assert_eq!(ws_pro.week, Some(7));
    assert_eq!(ws_pro.weeks_to_exam, Some(2));
    assert!(ws_pro.next_is_oikomi, "Pro/Master wte==2 must set next_is_oikomi");

    // If 追い込みレッスン is already visible on screen, next_is_oikomi stays false even in RPM.
    let rpm_oikomi_now = vec![
        el("text", "中間まで 2週", 0.05, 0.04, 0.25, 0.04),
        el("button", "追い込みレッスン Vo", 0.20, 0.74, 0.30, 0.06),
    ];
    assert!(!parse_week_status(&rpm_oikomi_now, 12, 6).next_is_oikomi);
}

#[test]
fn test_sp_lesson_badges_and_none_expected_gain_for_masterdata_wiring() {
    // 1. Android 3-tile schedule with floating `SP` badge above Da.レッス + advice bubble ignored.
    let android_sp = vec![
        el("text", "中間まで 6週", 0.044, 0.065, 0.222, 0.060),
        el("text", "32/40", 0.446, 0.075, 0.156, 0.030),
        el("text", "420", 0.500, 0.113, 0.098, 0.030),
        el("button", "SPレッスンがおすすめです", 0.431, 0.165, 0.470, 0.045),
        el("text", "SP", 0.455, 0.720, 0.075, 0.030),
        el("text", "Vo.レッスン", 0.176, 0.831, 0.193, 0.025),
        el("text", "Da.レッス", 0.398, 0.830, 0.202, 0.028),
        el("icon", "Vi.レッスン", 0.628, 0.752, 0.187, 0.104),
    ];
    let ws = parse_week_status(&android_sp, 18, 10);
    assert_eq!(ws.options.len(), 3);
    let vo = ws.options.iter().find(|o| o.stat.as_deref() == Some("vo")).unwrap();
    let da = ws.options.iter().find(|o| o.stat.as_deref() == Some("da")).unwrap();
    let vi = ws.options.iter().find(|o| o.stat.as_deref() == Some("vi")).unwrap();
    assert!(!vo.sp, "normal Vo tile must not be marked SP");
    assert!(da.sp, "Da tile with nearby SP badge must be marked SP");
    assert!(!vi.sp, "normal Vi tile must not inherit neighbor SP badge");
    assert_eq!(vo.expected_gain, None, "standard lesson must leave expected_gain None");
    assert_eq!(da.expected_gain, None, "SP lesson must leave expected_gain None");
    assert_eq!(vi.expected_gain, None, "standard lesson must leave expected_gain None");

    // 2. Full-width `ＳＰ`, `SP発生`, and `SPレッスン` text badge above lesson button.
    for badge in ["ＳＰ", "SP発生", "SP発生!", "SPレッスン"] {
        let items = vec![
            el("text", "最終まで 4週", 0.05, 0.06, 0.25, 0.04),
            el("text", badge, 0.66, 0.65, 0.12, 0.03),
            el("button", "ボーカルレッスン", 0.10, 0.74, 0.24, 0.06),
            el("button", "ビジュアルレッスン", 0.62, 0.74, 0.24, 0.06),
        ];
        let parsed = parse_week_status(&items, 18, 10);
        assert_eq!(
            parsed.options.len(),
            2,
            "badge `{badge}` must attach to Vi tile without creating a duplicate option: {:?}",
            parsed.options
        );
        let p_vo = parsed.options.iter().find(|o| o.stat.as_deref() == Some("vo")).unwrap();
        let p_vi = parsed.options.iter().find(|o| o.stat.as_deref() == Some("vi")).unwrap();
        assert!(!p_vo.sp, "Vo must remain non-SP for badge `{badge}`");
        assert!(p_vi.sp, "Vi must be SP for badge `{badge}`");
        assert_eq!(p_vi.expected_gain, None);
    }

    // 3. `text` `SPレッスン` badge above a `text` `Da.レッス` label merges cleanly (no duplicate).
    let text_badge_over_text = vec![
        el("text", "最終まで 4週", 0.05, 0.06, 0.25, 0.04),
        el("text", "SPレッスン", 0.44, 0.72, 0.12, 0.03),
        el("text", "Vo.レッスン", 0.176, 0.831, 0.193, 0.025),
        el("text", "Da.レッス", 0.398, 0.830, 0.202, 0.028),
    ];
    let ws_tbt = parse_week_status(&text_badge_over_text, 18, 10);
    assert_eq!(ws_tbt.options.len(), 2, "must not duplicate Da tile: {:?}", ws_tbt.options);
    let tbt_vo = ws_tbt.options.iter().find(|o| o.stat.as_deref() == Some("vo")).unwrap();
    let tbt_da = ws_tbt.options.iter().find(|o| o.stat.as_deref() == Some("da")).unwrap();
    assert!(!tbt_vo.sp);
    assert!(tbt_da.sp);
    assert_eq!(tbt_da.expected_gain, None);

    // 4. Inline `SP Vo.レッスン` resolves both stat and sp, while explicit `+210` is preserved.
    let inline = vec![
        el("text", "中間まで 3週", 0.05, 0.06, 0.25, 0.04),
        el("button", "SP Vo.レッスン", 0.12, 0.74, 0.24, 0.06),
        el("button", "SPレッスン Da +210", 0.42, 0.74, 0.26, 0.06),
    ];
    let ws_inline = parse_week_status(&inline, 18, 10);
    let in_vo = ws_inline.options.iter().find(|o| o.stat.as_deref() == Some("vo")).unwrap();
    let in_da = ws_inline.options.iter().find(|o| o.stat.as_deref() == Some("da")).unwrap();
    assert!(in_vo.sp);
    assert_eq!(in_vo.expected_gain, None);
    assert!(in_da.sp);
    assert_eq!(in_da.expected_gain, Some(210.0));
}

#[test]
fn test_post_produce_friend_follow_modal_never_misclassifies_as_rental_picker() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact live OCR snapshot captured on the post-produce `フォロー確認` modal right after
    // `プロデュース完了` (borrowing friend `しょぼぼ`'s rental support card).
    let live_follow_modal = vec![
        el("dialog", "フォロー確認", 0.0611, 0.1417, 0.8778, 0.7688),
        el_state("button", "フォロー確認", 0.063, 0.1417, 0.7222, 0.0458, "dim"),
        el("icon", "GRADE", 0.7315, 0.5656, 0.1296, 0.0958),
        el_state("button", "13 国", 0.6074, 0.751, 0.287, 0.0917, "secondary"),
        el_state("button", "キャンセル", 0.1481, 0.8823, 0.3333, 0.0563, "secondary"),
        el_state("button", "フォローする", 0.5167, 0.8833, 0.3389, 0.0563, "primary"),
        el("text", "火香", 0.0, 0.0156, 0.2889, 0.0979),
        el("text", "サポートカードをレンタルしたプロデーサーを", 0.0944, 0.2146, 0.6981, 0.0208),
        el("text", "フォローしますか?", 0.0944, 0.2406, 0.287, 0.024),
        el("text", "しよぼぼ", 0.1241, 0.4667, 0.1574, 0.0281),
        el("text", "のんびり~", 0.1241, 0.501, 0.1019, 0.0187),
        el("text", "PLv 90", 0.1037, 0.5531, 0.1296, 0.025),
        el("text", "TOP500D", 0.5426, 0.5729, 0.1333, 0.025),
        el("text", "合計ファン数", 0.1056, 0.5865, 0.1704, 0.0208),
        el("text", "4562万人", 0.1037, 0.6073, 0.1759, 0.025),
        el("text", "所属サークル", 0.1056, 0.6406, 0.1685, 0.0219),
        el("text", "まじかる*すたー!", 0.1074, 0.6615, 0.3296, 0.0271),
        el("text", "サポートカード", 0.2907, 0.726, 0.1907, 0.0208),
        el("text", "メモリー", 0.6074, 0.726, 0.1, 0.0187),
        el("text", "レンタル", 0.1056, 0.7833, 0.1352, 0.025),
        el("tile", "アイドルになります", 0.6111, 0.7771, 0.1093, 0.0615).with_tile_class("card"),
    ];

    let info = inspect_produce_screen(&live_follow_modal, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupModal);
    assert_eq!(info.modal_title.as_deref(), Some("フォロー確認"));
    assert_ne!(info.setup_step.as_deref(), Some("rental_picker"));

    // Even if RapidOCR drops both the `dialog` box AND the orange `フォロー確認` header,
    // the body cues (`フォローしますか?` / `フォローする` + `キャンセル`) must still classify
    // as `SetupModal` (`フォロー確認`) and NEVER as `SetupWizard` (`rental_picker`).
    let dropped_title: Vec<_> = live_follow_modal
        .iter()
        .filter(|e| e.kind != "dialog" && e.text != "フォロー確認")
        .cloned()
        .collect();
    let info_dropped = inspect_produce_screen(&dropped_title, &cat, opts);
    assert_eq!(info_dropped.kind, ScreenKind::SetupModal);
    assert_eq!(info_dropped.modal_title.as_deref(), Some("フォロー確認"));
    assert_ne!(info_dropped.setup_step.as_deref(), Some("rental_picker"));

    // And a hypothetical post-produce screen mentioning `レンタル` + `サポートカード` + `次へ`
    // (without picker chrome like `編成詳細` or `決定`) must NOT trigger `rental_picker`.
    let non_picker_rental = vec![
        el("text", "サポートカード", 0.29, 0.72, 0.19, 0.02),
        el("text", "レンタル", 0.10, 0.78, 0.14, 0.03),
        el("text", "しよぼぼ", 0.12, 0.46, 0.16, 0.03),
        el("text", "PLv 90", 0.10, 0.55, 0.13, 0.03),
        el_state("button", "次へ", 0.35, 0.88, 0.30, 0.06, "primary"),
    ];
    let info_non_picker = inspect_produce_screen(&non_picker_rental, &cat, opts);
    assert_ne!(info_non_picker.kind, ScreenKind::SetupWizard);
    assert_ne!(info_non_picker.setup_step.as_deref(), Some("rental_picker"));
}

#[test]
fn test_card_pick_and_deck_picker_exclude_held_drink_hud_and_cross_catalog_names() {
    let cards: Vec<String> = [
        "ブースト",
        "ブースト+",
        "ひと呼吸",
        "飛躍+",
        "成功への道筋",
        "メイクアップ",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let drinks: Vec<String> = ["ブーストエキス", "初星水", "烏龍茶"]
        .into_iter()
        .map(String::from)
        .collect();
    let items: Vec<String> = ["メイクアップミラー", "初星ブレス"]
        .into_iter()
        .map(String::from)
        .collect();
    let cat = ScreenCatalog::from_names(&cards, &drinks, &items);

    // Real Week 2 `葛城リーリヤ【Agitato】` card_pick layout: 3 real skill cards +
    // held bottom-bar P-drink `ブーストエキス` at center [0.1074, 0.94165].
    let live_card_pick = vec![
        el("text", "受け取るスキルカードを選んでください。", 0.16, 0.49, 0.68, 0.03),
        el("tile", "ひと呼吸", 0.14, 0.67, 0.20, 0.11).with_tile_class("card"),
        el("tile", "飛躍+", 0.40, 0.67, 0.20, 0.11).with_tile_class("card"),
        el("tile", "成功への道筋", 0.66, 0.67, 0.20, 0.11).with_tile_class("card"),
        el("tile", "ブーストエキス", 0.0648, 0.9083, 0.0852, 0.0667).with_tile_class("drink"),
        el_state("button", "受け取る", 0.52, 0.84, 0.34, 0.05, "dim"),
    ];
    let offers = parse_card_offers(&live_card_pick, &cat);
    let names: Vec<&str> = offers.candidates.iter().map(|c| c.name.as_str()).collect();
    assert_eq!(names, vec!["ひと呼吸", "飛躍+", "成功への道筋"]);

    // Same protection applies to `parse_deck_picker` (`upgrade_pick` / `delete_pick` / `change_pick`).
    let dp = parse_deck_picker(&live_card_pick, &cat, "upgrade_pick");
    let dp_names: Vec<&str> = dp.candidates.iter().map(|c| c.name.as_str()).collect();
    assert_eq!(dp_names, vec!["ひと呼吸", "飛躍+", "成功への道筋"]);

    // Defense-in-depth checks:
    // 1. `tile_class == "drink"` or `"item"` excluded even in mid-screen (`y = 0.50`).
    // 2. Known P-drink (`ブーストエキス`) and P-item (`メイクアップミラー`) text without
    //    `tile_class` excluded instead of substring-matching shorter cards (`ブースト`, `メイクアップ`).
    // 3. Bottom HUD / held-drinks bar (`cy >= 0.88`) elements excluded even if card-named.
    // 4. The real skill card `ブースト` in the card grid STILL matches cleanly!
    let defense_items = vec![
        el("tile", "ブースト", 0.10, 0.91, 0.10, 0.06), // bottom HUD (cy = 0.94 >= 0.88)
        el("tile", "ブースト", 0.14, 0.50, 0.18, 0.10).with_tile_class("drink"),
        el("tile", "メイクアップ", 0.40, 0.50, 0.18, 0.10).with_tile_class("item"),
        el("text", "ブーストエキス", 0.14, 0.58, 0.25, 0.04),
        el("text", "メイクアップミラー", 0.45, 0.58, 0.28, 0.04),
        el("tile", "ブースト", 0.14, 0.68, 0.20, 0.11).with_tile_class("card"),
        el("tile", "ひと呼吸", 0.40, 0.68, 0.20, 0.11).with_tile_class("card"),
    ];
    let def_offers = parse_card_offers(&defense_items, &cat);
    let def_names: Vec<&str> = def_offers.candidates.iter().map(|c| c.name.as_str()).collect();
    assert_eq!(def_names, vec!["ブースト", "ひと呼吸"]);
}

#[test]
fn test_android_consult_dimmed_exit_button_behind_post_purchase_overlay() {
    let cards: Vec<String> = ["静かな意志"].into_iter().map(String::from).collect();
    let drinks: Vec<String> = ["パワフル漢方ドリンク"].into_iter().map(String::from).collect();
    let items: Vec<String> = Vec::new();
    let cat = ScreenCatalog::from_names(&cards, &drinks, &items);

    // Exact live Android ADB Week 5 `相談` snapshot after buying `パワフル漢方ドリンク`
    // (18 P-points left): the post-purchase fanfare overlay scrim dims `×終了` to `state="dim"`.
    let live_android_consult = vec![
        el_state("button", "相談", 0.0704, 0.0688, 0.2093, 0.0865, "secondary"),
        el_state("button", "300 審查基準", 0.7222, 0.0688, 0.2093, 0.0865, "secondary"),
        el_state("button", "ザパワフル漢方ドリンク", 0.1259, 0.6521, 0.7481, 0.0417, "primary"),
        el_state(
            "button",
            "山札か捨札にあるアイドル固有スキルカード1枚を 手札に移動 消費体力減少3ターン",
            0.1222,
            0.6937,
            0.7593,
            0.0969,
            "secondary",
        ),
        el_state("button", "リフレッシュ", 0.05, 0.8385, 0.2407, 0.0333, "secondary"),
        el_state("button", "交換する", 0.3407, 0.8271, 0.3185, 0.0583, "dim"),
        el_state("button", "×終了", 0.7963, 0.8271, 0.2037, 0.0573, "dim"),
        el("text", "23/36", 0.45, 0.0875, 0.1463, 0.0292),
        el("text", "18", 0.5352, 0.1198, 0.0685, 0.0292),
        el("text", "パワフル漢方ドリンク", 0.2963, 0.1812, 0.3704, 0.024),
        el("text", "山札か捨札にあるアイドル固有スキル", 0.2981, 0.2177, 0.5407, 0.0208),
        el("text", "カード1枚を手札に移動", 0.2907, 0.2417, 0.3519, 0.026),
        el("text", "消费体力減少3夕ーン", 0.3574, 0.2698, 0.3074, 0.024),
        el("text", "SALE", 0.1556, 0.6333, 0.0759, 0.0177),
        el("text", "あと1回", 0.1111, 0.8146, 0.1241, 0.025),
        el("icon", "menu", 0.8481, 0.9313, 0.0704, 0.0396),
        el("tile", "パワフル漢方ドリンク", 0.0889, 0.1823, 0.1944, 0.1094).with_tile_class("drink"),
        el("tile", "静かな意志", 0.7204, 0.4083, 0.1704, 0.0938).with_tile_class("card"),
        el("tile", "", 0.1074, 0.4073, 0.1722, 0.0938).with_tile_class("card"),
    ];

    let info = inspect_produce_screen(&live_android_consult, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::Consult);
    assert!(!info.dangerous);
    assert!(info.in_consult_shop);

    let cs = parse_consult_shop(&live_android_consult, &cat, None, 0, 0);
    assert_eq!(cs.p_points, Some(18));
    assert!(cs.can_exit);
    let exit_el = cs.exit_el.expect("expected dimmed bottom-right ×終了 exit_el");
    assert_eq!(exit_el.text, "×終了");
    assert!((exit_el.point[0] - 0.8982).abs() < 1e-3);
    assert!((exit_el.point[1] - 0.8558).abs() < 1e-3);

    // Dimmed `…終了確認` modal header must still NEVER match even if placed in bottom-right.
    let bad_header = vec![el_state("button", "相談終了確認", 0.70, 0.82, 0.25, 0.06, "dim")];
    assert!(find_consult_exit(&bad_header, &["相談を終了", "相談終了", "終了", "戻る"]).is_none());

    // Active (`secondary`) exit button is still preferred over any dimmed button.
    let active_wins = vec![
        el_state("button", "×終了", 0.7963, 0.8271, 0.2037, 0.0573, "dim"),
        el_state("button", "終了", 0.785, 0.817, 0.215, 0.062, "secondary"),
    ];
    let picked = find_consult_exit(&active_wins, &["相談を終了", "相談終了", "終了", "戻る"])
        .expect("expected active 終了 button");
    assert_eq!(picked.text, "終了");
    assert_eq!(picked.state, "secondary");
}

#[test]
fn test_tokubetsu_shido_hub_three_option_picker_and_customize_confirm() {
    let cards: Vec<String> = ["ファンサ+", "前途洋々+", "アピールの基本", "国民的アイドル+"]
        .into_iter()
        .map(String::from)
        .collect();
    let cat = ScreenCatalog::from_names(&cards, &[], &[]);
    let opts = InspectOptions::default();

    // 1. Hub / card-selection screen (unselected, dim カスタマイズ, active 強化, ×終了).
    let hub_unselected = vec![
        el_state("button", "特别指導", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        el("text", "カスタマイズするスキルカードを1つ選んでください", 0.107, 0.292, 0.787, 0.021),
        el("tile", "ファンサ+", 0.10, 0.45, 0.19, 0.10).with_tile_class("card"),
        el("tile", "前途洋々+", 0.35, 0.45, 0.19, 0.10).with_tile_class("card"),
        el("tile", "アピールの基本", 0.60, 0.45, 0.19, 0.10).with_tile_class("card"),
        el_state("button", "スキルカードを強化", 0.05, 0.76, 0.32, 0.05, "secondary"),
        el("text", "P 100", 0.12, 0.815, 0.15, 0.025),
        el_state("button", "カスタマイズ", 0.38, 0.82, 0.32, 0.06, "dim"),
        el_state("button", "×終了", 0.76, 0.82, 0.20, 0.06, "secondary"),
    ];
    let info_hub = inspect_produce_screen(&hub_unselected, &cat, opts);
    assert_eq!(info_hub.kind, ScreenKind::Consult);
    assert!(!info_hub.dangerous);

    let cs_hub = parse_consult_shop(&hub_unselected, &cat, None, 0, 0);
    assert!(cs_hub.is_tokubetsu_shido);
    assert!(!cs_hub.is_custom_picker);
    assert!(!cs_hub.is_customize_confirm);
    assert!(!cs_hub.is_exit_confirm);
    assert_eq!(cs_hub.p_points, Some(200));
    assert_eq!(cs_hub.selected_name, None);
    let hub_names: Vec<&str> = cs_hub.cards.iter().map(|c| c.name.as_str()).collect();
    assert_eq!(hub_names, vec!["ファンサ+", "前途洋々+", "アピールの基本"]);
    assert!(cs_hub.can_customize);
    assert_eq!(cs_hub.customize_el.as_ref().map(|e| e.state.as_str()), Some("dim"));
    assert!(cs_hub.can_upgrade);
    assert_eq!(cs_hub.upgrade_cost, Some(100));
    assert!(cs_hub.can_exit);
    assert_eq!(cs_hub.exit_el.as_ref().map(|e| e.text.as_str()), Some("×終了"));

    // 1b. Hub with selected card preview and primary `→カスタマイズ`.
    let hub_selected = vec![
        el_state("button", "特別指導", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "所持Pポイント 200", 0.52, 0.08, 0.35, 0.03),
        el("text", "ファンサ+", 0.30, 0.18, 0.30, 0.04),
        el("tile", "ファンサ+", 0.10, 0.45, 0.19, 0.10).with_tile_class("card"),
        el("tile", "前途洋々+", 0.35, 0.45, 0.19, 0.10).with_tile_class("card"),
        el_state("button", "→カスタマイズ", 0.36, 0.82, 0.34, 0.06, "primary"),
        el_state("button", "終了", 0.76, 0.82, 0.20, 0.06, "secondary"),
    ];
    let cs_sel = parse_consult_shop(&hub_selected, &cat, None, 0, 0);
    assert!(cs_sel.is_tokubetsu_shido);
    assert_eq!(cs_sel.selected_name.as_deref(), Some("ファンサ+"));
    assert_eq!(cs_sel.customize_el.as_ref().map(|e| e.state.as_str()), Some("primary"));

    // 2. 3-option customization picker sub-state (with unaffordable row + selected row).
    let custom_picker = vec![
        el_state("button", "特別指導", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "所持Pポイント 80", 0.52, 0.08, 0.35, 0.03),
        el("text", "前途洋々+", 0.15, 0.18, 0.35, 0.04),
        el_state("button", "パラメータ+11", 0.10, 0.43, 0.55, 0.07, "secondary"),
        el("text", "P 40", 0.72, 0.45, 0.16, 0.03),
        el_state("button", "元気+13", 0.10, 0.53, 0.55, 0.07, "primary"),
        el("text", "P 70", 0.72, 0.55, 0.16, 0.03),
        el_state("button", "パラメータ上昇回数+", 0.10, 0.63, 0.55, 0.07, "secondary"),
        el("text", "P 100", 0.72, 0.65, 0.16, 0.03),
        el_state("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, "secondary"),
        el_state("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, "primary"),
    ];
    let info_picker = inspect_produce_screen(&custom_picker, &cat, opts);
    assert_eq!(info_picker.kind, ScreenKind::Consult);
    assert!(!info_picker.dangerous);

    let cs_picker = parse_consult_shop(&custom_picker, &cat, None, 0, 0);
    assert!(cs_picker.is_tokubetsu_shido);
    assert!(cs_picker.is_custom_picker);
    assert_eq!(cs_picker.selected_name.as_deref(), Some("前途洋々+"));
    assert_eq!(cs_picker.p_points, Some(80));
    assert_eq!(cs_picker.custom_options.len(), 3);
    assert_eq!(cs_picker.custom_options[0].text, "パラメータ+11");
    assert_eq!(cs_picker.custom_options[0].cost, Some(40));
    assert!(!cs_picker.custom_options[0].dimmed);
    assert!(!cs_picker.custom_options[0].selected);
    assert_eq!(cs_picker.custom_options[1].text, "元気+13");
    assert_eq!(cs_picker.custom_options[1].cost, Some(70));
    assert!(!cs_picker.custom_options[1].dimmed);
    assert!(cs_picker.custom_options[1].selected);
    assert_eq!(cs_picker.custom_options[2].text, "パラメータ上昇回数+");
    assert_eq!(cs_picker.custom_options[2].cost, Some(100));
    assert!(cs_picker.custom_options[2].dimmed); // 100 > p_points (80)
    assert_eq!(cs_picker.cancel_el.as_ref().map(|e| e.text.as_str()), Some("キャンセル"));
    assert_eq!(cs_picker.confirm_el.as_ref().map(|e| e.text.as_str()), Some("カスタマイズする"));
    assert!(cs_picker.confirm_enabled);

    // 2b. Headerless 3-option picker with `戻る` and `決定` also classifies as Consult.
    let headerless_picker = vec![
        el("text", "スキルカード", 0.05, 0.03, 0.30, 0.04),
        el_state("button", "消費体力減少", 0.10, 0.45, 0.78, 0.07, "secondary"),
        el("text", "P 40", 0.72, 0.47, 0.16, 0.03),
        el_state("button", "開始時手札に入る", 0.10, 0.56, 0.78, 0.07, "secondary"),
        el("text", "P 70", 0.72, 0.58, 0.16, 0.03),
        el_state("button", "戻る", 0.126, 0.875, 0.356, 0.062, "secondary"),
        el_state("button", "決定", 0.518, 0.875, 0.356, 0.062, "dim"),
    ];
    let info_hl = inspect_produce_screen(&headerless_picker, &cat, opts);
    assert_eq!(info_hl.kind, ScreenKind::Consult);
    let cs_hl = parse_consult_shop(&headerless_picker, &cat, None, 0, 0);
    assert!(cs_hl.is_custom_picker);
    assert_eq!(cs_hl.custom_options.len(), 2);
    assert_eq!(cs_hl.cancel_el.as_ref().map(|e| e.text.as_str()), Some("戻る"));
    assert_eq!(cs_hl.confirm_el.as_ref().map(|e| e.text.as_str()), Some("決定"));

    // 3. Customize confirm modal (`スキルカードカスタマイズ確認` / `カスタマイズ確認` + `Pポイント`).
    for title in ["カスタマイズ確認", "スキルカードカスタマイズ確認"] {
        let confirm_modal = vec![
            el("dialog", title, 0.10, 0.62, 0.80, 0.05),
            el("text", "Pポイントを70消費してカスタマイズしますか？", 0.10, 0.72, 0.80, 0.04),
            el_state("button", "キャンセル", 0.126, 0.875, 0.356, 0.062, "secondary"),
            el_state("button", "カスタマイズする", 0.518, 0.875, 0.356, 0.062, "primary"),
        ];
        let info_conf = inspect_produce_screen(&confirm_modal, &cat, opts);
        assert_eq!(info_conf.kind, ScreenKind::Consult);
        let cs_conf = parse_consult_shop(&confirm_modal, &cat, None, 0, 0);
        assert!(cs_conf.is_customize_confirm);
        assert!(cs_conf.is_tokubetsu_shido);
        assert!(cs_conf.confirm_enabled);
        assert_eq!(
            cs_conf.confirm_el.as_ref().map(|e| e.text.as_str()),
            Some("カスタマイズする")
        );
    }
}

#[test]
fn test_challenge_item_picker_and_slot_pickers_classify_before_item_card_and_modal() {
    let mut cat = sample_catalog();
    cat = cat.with_item_names(&[
        "メイクアップミラー".to_string(),
        "はつぼし手鏡（紫）".to_string(),
        "初星名刺ケース（橙）".to_string(),
        "ビジュアルの教科書".to_string(),
    ]);
    let opts = InspectOptions::default();

    // 1. Challenge P-item picker with `チャレンジPアイテム` header, `通常・SPレッスン上限`,
    //    `ライバルスコア`, item list, and bottom `キャンセル` / `決定` (or `装備`/`選択`).
    for confirm_label in ["決定", "装備", "選択"] {
        let picker = vec![
            el("dialog", "チャレンジPアイテム", 0.08, 0.12, 0.84, 0.05),
            el("text", "通常・SPレッスン上限 +30", 0.12, 0.22, 0.70, 0.03),
            el("text", "ライバルスコア +8%", 0.12, 0.26, 0.60, 0.03),
            el("tile", "メイクアップミラー", 0.10, 0.36, 0.22, 0.12).with_tile_class("item"),
            el("tile", "はつぼし手鏡（紫）", 0.39, 0.36, 0.22, 0.12).with_tile_class("item"),
            el("tile", "初星名刺ケース（橙）", 0.68, 0.36, 0.22, 0.12).with_tile_class("item"),
            el_state("button", "キャンセル", 0.12, 0.84, 0.34, 0.06, "secondary"),
            el_state("button", confirm_label, 0.54, 0.84, 0.34, 0.06, "primary"),
        ];
        let info = inspect_produce_screen(&picker, &cat, opts);
        assert_eq!(info.kind, ScreenKind::SetupWizard);
        assert_eq!(info.setup_step.as_deref(), Some("challenge_item_picker"));
    }

    // 1b. Stats-only (`通常・SPレッスン上限` + `ライバルスコア`) + `キャンセル`/`決定` also classifies.
    let stats_only_picker = vec![
        el("text", "通常・SPレッスン上限 合計+30", 0.10, 0.16, 0.70, 0.03),
        el("text", "ライバルスコア増加", 0.10, 0.20, 0.55, 0.03),
        el("button", "ビジュアルの教科書", 0.12, 0.40, 0.76, 0.08),
        el_state("button", "キャンセル", 0.12, 0.84, 0.34, 0.06, "secondary"),
        el_state("button", "決定", 0.54, 0.84, 0.34, 0.06, "dim"),
    ];
    let info_stats = inspect_produce_screen(&stats_only_picker, &cat, opts);
    assert_eq!(info_stats.kind, ScreenKind::SetupWizard);
    assert_eq!(info_stats.setup_step.as_deref(), Some("challenge_item_picker"));

    // 1c. Step 4 confirm itself (`4. 最終確認` + `チャレンジPアイテム` + `プロデュース開始`) must stay `step4_confirm`.
    let step4 = vec![
        el("button", "4. 最終確認", 0.05, 0.07, 0.25, 0.03),
        el("text", "通常・SPレッスン上限 合計+0", 0.10, 0.50, 0.38, 0.03),
        el("button", "チャレンジPアイテム", 0.10, 0.55, 0.35, 0.06),
        el("button", "獲得量上昇アイテム", 0.55, 0.55, 0.35, 0.06),
        el_state("button", "プロデュース開始", 0.33, 0.83, 0.34, 0.06, "primary"),
    ];
    let info_step4 = inspect_produce_screen(&step4, &cat, opts);
    assert_eq!(info_step4.kind, ScreenKind::SetupWizard);
    assert_eq!(info_step4.setup_step.as_deref(), Some("step4_confirm"));

    // 1d. `Pアイテム詳細` modal on top of `challenge_item_picker` must remain `SetupModal`.
    let detail_modal = vec![
        el("dialog", "Pアイテム詳細", 0.10, 0.22, 0.80, 0.05),
        el("text", "チャレンジPアイテム", 0.12, 0.32, 0.50, 0.03),
        el_state("button", "閉じる", 0.35, 0.84, 0.30, 0.06, "secondary"),
    ];
    let info_detail = inspect_produce_screen(&detail_modal, &cat, opts);
    assert_eq!(info_detail.kind, ScreenKind::SetupModal);
    assert_eq!(info_detail.modal_title.as_deref(), Some("Pアイテム詳細"));

    // 2. Non-rental `support_picker` and `memory_picker` opened from slot `20/20`.
    let support_picker = vec![
        el("text", "サポートカード編成", 0.06, 0.04, 0.38, 0.04),
        el("button", "SSR Lv60 あさり先生", 0.08, 0.36, 0.26, 0.14),
        el_state("button", "キャンセル", 0.12, 0.85, 0.34, 0.06, "secondary"),
        el_state("button", "決定", 0.54, 0.85, 0.34, 0.06, "dim"),
    ];
    let info_sup = inspect_produce_screen(&support_picker, &cat, opts);
    assert_eq!(info_sup.kind, ScreenKind::SetupWizard);
    assert_eq!(info_sup.setup_step.as_deref(), Some("support_picker"));

    let memory_picker = vec![
        el("text", "メモリー選択", 0.06, 0.04, 0.30, 0.04),
        el("button", "SS+ センス メモリー", 0.08, 0.36, 0.26, 0.14),
        el_state("button", "キャンセル", 0.12, 0.85, 0.34, 0.06, "secondary"),
        el_state("button", "決定", 0.54, 0.85, 0.34, 0.06, "dim"),
    ];
    let info_mem = inspect_produce_screen(&memory_picker, &cat, opts);
    assert_eq!(info_mem.kind, ScreenKind::SetupWizard);
    assert_eq!(info_mem.setup_step.as_deref(), Some("memory_picker"));
}

#[test]
fn inspect_battle_skip_d_and_ocr_turn_typos() {
    let cat = ScreenCatalog::default();

    // Live Android Midterm T1 (`17:13:48` bug): `SKIP` button read as `SKIP D` at right mid-screen
    // while `3rd` is on the top scoreboard -> must classify as LessonOrExam, NEVER EventChoice.
    let midterm_t1_skip_d = vec![
        el("text", "3rd", 0.30, 0.05, 0.08, 0.03),
        el("text", "1245%", 0.25, 0.09, 0.14, 0.03),
        el_state("button", "SKIP D", 0.87, 0.581, 0.104, 0.058, "secondary"),
    ];
    let info_mid = inspect_produce_screen(&midterm_t1_skip_d, &cat, InspectOptions::default());
    assert_eq!(info_mid.kind, ScreenKind::LessonOrExam);

    // Live Android Lesson HUD with `残り夕 数` OCR typo (`17:09:31` bug) -> LessonOrExam + turns_left=10.
    let lesson_turn_typo = vec![
        el("text", "残り夕 数", 0.02, 0.02, 0.18, 0.03),
        el("text", "10", 0.80, 0.02, 0.08, 0.04),
        el("text", "PERFECT まで 120", 0.32, 0.03, 0.30, 0.04),
        el_state("button", "SKIP D", 0.87, 0.581, 0.104, 0.058, "secondary"),
    ];
    let info_les = inspect_produce_screen(&lesson_turn_typo, &cat, InspectOptions::default());
    assert_eq!(info_les.kind, ScreenKind::LessonOrExam);
    assert_eq!(info_les.battle_turns_left, Some(10));

    // Top-bar dialogue `SKIP` (`y=0.04`) with NO battle cues still classifies as EventChoice.
    let dialogue_skip = vec![
        el_state("button", "SKIP", 0.82, 0.04, 0.14, 0.04, "secondary"),
        el("button", "リーリヤ", 0.06, 0.71, 0.22, 0.04),
        el("text", "プロデューサーさん、頑張ります！", 0.08, 0.78, 0.84, 0.06),
    ];
    let info_dlg = inspect_produce_screen(&dialogue_skip, &cat, InspectOptions::default());
    assert_eq!(info_dlg.kind, ScreenKind::EventChoice);
}

#[test]
fn test_own_support_picker_vs_rental_picker_and_swap_modal() {
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();

    // Own Support Card Picker has `編成詳細` + `Lv` + `ボーカル`/`ダンス`/`ビジュアル` +
    // `キャンセル` + active `決定`, and NO friend-rental cues (`フォロー`/`PLv`/`ゲスト`/`レンタル`).
    // Must classify as `support_picker`, NEVER `rental_picker`!
    let own_support_picker = vec![
        el("text", "ボーカル", 0.2148, 0.0469, 0.1185, 0.0219),
        el("text", "ダンス", 0.4130, 0.0490, 0.0852, 0.0177),
        el("text", "ビジュアル", 0.5722, 0.0458, 0.1389, 0.0240),
        el("text", "編成中", 0.10, 0.42, 0.16, 0.03),
        el("button", "SSR Lv60 いつも頑張ってるね", 0.08, 0.36, 0.24, 0.16),
        el("button", "SSR Lv50 新しい自分へ", 0.38, 0.36, 0.24, 0.16),
        el_state("button", "編成詳細", 0.0630, 0.8083, 0.2444, 0.0531, "secondary"),
        el_state("button", "Lv", 0.6296, 0.8333, 0.1778, 0.0271, "dim"),
        el_state("button", "× キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, "secondary"),
        el_state("button", "決定", 0.5222, 0.8833, 0.3333, 0.0552, "primary"),
    ];
    let info_own = inspect_produce_screen(&own_support_picker, &cat, opts);
    assert_eq!(info_own.kind, ScreenKind::SetupWizard);
    assert_eq!(info_own.setup_step.as_deref(), Some("support_picker"));

    // Friend Rental Picker with `フォロー` + `PLv 84` + `編成詳細` + `キャンセル`/`決定` -> `rental_picker`.
    let mut friend_rental_picker = own_support_picker.clone();
    friend_rental_picker.push(el_state("button", "フォロー", 0.7667, 0.6021, 0.1722, 0.0229, "primary"));
    friend_rental_picker.push(el("text", "PLv 84", 0.5074, 0.6385, 0.1093, 0.0219));
    let info_rental = inspect_produce_screen(&friend_rental_picker, &cat, opts);
    assert_eq!(info_rental.kind, ScreenKind::SetupWizard);
    assert_eq!(info_rental.setup_step.as_deref(), Some("rental_picker"));

    // `サポートカード入れ替え` modal -> `SetupModal` (never `EventChoice`).
    let swap_support_modal = vec![
        el("dialog", "サポートカード入れ替え", 0.18, 0.28, 0.64, 0.05),
        el("text", "すでに同名のサポートカードが編成中です", 0.14, 0.48, 0.72, 0.06),
        el_state("button", "キャンセル", 0.15, 0.88, 0.32, 0.06, "secondary"),
        el_state("button", "OK", 0.53, 0.88, 0.32, 0.06, "primary"),
    ];
    let info_swap = inspect_produce_screen(&swap_support_modal, &cat, opts);
    assert_eq!(info_swap.kind, ScreenKind::SetupModal);
    assert_eq!(info_swap.modal_title.as_deref(), Some("サポートカード入れ替え"));

    // `メモリー入れ替え` modal -> `SetupModal` (never `EventChoice`).
    let swap_memory_modal = vec![
        el("dialog", "メモリー入れ替え", 0.22, 0.28, 0.56, 0.05),
        el("text", "すでに同名のメモリーが編成中です", 0.16, 0.48, 0.68, 0.06),
        el_state("button", "キャンセル", 0.15, 0.88, 0.32, 0.06, "secondary"),
        el_state("button", "OK", 0.53, 0.88, 0.32, 0.06, "primary"),
    ];
    let info_mem_swap = inspect_produce_screen(&swap_memory_modal, &cat, opts);
    assert_eq!(info_mem_swap.kind, ScreenKind::SetupModal);
    assert_eq!(info_mem_swap.modal_title.as_deref(), Some("メモリー入れ替え"));
}

#[test]
fn formation_detail_overlay_classifies_as_setup_modal_not_step4_confirm() {
    // Live Android `/api/scene` snapshot of `編成詳細` overlay:
    // contains `プロデュース開始時から所持` (substring `プロデュース開始`), `獲得ガイド`,
    // `カード/アイテム`/`アビリティ`/`イベント` tabs, and bottom-left `icon("back")`.
    // Must classify as `SetupModal("編成詳細")` and NEVER as `SetupWizard("step4_confirm")`.
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();
    let items = vec![
        el_state("button", "獲得ガイド", 0.7704, 0.0833, 0.1667, 0.0292, "dim"),
        el("text", "編成詳細", 0.0722, 0.076, 0.1667, 0.0323),
        el("text", "タイミングの基本", 0.2852, 0.1365, 0.3111, 0.0312),
        el("text", "元気+5", 0.337, 0.1708, 0.1519, 0.0281),
        el("text", "プロデュース開始時から所持", 0.063, 0.3531, 0.4852, 0.0271),
        el("text", "プデス中獲得", 0.063, 0.5604, 0.337, 0.0302),
        el("text", "カード/アイテム", 0.087, 0.8417, 0.2463, 0.024),
        el("text", "アビリティ", 0.4111, 0.8406, 0.1778, 0.025),
        el("text", "イベント", 0.7204, 0.8406, 0.1407, 0.026),
        el("icon", "back", 0.0704, 0.9271, 0.0815, 0.0458),
    ];
    let info = inspect_produce_screen(&items, &cat, opts);
    assert_eq!(info.kind, ScreenKind::SetupModal);
    assert_eq!(info.modal_title.as_deref(), Some("編成詳細"));
    assert_eq!(info.setup_step, None);
}

#[test]
fn live_support_picker_single_footer_button_never_misclassifies_as_step2_support() {
    // Live `/api/scene` snapshot of `support_picker` with `1編成詳細`, `Lv`, `プ正`,
    // `プラン不一致` badges, `×キャンセル`, and `決定`. Even if RapidOCR drops `決定` or
    // `×キャンセル`, `has_setup_wizard_chrome` must NOT hijack it into `step2_support`.
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();
    let base = vec![
        el_state("button", "1編成詳細", 0.063, 0.8167, 0.2444, 0.0448, "secondary"),
        el_state("button", "Lv", 0.6278, 0.8323, 0.1815, 0.0271, "dim"),
        el("text", "プラン不一致", 0.7444, 0.4969, 0.1833, 0.025),
        el("text", "プラ不一致", 0.163, 0.599, 0.1833, 0.024),
        el("text", "プラン不ー", 0.0759, 0.8, 0.2241, 0.0229),
        el("text", "一致", 0.2981, 0.8042, 0.0481, 0.0208),
        el("text", "プ正", 0.7722, 0.7906, 0.1556, 0.026),
    ];
    let mut full = base.clone();
    full.push(el_state("button", "×キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, "secondary"));
    full.push(el_state("button", "決定", 0.5222, 0.8833, 0.3296, 0.0552, "primary"));
    let info_full = inspect_produce_screen(&full, &cat, opts);
    assert_eq!(info_full.kind, ScreenKind::SetupWizard);
    assert_eq!(info_full.setup_step.as_deref(), Some("support_picker"));

    let mut cancel_only = base.clone();
    cancel_only.push(el_state("button", "×キャンセル", 0.1481, 0.8823, 0.3315, 0.0583, "secondary"));
    let info_cancel_only = inspect_produce_screen(&cancel_only, &cat, opts);
    assert_eq!(info_cancel_only.kind, ScreenKind::SetupWizard);
    assert_eq!(info_cancel_only.setup_step.as_deref(), Some("support_picker"));

    let mut confirm_only = base;
    confirm_only.push(el_state("button", "決定", 0.5222, 0.8833, 0.3296, 0.0552, "primary"));
    let info_confirm_only = inspect_produce_screen(&confirm_only, &cat, opts);
    assert_eq!(info_confirm_only.kind, ScreenKind::SetupWizard);
    assert_eq!(info_confirm_only.setup_step.as_deref(), Some("support_picker"));
}

#[test]
fn live_event_choice_preview_with_card_change_desc_stays_event_choice() {
    // Live `/api/scene` snapshot from run `20261211-114921-初-legend-葛城リーリヤ_Agitato_`
    // after 1st tap on `シナモンロール`. Its effect preview bubble contains
    // `トラブルカード以外のスキルカードを選択して異なる好調関係のスキルカードにチェンジ`
    // and bottom fast-forward is OCR-clipped to `早送`.
    // Must stay `ScreenKind::EventChoice` (NOT `PopupReward`), exclude the preview
    // bubble from `choices`, and expose `シナモンロール` as `selected_choice` for 2nd tap.
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();
    let items = vec![
        el_state("button", "授業", 0.0685, 0.0792, 0.2093, 0.0854, "secondary"),
        el_state("button", "300 審查基準", 0.7222, 0.0792, 0.2093, 0.0854, "secondary"),
        el_state("button", "C", 0.2278, 0.2031, 0.1241, 0.075, "dim"),
        el_state("button", "D", 0.4704, 0.2167, 0.063, 0.0396, "secondary"),
        el("icon", "422", 0.25, 0.2146, 0.1204, 0.0885),
        el("icon", "242", 0.437, 0.2021, 0.1426, 0.1),
        el("icon", "456", 0.6407, 0.2021, 0.1481, 0.101),
        el_state(
            "button",
            "ボーカル上昇+150 トラブルカード以外のスキルカードを選択し て異なる好調関係のスキルカードにチェンジ",
            0.1,
            0.4052,
            0.8037,
            0.1208,
            "secondary",
        ),
        el_state("button", "县シナモンロール", 0.0852, 0.5417, 0.8296, 0.0542, "primary"),
        el_state("button", "亀クリームパン", 0.0963, 0.6167, 0.8074, 0.0552, "secondary"),
        el_state("button", "ようかん", 0.0963, 0.6917, 0.8074, 0.0552, "secondary"),
        el_state("button", "早送", 0.7926, 0.9208, 0.1704, 0.0354, "primary"),
        el("text", "20/36", 0.4463, 0.0969, 0.15, 0.0312),
        el("text", "20", 0.5333, 0.1292, 0.0741, 0.0292),
        el("text", "+150", 0.2259, 0.1604, 0.1296, 0.0292),
        el("text", "/3000", 0.237, 0.2969, 0.113, 0.024),
        el("text", "/3000", 0.4537, 0.299, 0.1056, 0.0219),
        el("text", "/3000", 0.6704, 0.299, 0.1, 0.0219),
        el("text", "トラブル追加", 0.6926, 0.5281, 0.2185, 0.025),
        el("text", "実はあるお菓子のスウェーデン語", 0.1037, 0.7635, 0.5648, 0.0271),
        el("text", "なんですが、なんだと思いますか?", 0.1074, 0.7948, 0.5815, 0.0208),
    ];

    let info = inspect_produce_screen(&items, &cat, opts);
    assert_eq!(info.kind, ScreenKind::EventChoice);

    let ev = parse_event_choices(&items);
    assert_eq!(ev.choices.len(), 3);
    assert_eq!(ev.selected_index, Some(0));
    assert_eq!(
        ev.selected_choice.as_ref().map(|c| c.text.as_str()),
        Some("县シナモンロール")
    );
    assert!(ev.has_fast_forward);
    assert!(
        ev.choice_tooltips
            .get(&0)
            .is_some_and(|t| t.contains("にチェンジ")),
        "expected tooltip attached to choice 0, got {:?}",
        ev.choice_tooltips
    );

    // Even if OCR misses `早送` completely, the choice preview text must not hijack as `PopupReward`.
    let items_no_ff: Vec<SceneItem> = items
        .into_iter()
        .filter(|e| e.text != "早送")
        .collect();
    let info_no_ff = inspect_produce_screen(&items_no_ff, &cat, opts);
    assert_eq!(info_no_ff.kind, ScreenKind::EventChoice);
}

#[test]
fn week_status_ring_stats_ignore_plus_gain_previews() {
    // Android week_schedule HUD has no `Vo/Da/Vi` labels: stats are icon digits above the `/3000` caps. When the
    // Vi value is missed, a `+16` gain preview in the Vi column must not become the stat (run 20261211-115758).
    let items = vec![
        el("text", "20/36", 0.4463, 0.0969, 0.15, 0.0312),
        el("icon", "767", 0.25, 0.2146, 0.1204, 0.0885),
        el("icon", "356", 0.437, 0.2021, 0.1426, 0.1),
        el("text", "+16", 0.6407, 0.2300, 0.1481, 0.04),
        el("text", "/3000", 0.237, 0.2969, 0.113, 0.024),
        el("text", "/3000", 0.4537, 0.299, 0.1056, 0.0219),
        el("text", "/3000", 0.6704, 0.299, 0.1, 0.0219),
    ];
    let ws = parse_week_status(&items, 18, 10);
    assert_eq!(ws.stats.vo, Some(767));
    assert_eq!(ws.stats.da, Some(356));
    assert_eq!(ws.stats.vi, None);
}

#[test]
fn card_offers_reads_rerolls_left_near_reroll_button_only() {
    let cat = sample_catalog();
    let base = |extra: Vec<SceneItem>, state: &str| {
        let mut v = vec![
            el("button", "獲得ガイド", 0.746, 0.326, 0.176, 0.031),
            el("button", "国民的アイドル+", 0.1, 0.45, 0.25, 0.05),
            el("button", "魅惑の視線+", 0.4, 0.45, 0.25, 0.05),
            el("button", "スキップ", 0.2, 0.90, 0.25, 0.04),
            el_state("button", "再抽選", 0.772, 0.839, 0.154, 0.036, state),
            // card-removal counter on the opposite side must not be read as rerolls
            el("text", "あと1回", 0.11, 0.80, 0.12, 0.025),
        ];
        v.extend(extra);
        v
    };
    let none = parse_card_offers(&base(vec![], "secondary"), &cat);
    assert!(none.has_reroll);
    assert_eq!(none.rerolls_left, None);
    let two = parse_card_offers(
        &base(vec![el("text", "あと2回", 0.78, 0.80, 0.12, 0.025)], "secondary"),
        &cat,
    );
    assert_eq!(two.rerolls_left, Some(2));
    let in_btn = parse_card_offers(
        &[
            el("button", "獲得ガイド", 0.746, 0.326, 0.176, 0.031),
            el("button", "国民的アイドル+", 0.1, 0.45, 0.25, 0.05),
            el("button", "再抽選 あと3回", 0.772, 0.839, 0.154, 0.036),
        ],
        &cat,
    );
    assert_eq!(in_btn.rerolls_left, Some(3));
    let dim = parse_card_offers(&base(vec![], "dim"), &cat);
    assert_eq!(dim.rerolls_left, Some(0));
}

#[test]
fn class_preview_without_title_or_select_keeps_week_context() {
    // Live 20261212-101537 W2, with both 授業 and the glowing SELECT unreadable.
    let items = [
        el("button", "中間まで 8週", 0.044, 0.019, 0.224, 0.093),
        el("button", "主に体カを消費しパラメータを獲得します。 選択肢により様々な効果が発生します。",
           0.2, 0.626, 0.602, 0.056),
        el("text", "36/36", 0.409, 0.038, 0.194, 0.032),
    ];
    let info = inspect_produce_screen(&items, &sample_catalog(), InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::WeekSchedule);
    assert!(parse_week_status(&items, 18, 10).options.is_empty());
}

#[test]
fn reroll_dialog_is_an_offer_even_when_it_mentions_obtainable_cards() {
    let mut items = [
        el("button", "スキルカード再抽選確認", 0.1, 0.2, 0.8, 0.1),
        el("text", "獲得可能スキルカード", 0.1, 0.5, 0.5, 0.06),
        el("button", "X キャンセル", 0.12, 0.88, 0.34, 0.06),
        el("button", "再抽選する", 0.54, 0.88, 0.34, 0.06),
    ];
    let inspect = |els: &[SceneItem]| inspect_produce_screen(els, &sample_catalog(), InspectOptions::default());
    let result = inspect(&items);
    assert_eq!(result.kind, ScreenKind::CardPick);
    assert!(result.cues.iter().any(|c| c == "reroll_confirm"));
    items[0].text = "所持メモリー".to_string();
    items[3].text = "決定".to_string();
    assert_eq!(inspect(&items).setup_step.as_deref(), Some("memory_picker"));
}

#[test]
fn final_visit_preserves_distinct_targets_and_requires_anchored_budget() {
    let mut items = vec![
        el("text", "最終まで 1週", 0.03, 0.04, 0.2, 0.04),
        el("text", "32/45", 0.42, 0.04, 0.15, 0.035),
        el("text", "445", 0.42, 0.08, 0.15, 0.035),
        el("button", "特别指導", 0.5111, 0.7281, 0.2093, 0.1323),
        el("button", "相談", 0.337, 0.7573, 0.0963, 0.099),
        el("text", "先生に相談して、準備を整えてみませんか？", 0.3, 0.4, 0.4, 0.05),
        el("text", "特別指導開始確認", 0.05, 0.55, 0.3, 0.04),
    ];
    for _ in 0..2 {
        let ws = parse_week_status(&items, 18, 10);
        assert_eq!(ws.p_points, Some(445));
        assert_eq!(ws.options.len(), 2);
        for opt in &ws.options {
            let label = &items[opt.element_index].text;
            assert_eq!(opt.kind, if label == "相談" { "consult" } else { "special_guidance" });
            assert_eq!(opt.stamina_cost, Some(0));
            assert!(!opt.sp);
        }
        items.reverse();
    }
    items.push(el("text", "550", 0.45, 0.09, 0.15, 0.035));
    assert_eq!(parse_week_status(&items, 18, 10).p_points, None);
    items.remove(1);
    assert_eq!(parse_week_status(&items, 18, 10).p_points, None);
}

#[test]
fn outing_event_choices_ignore_right_corner_option_badges() {
    let mut items = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "300 審查基準", 0.7352, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "P -80", 0.7926, 0.5000, 0.1352, 0.0354, "dim"),
        el_state("button", "似合いそうですね", 0.0741, 0.5177, 0.8537, 0.0583, "secondary"),
        el_state("button", "プレゼントしますよ", 0.0741, 0.5969, 0.8537, 0.0583, "secondary"),
        el_state("button", "トラブル追加", 0.7333, 0.6615, 0.1944, 0.0281, "dim"),
        el_state("button", "番大事な要素は？", 0.0741, 0.6760, 0.8537, 0.0583, "secondary"),
        el_state("button", "早送り", 0.7907, 0.9198, 0.1741, 0.0375, "primary"),
    ];
    let ev = parse_event_choices(&items);
    assert_eq!(ev.choices.len(), 3);
    assert_eq!(ev.selected_index, None);
    assert!(ev.choice_tooltips.is_empty());
    assert_eq!(ev.tooltip_text, None);

    items[3].state = "primary".to_string();
    items.push(el_state(
        "button",
        "ビジュアル上昇+80 / スキルカードを選択して獲得",
        0.10,
        0.37,
        0.80,
        0.10,
        "secondary",
    ));
    let selected = parse_event_choices(&items);
    assert_eq!(selected.selected_index, Some(0));
    assert_eq!(
        selected.choice_tooltips.get(&0).map(String::as_str),
        Some("ビジュアル上昇+80 / スキルカードを選択して獲得 / P -80")
    );
    assert_eq!(
        selected.tooltip_text.as_deref(),
        Some("ビジュアル上昇+80 / スキルカードを選択して獲得 / P -80")
    );

    items[3].state = "secondary".to_string();
    items[6].state = "primary".to_string();
    let sel2 = parse_event_choices(&items);
    assert_eq!(sel2.selected_index, Some(2));
    assert_eq!(
        sel2.choice_tooltips.get(&2).map(String::as_str),
        Some("ビジュアル上昇+80 / スキルカードを選択して獲得")
    );
}

#[test]
fn ocr_similarity_tolerates_minor_label_drift_and_keeps_digits_strict() {
    use gk_produce_ui::screen::{ocr_close_label, ocr_similar};

    assert!(ocr_similar(
        "今日のレッスンメニューです",
        "今日のレッスンメニユーです"
    ));
    assert!(ocr_similar("似合いそうですね", "似合いそうですれ"));
    assert!(!ocr_similar("赤にする", "青にする"));
    assert!(!ocr_similar("ビジュアル上昇+100", "ビジュアル上昇+80"));
    assert!(ocr_close_label("活動支絲", "活動支給"));
    assert!(ocr_close_label("特别指導", "特別指導"));
    assert!(!ocr_close_label("特別指導開始確認", "特別指導"));

    let fading = vec![
        el_state("button", "中間まで 7週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "35/45", 0.4093, 0.0375, 0.1926, 0.0323),
        el_state("button", "110", 0.3889, 0.0729, 0.2241, 0.0333, "dim"),
        el("text", "おでかけ", 0.3185, 0.8208, 0.1370, 0.0219),
        el_state("button", "活動支絲", 0.5130, 0.7281, 0.2074, 0.1375, "secondary"),
        el_state("button", "特別指導開始確認", 0.10, 0.60, 0.30, 0.05, "secondary"),
    ];
    let ws = parse_week_status(&fading, 18, 10);
    let kinds: Vec<&str> = ws.options.iter().map(|o| o.kind.as_str()).collect();
    assert_eq!(kinds, vec!["allowance", "outing"]);

    let guidance = vec![
        el_state("button", "特別指導", 0.51, 0.73, 0.21, 0.13, "secondary"),
    ];
    assert_eq!(
        parse_week_status(&guidance, 18, 10)
            .options
            .iter()
            .map(|o| o.kind.as_str())
            .collect::<Vec<_>>(),
        vec!["special_guidance"]
    );
}

#[test]
fn outing_event_choice_assembles_loose_4line_text_tooltip() {
    let mut items = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "300 審查基準", 0.7352, 0.0292, 0.2222, 0.0917, "secondary"),
        el("text", "/3000", 0.2222, 0.2865, 0.1204, 0.0260),
        el("text", "13000", 0.4500, 0.2875, 0.1148, 0.0250),
        el("text", "/3000", 0.6704, 0.2875, 0.1167, 0.0250),
        // Four loose tooltip text lines supplied deliberately out of visual order:
        el("text", "て異なる集中関係のスキルカードにチェンジ", 0.1167, 0.4573, 0.7500, 0.0240),
        el("text", "Pドリンク（SR以上）を選択して獲得", 0.1074, 0.3885, 0.6389, 0.0271),
        el("text", "最大体力の40%分回復", 0.1093, 0.3573, 0.3907, 0.0271),
        el("text", "トラブルカード以外のスキルカードを選択し", 0.1167, 0.4240, 0.7556, 0.0240),
        // Right-corner ungrouped cost pill just above option 0:
        el("text", "80", 0.8704, 0.5083, 0.0444, 0.0167),
        el_state("button", "似合いそうですね", 0.0741, 0.5177, 0.8537, 0.0583, "secondary"),
        el_state("button", "プレゼントしますよ", 0.0741, 0.5969, 0.8537, 0.0583, "secondary"),
        el("text", "回トラブル追加", 0.6981, 0.6594, 0.2389, 0.0312),
        el_state("button", "一番大事な要素は？", 0.0667, 0.6760, 0.8685, 0.0573, "primary"),
        el_state("button", "早送り", 0.7907, 0.9198, 0.1741, 0.0375, "primary"),
        el("text", "（トレーニングウェアか。", 0.1222, 0.7625, 0.4111, 0.0292),
        el("text", "買い物でも一生懸命だな……)", 0.1407, 0.7937, 0.5056, 0.0240),
    ];

    let expected = "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 トラブルカード以外のスキルカードを選択し て異なる集中関係のスキルカードにチェンジ";
    let ev = parse_event_choices(&items);
    assert_eq!(ev.choices.len(), 3);
    assert_eq!(ev.selected_index, Some(2));
    assert_eq!(ev.choice_tooltips.get(&2).map(String::as_str), Some(expected));
    assert_eq!(ev.tooltip_text.as_deref(), Some(expected));

    for item in &mut items {
        if item.text == "一番大事な要素は？" {
            item.state = "secondary".to_string();
        }
    }
    let unselected = parse_event_choices(&items);
    assert_eq!(unselected.selected_index, None);
    assert!(unselected.choice_tooltips.is_empty());
    assert_eq!(unselected.tooltip_text, None);
}

#[test]
fn upgraded_card_reveal_with_base_tile_classifies_as_popup_reward() {
    let cat = ScreenCatalog::from_names(
        &["なりきりデビル".to_string(), "なりきりデビル+".to_string()],
        &[],
        &[],
    );
    let opts = InspectOptions::default();

    let seq351 = vec![
        el_state("button", "中間まで 6週", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "300 審查基準", 0.7352, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "なりきりデビル+", 0.1056, 0.6604, 0.7907, 0.0448, "primary"),
        el("text", "45/45", 0.4556, 0.0500, 0.1426, 0.0281),
        el("text", "30", 0.5389, 0.0833, 0.0722, 0.0292),
        el("text", "なりきりデビル+", 0.3759, 0.6188, 0.2519, 0.0240),
        el("text", "集中消費2", 0.1796, 0.7146, 0.1685, 0.0250),
        el("text", "3ターン目以降の場合、使用可", 0.1167, 0.7427, 0.4611, 0.0240),
        el("text", "好調増加量追加+2(3ターン)", 0.1889, 0.7698, 0.5130, 0.0271),
        el("text", "好調4ターン", 0.3889, 0.7990, 0.2500, 0.0250),
        el("text", "重複不可レッスン中1回", 0.1148, 0.8271, 0.3741, 0.0250),
        el("tile", "なりきりデビル", 0.3500, 0.4250, 0.3037, 0.1906),
    ];
    assert!(parse_event_choices(&seq351).choices.is_empty());
    let info351 = inspect_produce_screen(&seq351, &cat, opts);
    assert_eq!(info351.kind, ScreenKind::PopupReward);
    assert!(info351.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info351.acquired_card.as_deref(), Some("なりきりデビル+"));

    let mut seq343 = seq351.clone();
    seq343[5] = el_state("button", "なりきりデビル+", 0.3519, 0.6031, 0.3000, 0.0458, "secondary");
    assert!(parse_event_choices(&seq343).choices.is_empty());
    let info343 = inspect_produce_screen(&seq343, &cat, opts);
    assert_eq!(info343.kind, ScreenKind::PopupReward);
    assert!(info343.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info343.acquired_card.as_deref(), Some("なりきりデビル+"));
}

#[test]
fn parse_week_status_joins_split_top_left_exam_counter() {
    let seq311 = vec![
        el_state("button", "300 審查基準", 0.7352, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "中間まで", 0.0944, 0.0281, 0.1222, 0.0219),
        el("text", "45/45", 0.4111, 0.0385, 0.1907, 0.0292),
        el("text", "6週", 0.1037, 0.0604, 0.1130, 0.0448),
    ];
    let ws = parse_week_status(&seq311, 18, 10);
    assert_eq!(ws.week, Some(4));
    assert_eq!(ws.weeks_to_exam, Some(6));
    assert_eq!(ws.weeks_remaining, Some(14));
}

#[test]
fn class_card_receipt_accepts_text_and_secondary_button_banners() {
    let cat = ScreenCatalog::from_names(
        &["深呼吸".to_string(), "深呼吸+".to_string()],
        &[],
        &[],
    );
    let opts = InspectOptions::default();
    let mut card_tile = el("tile", "深呼吸", 0.344, 0.421, 0.315, 0.200);
    card_tile.tile_class = "card".to_string();

    let seq294 = vec![
        el_state("button", "授業", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092, "secondary"),
        el("text", "39/45", 0.411, 0.050, 0.189, 0.029),
        el("text", "290", 0.509, 0.082, 0.107, 0.031),
        el("text", "【高難易度】", 0.239, 0.341, 0.122, 0.021),
        el("text", "授業終了時", 0.226, 0.358, 0.124, 0.022),
        card_tile,
        el("text", "深呼吸", 0.443, 0.620, 0.117, 0.029),
        el("text", "深呼吸", 0.428, 0.668, 0.159, 0.028),
        el("text", "集中+2", 0.244, 0.713, 0.130, 0.029),
    ];

    let info_text = inspect_produce_screen(&seq294, &cat, opts);
    assert_eq!(info_text.kind, ScreenKind::PopupReward);
    assert!(info_text.cues.iter().any(|c| c == "class_card_receipt"));
    assert_eq!(info_text.acquired_card.as_deref(), Some("深呼吸"));

    let mut with_btn = seq294.clone();
    with_btn[8] = el_state("button", "深呼吸", 0.106, 0.660, 0.791, 0.045, "secondary");
    let info_btn = inspect_produce_screen(&with_btn, &cat, opts);
    assert_eq!(info_btn.acquired_card.as_deref(), Some("深呼吸"));

    let mut upgraded = seq294.clone();
    upgraded[7] = el("text", "深呼吸+", 0.443, 0.620, 0.117, 0.029);
    upgraded[8] = el("text", "深呼吸+", 0.428, 0.668, 0.159, 0.028);
    let info_up = inspect_produce_screen(&upgraded, &cat, opts);
    assert_eq!(info_up.acquired_card.as_deref(), Some("深呼吸+"));

    let mut single_label = seq294;
    single_label.remove(8);
    let info_single = inspect_produce_screen(&single_label, &cat, opts);
    assert_eq!(info_single.kind, ScreenKind::PopupReward);
    assert!(info_single.cues.iter().any(|c| c == "class_card_receipt"));
    assert_eq!(info_single.acquired_card, None);
}

#[test]
fn class_card_receipt_accepts_empty_tile_text_when_centered_titles_agree() {
    let cat = ScreenCatalog::from_names(
        &[
            "思い出し笑い".to_string(),
            "思い出し笑い+".to_string(),
            "深呼吸".to_string(),
            "深呼吸+".to_string(),
        ],
        &[],
        &[],
    );
    let opts = InspectOptions::default();

    // Run #13 W2 `授業` card receipt (`/tmp/run13_ume_resumed_scene.json`):
    // OCR label `"思い出し笑い+"` sits just below the card tile bottom, leaving `tile.text == ""`,
    // while both centered titles below the tile agree on `"思い出し笑い+"`.
    let mut empty_card_tile = el("tile", "", 0.3593, 0.4333, 0.2815, 0.1771);
    empty_card_tile.tile_class = "card".to_string();

    let run13_w2 = vec![
        el_state("button", "授業", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state(
            "button",
            "審查基准 300",
            0.7333,
            0.0292,
            0.2222,
            0.0917,
            "secondary",
        ),
        el_state(
            "button",
            "思い出し笑い+",
            0.1056,
            0.6594,
            0.7889,
            0.0448,
            "secondary",
        ),
        el("text", "34/44", 0.4444, 0.051, 0.1556, 0.0281),
        el("text", "230", 0.5093, 0.0823, 0.1037, 0.0312),
        el("text", "【高難易度】", 0.2389, 0.3406, 0.1222, 0.0208),
        el("text", "授業終了時、", 0.2259, 0.3583, 0.1278, 0.0208),
        el("text", "思い出し笑い+", 0.3963, 0.6115, 0.2074, 0.024),
        el("text", "好印象+4", 0.2444, 0.7115, 0.1593, 0.0281),
        el("text", "好印象が3以上の場合、", 0.2444, 0.7406, 0.35, 0.0271),
        el("text", "?", 0.6056, 0.7344, 0.0685, 0.0375),
        el("text", "やる気+3", 0.6667, 0.7406, 0.1593, 0.0281),
        el("text", "見つかるといいですね』", 0.1056, 0.7937, 0.4074, 0.024),
        el("text", "ß", 0.7407, 0.9177, 0.0704, 0.0354),
        el("badge", "", 0.6056, 0.5573, 0.0222, 0.0125),
        empty_card_tile,
    ];

    let info = inspect_produce_screen(&run13_w2, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "class_card_receipt"));
    assert_eq!(info.acquired_card.as_deref(), Some("思い出し笑い+"));

    // Negative: non-empty `tile.text` mismatching `upper`/`lower` stays fail-closed.
    let mut mismatch_tile = run13_w2.clone();
    mismatch_tile[15].text = "深呼吸".to_string();
    let info_mismatch_tile = inspect_produce_screen(&mismatch_tile, &cat, opts);
    assert_eq!(info_mismatch_tile.kind, ScreenKind::PopupReward);
    assert!(info_mismatch_tile
        .cues
        .iter()
        .any(|c| c == "class_card_receipt"));
    assert_eq!(info_mismatch_tile.acquired_card, None);

    // Negative: empty `tile.text` with disagreeing `upper` vs `lower` stays fail-closed.
    let mut disagree_titles = run13_w2.clone();
    disagree_titles[7].text = "思い出し笑い".to_string();
    let info_disagree = inspect_produce_screen(&disagree_titles, &cat, opts);
    assert_eq!(info_disagree.kind, ScreenKind::PopupReward);
    assert!(info_disagree
        .cues
        .iter()
        .any(|c| c == "class_card_receipt"));
    assert_eq!(info_disagree.acquired_card, None);

    // Negative: empty `tile.text` with one centered title missing stays fail-closed.
    let mut missing_lower = run13_w2;
    missing_lower.remove(2);
    let info_missing = inspect_produce_screen(&missing_lower, &cat, opts);
    assert_eq!(info_missing.kind, ScreenKind::PopupReward);
    assert!(info_missing
        .cues
        .iter()
        .any(|c| c == "class_card_receipt"));
    assert_eq!(info_missing.acquired_card, None);
}

#[test]
fn home_hif_banner_classifies_as_lobby_not_scenario_select() {
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();

    // Live Home screen (`20261215-031625`) with `H.I.F応摆尔` mission banner,
    // `プロデュース中 9週目`, Home side/bottom widgets, and OCR-clipped `ホ一` / `ガシ`.
    let live_home_hif = vec![
        el_state("button", "B 100/100", 0.415, 0.023, 0.267, 0.029, "dim"),
        el("icon", "親爱度", 0.046, 0.326, 0.098, 0.075),
        el("icon", "プレゼント", 0.830, 0.323, 0.141, 0.078),
        el("icon", "活動费", 0.044, 0.417, 0.100, 0.077),
        el("icon", "ミッション", 0.837, 0.418, 0.133, 0.076),
        el("text", "お仕事", 0.044, 0.560, 0.104, 0.025),
        el("text", "H.I.F応摆尔", 0.057, 0.735, 0.120, 0.015),
        el("text", "ミッション", 0.070, 0.716, 0.113, 0.021),
        el_state("button", "プロデュース中 9週目", 0.252, 0.740, 0.380, 0.104, "secondary"),
        el("icon", "ショップ", 0.807, 0.689, 0.146, 0.101),
        el("text", "アイドル", 0.248, 0.899, 0.124, 0.040),
        el("text", "ホ一", 0.456, 0.925, 0.043, 0.016),
        el("text", "コンテスト", 0.615, 0.897, 0.150, 0.043),
        el("text", "ガシ", 0.820, 0.865, 0.076, 0.034),
    ];
    let info = inspect_produce_screen(&live_home_hif, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Lobby);
    assert!(!info.dangerous);

    // Same layout with bare `プロデュース` button and 540x960 pixel coordinates (scale-invariant).
    let pixel_home_hif: Vec<SceneItem> = live_home_hif
        .iter()
        .map(|it| {
            let mut c = it.clone();
            if c.text == "プロデュース中 9週目" {
                c.text = "プロデュース".to_string();
            }
            if let Some([x, y, w, h]) = c.box_xywh {
                c.box_xywh = Some([x * 540.0, y * 960.0, w * 540.0, h * 960.0]);
            }
            c
        })
        .collect();
    assert_eq!(
        inspect_produce_screen(&pixel_home_hif, &cat, opts).kind,
        ScreenKind::Lobby
    );

    // Real H.I.F scenario carousel with top-left `プロデュース` header & scenario chrome MUST stay ScenarioSelect.
    let real_hif_scenario = vec![
        el("text", "プロデュース", 0.05, 0.03, 0.24, 0.04),
        el("button", "遊び方", 0.75, 0.03, 0.18, 0.04),
        el("text", "H.I.F", 0.30, 0.35, 0.40, 0.08),
        el("text", "初星アイドルフェス選抜試験", 0.20, 0.45, 0.60, 0.04),
    ];
    assert_eq!(
        inspect_produce_screen(&real_hif_scenario, &cat, opts).kind,
        ScreenKind::ScenarioSelect
    );
}

#[test]
fn ssr_card_reveal_with_dimmed_guide_never_misclassifies_as_card_pick() {
    let cat = ScreenCatalog::from_names(
        &["スタンドプレー".to_string(), "スタンドプレー+".to_string()],
        &[],
        &[],
    );
    let opts = InspectOptions::default();

    // Exact live SSR card reveal overlay (`20261215-055733` Step 25..28) after `confirm_card`.
    let live_ssr_reveal = vec![
        el_state("button", "Da.レッスン asP", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.733, 0.019, 0.222, 0.092, "secondary"),
        el_state("button", "獲得ガイド", 0.744, 0.326, 0.178, 0.031, "dim"),
        el_state("button", "スタンドプレー+", 0.106, 0.659, 0.789, 0.045, "primary"),
        el_state("button", "+", 0.719, 0.917, 0.111, 0.062, "dim"),
        el("text", "22/45", 0.457, 0.042, 0.139, 0.025),
        el("text", "240", 0.513, 0.075, 0.096, 0.026),
        el("text", "スタンドプレー+", 0.380, 0.605, 0.243, 0.030),
        el("text", "パラメータ+12", 0.144, 0.714, 0.278, 0.025),
        el("text", "元気+7", 0.191, 0.740, 0.181, 0.029),
        el("text", "集中+7", 0.244, 0.768, 0.128, 0.029),
        el("text", "消費体力増加2ターン", 0.244, 0.798, 0.333, 0.027),
        el("text", "重複不可", 0.120, 0.828, 0.137, 0.022),
        el("tile", "", 0.363, 0.435, 0.274, 0.172),
    ];

    assert!(parse_event_choices(&live_ssr_reveal).choices.is_empty());
    let info = inspect_produce_screen(&live_ssr_reveal, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert_eq!(info.acquired_card.as_deref(), Some("スタンドプレー+"));
    assert!(info.cues.iter().any(|c| c == "card_popup"));

    // Even with an empty catalog, the dimmed-guide SSR reveal must NOT classify as CardPick or EventChoice.
    let info_empty = inspect_produce_screen(&live_ssr_reveal, &ScreenCatalog::default(), opts);
    assert_ne!(info_empty.kind, ScreenKind::CardPick);
    assert_ne!(info_empty.kind, ScreenKind::EventChoice);
    assert_eq!(info_empty.kind, ScreenKind::PopupReward);

    // Real card_pick screens MUST STILL classify as CardPick when `獲得ガイド` is active,
    // or when pick controls (`受け取る`/`再抽選`/`選択`) or multiple offer tiles are present.
    let mut active_guide = live_ssr_reveal.clone();
    active_guide[2].state = "secondary".to_string();
    assert_eq!(inspect_produce_screen(&active_guide, &cat, opts).kind, ScreenKind::CardPick);

    for ctrl in ["受け取る", "再抽選", "受け取るスキルカードを選んでください"] {
        let mut with_ctrl = live_ssr_reveal.clone();
        with_ctrl.push(el_state("button", ctrl, 0.32, 0.83, 0.35, 0.06, "dim"));
        assert_eq!(
            inspect_produce_screen(&with_ctrl, &cat, opts).kind,
            ScreenKind::CardPick,
            "pick control `{ctrl}` must keep CardPick"
        );
    }

    let mut two_tiles = live_ssr_reveal;
    two_tiles.push(el("tile", "深呼吸", 0.65, 0.435, 0.274, 0.172));
    assert_eq!(inspect_produce_screen(&two_tiles, &cat, opts).kind, ScreenKind::CardPick);
}

#[test]
fn hud_parsers_handle_merged_pill_slash_misread_stat_ring_icons_and_lesson_dial() {
    let cat = sample_catalog();

    // 1. Merged top-HUD `'45/45 370'` pill (`20261215-032140` Step 2).
    let merged_pill_scene = vec![
        el_state("button", "特别指導", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "300 審查基准", 0.733, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "45/45 370", 0.254, 0.041, 0.494, 0.082, "secondary"),
        el_state("button", "×終了", 0.785, 0.732, 0.215, 0.062, "secondary"),
    ];
    let ws_merged = parse_week_status(&merged_pill_scene, 18, 10);
    assert_eq!(ws_merged.stamina, Some(45));
    assert_eq!(ws_merged.max_stamina, Some(45));
    assert_eq!(ws_merged.p_points, Some(370));
    let cs_merged = parse_consult_shop(&merged_pill_scene, &cat, None, 0, 0);
    assert_eq!(cs_merged.p_points, Some(370));

    // Week 17 `visit_budget` also reads merged `'45/45 370'` cleanly.
    let w17_merged = vec![
        el_state("button", "最終まで 1 週", 0.044, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基准", 0.733, 0.029, 0.222, 0.092, "secondary"),
        el_state("button", "45/45 370", 0.254, 0.041, 0.494, 0.082, "secondary"),
    ];
    let ws_w17 = parse_week_status(&w17_merged, 18, 10);
    assert_eq!(ws_w17.week, Some(17));
    assert_eq!(ws_w17.stamina, Some(45));
    assert_eq!(ws_w17.max_stamina, Some(45));
    assert_eq!(ws_w17.p_points, Some(370));

    // 2. Stamina slash misread `'33745'` -> `33/45` (`20261215-060651` Step 33).
    for (raw_stamina, exp_cur, exp_max) in [
        ("33745", 33, 45),
        ("39145", 39, 45),
        ("33I45", 33, 45),
        ("33l45", 33, 45),
        ("33|45", 33, 45),
        ("9745", 9, 45),
    ] {
        let slash_misread = vec![
            el_state("button", "Vo.レッスン 日", 0.044, 0.019, 0.222, 0.092, "secondary"),
            el_state("button", "950 審查基準", 0.733, 0.019, 0.222, 0.092, "secondary"),
            el("text", raw_stamina, 0.446, 0.036, 0.159, 0.035),
            el("text", "320", 0.509, 0.073, 0.102, 0.030),
        ];
        let ws = parse_week_status(&slash_misread, 18, 10);
        assert_eq!(ws.stamina, Some(exp_cur), "raw={raw_stamina}");
        assert_eq!(ws.max_stamina, Some(exp_max), "raw={raw_stamina}");
        assert_eq!(ws.p_points, Some(320), "raw={raw_stamina}");
    }

    // When a real `/` stamina exists in the top HUD, slash-misread fallback must not override it.
    let with_real_slash = vec![
        el_state("button", "Vo.レッスン 日", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.733, 0.019, 0.222, 0.092, "secondary"),
        el("text", "34/45", 0.446, 0.036, 0.159, 0.035),
        el("text", "33745", 0.446, 0.450, 0.159, 0.035),
    ];
    let ws_real = parse_week_status(&with_real_slash, 18, 10);
    assert_eq!(ws_real.stamina, Some(34));
    assert_eq!(ws_real.max_stamina, Some(45));

    // Body-positioned `'33745'` (below HUD bar) or out-of-range cap must NOT parse as stamina.
    let body_only = vec![
        el_state("button", "Vo.レッスン 日", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基準", 0.733, 0.019, 0.222, 0.092, "secondary"),
        el("text", "33745", 0.446, 0.500, 0.159, 0.035),
    ];
    assert_eq!(parse_week_status(&body_only, 18, 10).stamina, None);

    // 3. `/3000` (`/cap`) stat-ring icon splits (`20261215-045509` Step 33).
    let ring_split = vec![
        el_state("button", "最終まで 7 週", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el_state("button", "950 審查基准", 0.733, 0.019, 0.222, 0.092, "secondary"),
        el("text", "37/45", 0.456, 0.040, 0.143, 0.029),
        el_state("button", "150", 0.480, 0.073, 0.132, 0.033, "dim"),
        el("icon", "373", 0.232, 0.458, 0.144, 0.106),
        el("icon", "/3000", 0.424, 0.464, 0.135, 0.122),
        el("text", "734", 0.478, 0.531, 0.100, 0.031),
        el("icon", "902", 0.633, 0.459, 0.139, 0.104),
        el("text", "/3000", 0.256, 0.560, 0.102, 0.023),
        el("text", "/3000", 0.639, 0.560, 0.115, 0.022),
        el("text", "六20.1%", 0.230, 0.588, 0.128, 0.018),
        el("text", "人28.9%", 0.428, 0.587, 0.128, 0.018),
    ];
    let ws_ring = parse_week_status(&ring_split, 18, 10);
    assert_eq!(ws_ring.stats.vo, Some(373));
    assert_eq!(ws_ring.stats.da, Some(734));
    assert_eq!(ws_ring.stats.vi, Some(902));

    // Inline stat + `/cap` inside a single ring icon (`'734 /3000'`).
    let ring_inline = vec![
        el("icon", "373 /3000", 0.232, 0.458, 0.144, 0.122),
        el("icon", "734/3000", 0.424, 0.464, 0.135, 0.122),
        el("icon", "902 /3000", 0.633, 0.459, 0.139, 0.122),
    ];
    let ws_inline = parse_week_status(&ring_inline, 18, 10);
    assert_eq!(ws_inline.stats.vo, Some(373));
    assert_eq!(ws_inline.stats.da, Some(734));
    assert_eq!(ws_inline.stats.vi, Some(902));

    // 4. Lesson `CLEARまで`/`PERFECTまで` dial target (`20261215-050544` Step 18, avoiding `'3ターン後'`).
    let live_lesson_dial = vec![
        el_state("button", "残りターン数 8", 0.028, 0.022, 0.222, 0.073, "dim"),
        el_state("button", "373", 0.754, 0.023, 0.218, 0.052, "primary"),
        el_state("button", "155", 0.382, 0.033, 0.235, 0.128, "secondary"),
        el_state("button", "SKIP", 0.870, 0.581, 0.104, 0.058, "secondary"),
        el("text", "CLEARまで", 0.422, 0.073, 0.159, 0.021),
        el("text", "3ターン後", 0.143, 0.120, 0.139, 0.022),
        el("text", "45", 0.798, 0.132, 0.065, 0.029),
    ];
    let hud_clear = parse_battle_hud(&live_lesson_dial);
    assert_eq!(hud_clear.clear_score, Some(155.0));
    assert_eq!(hud_clear.turns_left, Some(8));
    assert!(hud_clear.is_lesson_cue);
    assert!(!hud_clear.is_exam_cue);

    // Separate multi-digit target under `PERFECTまで` also recovers cleanly while ignoring `'2ターン後'`.
    let live_perfect_dial = vec![
        el_state("button", "残りターン数 5", 0.028, 0.022, 0.222, 0.073, "dim"),
        el("text", "PERFECTまで", 0.400, 0.065, 0.200, 0.022),
        el("text", "2ターン後", 0.140, 0.120, 0.140, 0.022),
        el("text", "240", 0.450, 0.095, 0.100, 0.032),
        el_state("button", "SKIP", 0.870, 0.581, 0.104, 0.058, "secondary"),
    ];
    let hud_perf = parse_battle_hud(&live_perfect_dial);
    assert_eq!(hud_perf.perfect_score, Some(240.0));

    // `'3ターン後'` alone after `CLEARまで` with no dial number must return `None` (never `3.0`).
    let turn_only = vec![
        el_state("button", "残りターン数 8", 0.028, 0.022, 0.222, 0.073, "dim"),
        el("text", "CLEARまで", 0.422, 0.073, 0.159, 0.021),
        el("text", "3ターン後", 0.143, 0.120, 0.139, 0.022),
        el_state("button", "SKIP", 0.870, 0.581, 0.104, 0.058, "secondary"),
    ];
    assert_eq!(parse_battle_hud(&turn_only).clear_score, None);
}

#[test]
fn consult_shop_strips_coin_icon_prefixes_and_rejects_malformed_prices() {
    let cat = sample_catalog();

    // Every coin-icon prefix `[P?℗©®$¥☃○●◎]` on tile price pills & service buttons.
    for (prefix, expected) in [
        ("P", 110),
        ("?", 100),
        ("℗", 90),
        ("©", 100),
        ("®", 75),
        ("$", 80),
        ("¥", 120),
        ("☃", 100),
        ("○", 60),
        ("●", 70),
        ("◎", 50),
    ] {
        let items = vec![
            el_state("button", "相談", 0.044, 0.019, 0.222, 0.092, "secondary"),
            el_state("button", "230", 0.389, 0.073, 0.222, 0.033, "dim"),
            el("tile", "静かな意志", 0.091, 0.376, 0.178, 0.100),
            el_state("button", &format!("{prefix} {expected}"), 0.082, 0.482, 0.193, 0.025, "secondary"),
            el("tile", "初星水", 0.518, 0.521, 0.178, 0.100),
            el_state("button", &format!("{prefix}{expected}"), 0.511, 0.627, 0.193, 0.025, "secondary"),
            el_state("button", &format!("{prefix} 強化 100"), 0.074, 0.729, 0.413, 0.056, "primary"),
            el_state("button", &format!("削除 {prefix}75"), 0.513, 0.729, 0.413, 0.056, "secondary"),
            el_state("button", "交換する", 0.335, 0.819, 0.332, 0.058, "primary"),
            el_state("button", "×終了", 0.785, 0.817, 0.215, 0.062, "secondary"),
        ];
        let cs = parse_consult_shop(&items, &cat, None, 0, 0);
        assert_eq!(cs.cards.len(), 1, "prefix={prefix}");
        assert_eq!(cs.cards[0].price, Some(expected), "card pill prefix={prefix}");
        assert_eq!(cs.drinks.len(), 1, "prefix={prefix}");
        assert_eq!(cs.drinks[0].price, Some(expected), "drink pill prefix={prefix}");
        assert_eq!(cs.upgrade_cost, Some(100), "upgrade button prefix={prefix}");
        assert_eq!(cs.delete_cost, Some(75), "delete button prefix={prefix}");
    }

    // Two-token SALE tile pills (`'P 75 52'` -> `52`, `'? 100 70'` -> `70`) and split adjacent `'強化'` + `'©100'`.
    let sale_and_split = vec![
        el_state("button", "相談", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("tile", "魅惑の視線", 0.091, 0.376, 0.178, 0.100),
        el_state("button", "P 75 52", 0.082, 0.482, 0.193, 0.025, "secondary"),
        el("tile", "初星水", 0.518, 0.521, 0.178, 0.100),
        el_state("button", "? 100 70", 0.511, 0.627, 0.193, 0.025, "secondary"),
        el_state("button", "強化", 0.074, 0.729, 0.233, 0.056, "primary"),
        el_state("button", "©100", 0.307, 0.729, 0.180, 0.056, "primary"),
        el_state("button", "区 削除 © 80", 0.513, 0.729, 0.413, 0.056, "secondary"),
        el_state("button", "交換する", 0.335, 0.819, 0.332, 0.058, "primary"),
        el_state("button", "終了", 0.785, 0.817, 0.215, 0.062, "secondary"),
    ];
    let cs_sale = parse_consult_shop(&sale_and_split, &cat, None, 0, 0);
    assert_eq!(cs_sale.cards[0].price, Some(52));
    assert_eq!(cs_sale.drinks[0].price, Some(70));
    assert_eq!(cs_sale.upgrade_cost, Some(100));
    assert_eq!(cs_sale.delete_cost, Some(80));

    // Malformed or ambiguous numbers MUST be rejected (`None` when no master fallback is supplied).
    for bad_pill in [
        "P 10070",
        "? 10070",
        "© 50 100",
        "© 100 70 50",
        "© 12.5",
        "© 50%",
        "© 100abc",
        "© 5",
        "© 900",
        "P $7 52",
    ] {
        let items = vec![
            el_state("button", "相談", 0.044, 0.019, 0.222, 0.092, "secondary"),
            el("tile", "静かな意志", 0.091, 0.376, 0.178, 0.100),
            el_state("button", bad_pill, 0.082, 0.482, 0.193, 0.025, "secondary"),
            el_state("button", "交換する", 0.335, 0.819, 0.332, 0.058, "primary"),
            el_state("button", "終了", 0.785, 0.817, 0.215, 0.062, "secondary"),
        ];
        let cs = parse_consult_shop(&items, &cat, None, 0, 0);
        assert_eq!(
            cs.cards[0].price, None,
            "malformed tile pill `{bad_pill}` must be rejected"
        );
    }

    for bad_svc in [
        "削除 10070",
        "削除 ©10070",
        "削除 100 200",
        "強化 ©50%",
        "強化 12.5",
        "削除 100/200",
        "強化 5",
        "強化 900",
        "削除 ©100abc",
    ] {
        let items = vec![
            el_state("button", "相談", 0.044, 0.019, 0.222, 0.092, "secondary"),
            el_state("button", bad_svc, 0.074, 0.729, 0.413, 0.056, "primary"),
            el_state("button", "交換する", 0.335, 0.819, 0.332, 0.058, "primary"),
            el_state("button", "終了", 0.785, 0.817, 0.215, 0.062, "secondary"),
        ];
        let cs = parse_consult_shop(&items, &cat, None, 0, 0);
        assert_eq!(
            cs.upgrade_cost.or(cs.delete_cost),
            None,
            "malformed service button `{bad_svc}` must be rejected"
        );
    }
}

#[test]
fn test_forced_event_upgrade_pick_without_cancel_unselected_and_selected() {
    let cards: Vec<String> = [
        "ステップの基本",
        "ステップの基本+",
        "視線の基本",
        "視線の基本+",
        "思考の基本",
        "タイミングの基本",
        "ステージングの基本",
        "シュプレヒコール+",
        "存在感+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let cat = ScreenCatalog::from_names(&cards, &[], &[]);
    let opts = InspectOptions::default();

    // Live W3 forced event `強化` (`20261219-094421` step 197):
    // short top-left `強化`, two `スキルカードが選択されていません` panes, 5 lit + dimmed deck tiles,
    // bottom center `+ 強化` button, and NO `キャンセル` button.
    let unselected = vec![
        el_state("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, "secondary"),
        el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        el("text", "スキルカードが選択されていません", 0.23, 0.18, 0.54, 0.025),
        el("text", "スキルカードが選択されていません", 0.23, 0.41, 0.54, 0.025),
        el("tile", "ステップの基本", 0.11, 0.54, 0.17, 0.095).with_tile_class("card"),
        el("tile", "視線の基本", 0.31, 0.54, 0.17, 0.095).with_tile_class("card"),
        el("tile", "思考の基本", 0.51, 0.54, 0.17, 0.095).with_tile_class("card"),
        el("tile", "タイミングの基本", 0.71, 0.54, 0.17, 0.095).with_tile_class("card"),
        el("tile", "ステージングの基本", 0.11, 0.65, 0.17, 0.095).with_tile_class("card"),
        el_state("tile", "視線の基本+", 0.31, 0.65, 0.17, 0.095, "dim").with_tile_class("card"),
        el_state("tile", "シュプレヒコール+", 0.51, 0.65, 0.17, 0.095, "dim").with_tile_class("card"),
        el_state("tile", "存在感+", 0.71, 0.65, 0.17, 0.095, "dim").with_tile_class("card"),
        el_state("button", "+ 強化", 0.32, 0.875, 0.36, 0.06, "dim"),
    ];
    let info_unsel = inspect_produce_screen(&unselected, &cat, opts);
    assert_eq!(info_unsel.kind, ScreenKind::UpgradePick);
    assert!(!info_unsel.dangerous);
    assert!(!info_unsel.in_consult_shop);

    let dp_unsel = parse_deck_picker(&unselected, &cat, "upgrade_pick");
    assert_eq!(dp_unsel.selected_name, None);
    assert!(!dp_unsel.confirm_enabled);
    assert_eq!(dp_unsel.confirm_el.as_ref().map(|e| e.text.as_str()), Some("+ 強化"));
    assert_eq!(dp_unsel.cancel_el, None);

    // Post-selection state: preview panes show before/after card and bottom `+ 強化` is enabled.
    let selected = vec![
        el_state("button", "強化", 0.0, 0.0219, 0.3944, 0.0437, "secondary"),
        el("text", "ステップの基本", 0.27, 0.11, 0.30, 0.03),
        el("text", "ステップの基本+", 0.27, 0.34, 0.32, 0.03),
        el("tile", "ステップの基本", 0.11, 0.54, 0.17, 0.095).with_tile_class("card"),
        el("tile", "視線の基本", 0.31, 0.54, 0.17, 0.095).with_tile_class("card"),
        el_state("tile", "シュプレヒコール+", 0.51, 0.65, 0.17, 0.095, "dim").with_tile_class("card"),
        el_state("button", "+ 強化", 0.32, 0.875, 0.36, 0.06, "primary"),
    ];
    let info_sel = inspect_produce_screen(&selected, &cat, opts);
    assert_eq!(info_sel.kind, ScreenKind::UpgradePick);
    assert!(!info_sel.dangerous);
    assert!(!info_sel.in_consult_shop);

    let dp_sel = parse_deck_picker(&selected, &cat, "upgrade_pick");
    assert_eq!(dp_sel.selected_name.as_deref(), Some("ステップの基本"));
    assert!(dp_sel.confirm_enabled);
    assert_eq!(dp_sel.confirm_el.as_ref().map(|e| e.text.as_str()), Some("+ 強化"));
}

#[test]
fn daily_reset_modal_wins_over_blurred_produce_screens_but_below_danger() {
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();

    // 1. Live W9 特別指導 blurred behind 05:00 JST 日付変更 modal (exact shape from stop_step10_training_wait_scene.json).
    let over_consult = vec![
        el("dialog", "日付変更", 0.037, 0.7365, 0.9278, 0.1708),
        el_state("button", "-70", 0.0556, 0.025, 0.3963, 0.099, "secondary"),
        el_state("button", "好調+", 0.3722, 0.6271, 0.2593, 0.0656, "dim"),
        el_state("button", "パラメータ追加", 0.6685, 0.6281, 0.2556, 0.0635, "primary"),
        el_state("button", "日付変更", 0.037, 0.7365, 0.7667, 0.049, "secondary"),
        el_state("button", "日付が変わりました。", 0.037, 0.7906, 0.9278, 0.1167, "secondary"),
        el_state("button", "タイトルへ", 0.3241, 0.876, 0.3537, 0.0625, "secondary"),
        el("text", "特別指導", 0.06, 0.02, 0.20, 0.03),
        el("text", "45/45", 0.4667, 0.0573, 0.1259, 0.0219),
        el("text", "138", 0.5037, 0.0813, 0.1019, 0.0354),
        el("tile", "楽観的", 0.0574, 0.1469, 0.2056, 0.1125).with_tile_class("card"),
    ];
    let info_consult = inspect_produce_screen(&over_consult, &cat, InspectOptions { in_consult: true, ..opts });
    assert_eq!(info_consult.kind, ScreenKind::Unknown);
    assert!(!info_consult.dangerous);
    assert!(!info_consult.in_consult_shop);
    assert!(!info_consult.danger.in_consult_shop);
    assert!(info_consult.cues.iter().any(|c| c == "日付変更"));
    assert_eq!(info_consult.modal_title.as_deref(), Some("日付変更"));

    // 2. Without `dialog` element (OCR read header as button/text only) over week_schedule, popup_reward, event_choice.
    let over_schedule = vec![
        el("text", "9/18週目", 0.05, 0.03, 0.25, 0.03),
        el("text", "45/45", 0.45, 0.05, 0.14, 0.03),
        el_state("button", "ボーカルレッスン", 0.10, 0.65, 0.25, 0.08, "secondary"),
        el_state("button", "休む", 0.72, 0.78, 0.20, 0.06, "secondary"),
        el_state("button", "日付変更", 0.037, 0.7365, 0.7667, 0.049, "secondary"),
        el_state("button", "日付が変わりました。", 0.037, 0.7906, 0.9278, 0.1167, "secondary"),
        el_state("button", "タイトルヘ", 0.3241, 0.876, 0.3537, 0.0625, "secondary"),
    ];
    let info_sched = inspect_produce_screen(&over_schedule, &cat, opts);
    assert_eq!(info_sched.kind, ScreenKind::Unknown);
    assert!(info_sched.cues.iter().any(|c| c == "日付変更"));

    let over_popup = vec![
        el("text", "スキルカード獲得", 0.30, 0.30, 0.40, 0.04),
        el("text", "Vo.が20上昇した", 0.30, 0.45, 0.40, 0.04),
        el_state("button", "日付変更", 0.037, 0.7365, 0.7667, 0.049, "secondary"),
        el_state("button", "日付が変わりました。", 0.037, 0.7906, 0.9278, 0.1167, "secondary"),
        el_state("button", "タイトルへ", 0.3241, 0.876, 0.3537, 0.0625, "secondary"),
    ];
    let info_popup = inspect_produce_screen(&over_popup, &cat, opts);
    assert_eq!(info_popup.kind, ScreenKind::Unknown);
    assert!(info_popup.cues.iter().any(|c| c == "日付変更"));

    // 3. Hard Danger ALWAYS still wins over 日付変更.
    let with_danger = vec![
        el("dialog", "日付変更", 0.037, 0.7365, 0.9278, 0.1708),
        el_state("button", "日付が変わりました。", 0.037, 0.7906, 0.9278, 0.1167, "secondary"),
        el_state("button", "タイトルへ", 0.3241, 0.876, 0.3537, 0.0625, "secondary"),
        el_state("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, "primary"),
    ];
    let info_danger = inspect_produce_screen(&with_danger, &cat, opts);
    assert_eq!(info_danger.kind, ScreenKind::Danger);
    assert!(info_danger.dangerous);
}

#[test]
fn login_bonus_split_en_header_never_misclassifies_as_event_choice() {
    let cat = ScreenCatalog::default();
    let opts = InspectOptions::default();

    // Exact live post-05:00-JST LOGIN BONUS capture (`stop_step4_post_reset_scene.json`):
    // `LOGIN` and `BONUS` split into two text boxes, `ログインボーナス` (contains `"ログ"`),
    // and white milestone card `150日ログインまで あとろ日 1,000` boxed as a secondary button.
    let split_login_bonus = vec![
        el_state("button", "150日ログインまで あとろ日 1,000", 0.487, 0.5406, 0.4778, 0.0917, "secondary"),
        el("icon", "1,500", 0.7574, 0.6823, 0.1222, 0.0917),
        el("text", "LOGIN", 0.3222, 0.0542, 0.1889, 0.0323),
        el("text", "BONUS", 0.4963, 0.0542, 0.187, 0.0312),
        el("text", "ログインボーナス", 0.1204, 0.0833, 0.7537, 0.0625),
        el("text", "5,000", 0.6889, 0.4, 0.1093, 0.025),
        el("text", "1,000", 0.3759, 0.7469, 0.1204, 0.0281),
        el("text", "100", 0.6, 0.7479, 0.087, 0.025),
        el("text", "再挑戦", 0.2352, 0.8198, 0.1333, 0.0437),
        el("text", "3", 0.3556, 0.8698, 0.0204, 0.0146),
        el("text", "100", 0.5111, 0.8708, 0.0796, 0.0229),
        el("text", "100", 0.7037, 0.8708, 0.0796, 0.0229),
    ];
    let info = inspect_produce_screen(&split_login_bonus, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Unknown);
    assert_ne!(info.kind, ScreenKind::EventChoice);
    assert!(!info.dangerous);
    assert!(info.cues.iter().any(|c| c == "ログインボーナス"));

    // Merged `LOGIN BONUS` header also classifies cleanly as Unknown (`ログインボーナス`).
    let merged_login_bonus = vec![
        el_state("button", "150日ログインまで あと10日 1,000", 0.487, 0.5406, 0.4778, 0.0917, "secondary"),
        el("text", "LOGIN BONUS", 0.3315, 0.0573, 0.3556, 0.0281),
        el("text", "ログインボーナス", 0.1185, 0.0833, 0.7556, 0.0625),
    ];
    let info_merged = inspect_produce_screen(&merged_login_bonus, &cat, opts);
    assert_eq!(info_merged.kind, ScreenKind::Unknown);
    assert!(!info_merged.dangerous);
    assert!(info_merged.cues.iter().any(|c| c == "ログインボーナス"));

    // Hard Danger ALWAYS still wins over `ログインボーナス`.
    let mut with_danger = split_login_bonus;
    with_danger.push(el_state("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, "primary"));
    let info_danger = inspect_produce_screen(&with_danger, &cat, opts);
    assert_eq!(info_danger.kind, ScreenKind::Danger);
    assert!(info_danger.dangerous);
}

#[test]
fn victory_live_mv_pre_start_never_misclassifies_as_event_choice() {
    let cat = ScreenCatalog::default();

    // Exact live landscape Victory Live MV pre-start capture (`stop_step43_post_mv_scene.json`).
    let mv_pre_start = vec![
        el_state("button", "AUTO 才ート", 0.4646, 0.7, 0.2094, 0.1056, "dim"),
        el("text", "Agitato", 0.3792, 0.2333, 0.1073, 0.0741),
        el("text", "葛城リーリヤ", 0.3823, 0.3167, 0.1396, 0.0593),
        el("text", "作詞：Ryo'LEFTY'Miyata", 0.3833, 0.3963, 0.1885, 0.0426),
        el("text", "作曲：Ryo'LEFTY'Miyata", 0.3823, 0.4278, 0.1917, 0.0463),
        el("text", "編曲：Ryo'LEFTY'Miyata", 0.3823, 0.4611, 0.1917, 0.0463),
        el("text", "初期カメラ：", 0.3219, 0.7259, 0.1323, 0.05),
        el("text", "カメラ設定はライブ撮影中でも切り替えられます", 0.3146, 0.8204, 0.3771, 0.037),
        el("text", "TAP TO START", 0.4281, 0.8889, 0.1448, 0.0426),
    ];

    for post_produce in [false, true] {
        let opts = InspectOptions {
            post_produce,
            ..Default::default()
        };
        let info = inspect_produce_screen(&mv_pre_start, &cat, opts);
        assert_eq!(info.kind, ScreenKind::PopupReward);
        assert_ne!(info.kind, ScreenKind::EventChoice);
        assert!(!info.dangerous);
        assert!(info.cues.iter().any(|c| c == "TAP TO START"));
        assert!(info.cues.iter().any(|c| c == "victory_live_start"));
    }

    // Even if `TAP TO START` fades out on a pulsing frame, `AUTO オート` + `初期カメラ`
    // must stay `PopupReward` (never fall through to `EventChoice`).
    let without_prompt: Vec<_> = mv_pre_start
        .iter()
        .filter(|e| e.text != "TAP TO START")
        .cloned()
        .collect();
    let info_pulse = inspect_produce_screen(&without_prompt, &cat, InspectOptions::default());
    assert_eq!(info_pulse.kind, ScreenKind::PopupReward);
    assert!(info_pulse.cues.iter().any(|c| c == "victory_live_start"));

    // Title screen `TAP TO START` without live camera cues must NOT match `victory_live_start`.
    let title_screen = vec![
        el("text", "学園アイドルマスター", 0.25, 0.20, 0.50, 0.10),
        el("text", "TAP TO START", 0.35, 0.85, 0.30, 0.04),
    ];
    let info_title = inspect_produce_screen(&title_screen, &cat, InspectOptions::default());
    assert_eq!(info_title.kind, ScreenKind::Unknown);

    // Hard Danger ALWAYS still wins over Victory Live MV pre-start.
    let mut with_danger = mv_pre_start;
    with_danger.push(el_state("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, "primary"));
    let info_danger = inspect_produce_screen(&with_danger, &cat, InspectOptions::default());
    assert_eq!(info_danger.kind, ScreenKind::Danger);
    assert!(info_danger.dangerous);
}

#[test]
fn full_hp_event_recovery_modal_never_misclassifies_as_consult() {
    let cat = ScreenCatalog::default();

    // Exact live capture (`stop_w13_step25_scene.json`) after confirming an `おでかけ` choice at 45/45 HP.
    let modal = vec![
        el("dialog", "+", 0.037, 0.7073, 0.9259, 0.199),
        el_state("button", "80", 0.2444, 0.0979, 0.1444, 0.0292, "secondary"),
        el("icon", "641", 0.4315, 0.1938, 0.1407, 0.1021),
        el("icon", "1306", 0.6481, 0.1948, 0.1648, 0.1031),
        el_state(
            "button",
            "最大体力の60％分国覆 Pドリンク （SR以上）を退択て得 好印象関保の力一ドを択て得",
            0.1519,
            0.3781,
            0.7574,
            0.1208,
            "secondary",
        ),
        el_state("button", "新しいお仕事の話ですか？", 0.0815, 0.5177, 0.8389, 0.0583, "primary"),
        el_state("button", "紫雲さん係でしよ", 0.0852, 0.5865, 0.8315, 0.0688, "dim"),
        el_state("button", "確認", 0.037, 0.7073, 0.7667, 0.049, "dim"),
        el_state("button", "X キャンセル", 0.1259, 0.875, 0.3556, 0.0625, "secondary"),
        el_state("button", "選択する", 0.5222, 0.8771, 0.3519, 0.0583, "primary"),
        el("text", "45/45", 0.4556, 0.0635, 0.1407, 0.0271),
        el("text", "P", 0.413, 0.1052, 0.0241, 0.0135),
        el("text", "190", 0.5111, 0.0938, 0.0944, 0.0302),
        el("text", "513", 0.2722, 0.2677, 0.087, 0.0271),
        el("text", "体力が最大なので回復効果は発動しません。", 0.0778, 0.7823, 0.6593, 0.026),
        el("text", "次に進みますか?", 0.0778, 0.8115, 0.2741, 0.024),
    ];

    let info = inspect_produce_screen(&modal, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::SetupModal);
    assert_ne!(info.kind, ScreenKind::Consult);
    assert!(!info.dangerous);
    assert_eq!(info.modal_title.as_deref(), Some("体力最大回復確認"));
    assert!(info.cues.iter().any(|c| c == "体力最大回復確認"));

    // Hard Danger ALWAYS still wins over the full-HP event recovery modal.
    let mut with_billing = modal.clone();
    with_billing.push(el_state("button", "ジュエル購入", 0.25, 0.50, 0.50, 0.06, "primary"));
    let info_danger = inspect_produce_screen(&with_billing, &cat, InspectOptions::default());
    assert_eq!(info_danger.kind, ScreenKind::Danger);
    assert!(info_danger.dangerous);

    // Missing the full-HP recovery copy must NOT match `体力最大回復確認`.
    let without_copy: Vec<_> = modal
        .iter()
        .filter(|e| !e.text.contains("回復効果は発動しません"))
        .cloned()
        .collect();
    let info_no_copy = inspect_produce_screen(&without_copy, &cat, InspectOptions::default());
    assert_ne!(info_no_copy.modal_title.as_deref(), Some("体力最大回復確認"));

    // Dimmed `選択する` button must NOT match `体力最大回復確認`.
    let mut with_dim_confirm = modal;
    for e in &mut with_dim_confirm {
        if e.text == "選択する" {
            e.state = "dim".to_string();
        }
    }
    let info_dim = inspect_produce_screen(&with_dim_confirm, &cat, InspectOptions::default());
    assert_ne!(info_dim.modal_title.as_deref(), Some("体力最大回復確認"));
}


#[test]
fn legend_week8_consult_and_sp_lesson_masterdata_tier_gains_end_to_end() {
    use gk_produce::{
        ProduceMaster, StatMap, WeekHeuristicParams, WeekOptionInput, WeekStatus,
        recommend_week_action,
    };

    let m = ProduceMaster::from_json(
        r#"{
          "scenario": {
            "id": "produce-006",
            "name": "レジェンド",
            "total_weeks": 18,
            "midterm_week": 10,
            "final_week": 18,
            "stat_cap": 3000
          },
          "schedule": [
            {"week": 4, "phase": "early", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 1, "exam_kind": null, "event_phase": null},
            {"week": 7, "phase": "early", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 2, "exam_kind": null, "event_phase": null},
            {"week": 8, "phase": "early", "steps": ["consult"], "labels": ["相談"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 9, "phase": "early", "steps": ["special_guidance"], "labels": ["特別指導"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 10, "phase": "midterm", "steps": ["midterm_exam"], "labels": ["中間試験"], "lesson_tier": null, "exam_kind": "midterm", "event_phase": null},
            {"week": 12, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 3, "exam_kind": null, "event_phase": null},
            {"week": 14, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 4, "exam_kind": null, "event_phase": null},
            {"week": 16, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 5, "exam_kind": null, "event_phase": null},
            {"week": 17, "phase": "late", "steps": ["consult", "special_guidance"], "labels": ["相談", "特別指導"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 18, "phase": "final", "steps": ["final_exam"], "labels": ["最終試験"], "lesson_tier": null, "exam_kind": "final", "event_phase": null}
          ],
          "lessons": {
            "tiers": {
              "1": {"tier": 1, "week": 4, "turns": 8, "normal": {"clear_score": 60, "perfect_score": 120, "stat_gain_perfect": 120}, "sp": {"clear_score": 85, "perfect_score": 160, "stat_gain_perfect": 160}},
              "2": {"tier": 2, "week": 7, "turns": 8, "normal": {"clear_score": 80, "perfect_score": 160, "stat_gain_perfect": 160}, "sp": {"clear_score": 105, "perfect_score": 210, "stat_gain_perfect": 210}},
              "3": {"tier": 3, "week": 12, "turns": 8, "normal": {"clear_score": 120, "perfect_score": 240, "stat_gain_perfect": 240}, "sp": {"clear_score": 155, "perfect_score": 310, "stat_gain_perfect": 310}},
              "4": {"tier": 4, "week": 14, "turns": 8, "normal": {"clear_score": 190, "perfect_score": 380, "stat_gain_perfect": 380}, "sp": {"clear_score": 230, "perfect_score": 460, "stat_gain_perfect": 460}},
              "5": {"tier": 5, "week": 16, "turns": 8, "normal": {"clear_score": 315, "perfect_score": 630, "stat_gain_perfect": 630}, "sp": {"clear_score": 355, "perfect_score": 710, "stat_gain_perfect": 710}}
            }
          }
        }"#,
    )
    .unwrap();

    // 1. Android Week 8 (`中間まで 2週`, stamina 18/40, P-points 700 shifted to cy=0.135):
    //    Must parse p_points=700, next_is_oikomi=false, and pick `consult` instead of `rest`.
    let w8_scene = vec![
        SceneItem::with_box("text", "中間まで 2週", [0.05, 0.07, 0.25, 0.04]),
        SceneItem::with_box("text", "18/40", [0.45, 0.08, 0.15, 0.03]),
        SceneItem::with_box("text", "700", [0.50, 0.12, 0.09, 0.03]), // cy = 0.135
        SceneItem::with_box("button", "相談", [0.30, 0.74, 0.22, 0.06]),
        SceneItem::with_box("button", "休む", [0.64, 0.74, 0.22, 0.06]),
    ];
    let parsed_w8 = parse_week_status(&w8_scene, 18, 10);
    assert_eq!(parsed_w8.week, Some(8));
    assert_eq!(parsed_w8.p_points, Some(700));
    assert!(!parsed_w8.next_is_oikomi);

    let to_inputs = |opts: &[gk_produce_ui::ParsedWeekOption]| -> Vec<WeekOptionInput> {
        opts.iter()
            .map(|o| WeekOptionInput {
                kind: Some(o.kind.clone()),
                stat: o.stat.clone(),
                sp: o.sp,
                stamina_cost: o.stamina_cost,
                expected_gain: o.expected_gain,
                raw_label: None,
            })
            .collect()
    };

    let status_w8 = WeekStatus {
        week: parsed_w8.week.unwrap(),
        total_weeks: Some(parsed_w8.total_weeks),
        midterm_week: Some(parsed_w8.midterm_week),
        weeks_to_exam: parsed_w8.weeks_to_exam,
        difficulty: Some("legend".into()),
        stamina: parsed_w8.stamina,
        max_stamina: parsed_w8.max_stamina,
        stats: StatMap::new(500.0, 480.0, 520.0),
        p_points: parsed_w8.p_points.unwrap_or(0),
        next_is_oikomi: parsed_w8.next_is_oikomi,
        next_is_exam: parsed_w8.next_is_exam,
        ..Default::default()
    };
    let rec_w8 = recommend_week_action(
        &status_w8,
        &to_inputs(&parsed_w8.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w8.kind, "consult", "W8 with 700P must choose 相談 over 休む: {rec_w8:?}");

    // Defense-in-depth: even if caller mistakenly passes next_is_oikomi=true on Legend W8,
    // `recommend_week_action` checks `master.week_schedule(9)` (特別指導) and still chooses `consult`.
    let mut forced_flag = status_w8.clone();
    forced_flag.next_is_oikomi = true;
    let rec_w8_forced = recommend_week_action(
        &forced_flag,
        &to_inputs(&parsed_w8.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w8_forced.kind, "consult");

    // 2. Android Week 16 (Tier 5: SP +710 vs Normal +630) with floating `SP` badge above Da.レッス:
    //    `parse_week_status` sets sp=true and expected_gain=None so `recommend_week_action` uses
    //    `master.lesson_spec(16, true)` (+710) and strongly prefers SP Da over normal Vo and consult.
    let w16_scene = vec![
        SceneItem::with_box("text", "最終まで 2週", [0.05, 0.07, 0.25, 0.04]),
        SceneItem::with_box("text", "26/40", [0.45, 0.08, 0.15, 0.03]),
        SceneItem::with_box("text", "620", [0.50, 0.113, 0.09, 0.03]), // cy = 0.128
        SceneItem::with_box("text", "SP", [0.455, 0.720, 0.075, 0.030]),
        SceneItem::with_box("text", "Vo.レッスン", [0.176, 0.831, 0.193, 0.025]),
        SceneItem::with_box("text", "Da.レッス", [0.398, 0.830, 0.202, 0.028]),
        SceneItem::with_box("button", "相談", [0.680, 0.800, 0.200, 0.050]),
    ];
    let parsed_w16 = parse_week_status(&w16_scene, 18, 10);
    assert_eq!(parsed_w16.week, Some(16));
    assert_eq!(parsed_w16.p_points, Some(620));
    assert!(!parsed_w16.next_is_oikomi);
    let da_opt = parsed_w16
        .options
        .iter()
        .find(|o| o.stat.as_deref() == Some("da"))
        .unwrap();
    assert!(da_opt.sp);
    assert_eq!(da_opt.expected_gain, None);

    let status_w16 = WeekStatus {
        week: 16,
        total_weeks: Some(18),
        midterm_week: Some(10),
        weeks_to_exam: Some(2),
        difficulty: Some("legend".into()),
        stamina: parsed_w16.stamina,
        max_stamina: parsed_w16.max_stamina,
        stats: StatMap::new(1400.0, 1400.0, 1400.0),
        stat_weights: Some(StatMap::new(1.0, 1.0, 1.0)),
        p_points: parsed_w16.p_points.unwrap_or(0),
        next_is_oikomi: parsed_w16.next_is_oikomi,
        next_is_exam: parsed_w16.next_is_exam,
        ..Default::default()
    };
    let rec_w16 = recommend_week_action(
        &status_w16,
        &to_inputs(&parsed_w16.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w16.kind, "lesson");
    assert_eq!(rec_w16.stat.as_deref(), Some("da"));
    assert!(
        rec_w16.reason.contains("+710"),
        "W16 SP lesson must use masterdata tier-5 gain (+710), got: {}",
        rec_w16.reason
    );
    let vo_score = rec_w16
        .ranked
        .iter()
        .find(|r| r.kind == "lesson" && r.stat.as_deref() == Some("vo"))
        .unwrap();
    assert!(
        vo_score.reason.contains("+630"),
        "W16 normal lesson must use masterdata tier-5 gain (+630), got: {}",
        vo_score.reason
    );
    assert!(rec_w16.ranked[0].score > vo_score.score + 100.0);
}


/// The pickers' `ScreenCatalog` returns the same canonical spelling the resolver does.
#[test]
fn real_screen_catalog_returns_canonical_spelling() {
    let rules_dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .join("server/gk/exam/rules");
    let cards = gk_rules::load_cards(&rules_dir).unwrap();
    let drinks = gk_rules::load_drinks(&rules_dir).unwrap();
    let items = gk_rules::load_item_db(&rules_dir).unwrap();
    let aliases = gk_rules::RuleAliases::load(&rules_dir).unwrap();
    let cat = ScreenCatalog::from_rules(&cards, &drinks, &items).with_aliases(&aliases);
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

#[test]
fn test_w9_special_training_with_honban_zenya_not_misclassified_as_pitem_popup() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact OCR texts/boxes from saved W9 `特別指導` scene (`blocker_w9_special_scene.json`)
    // where selecting `本番前夜+` displays `レッスン開始時手札に入る` (a P-item trigger phrase).
    let w9_special = vec![
        el_state("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基準 300", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "120", 0.3889, 0.0729, 0.2222, 0.0333, "dim"),
        el_state("button", "コスト値- P 20", 0.0593, 0.3865, 0.2741, 0.0708, "primary"),
        el_state("button", "やる気+ P 40", 0.363, 0.3865, 0.2741, 0.0708, "primary"),
        el_state("button", "好印象+ P 40", 0.6667, 0.3865, 0.2741, 0.0708, "primary"),
        el_state("button", "カスタマイズ", 0.3259, 0.8187, 0.35, 0.0583, "primary"),
        el_state("button", "終了", 0.7852, 0.8167, 0.2148, 0.0625, "secondary"),
        el_state("button", "国", 0.5852, 0.9167, 0.1111, 0.0625, "dim"),
        el("text", "45/45", 0.4611, 0.0427, 0.1352, 0.025),
        el("text", "本番前夜+", 0.2648, 0.1375, 0.1907, 0.0281),
        el("text", "レッスン開始時手札に入る", 0.2704, 0.1771, 0.4, 0.024),
        el("text", "好印象+5", 0.3926, 0.2042, 0.1574, 0.025),
        el("text", "やる気+4", 0.3907, 0.2323, 0.1611, 0.025),
        el("text", "レッスン中1回", 0.2685, 0.2604, 0.2278, 0.026),
        el("text", "カスタマイズメニュー", 0.3519, 0.3573, 0.2944, 0.0177),
        el("text", "カスタマイズ可能スキルカードあと1枚", 0.2463, 0.7854, 0.5111, 0.0177),
        el("tile", "本番前夜", 0.05, 0.1417, 0.2037, 0.1146),
        el("tile", "幸せのおまじない", 0.0667, 0.6208, 0.2, 0.1125),
        el("tile", "手拍子", 0.0667, 0.4958, 0.2, 0.1125),
        el("tile", "励まし", 0.7333, 0.6208, 0.2019, 0.1125),
        el("tile", "冒険心", 0.7333, 0.4958, 0.2, 0.1125),
        el("tile", "成長痛", 0.2889, 0.6208, 0.2019, 0.1125),
        el("tile", "ファンシーチャーム", 0.5111, 0.4958, 0.2, 0.1125),
        el("tile", "みんな大好き", 0.2889, 0.4958, 0.2, 0.1125),
        el("tile", "本番前夜", 0.5111, 0.6208, 0.2019, 0.1125),
    ];
    let info = inspect_produce_screen(&w9_special, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Consult);
    assert!(!info.cues.iter().any(|c| c == "pitem_popup"));

    // Forced `upgrade_pick` (no cancel button) previewing `本番前夜` (`レッスン開始時手札に入る`)
    // must classify as `UpgradePick`, not `PopupReward` (`pitem_popup`).
    let forced_upgrade = vec![
        el_state("button", "スキルカード強化", 0.04, 0.02, 0.32, 0.06, "secondary"),
        el("text", "本番前夜", 0.26, 0.14, 0.20, 0.03),
        el("text", "レッスン開始時手札に入る", 0.27, 0.18, 0.40, 0.025),
        el("tile", "本番前夜", 0.10, 0.50, 0.20, 0.11),
        el_state("button", "強化する", 0.35, 0.82, 0.30, 0.06, "primary"),
    ];
    let up_info = inspect_produce_screen(&forced_upgrade, &cat, opts);
    assert_eq!(up_info.kind, ScreenKind::UpgradePick);
    assert!(!up_info.cues.iter().any(|c| c == "pitem_popup"));

    // Genuine P-item popup whose effect text mentions `ランダムなスキルカードを強化` (even if
    // boxed as `button` at y >= 0.78) must STILL classify as `PopupReward` (`pitem_popup`).
    let real_pitem = vec![
        el("button", "中間まで 9 週", 0.044, 0.029, 0.222, 0.092),
        el("button", "300 審查基準", 0.735, 0.029, 0.222, 0.092),
        el("text", "36/36", 0.45, 0.051, 0.159, 0.028),
        el("button", "?美鈴からの贈り物", 0.294, 0.66, 0.602, 0.045),
        el("text", "ボーカルSPレッスン終了時、ボーカルが400以上", 0.111, 0.713, 0.761, 0.027),
        el("button", "ランダムなスキルカードを強化", 0.143, 0.771, 0.517, 0.024),
    ];
    let pi_info = inspect_produce_screen(&real_pitem, &cat, opts);
    assert_eq!(pi_info.kind, ScreenKind::PopupReward);
    assert!(pi_info.cues.iter().any(|c| c == "pitem_popup"));
}

#[test]
fn test_w11_outing_nemuke_merged_banner_classifies_as_popup_reward() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact saved W11 `おでかけ` `眠気` reveal (`blocker_w11_nemuke_scene.json`):
    // the card info banner merges card name + flag into one wide secondary button
    // (`眠気 レッスン中1回`) which `parse_event_choices` picks up as a single choice.
    let w11_nemuke = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "10", 0.337, 0.3354, 0.1111, 0.0688, "dim"),
        el_state("button", "眠気 レッスン中1回", 0.1, 0.6573, 0.7981, 0.0917, "secondary"),
        el("text", "25/45", 0.4463, 0.0479, 0.1537, 0.0312),
        el("text", "10", 0.5389, 0.0833, 0.0704, 0.0281),
        el("text", "0", 0.5722, 0.5813, 0.0389, 0.0177),
        el("text", "眠気", 0.4667, 0.6073, 0.0685, 0.0229),
        el("tile", "", 0.3667, 0.4375, 0.2685, 0.1646),
    ];
    let info = inspect_produce_screen(&w11_nemuke, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info.acquired_card.as_deref(), Some("眠気"));

    // Variant where OCR misses the separate `眠気` text and reads flag-first (`レッスン中1回 眠気`).
    let w11_nemuke_flag_first = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "レッスン中1回 眠気", 0.1, 0.6573, 0.7981, 0.0917, "secondary"),
        el("text", "25/45", 0.4463, 0.0479, 0.1537, 0.0312),
        el("tile", "", 0.3667, 0.4375, 0.2685, 0.1646),
    ];
    let info_rev = inspect_produce_screen(&w11_nemuke_flag_first, &cat, opts);
    assert_eq!(info_rev.kind, ScreenKind::PopupReward);
    assert!(info_rev.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info_rev.acquired_card.as_deref(), Some("眠気"));

    // Real W11 `おでかけ` event choices must STILL classify as `EventChoice`.
    let w11_outing_choices = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el("text", "25/45", 0.4463, 0.0479, 0.1537, 0.0312),
        el_state("button", "応援してます", 0.10, 0.50, 0.80, 0.06, "dim"),
        el_state("button", "ファンです！", 0.10, 0.59, 0.80, 0.06, "dim"),
        el_state("button", "一言ください!", 0.10, 0.68, 0.80, 0.06, "secondary"),
    ];
    assert_eq!(
        classify_produce_screen(&w11_outing_choices, &cat, opts),
        ScreenKind::EventChoice
    );
}

#[test]
fn test_w13_supply_ssr_card_reveal_with_icon_prefix_and_kana_confusable() {
    let cat = sample_catalog().with_card_names(&[
        "輝くキミへ".to_string(),
        "輝くキミへ+".to_string(),
    ]);
    let opts = InspectOptions::default();

    // Exact saved W13 `活動支給` SSR reveal (`blocker_w13_cardreveal_scene.json`),
    // tested with both plain `"輝くキミへ+"` and icon-prefixed `"£ 輝くキミヘ+"`
    // (leading `£` glyph + katakana `ヘ` vs hiragana `へ`, plus tile `"輝くキ三へ"`).
    for banner_text in ["輝くキミへ+", "£ 輝くキミヘ+"] {
        let scene = vec![
            el_state("button", "審查基準", 0.7333, 0.0187, 0.2241, 0.1083, "secondary"),
            el_state("button", "獲得ガイド", 0.7444, 0.326, 0.1778, 0.0312, "dim"),
            el_state("button", banner_text, 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
            el_state("button", "国", 0.5852, 0.9167, 0.1111, 0.0833, "dim"),
            el_state("button", "+", 0.7185, 0.9167, 0.113, 0.0625, "dim"),
            el("text", "活動支給", 0.0963, 0.0281, 0.1204, 0.0219),
            el("text", "45/45", 0.4537, 0.0396, 0.1593, 0.0302),
            el("text", "270", 0.5074, 0.0719, 0.1, 0.0312),
            el("text", "950", 0.7481, 0.0667, 0.063, 0.0187),
            el("text", "やる", 0.2259, 0.4344, 0.0648, 0.0187),
            el("text", "の50%", 0.1574, 0.5177, 0.1, 0.0229),
            el("text", "輝くキミヘ+", 0.4019, 0.6208, 0.1963, 0.025),
            el("text", "やる気消費4", 0.1815, 0.7135, 0.2, 0.025),
            el("text", "スキルカード使用数追加+1", 0.187, 0.7396, 0.4815, 0.0281),
            el("text", "以降、スキルカード使用時、", 0.1444, 0.7708, 0.463, 0.024),
            el("text", "好印象の", 0.6796, 0.7698, 0.1463, 0.025),
            el("text", "50％分パラメータ上昇", 0.1185, 0.799, 0.35, 0.024),
            el("text", "重複不可レッスン中1回", 0.1148, 0.826, 0.3722, 0.025),
            el("tile", "輝くキ三へ", 0.3407, 0.4188, 0.3167, 0.2),
        ];
        let info = inspect_produce_screen(&scene, &cat, opts);
        assert_eq!(info.kind, ScreenKind::PopupReward, "banner={banner_text}");
        assert!(info.cues.iter().any(|c| c == "card_popup"), "banner={banner_text}");
        assert_eq!(info.acquired_card.as_deref(), Some("輝くキミへ+"), "banner={banner_text}");
    }
}

#[test]
fn test_passive_acquire_trigger_toasts_not_misclassified_as_reward_pick() {
    let cat = sample_catalog();
    let opts = InspectOptions::default();

    // Exact Run #1 W2 `seq=726` (`scene-229.png`): passive support-card ability toast
    // `Pアイテム獲得時、ビジュアル 上昇+11（プロデュース中6 回)` during post-reward transition
    // must NOT be classified as `DrinkPick` (and must not set `is_pitem` or `has_confirm`).
    let seq_726 = vec![
        el_state("button", "中間まで 8週", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el("icon", "210", 0.213, 0.1719, 0.1481, 0.1052),
        el("icon", "192", 0.4333, 0.1719, 0.1481, 0.1052),
        el("icon", "302", 0.6815, 0.1854, 0.1185, 0.0896),
        el_state(
            "button",
            "Pアイテム獲得時、ビジュアル 上昇+11（プロデュース中6 回)",
            0.037,
            0.3417,
            0.6315,
            0.0938,
            "secondary",
        ),
        el_state("button", "広", 0.0556, 0.7083, 0.3926, 0.0333, "dim"),
        el("text", "31/36", 0.4481, 0.05, 0.1537, 0.0292),
        el("text", "80", 0.5407, 0.0823, 0.0685, 0.0292),
        el("text", "C", 0.6889, 0.1906, 0.0667, 0.0365),
        el("text", "/3000", 0.2315, 0.274, 0.1093, 0.0219),
        el("text", "/3000", 0.4519, 0.274, 0.1093, 0.0219),
        el("text", "/3000", 0.6667, 0.2729, 0.1204, 0.025),
        el("text", "……ふふ、明日は筋肉痛で動けないね。", 0.1222, 0.7656, 0.6333, 0.024),
        el("text", "+'", 0.8889, 0.9333, 0.037, 0.0177),
    ];
    let info = inspect_produce_screen(&seq_726, &cat, opts);
    assert_eq!(info.kind, ScreenKind::Unknown, "info={info:?}");
    let dp = parse_drink_offers(&seq_726, &cat);
    assert!(!dp.is_pitem, "dp={dp:?}");
    assert!(!dp.has_confirm, "dp={dp:?}");

    // Same guard for Pドリンク獲得時 and スキルカード獲得時 toasts with body chrome
    // (must never classify as `DrinkPick` or `CardPick`).
    for toast in [
        "Pアイテム獲得時、ビジュアル 上昇+11（プロデュース中6 回)",
        "Pドリンク獲得時、ボーカル上昇+7",
        "スキルカード獲得時、ダンス上昇+5",
        "メンタルスキルカード獲得 時、 ビジュアル上昇+2",
    ] {
        let scene = vec![
            el_state("button", "中間まで 8週", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
            el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
            el_state("button", toast, 0.037, 0.3417, 0.6315, 0.0938, "secondary"),
            el_state("button", "広", 0.0556, 0.7083, 0.3926, 0.0333, "dim"),
            el("text", "31/36", 0.4481, 0.05, 0.1537, 0.0292),
            el("text", "80", 0.5407, 0.0823, 0.0685, 0.0292),
        ];
        let inf = inspect_produce_screen(&scene, &cat, opts);
        assert_eq!(inf.kind, ScreenKind::Unknown, "toast={toast} inf={inf:?}");
    }

    // Genuine reward offer headers MUST still classify even when a passive `獲得時` toast coexists.
    let real_pitem_offer = vec![
        el("text", "Pアイテム獲得", 0.30, 0.08, 0.40, 0.04),
        el_state(
            "button",
            "Pアイテム獲得時、ビジュアル 上昇+11（プロデュース中6 回)",
            0.037,
            0.3417,
            0.6315,
            0.0938,
            "secondary",
        ),
        el_state("button", "受け取る", 0.32, 0.83, 0.36, 0.06, "primary"),
    ];
    assert_eq!(
        classify_produce_screen(&real_pitem_offer, &cat, opts),
        ScreenKind::DrinkPick
    );
    let real_drink_offer = vec![
        el("text", "Pドリンク獲得", 0.30, 0.08, 0.40, 0.04),
        el_state("button", "Pドリンク獲得時、ボーカル上昇+7", 0.037, 0.3417, 0.6315, 0.0938, "secondary"),
    ];
    assert_eq!(
        classify_produce_screen(&real_drink_offer, &cat, opts),
        ScreenKind::DrinkPick
    );
    let real_card_offer = vec![
        el("text", "スキルカード獲得", 0.30, 0.08, 0.40, 0.04),
        el_state("button", "スキルカード獲得時、ダンス上昇+5", 0.037, 0.3417, 0.6315, 0.0938, "secondary"),
    ];
    assert_eq!(
        classify_produce_screen(&real_card_offer, &cat, opts),
        ScreenKind::CardPick
    );
}

#[test]
fn test_w3_change_pick_clipped_header_does_not_fuzzy_match_imechen_selected_name() {
    // Exact live Run #1 Week 3 `change_pick` frame (`20261221-191406-初-legend-葛城リーリヤ_白線_`,
    // seq 17 / step 3): top-left header `チェン` previously fuzzy-matched `イメチェン` (0.75 >= 0.68)
    // and shadowed the real detail preview title `ゆるふわおしゃべり`.
    let cat = sample_catalog().with_card_names(&[
        "イメチェン".to_string(),
        "ゆるふわおしゃべり".to_string(),
        "盛り上げの基本".to_string(),
        "手拍子".to_string(),
        "アイドル宣言".to_string(),
        "おまもりミラクル".to_string(),
    ]);
    let seq17 = vec![
        el_state("button", "チェン", 0.0, 0.0219, 0.3944, 0.0437, "secondary"),
        el_state("button", "強化確認", 0.0463, 0.2083, 0.2093, 0.0375, "secondary"),
        el_state("button", "カスタマイズ確認", 0.0463, 0.25, 0.2093, 0.0375, "secondary"),
        el_state("button", "チェンジ", 0.3259, 0.8771, 0.35, 0.0583, "primary"),
        el("text", "ゆるふわおしゃべり", 0.2648, 0.0813, 0.3704, 0.0281),
        el("text", "4", 0.8778, 0.0833, 0.0759, 0.0333),
        el("text", "体力消費4", 0.3296, 0.1198, 0.1685, 0.0281),
        el("text", "やる気+3", 0.3926, 0.1458, 0.1611, 0.0312),
        el("text", "元気の60％分パラメータ上昇", 0.3926, 0.174, 0.4574, 0.0302),
        el("text", "レッスン中1回", 0.2667, 0.2073, 0.2296, 0.024),
        el("tile", "アイドル宣言", 0.05, 0.0854, 0.2, 0.1125),
        el("tile", "盛り上げの基本", 0.3148, 0.3115, 0.1667, 0.0927),
        el("tile", "手拍子", 0.5204, 0.3115, 0.1648, 0.0927),
        el("tile", "ゆるふわおしゃべり", 0.7241, 0.3115, 0.163, 0.0917),
    ];

    let info = inspect_produce_screen(&seq17, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::ChangePick);

    let dp = parse_deck_picker(&seq17, &cat, "change_pick");
    assert_eq!(
        dp.selected_name.as_deref(),
        Some("ゆるふわおしゃべり"),
        "top-left header `チェン` must never fuzzy-match `イメチェン` as selected_name"
    );
    assert_eq!(dp.selected_base_name.as_deref(), Some("ゆるふわおしゃべり"));
    assert!(dp.confirm_enabled);

    // Same protection if the top-left header is OCR'd as `text` or as `チェンジ` / `二 チェン`.
    for (kind, hdr) in [
        ("button", "チェンジ"),
        ("button", "二 チェン"),
        ("text", "チェン"),
        ("text", "チェンジ"),
    ] {
        let mut variant = seq17.clone();
        variant[0] = el_state(kind, hdr, 0.0, 0.0219, 0.3944, 0.0437, "secondary");
        let dp_v = parse_deck_picker(&variant, &cat, "change_pick");
        assert_eq!(
            dp_v.selected_name.as_deref(),
            Some("ゆるふわおしゃべり"),
            "header ({kind}, {hdr:?}) must not shadow selected_name"
        );
    }
}

#[test]
fn outing_event_choice_wide_trouble_badge_does_not_suppress_loose_5line_tooltip() {
    // Exact live Run #2 Week 3 `おでかけ` frames (`20261221-222818-初-legend-葛城リーリヤ_白線_`,
    // seq 826 / 830 / 834): the right-corner `トラブル追加` / `トラプル追加` dim badge had
    // wider bounding boxes (`x=0.5074..0.5833`, `w=0.363..0.4389`), which previously escaped
    // `right_badge_indices`, landed in `tooltip_indices`, and suppressed `assemble_loose_event_tooltip`.
    let expected = "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 トラブルカード以外のスキルカードを選択し て異なる好印象関係のスキルカードにチェン ジ";
    for (badge_text, bx, bw) in [
        ("トラブル追加", 0.5074_f32, 0.4389_f32), // seq 826
        ("トラプル追加", 0.5685_f32, 0.3778_f32), // seq 830
        ("トラブル追加", 0.5833_f32, 0.3630_f32), // seq 834
    ] {
        let items = vec![
            el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
            el_state("button", "審查基準 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
            el("text", "13000", 0.2407, 0.2896, 0.0981, 0.0187),
            el("text", "3000", 0.4630, 0.2896, 0.0963, 0.0177),
            el("text", "/3000", 0.6796, 0.2875, 0.1037, 0.0219),
            el("text", "最大体力の40%分回復", 0.1074, 0.3240, 0.3926, 0.0271),
            el("text", "Pドリンク（SR以上）を選択して獲得", 0.1074, 0.3573, 0.6352, 0.0240),
            el("text", "トラブルカード以外のスキルカードを選択し", 0.1167, 0.3906, 0.7556, 0.0240),
            el("text", "て異なる好印象関係のスキルカードにチェン", 0.1130, 0.4229, 0.7519, 0.0250),
            el("text", "ジ", 0.1074, 0.4542, 0.0500, 0.0271),
            el("text", "80", 0.8667, 0.5062, 0.0519, 0.0198),
            el_state("button", "切磋琢磨できていますね", 0.0741, 0.5167, 0.8519, 0.0583, "secondary"),
            el_state("button", "仲良しなんですね", 0.0741, 0.5958, 0.8519, 0.0583, "secondary"),
            el_state("button", badge_text, bx, 0.6562, bw, 0.0344, "dim"),
            el_state("button", "上手くやれているようですね", 0.0556, 0.6750, 0.8889, 0.0583, "primary"),
            el_state("button", "Ⅷ早送り", 0.7889, 0.9187, 0.1741, 0.0375, "primary"),
            el("text", "いいですね。葛城さんは、", 0.1000, 0.7615, 0.4333, 0.0292),
            el("text", "クラスの皆さんと-", 0.1037, 0.7917, 0.3074, 0.0271),
        ];
        let ev = parse_event_choices(&items);
        assert_eq!(ev.choices.len(), 3);
        assert_eq!(ev.selected_index, Some(2));
        assert_eq!(
            ev.choice_tooltips.get(&2).map(String::as_str),
            Some(expected),
            "badge ({badge_text:?}, x={bx}, w={bw}) must not suppress 5-line loose tooltip"
        );
        assert_eq!(ev.tooltip_text.as_deref(), Some(expected));
    }
}

#[test]
fn test_w4_vi_lesson_ssr_card_reveal_single_line_criteria_hud_and_icon_banner() {
    let cat = sample_catalog().with_card_names(&[
        "輝くキミへ".to_string(),
        "輝くキミへ+".to_string(),
    ]);
    let opts = InspectOptions::default();

    // Exact live Run #2 Week 4 `Vi.レッスン` SSR acquired-card reveal (`20261221-224658`,
    // seq=961 / seq=965): `審查基準` and `Vi.レッスン` are single-line `text` elements (not tall
    // 2-row buttons), `45/45` OCRs as `"45145"`, tile OCRs as `"輝くキ三へ"`, and the rainbow
    // title banner is a wide primary button `"因 輝くキミへ"` with a leading OCR icon glyph.
    let seq_961 = vec![
        el_state("button", "獲得ガイド", 0.7444, 0.326, 0.1778, 0.0312, "dim"),
        el_state("button", "輝くキミへ", 0.35, 0.5969, 0.3019, 0.051, "secondary"),
        el_state("button", "因 輝くキミへ", 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
        el("text", "Vi.レッスン", 0.0778, 0.0281, 0.1537, 0.0208),
        el("text", "45145", 0.4315, 0.0365, 0.1796, 0.0323),
        el("text", "審查基準", 0.7833, 0.0271, 0.1204, 0.0208),
        el("text", "80", 0.537, 0.0729, 0.0722, 0.0281),
        el("text", "300", 0.7481, 0.0667, 0.063, 0.0187),
        el("text", "の30%", 0.1574, 0.5177, 0.1, 0.0229),
        el("text", "重複不", 0.1574, 0.5469, 0.0944, 0.0219),
        el("text", "国", 0.3574, 0.5531, 0.0352, 0.0177),
        el("text", "やる気消費4", 0.1833, 0.7135, 0.1981, 0.025),
        el("text", "スキルカード使用数追加+1", 0.1907, 0.7427, 0.4759, 0.024),
        el("text", "以降、スキルカード使用時、", 0.1426, 0.7688, 0.4648, 0.026),
        el("text", "好印象の", 0.6778, 0.7688, 0.1463, 0.025),
        el("text", "30％分パラメータ上昇", 0.1185, 0.799, 0.35, 0.024),
        el("text", "重複不可レッスン中1回", 0.1148, 0.826, 0.3722, 0.025),
        el("tile", "輝くキ三へ", 0.3444, 0.4208, 0.313, 0.1969),
    ];

    // Top-HUD slash-misread stamina `"45145"` must parse as `45/45` even with single-line `審查基準`.
    let ws = parse_week_status(&seq_961, 18, 10);
    assert_eq!(ws.stamina, Some(45));
    assert_eq!(ws.max_stamina, Some(45));
    assert_eq!(ws.p_points, Some(80));

    let info = inspect_produce_screen(&seq_961, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info.acquired_card.as_deref(), Some("輝くキミへ"));

    // Even if stamina OCR drops completely on the dimmed `獲得ガイド` SSR reveal overlay,
    // `審査基準` + dimmed card reveal must still classify as `PopupReward`, never `EventChoice`.
    let no_stamina: Vec<_> = seq_961
        .iter()
        .filter(|e| e.text != "45145")
        .cloned()
        .collect();
    let info_no_stamina = inspect_produce_screen(&no_stamina, &cat, opts);
    assert_eq!(info_no_stamina.kind, ScreenKind::PopupReward);
    assert!(info_no_stamina.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info_no_stamina.acquired_card.as_deref(), Some("輝くキミへ"));

    // Body-positioned `"45145"` under a single-line `審查基準` HUD must still NOT parse as stamina.
    let body_45145 = vec![
        el("text", "Vi.レッスン", 0.0778, 0.0281, 0.1537, 0.0208),
        el("text", "審查基準", 0.7833, 0.0271, 0.1204, 0.0208),
        el("text", "45145", 0.4315, 0.5000, 0.1796, 0.0323),
        el("text", "80", 0.537, 0.5400, 0.0722, 0.0281),
    ];
    assert_eq!(parse_week_status(&body_45145, 18, 10).stamina, None);

    // Genuine `event_choice` screen with single-line `審查基準` HUD must remain `EventChoice`.
    let real_event = vec![
        el("text", "Vi.レッスン", 0.0778, 0.0281, 0.1537, 0.0208),
        el("text", "45145", 0.4315, 0.0365, 0.1796, 0.0323),
        el("text", "審查基準", 0.7833, 0.0271, 0.1204, 0.0208),
        el("text", "80", 0.537, 0.0729, 0.0722, 0.0281),
        el_state("button", "もっと練習しよう", 0.0741, 0.5200, 0.8519, 0.0583, "secondary"),
        el_state("button", "少し休憩しよう", 0.0741, 0.6000, 0.8519, 0.0583, "primary"),
        el_state("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, "secondary"),
    ];
    assert_eq!(inspect_produce_screen(&real_event, &cat, opts).kind, ScreenKind::EventChoice);
}

#[test]
fn pdrink_reveal_primary_banner_classifies_as_popup_reward_not_event_choice() {
    // Live regression (`20261222-223934-初-legend-葛城リーリヤ_白線_` week 3 `おでかけ`, step 191):
    // single wide primary banner `特製ハツボシエキス` at `y=0.6594` with wrapped effect lines below
    // must classify as `PopupReward` (`drink_popup`), never `EventChoice`.
    let cat = ScreenCatalog::from_names(&[], &["特製ハツボシエキス".to_string()], &[]);
    let opts = InspectOptions::default();

    let step_191 = vec![
        el_state("button", "おでかけ", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "特製ハツボシエキス", 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
        el("text", "45/45", 0.4481, 0.049, 0.1519, 0.0292),
        el("text", "40", 0.5407, 0.0854, 0.0667, 0.025),
        el("text", "次に使用する", 0.1093, 0.7115, 0.2222, 0.0271),
        el("text", "アクティブスキルカードの効果", 0.3778, 0.7135, 0.4815, 0.024),
        el("text", "をもう1回発動(1回・1ターン)", 0.1167, 0.7406, 0.4833, 0.024),
        el("text", "固定体力消費2", 0.1833, 0.7698, 0.2296, 0.025),
        el("text", "消費体力增加1タン", 0.1759, 0.7948, 0.3352, 0.0302),
        el("text", "国", 0.7426, 0.9146, 0.0685, 0.0396),
    ];

    let info = inspect_produce_screen(&step_191, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "drink_popup"));

    // Negative safety: removing the effect lines below the banner must NOT classify as `drink_popup`.
    let no_effects: Vec<_> = step_191
        .iter()
        .filter(|e| e.centre()[1] <= 0.70)
        .cloned()
        .collect();
    let info_no_effects = inspect_produce_screen(&no_effects, &cat, opts);
    assert_ne!(info_no_effects.kind, ScreenKind::PopupReward);

    // Negative safety: a multi-button `event_choice` layout must still classify as `EventChoice`.
    let mut multi_choice = step_191.clone();
    multi_choice.push(el_state(
        "button",
        "別の選択肢を選ぶ",
        0.0741,
        0.5800,
        0.8519,
        0.0583,
        "secondary",
    ));
    let info_multi = inspect_produce_screen(&multi_choice, &cat, opts);
    assert_eq!(info_multi.kind, ScreenKind::EventChoice);
}

#[test]
fn passive_memory_trigger_toast_with_thumbnail_classifies_as_popup_reward_not_event_choice() {
    // Live regression (`20261223-082508-初-legend-葛城リーリヤ_Agitato_` post-Midterm steps 40-44):
    // passive memory/support trigger toast banners (`アクティブスキルカード獲 得時、ダンス上昇+2` /
    // `メンタルスキルカード獲得 時、 ビジュアル上昇+2`) accompanied by an unnamed thumbnail tile
    // inside the toast banner must classify as `PopupReward` (`pitem_popup`), never `EventChoice`.
    let cat = ScreenCatalog::from_names(&[], &[], &[]);
    let opts = InspectOptions::default();

    let step_40 = vec![
        el_state("button", "+2", 0.4352, 0.1292, 0.1296, 0.0292, "secondary"),
        el("icon", "482", 0.213, 0.1719, 0.1463, 0.1052),
        el("icon", "599", 0.4333, 0.1719, 0.1463, 0.1062),
        el("icon", "823", 0.6537, 0.1719, 0.1481, 0.1052),
        el_state(
            "button",
            "アクティプスキルカード獲 得時、ダンス上昇+2",
            0.037,
            0.3417,
            0.6296,
            0.0938,
            "secondary",
        ),
        el("text", "【高難易度】", 0.2389, 0.4427, 0.1222, 0.0208),
        el("text", "スキルカード得時、所持スキルカードが17枚以上の場合、", 0.2315, 0.4625, 0.5944, 0.0177),
        el("text", "+ピジュアル上昇+15", 0.25, 0.4813, 0.2278, 0.0177),
        el_state(
            "button",
            "アクティブスキルカード獲 得時、ダンス上昇+2",
            0.037,
            0.5458,
            0.6296,
            0.0938,
            "secondary",
        ),
        el("text", "/3000", 0.2315, 0.274, 0.1074, 0.0219),
        el("tile", "", 0.0593, 0.3635, 0.0889, 0.05).with_tile_class("card"),
    ];
    let info_40 = inspect_produce_screen(&step_40, &cat, opts);
    assert_eq!(info_40.kind, ScreenKind::PopupReward);
    assert!(info_40.cues.iter().any(|c| c == "pitem_popup"));

    let step_44 = vec![
        el("text", "【高難易度】", 0.2407, 0.3417, 0.1185, 0.0177),
        el("text", "スキルカード得時、所持スキルカードが17枚以上の場合、", 0.2296, 0.3594, 0.5944, 0.0177),
        el("text", "+ピジュアル上昇+15", 0.2463, 0.3781, 0.2333, 0.0187),
        el_state(
            "button",
            "アクティブスキルカード獲 得時、ダンス上昇+2",
            0.037,
            0.4437,
            0.6296,
            0.0938,
            "secondary",
        ),
        el("text", "【高難易度】", 0.2389, 0.5448, 0.1204, 0.0198),
        el_state(
            "button",
            "メンタルスキルカード獲得 時、 ビジュアル上昇+2",
            0.037,
            0.6479,
            0.6315,
            0.0938,
            "secondary",
        ),
        el("tile", "", 0.0593, 0.4656, 0.0889, 0.05).with_tile_class("card"),
    ];
    let info_44 = inspect_produce_screen(&step_44, &cat, opts);
    assert_eq!(info_44.kind, ScreenKind::PopupReward);
    assert!(info_44.cues.iter().any(|c| c == "pitem_popup"));

    // Negative safety: real event dialogue chrome (`早送り`) must remain `EventChoice`.
    let mut with_fast_forward = step_44.clone();
    with_fast_forward.push(el_state("button", "早送り", 0.7889, 0.9187, 0.1741, 0.0375, "secondary"));
    assert_eq!(
        inspect_produce_screen(&with_fast_forward, &cat, opts).kind,
        ScreenKind::EventChoice
    );

    // Negative safety: a normal event choice button in the choice band must remain `EventChoice`.
    let mut with_real_choice = step_44.clone();
    with_real_choice.push(el_state("button", "別の選択肢を選ぶ", 0.0741, 0.5600, 0.8519, 0.0583, "secondary"));
    assert_eq!(
        inspect_produce_screen(&with_real_choice, &cat, opts).kind,
        ScreenKind::EventChoice
    );
}

#[test]
fn parse_week_status_does_not_assign_vi_stat_to_da_column() {
    // Wave 32C Bug 2: Da label at x=0.50 with missing Da value must not steal Vi=1971 at x=0.70.
    let missing_da = vec![
        el_state("button", "最終まで 1週", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "1063", 0.25, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.25, 0.56, 0.10, 0.02),
        el("text", "Da", 0.47, 0.49, 0.06, 0.03),
        el("text", "/3000", 0.45, 0.56, 0.10, 0.02),
        el("text", "1971", 0.65, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.65, 0.56, 0.10, 0.02),
    ];
    let ws_a = parse_week_status(&missing_da, 18, 10);
    assert_eq!(ws_a.stats.vo, Some(1063));
    assert_eq!(ws_a.stats.da, None);
    assert_eq!(ws_a.stats.vi, Some(1971));

    // Da label + merged `1312/3000` + Vi=1971: Da should read 1312 from Pass 3, not 1971 from Vi.
    let merged_da = vec![
        el_state("button", "最終まで 1週", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "1063", 0.25, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.25, 0.56, 0.10, 0.02),
        el("text", "Da", 0.47, 0.49, 0.06, 0.03),
        el("text", "1312/3000", 0.45, 0.53, 0.10, 0.05),
        el("text", "1971", 0.65, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.65, 0.56, 0.10, 0.02),
    ];
    let ws_b = parse_week_status(&merged_da, 18, 10);
    assert_eq!(ws_b.stats.vo, Some(1063));
    assert_eq!(ws_b.stats.da, Some(1312));
    assert_eq!(ws_b.stats.vi, Some(1971));

    // Stray `3000` at x=0.85 with missing Da `/3000` must not shift Vi=1971 into Da.
    let stray_cap = vec![
        el_state("button", "最終まで 1週", 0.044, 0.019, 0.222, 0.092, "secondary"),
        el("text", "1063", 0.25, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.25, 0.56, 0.10, 0.02),
        el("text", "1971", 0.65, 0.52, 0.10, 0.03),
        el("text", "/3000", 0.65, 0.56, 0.10, 0.02),
        el("text", "3000", 0.82, 0.56, 0.10, 0.02),
    ];
    let ws_c = parse_week_status(&stray_cap, 18, 10);
    assert_eq!(ws_c.stats.vo, Some(1063));
    assert_eq!(ws_c.stats.da, None);
    assert_eq!(ws_c.stats.vi, Some(1971));
}

#[test]
fn parse_consult_shop_ignores_shortfall_ppoints_badge_on_training_grid() {
    // Regression for Run #8 Week 9 特別指導: `5Pポイント不足` on an unaffordable card tile must
    // not hijack P-point parsing ahead of the top-center HUD balance `50`.
    let items = vec![
        el_state("button", "特別指導", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "50", 0.3889, 0.0729, 0.2222, 0.0333, "dim"),
        el("text", "29/45", 0.4574, 0.0417, 0.1389, 0.026),
        el("text", "カスタマイズするスキルカードを1つ選んでください", 0.1074, 0.2917, 0.787, 0.0208),
        el("text", "5Pポイント不足", 0.2926, 0.6219, 0.1815, 0.0208),
        el_state("button", "カスタマイズ", 0.3222, 0.8167, 0.3556, 0.0625, "dim"),
        el_state("button", "×終了", 0.7852, 0.8167, 0.2148, 0.0625, "secondary"),
    ];
    let ws = parse_week_status(&items, 18, 10);
    assert_eq!(ws.p_points, Some(50));

    let cs = parse_consult_shop(&items, &ScreenCatalog::default(), None, 0, 0);
    assert!(cs.is_tokubetsu_shido);
    assert_eq!(cs.p_points, Some(50));
}

#[test]
fn test_w1_class_card_reveal_with_card_effect_delta_classifies_as_popup_reward() {
    // Regression for Live Run #11 Week 1 step 28 (`20261224-052431-初-legend-葛城リーリヤ_白線_`):
    // `リスタート` card acquisition reveal overlaid on W1 `授業` dialogue has `好印象+3` in the
    // card's effect description (which triggers `matches_event_delta_re`), a centered card `tile`,
    // and ZERO choice buttons. Must classify as `PopupReward` (`card_popup`, `リスタート`),
    // never `EventChoice`.
    let cat = sample_catalog().with_card_names(&[
        "リスタート".to_string(),
        "リスタート+".to_string(),
    ]);
    let opts = InspectOptions::default();

    let live_step_28 = vec![
        el_state("button", "授業 0三", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el("text", "元気+2", 0.2407, 0.7115, 0.1315, 0.0292),
        el("text", "好印象+3", 0.2463, 0.7417, 0.1556, 0.025),
        el("text", "田リスタート", 0.3944, 0.6667, 0.2167, 0.0281),
        el("text", "40/45", 0.4481, 0.051, 0.1519, 0.0281),
        el("text", "100", 0.5111, 0.0833, 0.1, 0.0302),
        el("text", "リスタート", 0.4167, 0.6135, 0.1648, 0.0281),
        el("text", "つかししてるなっ、", 0.3333, 0.7729, 0.3074, 0.0167),
        el("text", "大丈夫そうですね♪", 0.1, 0.7896, 0.3407, 0.0312),
        el("tile", "リスタート", 0.3519, 0.4281, 0.2981, 0.1854),
    ];

    let info = inspect_produce_screen(&live_step_28, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "card_popup"));
    assert_eq!(info.acquired_card.as_deref(), Some("リスタート"));

    // Negative guard: real `event_choice` screen with `好印象+3` choice buttons must stay `EventChoice`.
    let real_event_with_delta = vec![
        el_state("button", "授業 0三", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審査基準 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el("text", "40/45", 0.4481, 0.051, 0.1519, 0.0281),
        el("text", "100", 0.5111, 0.0833, 0.1, 0.0302),
        el_state("button", "ボーカル+15 好印象+3", 0.0741, 0.5200, 0.8519, 0.0583, "secondary"),
        el_state("button", "体力+5 少し休憩しよう", 0.0741, 0.6000, 0.8519, 0.0583, "secondary"),
    ];
    assert_eq!(
        inspect_produce_screen(&real_event_with_delta, &cat, opts).kind,
        ScreenKind::EventChoice
    );
}

#[test]
fn test_w1_pitem_reveal_with_card_change_trigger_classifies_as_popup_reward() {
    // Regression for Wave 47C / Run #13 W1 (`20261225-120458-初-legend-花海佑芽_The_Rolling_Riceball_`):
    // P-item acquisition reveal overlay whose effect text starts with `スキルカードチェンジ時、...`
    // must NOT trigger `card_pick` (or `change_pick`/`consult` chrome); it must classify cleanly
    // as `PopupReward` (`pitem_popup`) with the extracted P-item name.
    let mut items_names = vec![
        "美鈴からの贈り物".to_string(),
        "はつぼしメダル(橙)".to_string(),
        "初星ブレス".to_string(),
        "素敵なお仕事".to_string(),
    ];
    let cat = ScreenCatalog::from_names(&[], &[], &items_names);
    let opts = InspectOptions::default();

    let live_run13_w1 = vec![
        el_state("button", "中間まで 9 週", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "素敵なお仕事", 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
        el("text", "44/44", 0.4667, 0.051, 0.1333, 0.0281),
        el("text", "230", 0.5093, 0.0823, 0.1019, 0.0312),
        el("text", "スキルカードチェンジ時、ビジュアルが400以上", 0.1167, 0.7135, 0.737, 0.024),
        el("text", "の場合、", 0.1167, 0.7417, 0.1259, 0.026),
        el("text", "ビジア上昇+25", 0.1426, 0.7677, 0.3463, 0.0271),
        el("text", "↓体力回復2", 0.1426, 0.7979, 0.2056, 0.025),
        el("text", "(プロデュース中3回)", 0.1963, 0.8271, 0.3278, 0.024),
        el("badge", "", 0.1481, 0.0615, 0.0148, 0.0083),
    ];

    let info = inspect_produce_screen(&live_run13_w1, &cat, opts);
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "pitem_popup"));
    assert_eq!(info.acquired_item.as_deref(), Some("素敵なお仕事"));

    // Even with an empty catalog (e.g. garbled P-item title OCR), the `スキルカードチェンジ時`
    // trigger phrase must still classify as `PopupReward` (`pitem_popup`), never `CardPick`.
    items_names.clear();
    let empty_cat = ScreenCatalog::from_names(&[], &[], &items_names);
    let info_empty = inspect_produce_screen(&live_run13_w1, &empty_cat, opts);
    assert_eq!(info_empty.kind, ScreenKind::PopupReward);
    assert!(info_empty.cues.iter().any(|c| c == "pitem_popup"));

    // Negative guard: real `スキルカードチェンジ` deck picker header must still classify as `ChangePick`.
    let real_change_pick = vec![
        el_state("button", "スキルカードチェンジ", 0.02, 0.02, 0.40, 0.04, "secondary"),
        el("text", "チェンジするスキルカードを選択してください", 0.10, 0.14, 0.80, 0.03),
        el("tile", "アピールの基本", 0.10, 0.35, 0.25, 0.18).with_tile_class("card"),
        el_state("button", "キャンセル", 0.10, 0.85, 0.35, 0.06, "secondary"),
        el_state("button", "チェンジ", 0.55, 0.85, 0.35, 0.06, "primary"),
    ];
    assert_eq!(
        inspect_produce_screen(&real_change_pick, &cat, opts).kind,
        ScreenKind::ChangePick
    );
}

#[test]
fn test_w11_split_stamina_top_hud_parses_stamina_ppoints_and_stats() {
    // Regression for Wave 55B / Run #15 W11 (`20261226-115924-初-legend-花海佑芽_The_Rolling_Riceball_`):
    // Top-HUD stamina `22/44` split across two horizontally adjacent text boxes (`"22"` + `"/44"`)
    // must parse cleanly as `stamina = 22, max_stamina = 44`, keep `p_points = 470` anchored below
    // (never confusing `"22"` with P-points), and preserve all three stat values.
    let run15_w11 = vec![
        el_state("button", "最終まで 7 週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "470", 0.4796, 0.0729, 0.1315, 0.0333, "dim"),
        el("icon", "887", 0.2315, 0.4573, 0.1426, 0.1073),
        el("icon", "612", 0.6296, 0.4583, 0.1426, 0.1031),
        el("icon", "P手帳", 0.8222, 0.4844, 0.1296, 0.0896),
        el("icon", "休む", 0.8556, 0.6271, 0.0759, 0.0771),
        el("text", "22", 0.4574, 0.0406, 0.0704, 0.026),
        el("text", "/44", 0.5093, 0.0448, 0.0889, 0.0219),
        el("text", "540", 0.4759, 0.5354, 0.0963, 0.0229),
        el("text", "/3000", 0.2556, 0.5604, 0.1019, 0.0229),
        el("text", "/3000", 0.4481, 0.5594, 0.1093, 0.025),
        el("text", "/3000", 0.6537, 0.5594, 0.1056, 0.025),
        el("text", "六36.1%", 0.2278, 0.5875, 0.1296, 0.0177),
        el("text", "31.9%", 0.4259, 0.5865, 0.1315, 0.0208),
        el("text", "六19.9%", 0.6278, 0.5875, 0.1296, 0.0177),
        el("text", "行動を選択してく", 0.3444, 0.6656, 0.2278, 0.0208),
        el("text", "おでかけ", 0.313, 0.8292, 0.1481, 0.0281),
        el("text", "活動支給", 0.537, 0.8292, 0.1481, 0.0292),
    ];

    let ws = parse_week_status(&run15_w11, 18, 10);
    assert_eq!(ws.week, Some(11));
    assert_eq!(ws.stamina, Some(22));
    assert_eq!(ws.max_stamina, Some(44));
    assert_eq!(ws.p_points, Some(470));
    assert_eq!(ws.stats.vo, Some(887));
    assert_eq!(ws.stats.da, Some(540));
    assert_eq!(ws.stats.vi, Some(612));
    let kinds: Vec<&str> = ws.options.iter().map(|o| o.kind.as_str()).collect();
    assert!(kinds.contains(&"outing") && kinds.contains(&"allowance") && kinds.contains(&"rest"));

    // Also support `"22/"` + `"44"` and `"22"` + `"/"` + `"44"` splits, including W17 `visit_budget`.
    let w17_split = vec![
        el_state("button", "最終まで 1 週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "22/", 0.4574, 0.0406, 0.0704, 0.026),
        el("text", "44", 0.5280, 0.0420, 0.0600, 0.024),
        el("text", "470", 0.4796, 0.0729, 0.1315, 0.0333),
    ];
    let ws17 = parse_week_status(&w17_split, 18, 10);
    assert_eq!(ws17.week, Some(17));
    assert_eq!(ws17.stamina, Some(22));
    assert_eq!(ws17.max_stamina, Some(44));
    assert_eq!(ws17.p_points, Some(470));

    let three_token = vec![
        el_state("button", "最終まで 7 週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "22", 0.450, 0.041, 0.050, 0.025),
        el("text", "/", 0.502, 0.042, 0.020, 0.024),
        el("text", "44", 0.525, 0.041, 0.050, 0.025),
        el("text", "470", 0.480, 0.073, 0.120, 0.032),
    ];
    let ws3 = parse_week_status(&three_token, 18, 10);
    assert_eq!(ws3.stamina, Some(22));
    assert_eq!(ws3.max_stamina, Some(44));
    assert_eq!(ws3.p_points, Some(470));

    // Negative fail-closed tests:
    // 1. Body numbers below top HUD must never be parsed as split stamina.
    let body_only = vec![
        el_state("button", "最終まで 7 週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "22", 0.4574, 0.5500, 0.0704, 0.026),
        el("text", "/44", 0.5093, 0.5520, 0.0889, 0.022),
    ];
    let ws_body = parse_week_status(&body_only, 18, 10);
    assert_eq!((ws_body.stamina, ws_body.max_stamina), (None, None));

    // 2. Vertically misaligned or overly distant tokens must not be merged.
    let distant = vec![
        el_state("button", "最終まで 7 週", 0.0444, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "22", 0.3500, 0.0406, 0.0500, 0.026),
        el("text", "/44", 0.5500, 0.0448, 0.0800, 0.022),
    ];
    let ws_dist = parse_week_status(&distant, 18, 10);
    assert_eq!((ws_dist.stamina, ws_dist.max_stamina), (None, None));
}

#[test]
fn test_w10_post_midterm_pdrink_reveal_with_attached_effect_button_and_negatives() {
    let cat = ScreenCatalog::from_names(&[], &["初星ホエイプロテイン".to_string()], &[]);
    let run16_w10_reveal = vec![
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "中間試験", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "初星ホエイプロテイン", 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
        el_state("button", "スカド使用数追加+1", 0.1019, 0.7031, 0.7981, 0.0469, "secondary"),
        el("text", "29/45", 0.4463, 0.051, 0.1519, 0.0281),
        el("text", "70", 0.537, 0.0833, 0.0741, 0.0312),
        el("text", "メンタルスキルカー", 0.2352, 0.3573, 0.2889, 0.0281),
        el("text", "時、", 0.1685, 0.3906, 0.0722, 0.024),
        el("text", "ビジュア", 0.2241, 0.3906, 0.137, 0.0219),
        el("text", "……はい。これからも、", 0.1148, 0.7635, 0.3815, 0.0271),
        el("text", "よろしくお願いします……！", 0.1037, 0.7906, 0.4759, 0.0271),
    ];
    let info = inspect_produce_screen(&run16_w10_reveal, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "drink_popup"), "{info:?}");

    // Negative 1: real event_choice with fast-forward control must stay EventChoice.
    let mut with_ff = run16_w10_reveal.clone();
    with_ff.push(el_state("button", "早送り", 0.82, 0.90, 0.14, 0.05, "secondary"));
    let info_ff = inspect_produce_screen(&with_ff, &cat, InspectOptions::default());
    assert_eq!(info_ff.kind, ScreenKind::EventChoice);

    // Negative 2: real 2-button event_choice (non-effect second button) must stay EventChoice.
    let mut real_choices = run16_w10_reveal.clone();
    real_choices[3] = el_state("button", "別の選択肢を選ぶ", 0.1019, 0.7031, 0.7981, 0.0469, "secondary");
    let info_real = inspect_produce_screen(&real_choices, &cat, InspectOptions::default());
    assert_eq!(info_real.kind, ScreenKind::EventChoice);

    // Negative 3: drink overflow / picker prompt must NOT classify as drink_popup.
    for prompt in ["保持しておくドリンクを選択", "Pドリンク所持上限", "選んでください"] {
        let mut overflow = run16_w10_reveal.clone();
        overflow.push(el("text", prompt, 0.15, 0.22, 0.70, 0.04));
        let info_ov = inspect_produce_screen(&overflow, &cat, InspectOptions::default());
        assert!(
            !info_ov.cues.iter().any(|c| c == "drink_popup"),
            "prompt={prompt} unexpectedly matched drink_popup: {info_ov:?}"
        );
    }

    // Negative 4: danger dialog must classify as Danger, never PopupReward.
    let mut danger_scene = run16_w10_reveal.clone();
    danger_scene.push(el("dialog", "ジュエル購入確認", 0.10, 0.25, 0.80, 0.50));
    let info_danger = inspect_produce_screen(&danger_scene, &cat, InspectOptions::default());
    assert_eq!(info_danger.kind, ScreenKind::Danger);
}

#[test]
fn test_w14_post_lesson_text_banner_pdrink_reveal_and_negatives() {
    // Exact Live Run #16 W14 post-lesson P-drink acquisition reveal overlay:
    // - Stamina fraction (`45/45`) was dropped by OCR, leaving top-left `Vo.レッスン ...` + top-right `審查基准 950`.
    // - Drink banner `スタミナ爆発ドリンク` was emitted as centered `kind="text"` (`w=0.3926`).
    // - Effect line 1 used traditional kanji `絕好調1ターン` (`絕` vs `絶`).
    let cat = ScreenCatalog::from_names(
        &[],
        &[
            "スタミナ爆発ドリンク".to_string(),
            "初星ホエイプロテイン".to_string(),
        ],
        &[],
    )
    .with_drink_descs([
        (
            "スタミナ爆発ドリンク".to_string(),
            vec!["絶好調1ターン", "元気+9"],
        ),
        (
            "初星ホエイプロテイン".to_string(),
            vec!["スキルカード使用数追加+1"],
        ),
    ]);
    let run16_w14_reveal = vec![
        el_state("button", "Vo.レッスン 日 心 SP", 0.0444, 0.0187, 0.2241, 0.0927, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "絕好調1ターン", 0.1759, 0.7104, 0.237, 0.0312),
        el("text", "元気+9", 0.1778, 0.7396, 0.1278, 0.0302),
        el("text", "スタミナ爆発ドリンク", 0.3093, 0.6635, 0.3926, 0.0344),
        el_state("button", "Q", 0.1241, 0.7771, 0.1519, 0.0187, "secondary"),
        el_state("button", "三", 0.8519, 0.9167, 0.1111, 0.0625, "dim"),
        el("text", "410", 0.5093, 0.0729, 0.1019, 0.0302),
        el("text", "80", 0.8074, 0.5833, 0.0741, 0.0281),
    ];
    let info = inspect_produce_screen(&run16_w14_reveal, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::PopupReward);
    assert!(info.cues.iter().any(|c| c == "drink_popup"), "{info:?}");

    // Negative 1: missing effect lines below the text banner must NOT match drink_popup.
    let no_desc: Vec<_> = run16_w14_reveal
        .iter()
        .filter(|e| e.text != "絕好調1ターン" && e.text != "元気+9")
        .cloned()
        .collect();
    let info_no_desc = inspect_produce_screen(&no_desc, &cat, InspectOptions::default());
    assert!(!info_no_desc.cues.iter().any(|c| c == "drink_popup"), "{info_no_desc:?}");

    // Negative 2: unrelated effect text below a text banner must NOT match drink_popup.
    let mut wrong_desc = run16_w14_reveal.clone();
    wrong_desc[2] = el("text", "スキルカード使用数追加+1", 0.1759, 0.7104, 0.35, 0.0312);
    wrong_desc[3] = el("text", "手札をすべて入れ替える", 0.1778, 0.7396, 0.35, 0.0302);
    let info_wrong = inspect_produce_screen(&wrong_desc, &cat, InspectOptions::default());
    assert!(!info_wrong.cues.iter().any(|c| c == "drink_popup"), "{info_wrong:?}");

    // Negative 3: multiple distinct drinks in the reveal band must NOT match drink_popup.
    let mut two_drinks = run16_w14_reveal.clone();
    two_drinks.push(el("text", "初星ホエイプロテイン", 0.3093, 0.60, 0.3926, 0.0344));
    let info_two = inspect_produce_screen(&two_drinks, &cat, InspectOptions::default());
    assert!(!info_two.cues.iter().any(|c| c == "drink_popup"), "{info_two:?}");

    // Negative 4: drink picker / overflow / consult / shop prompts must NOT match drink_popup.
    for prompt in [
        "保持しておくドリンクを選択",
        "Pドリンク所持上限",
        "選んでください",
        "受け取る",
        "相談を終了",
        "交換",
    ] {
        let mut blocked = run16_w14_reveal.clone();
        blocked.push(el("text", prompt, 0.15, 0.22, 0.70, 0.04));
        let info_b = inspect_produce_screen(&blocked, &cat, InspectOptions::default());
        assert!(
            !info_b.cues.iter().any(|c| c == "drink_popup"),
            "prompt={prompt} unexpectedly matched drink_popup: {info_b:?}"
        );
    }

    // Negative 5: danger / gacha dialog must classify as Danger, never PopupReward.
    let mut danger_scene = run16_w14_reveal.clone();
    danger_scene.push(el("dialog", "ジュエル購入確認", 0.10, 0.25, 0.80, 0.50));
    let info_danger = inspect_produce_screen(&danger_scene, &cat, InspectOptions::default());
    assert_eq!(info_danger.kind, ScreenKind::Danger);
}

#[test]
fn post_midterm_pitem_picker_and_deduped_passive_toast() {
    // Live Run #17 W10 (`20261227-025810-初-legend-葛城リーリヤ_Agitato_`):
    // 1. Post-Midterm 3-choice P-item picker (`受け取るPアイテムを選んでください。` + dim `受け取る`
    //    + 3 item tiles) must classify as `DrinkPick` (`受け取るPアイテム`), never `PopupReward`.
    let cat = ScreenCatalog::from_names(
        &[],
        &[],
        &[
            "はつぼしメダル（橙）".to_string(),
            "ガラスはつみ（橙）".to_string(),
            "はつぼし記章".to_string(),
        ],
    );
    let opts = InspectOptions::default();

    let pitem_picker = vec![
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "中間試験", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "0", 0.3852, 0.0813, 0.2315, 0.0385, "secondary"),
        el_state("button", "受け取る", 0.3222, 0.825, 0.3556, 0.0615, "dim"),
        el("text", "36/45", 0.4444, 0.05, 0.1537, 0.0292),
        el("text", "受け取るPアイテムを選んでください。", 0.2037, 0.4781, 0.5741, 0.025),
        el("tile", "はつぼしメダル(橙)", 0.4111, 0.6406, 0.1778, 0.1).with_tile_class("item"),
        el("tile", "ガラスはつみ（橙)", 0.2185, 0.6406, 0.1778, 0.1).with_tile_class("item"),
        el("tile", "はつぼし記章", 0.6037, 0.6406, 0.1778, 0.1).with_tile_class("item"),
    ];
    let info = inspect_produce_screen(&pitem_picker, &cat, opts);
    assert_eq!(info.kind, ScreenKind::DrinkPick, "{info:?}");
    assert_eq!(info.cues, vec!["受け取るPアイテム".to_string()]);
    let offers = parse_drink_offers(&pitem_picker, &cat);
    assert!(offers.is_pitem, "{offers:?}");
    assert_eq!(offers.slot_count, 3);

    // Even if a lingering passive trigger toast line overlaps the picker transition,
    // `受け取るPアイテムを選んでください。` + `受け取る` must still classify as `DrinkPick`.
    let mut picker_with_lingering_toast = pitem_picker.clone();
    picker_with_lingering_toast.push(el_state(
        "button",
        "試験終了時、ビジュアル上昇+11",
        0.037,
        0.3417,
        0.6296,
        0.0938,
        "secondary",
    ));
    let info_overlap = inspect_produce_screen(&picker_with_lingering_toast, &cat, opts);
    assert_eq!(info_overlap.kind, ScreenKind::DrinkPick, "{info_overlap:?}");

    // 2. Fail-closed negative: a genuine passive P-item trigger toast matching BOTH
    //    `PITEM_POPUP_TRIGGER_PHRASES` (`試験終了時`) and `PASSIVE_TOAST_TRIGGER_PHRASES` (`終了時、`)
    //    must still classify as `PopupReward` with a single deduplicated `"pitem_popup"` cue.
    let passive_toast = vec![
        el_state("button", "審查基准 300", 0.7333, 0.0292, 0.2222, 0.0917, "secondary"),
        el_state("button", "中間試験", 0.0444, 0.0292, 0.2222, 0.0917, "secondary"),
        el("text", "36/45", 0.4444, 0.05, 0.1537, 0.0292),
        el_state(
            "button",
            "試験終了時、ビジュアル上昇+11",
            0.037,
            0.5458,
            0.6296,
            0.0938,
            "secondary",
        ),
    ];
    let toast_info = inspect_produce_screen(&passive_toast, &cat, opts);
    assert_eq!(toast_info.kind, ScreenKind::PopupReward, "{toast_info:?}");
    assert_eq!(toast_info.cues, vec!["pitem_popup".to_string()]);
}

#[test]
fn test_w12_kurozu_pdrink_reveal_traditional_kanji_and_tutor_select_clause() {
    // Exact Live Run #19 W12 post-lesson P-drink acquisition reveal overlay (`初星黒酢`):
    // - Drink banner OCR'd as `初星黑酢` (`黑` U+9ED1 vs `黒` U+9ED2).
    // - Multi-line tutor effect text below the banner contains `山札か捨札にあるスキルカードを選択し、手札に`
    //   (`選択し、`), which previously tripped the raw `"選択"` exclusion and fell through to `EventChoice`.
    let cat = ScreenCatalog::from_names(&[], &["初星黒酢".to_string()], &[]).with_drink_descs([(
        "初星黒酢".to_string(),
        vec![
            "山札か捨札にあるスキルカードを選択し、手札に移動",
            "次に使用したスキルカードの消費体力を0にする（2回）",
            "固定体力消費2",
            "消費体力増加1ターン",
        ],
    )]);
    let run19_w12_reveal = vec![
        el_state("button", "Vo.レッスン 日 SP 心", 0.0444, 0.0187, 0.2241, 0.0927, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el_state("button", "初星黑酢", 0.1056, 0.6594, 0.7889, 0.0448, "primary"),
        el_state("button", "国", 0.5852, 0.9167, 0.1111, 0.0625, "dim"),
        el_state("button", "三", 0.8519, 0.9167, 0.1111, 0.0625, "dim"),
        el("text", "36/45", 0.4444, 0.0385, 0.1593, 0.0312),
        el("text", "450", 0.5093, 0.0729, 0.1019, 0.0302),
        el("text", "集中効果のスキルカード獲得時、ダンスが700以上の場合、", 0.2741, 0.35, 0.6111, 0.0177),
        el("text", "以上の場", 0.7852, 0.45, 0.1019, 0.0177),
        el("text", "山札か捨札にあるスキルカードを選択し、手札に", 0.1167, 0.7135, 0.7426, 0.024),
        el("text", "移動", 0.113, 0.7406, 0.0833, 0.0271),
        el("text", "次に使用したスキルカードの消費体カを0にする", 0.1185, 0.7719, 0.7241, 0.0208),
        el("text", "(2回)", 0.1315, 0.7969, 0.0981, 0.0271),
        el("text", "固定体力消費2", 0.1852, 0.826, 0.2259, 0.025),
        el("text", "消費体力增加1ターン", 0.1815, 0.8531, 0.3278, 0.0271),
    ];

    let info = inspect_produce_screen(&run19_w12_reveal, &cat, InspectOptions::default());
    assert_eq!(info.kind, ScreenKind::PopupReward, "{info:?}");
    assert!(info.cues.iter().any(|c| c == "drink_popup"), "{info:?}");

    // Negative 1: real `event_choice` with choice buttons must stay `EventChoice`.
    let real_event = vec![
        el_state("button", "Vo.レッスン 日 SP 心", 0.0444, 0.0187, 0.2241, 0.0927, "secondary"),
        el_state("button", "審查基准 950", 0.7333, 0.0187, 0.2222, 0.0917, "secondary"),
        el("text", "36/45", 0.4444, 0.0385, 0.1593, 0.0312),
        el("text", "450", 0.5093, 0.0729, 0.1019, 0.0302),
        el_state("button", "初星黒酢をもらう", 0.10, 0.60, 0.80, 0.06, "secondary"),
        el_state("button", "別の選択肢を選ぶ", 0.10, 0.70, 0.80, 0.06, "secondary"),
        el_state("button", "早送り", 0.82, 0.90, 0.14, 0.05, "secondary"),
    ];
    let info_event = inspect_produce_screen(&real_event, &cat, InspectOptions::default());
    assert_eq!(info_event.kind, ScreenKind::EventChoice, "{info_event:?}");

    // Negative 2: UI selection / picker / overflow prompts (above or below banner) must NOT match `drink_popup`.
    for (kind, prompt, y) in [
        ("text", "スキルカードを選択してください", 0.76),
        ("text", "選択したスキルカードを削除", 0.76),
        ("text", "保持しておくドリンクを選択", 0.22),
        ("text", "Pドリンク所持上限", 0.22),
        ("text", "山札か捨札にあるスキルカードを選択し、手札に", 0.22),
        ("button", "山札か捨札にあるスキルカードを選択し、手札に", 0.72),
    ] {
        let mut blocked = run19_w12_reveal.clone();
        blocked.push(el(kind, prompt, 0.12, y, 0.74, 0.03));
        let info_b = inspect_produce_screen(&blocked, &cat, InspectOptions::default());
        assert!(
            !info_b.cues.iter().any(|c| c == "drink_popup"),
            "({kind}, {prompt}, y={y}) unexpectedly matched drink_popup: {info_b:?}"
        );
    }

    // Negative 3: danger dialog must stay `Danger`.
    let mut danger_scene = run19_w12_reveal.clone();
    danger_scene.push(el("dialog", "ジュエル購入確認", 0.10, 0.25, 0.80, 0.50));
    let info_danger = inspect_produce_screen(&danger_scene, &cat, InspectOptions::default());
    assert_eq!(info_danger.kind, ScreenKind::Danger);
}
