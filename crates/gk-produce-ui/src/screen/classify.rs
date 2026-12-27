//! Produce screen classification helpers, battle HUD parser, and main screen classifier.

use std::collections::HashSet;

use crate::guard::{DangerReport, SceneItem, classify_danger, is_bare_home_scene};
use gk_produce::master::sequence_matcher_ratio;

use super::catalog::*;
use super::consult_event::{
    detect_custom_picker, is_full_hp_recovery_confirm_modal, is_tokubetsu_customize_confirm_text,
    parse_event_choices,
};
use super::helpers::*;
use super::offers::{parse_card_offers, parse_drink_offers};
use super::types::*;
use super::week::parse_stamina_from_elements;

// ───────────────────────────── screen classifier helpers ─────────────────────────────

pub(super) fn is_fast_forward_item(e: &SceneItem) -> bool {
    let ct = clean_text(&e.text);
    ct.contains("早送り")
        || (e.kind == "button"
            && ct == "早送"
            && (e.centre()[1] >= 0.85 || e.centre()[1] <= 0.15))
}

pub(super) fn has_picker_bottom_cancel_confirm(items: &[SceneItem]) -> (bool, bool) {
    let has_cancel = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text")
            && e.centre()[1] >= 0.72
            && clean_text(&e.text).contains("キャンセル")
    });
    let has_confirm = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text")
            && e.centre()[1] >= 0.72
            && matches!(
                clean_text(&e.text).as_str(),
                "決定" | "決定する" | "装備" | "装備する" | "選択" | "選択する"
            )
    });
    (has_cancel, has_confirm)
}

pub(super) fn has_produce_start_cue(items: &[SceneItem], joined: &str) -> bool {
    items
        .iter()
        .any(|e| clean_text(&e.text) == "プロデュース開始")
        || (joined.contains("プロデュース開始")
            && !joined.contains("プロデュース開始時から所持"))
}

pub(super) fn is_formation_detail_overlay(items: &[SceneItem], joined: &str) -> bool {
    if SETUP_WIZARD_STEPS
        .iter()
        .any(|&(lbl, _)| joined.contains(&clean_text(lbl)))
        || joined.contains("おまかせ")
    {
        return false;
    }
    let has_top_left_header = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        cy < 0.18 && cx < 0.40 && clean_text(&e.text) == "編成詳細"
    });
    let has_detail_cues = joined.contains("プロデュース開始時から所持")
        || (joined.contains("編成詳細")
            && (joined.contains("獲得ガイド")
                || (joined.contains("アビリティ") && joined.contains("イベント"))));
    has_top_left_header || has_detail_cues
}

pub(super) fn has_setup_wizard_chrome(items: &[SceneItem], joined: &str) -> bool {
    if SETUP_WIZARD_STEPS
        .iter()
        .any(|&(lbl, _)| joined.contains(&clean_text(lbl)))
    {
        return true;
    }
    let (has_bottom_cancel, has_bottom_confirm) = has_picker_bottom_cancel_confirm(items);
    let has_explicit_wiz_btn = joined.contains("おまかせ")
        || joined.contains("リセット")
        || joined.contains("レンタルのみ")
        || has_produce_start_cue(items, joined)
        || joined.contains("育成情報")
        || items.iter().any(|e| {
            e.kind == "button" && clean_text(&e.text) == "次へ" && e.centre()[1] >= 0.78
        });
    if (has_bottom_cancel || has_bottom_confirm) && !has_explicit_wiz_btn {
        return false;
    }
    if joined.contains("アイドル選択")
        || (joined.contains("サポート選択") && !joined.contains("レンタルサポート"))
        || (joined.contains("メモリー選択") && !joined.contains("レンタルメモリー"))
    {
        return true;
    }
    let has_wiz_anchor = joined.contains("育成情報")
        || joined.contains("編成詳細")
        || joined.contains("Pアイドル設定")
        || joined.contains("通常・SPレッスン上限")
        || joined.contains("通常SPレッスン上限");
    if !has_wiz_anchor {
        return false;
    }
    let has_wiz_control = joined.contains("おまかせ")
        || joined.contains("リセット")
        || joined.contains("レンタルのみ")
        || joined.contains("プラン不一致")
        || joined.contains("プラ不一致")
        || has_produce_start_cue(items, joined)
        || items.iter().any(|e| {
            e.kind == "button" && clean_text(&e.text) == "次へ" && e.centre()[1] >= 0.78
        });
    has_wiz_control || (joined.contains("育成情報") && joined.contains("編成詳細"))
}

pub(super) fn infer_setup_wizard_step(items: &[SceneItem], joined: &str) -> (&'static str, &'static str) {
    for &(step_label, step_tag) in SETUP_WIZARD_STEPS {
        if joined.contains(&clean_text(step_label)) {
            return (step_label, step_tag);
        }
    }
    if has_produce_start_cue(items, joined) || joined.contains("最終確認") {
        return ("4.開始確認", "step4_confirm");
    }
    if joined.contains("サポート選択") && !joined.contains("レンタルサポート") {
        return ("2.サポート選択", "step2_support");
    }
    // Step 3 shows the Challenge panel too (steps 1–3), so 「本日レンタル可能回数」 under its memory grid
    // must win over the panel: on the DMM / x11 read the step chip often misses, and step 3 was taken for
    // step 2 (2026-12-12), so memories were never written.
    if (joined.contains("メモリー選択") && !joined.contains("レンタルメモリー"))
        || joined.contains("レンタル可能回数")
    {
        return ("3.メモリー選択", "step3_memory");
    }
    if joined.contains("通常・SPレッスン上限") || joined.contains("通常SPレッスン上限") {
        return ("2.サポート選択", "step2_support");
    }
    if joined.contains("アイドル選択") {
        return ("1.アイドル選択", "step1_idol");
    }
    if joined.contains("おまかせ")
        || joined.contains("リセット")
        || joined.contains("レンタルのみ")
        || joined.contains("プラン不一致")
        || joined.contains("プラ不一致")
    {
        let has_top_pill = |digit: &str| {
            items.iter().any(|e| {
                let [cx, cy] = e.centre();
                cy < 0.14 && cx < 0.45 && clean_text(&e.text) == digit
            })
        };
        if has_top_pill("3") {
            return ("2.サポート選択", "step2_support");
        }
        if has_top_pill("2") && has_top_pill("4") {
            return ("3.メモリー選択", "step3_memory");
        }
        return ("2.サポート選択", "step2_support");
    }
    ("1.アイドル選択", "step1_idol")
}

pub(super) fn has_plv_token(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() < 4 {
        return false;
    }
    for i in 0..=bytes.len() - 4 {
        if bytes[i].eq_ignore_ascii_case(&b'p')
            && bytes[i + 1].eq_ignore_ascii_case(&b'l')
            && bytes[i + 2].eq_ignore_ascii_case(&b'v')
        {
            let mut j = i + 3;
            while j < bytes.len() && bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            if j < bytes.len() && bytes[j].is_ascii_digit() {
                return true;
            }
        }
    }
    false
}

pub(super) fn is_memory_picker_header(items: &[SceneItem], joined: &str) -> bool {
    let (has_cancel, has_confirm) = has_picker_bottom_cancel_confirm(items);
    (has_cancel || has_confirm)
        && !items.iter().any(|e| e.kind == "dialog")
        && joined.contains(&clean_text("所持メモリ"))
        && !joined.contains(&clean_text("フォロー"))
}

pub(super) fn detect_rental_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
    if is_memory_picker_header(items, joined) {
        return None;
    }
    if joined.contains("レンタル可能")
        || joined.contains("フォロー確認")
        || joined.contains("フォローする")
        || FOLLOW_CONFIRM_PHRASES
            .iter()
            .any(|&p| joined.contains(&clean_text(p)))
        || joined.contains("プロデュース完了")
        || joined.contains("プロデュース終了")
        || has_setup_wizard_chrome(items, joined)
        || RENTAL_PICKER_IN_PRODUCE_EXCLUSIONS
            .iter()
            .any(|&w| contains_acquire_header(joined, &clean_text(w)))
    {
        return None;
    }
    // Real Friend Rental Support/Memory Picker is a full-screen picker, never a modal dialog.
    if items.iter().any(|e| e.kind == "dialog") {
        return None;
    }
    if is_non_rental_support_slot_picker(items, joined) {
        return None;
    }
    for &title in RENTAL_PICKER_TITLES {
        if joined.contains(&clean_text(title)) {
            return Some(title.to_string());
        }
    }
    if let Some(e) = items
        .iter()
        .find(|e| e.centre()[1] < 0.16 && clean_text(&e.text).contains("レンタル"))
    {
        let t = e.text.trim();
        return Some(if t.is_empty() {
            "レンタル".to_string()
        } else {
            t.to_string()
        });
    }
    let has_bottom_cancel = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text")
            && e.centre()[1] >= 0.78
            && e.centre()[0] < 0.55
            && clean_text(&e.text).contains("キャンセル")
    });
    let has_bottom_confirm = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text")
            && e.centre()[1] >= 0.78
            && e.centre()[0] >= 0.45
            && matches!(clean_text(&e.text).as_str(), "決定" | "決定する")
    });
    let has_formation_detail = joined.contains("編成詳細");
    let has_friend_badge = ["フォロー", "フォロ-", "フォロワー", "ゲスト"]
        .iter()
        .any(|&w| joined.contains(&clean_text(w)));
    let has_picker_toolbar = ["リスト更新", "絞り込み", "絞込", "プラン適正", "プ適正"]
        .iter()
        .any(|&w| joined.contains(&clean_text(w)));
    let joined_no_renting = joined.replace("レンタル中", "");
    if joined_no_renting.contains("レンタル")
        && (has_formation_detail
            || has_picker_toolbar
            || (has_bottom_confirm
                && (has_bottom_cancel || has_friend_badge || joined.contains("サポートカード"))))
    {
        return Some("レンタル".to_string());
    }
    // Live Friend Rental Support Card Picker has no literal `レンタル` header:
    // top stat preview (`ボーカル`/`ダンス`/`ビジュアル`/`体力`), selected card preview,
    // friend rows (`フォロー`/`フォロ-`, `PLv NN`, skill-card preview icons), floating
    // `編成詳細` + `プラン適正` (`プ適正`) + `Lv` sort, and bottom `キャンセル` + `決定`.
    // Require a friend-rental cue (`フォロー`/`フォロ-`/`フォロワー`/`ゲスト`/`PLv`) so
    // the Own Support Card Picker (which also has `編成詳細` + `キャンセル`/`決定`) never
    // misclassifies as `rental_picker`.
    let has_plv = items.iter().any(|e| has_plv_token(&clean_text(&e.text)));
    let has_plan_fit = joined.contains("プラン適正") || joined.contains("プ適正");
    let has_lv_sort = items.iter().any(|e| {
        e.kind == "button"
            && e.centre()[1] >= 0.76
            && clean_text(&e.text).eq_ignore_ascii_case("LV")
    });
    let has_top_stat_bar = joined.contains("ボーカル")
        && joined.contains("ダンス")
        && joined.contains("ビジュアル")
        && items.iter().any(|e| {
            e.centre()[1] < 0.14
                && matches!(clean_text(&e.text).as_str(), "ボーカル" | "ダンス" | "ビジュアル")
        });

    let has_friend_rental_cue = has_friend_badge || has_plv;
    if has_friend_rental_cue
        && ((has_bottom_cancel && has_bottom_confirm)
            || (has_formation_detail && (has_bottom_cancel || has_bottom_confirm)))
        && (has_formation_detail || has_plv || has_plan_fit || has_lv_sort || has_top_stat_bar)
    {
        return Some("フレンドサポート選択".to_string());
    }
    None
}

pub(super) fn is_non_rental_support_slot_picker(items: &[SceneItem], joined: &str) -> bool {
    let joined_no_renting = joined.replace("レンタル中", "");
    let has_rental_or_friend = [
        "レンタル",
        "フォロー",
        "フォロ-",
        "フォロワー",
        "ゲスト",
        "フレンド",
        "リスト更新",
    ]
    .iter()
    .any(|&w| joined_no_renting.contains(&clean_text(w)))
        || items.iter().any(|e| has_plv_token(&clean_text(&e.text)));
    if has_rental_or_friend {
        return false;
    }
    let has_slot_picker_cue = ["編成中", "所持", "上限解放", "外す"]
        .iter()
        .any(|&w| joined.contains(&clean_text(w)));
    has_slot_picker_cue && joined.contains(&clean_text("サポートカード選択"))
}

pub(super) fn detect_challenge_item_picker(items: &[SceneItem], joined: &str) -> Option<String> {
    if [
        "スキルカード詳細",
        "Pアイテム詳細",
        "Pドリンク詳細",
        "フォロー確認",
        "再挑戦確認",
        "受け取るPアイテム",
        "Pアイテム獲得",
        "受け取るPドリンク",
        "Pドリンク選択",
        "Pドリンク獲得",
        "スキルカード選択",
        "スキルカード獲得",
        "相談を終了",
        "相談終了",
        "保存せず",
    ]
    .iter()
    .any(|&w| contains_acquire_header(joined, &clean_text(w)))
    {
        return None;
    }

    let has_challenge_title = joined.contains(&clean_text("チャレンジPアイテム"))
        || joined.contains(&clean_text("チャレンジアイテム"))
        || joined.contains(&clean_text("チャレジPアイテム"));
    let has_challenge_stats = joined.contains(&clean_text("通常・SPレッスン上限"))
        || joined.contains(&clean_text("通常SPレッスン上限"))
        || joined.contains(&clean_text("ライバルスコア"));
    if !has_challenge_title && !has_challenge_stats {
        return None;
    }

    let (has_bottom_cancel, has_bottom_confirm) = has_picker_bottom_cancel_confirm(items);
    let matches_buttons = (has_bottom_cancel && has_bottom_confirm)
        || (has_challenge_title
            && (has_bottom_cancel || has_bottom_confirm)
            && !joined.contains("プロデュース開始")
            && !joined.contains("おまかせ"));
    if !matches_buttons {
        return None;
    }

    if !has_challenge_title && !joined.contains(&clean_text("ライバルスコア")) {
        let is_rental_or_wizard = [
            "レンタルサポート",
            "レンタルメモリー",
            "フォロー",
            "フォロ-",
            "おまかせ",
            "プロデュース開始",
        ]
        .iter()
        .any(|&w| joined.contains(&clean_text(w)))
            || items.iter().any(|e| has_plv_token(&clean_text(&e.text)));
        if is_rental_or_wizard {
            return None;
        }
    }

    Some("チャレンジPアイテム".to_string())
}

pub(super) fn detect_support_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
    if items.iter().any(|e| e.kind == "dialog")
        || has_setup_wizard_chrome(items, joined)
        || RENTAL_PICKER_IN_PRODUCE_EXCLUSIONS
            .iter()
            .any(|&w| contains_acquire_header(joined, &clean_text(w)))
    {
        return None;
    }
    let joined_no_renting = joined.replace("レンタル中", "");
    let has_rental_or_friend = [
        "レンタル",
        "フォロー",
        "フォロ-",
        "フォロワー",
        "ゲスト",
        "フレンド",
        "リスト更新",
    ]
    .iter()
    .any(|&w| joined_no_renting.contains(&clean_text(w)))
        || items.iter().any(|e| has_plv_token(&clean_text(&e.text)));
    if has_rental_or_friend {
        return None;
    }
    let (has_bottom_cancel, has_bottom_confirm) = has_picker_bottom_cancel_confirm(items);
    if !(has_bottom_cancel || has_bottom_confirm) {
        return None;
    }
    for &title in &[
        "サポートカード編成",
        "サポート編成",
        "サポートカード変更",
        "サポート変更",
        "サポート選択",
    ] {
        if joined.contains(&clean_text(title)) {
            return Some(title.to_string());
        }
    }
    if is_non_rental_support_slot_picker(items, joined) {
        return Some("サポートカード選択".to_string());
    }
    if joined.contains(&clean_text("編成詳細")) && !joined.contains(&clean_text("メモリー")) {
        return Some("サポートカード選択".to_string());
    }
    None
}

pub(super) fn detect_memory_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
    if items.iter().any(|e| e.kind == "dialog")
        || has_setup_wizard_chrome(items, joined)
        || RENTAL_PICKER_IN_PRODUCE_EXCLUSIONS
            .iter()
            .any(|&w| contains_acquire_header(joined, &clean_text(w)))
        || ["メモリー生成", "メモリー獲得", "メモリーにするフォト"]
            .iter()
            .any(|&w| joined.contains(&clean_text(w)))
    {
        return None;
    }
    if is_memory_picker_header(items, joined) {
        return Some("メモリー選択".to_string());
    }
    let has_rental_or_friend = [
        "レンタル",
        "フォロー",
        "フォロ-",
        "フォロワー",
        "ゲスト",
        "フレンド",
        "リスト更新",
        "プラン適正",
        "プ適正",
    ]
    .iter()
    .any(|&w| joined.contains(&clean_text(w)))
        || items.iter().any(|e| has_plv_token(&clean_text(&e.text)));
    if has_rental_or_friend {
        return None;
    }
    let (has_bottom_cancel, has_bottom_confirm) = has_picker_bottom_cancel_confirm(items);
    if !(has_bottom_cancel || has_bottom_confirm) {
        return None;
    }
    for &title in &["メモリー編成", "メモリー変更", "メモリー選択"] {
        if joined.contains(&clean_text(title)) {
            return Some(title.to_string());
        }
    }
    None
}

pub(super) fn find_tap_to_next_el(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let ct = clean_text(&e.text).to_uppercase();
        if TAP_TO_NEXT_SUBSTRINGS.iter().any(|&sub| ct.contains(sub)) {
            return Some(i);
        }
    }
    None
}

pub(super) fn find_tap_to_start_el(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let ct = clean_text(&e.text).to_uppercase();
        if ct.contains("TAPTOSTART") || ct.contains("TAPT0START") {
            return Some(i);
        }
    }
    None
}

pub(super) fn find_bottom_tap_el(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.78 || !(0.30..=0.70).contains(&cx) {
            continue;
        }
        if clean_text(&e.text).to_uppercase() == "TAP" {
            return Some(i);
        }
    }
    None
}

pub(super) fn find_bottom_next_el(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if e.kind != "button" || e.state == "dim" {
            continue;
        }
        if clean_text(&e.text) != "次へ" {
            continue;
        }
        if e.box_or_default()[1] >= 0.82 {
            return Some(i);
        }
    }
    None
}

pub(super) fn is_generated_memory_detail_view(items: &[SceneItem], joined: &str) -> bool {
    if items.iter().any(|e| e.kind == "dialog") {
        return false;
    }
    let has_cancel = items.iter().any(|e| {
        let ct = clean_text(&e.text);
        GEN_MEM_MODAL_CANCEL_LABELS.iter().any(|&c| ct.contains(c))
    });
    let has_confirm = items.iter().any(|e| {
        let ct = clean_text(&e.text);
        GEN_MEM_MODAL_CONFIRM_LABELS.iter().any(|&c| ct.contains(c))
    });
    if has_cancel && has_confirm {
        return false;
    }
    if find_bottom_next_el(items).is_none() {
        return false;
    }
    let has_memory_footer = ["メモリー一覧", "メモリーー覧", "再生成"]
        .iter()
        .any(|&w| joined.contains(w));
    let has_detail_tabs = items.iter().any(|e| clean_text(&e.text) == "プロデュース")
        && items.iter().any(|e| clean_text(&e.text) == "ステージ");
    joined.contains("獲得可能スキルカード")
        || joined.contains("プロデュース履歴")
        || joined.contains("プロデース履歴")
        || joined.contains("プロデユース履歴")
        || (has_memory_footer && (joined.contains("アビリティ") || has_detail_tabs))
}

pub(super) fn is_produce_complete_view(items: &[SceneItem], joined: &str) -> bool {
    if items.iter().any(|e| e.kind == "dialog") {
        return false;
    }
    let has_split_header = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        cy < 0.20 && cx >= 0.40 && clean_text(&e.text) == "プロデュース"
    }) && items.iter().any(|e| {
        let [cx, cy] = e.centre();
        cy < 0.20 && cx >= 0.40 && clean_text(&e.text) == "完了"
    });
    if has_split_header {
        return true;
    }
    let has_history = joined.contains("プロデュース履歴") || joined.contains("プロデース履歴");
    let joined_up = joined.to_uppercase();
    if joined_up.contains("PLV") && joined.contains("獲得アイテム") && has_history {
        return true;
    }
    if joined.contains("プロデュース完了")
        && (joined_up.contains("PLV") || joined.contains("獲得アイテム") || has_history)
    {
        return true;
    }
    false
}

/// Return true if `haystack` contains `needle`, rejecting passive ability trigger
/// clauses where an action-header token (`...獲得`, `...強化`, `...削除`, `...チェンジ`,
/// `...交換`, `...選択`, `...購入`) is immediately followed by `'時'`
/// (e.g. `"Pアイテム獲得時、ビジュアル上昇+11"` must never match `"Pアイテム獲得"`,
/// and `"スキルカードチェンジ時、ビジュアルが400以上"` must never match `"スキルカードチェンジ"`).
pub(super) fn contains_acquire_header(haystack: &str, needle: &str) -> bool {
    if needle.is_empty() {
        return false;
    }
    const TRIGGER_ACTION_SUFFIXES: &[&str] = &[
        "獲得",
        "強化",
        "削除",
        "チェンジ",
        "交換",
        "選択",
        "購入",
    ];
    if !TRIGGER_ACTION_SUFFIXES.iter().any(|&s| needle.ends_with(s)) {
        return haystack.contains(needle);
    }
    let mut start = 0;
    while let Some(pos) = haystack[start..].find(needle) {
        let after = start + pos + needle.len();
        if !haystack[after..].starts_with('時') {
            return true;
        }
        start = after;
    }
    false
}

pub(super) fn is_acquire_confirm_text(text: &str) -> bool {
    let ct = clean_text(text);
    if ct.is_empty() || ct.contains("ガイド") || ct.contains("ない") || ct.contains("獲得時") {
        return false;
    }
    ct.contains("受け取る") || ct.contains("獲得する") || ct.contains("獲得")
}

pub(super) fn is_drink_overflow_screen(items: &[SceneItem], joined: &str) -> bool {
    if [
        "Pドリンク所持数が上限",
        "保持しておくドリンク",
        "保持しておくドンク",
    ]
    .iter()
    .any(|&w| joined.contains(w))
    {
        return true;
    }
    if joined.contains("受け取ったドリンク") && joined.contains("手持ちのドリンク") {
        return true;
    }
    if joined.contains("保持しておく") && joined.contains("ドリンク") && joined.contains("残す") {
        return true;
    }
    if joined.contains("Pドリンク所持上限") {
        let has_receive_btn = items.iter().any(|e| {
            let ct = clean_text(&e.text);
            e.kind == "button"
                && ct.contains("受け取る")
                && !ct.contains("受け取らない")
                && e.centre()[1] >= 0.75
        });
        let has_top_header = items
            .iter()
            .any(|e| clean_text(&e.text).contains("Pドリンク所持上限") && e.centre()[1] < 0.20);
        if has_top_header && !has_receive_btn {
            return true;
        }
    }
    false
}

pub(super) fn is_upgrade_confirm_text(clean: &str) -> bool {
    matches!(clean, "強化" | "強化する" | "+強化" | "+強化する")
        || (clean.chars().count() <= 8
            && !clean.contains("ガイド")
            && !clean.contains("ない")
            && !clean.contains("相談")
            && !clean.contains("確認")
            && !clean.contains("できません")
            && !clean.contains("追加")
            && (clean.ends_with("強化") || clean.ends_with("強化する")))
}

pub(super) fn is_change_header_text(clean: &str) -> bool {
    !clean.contains("相談")
        && (clean.contains("チェンジ")
            || clean.contains("チエンジ")
            || clean.contains("チェン")
            || clean.contains("チエン"))
}

pub(super) fn is_change_confirm_text(clean: &str) -> bool {
    matches!(
        clean,
        "チェンジ" | "チェンジする" | "チエンジ" | "チエンジする" | "チェン" | "チエン"
    ) || (clean.chars().count() <= 8
        && !clean.contains("ガイド")
        && !clean.contains("ない")
        && !clean.contains("相談")
        && (clean.contains("チェンジ")
            || clean.contains("チエンジ")
            || clean.contains("チェン")
            || clean.contains("チエン")))
}

/// Returns `true` when the scene is a post-selection SSR card reveal overlay showing a dimmed
/// background `獲得ガイド` button and a single prominent card tile with zero pick controls
/// (`受け取る`/`再抽選`/`選択`/`決定`/`キャンセル`/`カード除去`/`スキップ`).
pub(super) fn is_dimmed_card_reveal_overlay(items: &[SceneItem], joined: &str) -> bool {
    if items.iter().any(|e| e.kind == "dialog") {
        return false;
    }
    let mut saw_guide = false;
    for e in items {
        let ct = clean_text(&e.text);
        if ct.contains("獲得ガイド") {
            if e.state != "dim" {
                return false;
            }
            saw_guide = true;
        }
        if e.kind == "button" && (is_acquire_confirm_text(&ct) || is_change_confirm_text(&ct)) {
            return false;
        }
    }
    if !saw_guide {
        return false;
    }
    const PICK_CONTROL_WORDS: &[&str] = &[
        "受け取る",
        "受け取らない",
        "再抽選",
        "カード除去",
        "力ード除去",
        "選択",
        "決定",
        "キャンセル",
        "スキップ",
        "SKIP",
        "交換",
        "購入",
        "スキルカード選択",
        "スキルカード獲得",
        "獲得するスキルカード",
        "スキルカードチェンジ",
        "カード獲得",
    ];
    if PICK_CONTROL_WORDS
        .iter()
        .any(|&w| contains_acquire_header(joined, &clean_text(w)))
    {
        return false;
    }

    let card_tiles: Vec<[f64; 4]> = items
        .iter()
        .filter(|e| e.kind == "tile" && e.tile_class != "drink")
        .filter_map(|e| e.box_xywh.map(|b| b.map(f64::from)))
        .filter(|b| b[2] > 0.0 && b[3] > 0.0)
        .collect();
    if card_tiles.is_empty() {
        return false;
    }
    let max_w = card_tiles.iter().map(|b| b[2]).fold(0.0_f64, f64::max);
    let max_h = card_tiles.iter().map(|b| b[3]).fold(0.0_f64, f64::max);
    let major_tiles = card_tiles
        .iter()
        .filter(|b| b[2] >= max_w * 0.5 || b[3] >= max_h * 0.5)
        .count();
    major_tiles == 1
}

pub(super) fn is_home_produce_button_label(ct: &str) -> bool {
    if ct == "プロデュース" {
        return true;
    }
    let Some(rest) = ct.strip_prefix("プロデュース中") else {
        return false;
    };
    if rest.is_empty() {
        return true;
    }
    let Some(num) = rest.strip_suffix("週目") else {
        return false;
    };
    is_pure_int(num, 1, 2)
}

/// Returns `true` when the Home screen carries a promotional banner (e.g. `H.I.F応援ミッション`)
/// alongside `>= 3` Home markers and the lower `プロデュース` / `プロデュース中 <N>週目` button,
/// with zero scenario-carousel chrome and no top-left `プロデュース` header (anchor-relative,
/// zero hardcoded coordinates).
pub(super) fn is_home_banner_lobby(items: &[SceneItem], joined: &str) -> bool {
    if items.iter().any(|e| e.kind == "dialog") || is_oshigoto_subscreen_view(items) {
        return false;
    }
    let joined_upper = joined.to_uppercase();
    const SCENARIO_CHROME_WORDS: &[&str] = &[
        "遊び方",
        "イベントモード",
        "シナリオ選択",
        "難易度選択",
        "プロデュース開始",
        "プロデュース再開",
        "サポートカード編成",
        "メモリー編成",
        "フレンド選択",
        "レジェンド",
        "LEGEND",
        "定期公演",
        "『初』",
        "HAJIME",
        "N.I.A",
        "選抜試験",
        "P評価ランク",
    ];
    if SCENARIO_CHROME_WORDS.iter().any(|&tok| {
        if tok.is_ascii() {
            joined_upper.contains(&tok.to_uppercase())
        } else {
            joined.contains(tok)
        }
    }) {
        return false;
    }

    const HOME_MARKERS: &[&str] = &[
        "プレゼント",
        "ミッション",
        "活動費",
        "お仕事",
        "ショップ",
        "コンテスト",
        "ホーム",
    ];
    let home_marker_count = HOME_MARKERS
        .iter()
        .filter(|&&w| items.iter().any(|e| clean_text(&e.text).contains(w)))
        .count();
    if home_marker_count < 3 {
        return false;
    }

    let mut min_x = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut min_y = f64::INFINITY;
    let mut max_y = f64::NEG_INFINITY;
    let mut side_widget_ys: Vec<f64> = Vec::new();
    for e in items {
        if let Some(b) = e.box_xywh {
            let x = f64::from(b[0]);
            let y = f64::from(b[1]);
            let w = f64::from(b[2]);
            let h = f64::from(b[3]);
            if w > 0.0 && h > 0.0 {
                min_x = min_x.min(x);
                max_x = max_x.max(x + w);
                min_y = min_y.min(y);
                max_y = max_y.max(y + h);
                let ct = clean_text(&e.text);
                if ["プレゼント", "ミッション", "活動費", "お仕事"]
                    .iter()
                    .any(|&w| ct.contains(w))
                {
                    side_widget_ys.push(y + h / 2.0);
                }
            }
        }
    }
    let span_x = if max_x > min_x { max_x - min_x } else { 0.0 };
    let span_y = if max_y > min_y { max_y - min_y } else { 0.0 };

    // Reject if a bare `プロデュース` header sits in the top-left corner of the scene.
    let has_top_left_header = items.iter().any(|e| {
        if clean_text(&e.text) != "プロデュース" {
            return false;
        }
        let Some(b) = e.box_xywh else {
            return false;
        };
        if span_x <= 0.0 || span_y <= 0.0 {
            return false;
        }
        let cx = f64::from(b[0]) + f64::from(b[2]) / 2.0;
        let cy = f64::from(b[1]) + f64::from(b[3]) / 2.0;
        cy < min_y + 0.25 * span_y && cx < min_x + 0.50 * span_x
    });
    if has_top_left_header {
        return false;
    }

    items.iter().any(|e| {
        if !matches!(e.kind.as_str(), "button" | "text") {
            return false;
        }
        let ct = clean_text(&e.text);
        if !is_home_produce_button_label(&ct) {
            return false;
        }
        match e.box_xywh {
            Some(b) if span_y > 0.0 => {
                let cy = f64::from(b[1]) + f64::from(b[3]) / 2.0;
                cy >= min_y + 0.50 * span_y || side_widget_ys.iter().any(|&wy| cy > wy)
            }
            _ => true,
        }
    })
}

pub(super) fn is_picker_modal_chrome(items: &[SceneItem], joined: &str) -> bool {
    if is_drink_overflow_screen(items, joined) {
        return true;
    }
    if ["再抽選", "カード除去", "力ード除去"]
        .iter()
        .any(|&w| joined.contains(w))
    {
        return true;
    }
    if joined.contains("獲得ガイド") && !is_dimmed_card_reveal_overlay(items, joined) {
        return true;
    }
    let has_deck_tiles = items
        .iter()
        .any(|e| e.kind == "tile" && e.centre()[1] >= 0.25);
    for e in items {
        let ct = clean_text(&e.text);
        let [cx, cy] = e.centre();
        if e.kind == "button" && cy >= 0.75 && is_acquire_confirm_text(&ct) {
            return true;
        }
        if e.kind == "button" && cy >= 0.78 && is_change_confirm_text(&ct) {
            return true;
        }
        if cy < 0.12
            && cx < 0.45
            && is_change_header_text(&ct)
            && (joined.contains("スキルカードが選択されていません") || has_deck_tiles)
        {
            return true;
        }
        if cy < 0.10 && cx < 0.45 && ct.to_uppercase().contains("SELECT") && ct.contains("獲得") {
            return true;
        }
    }
    false
}

pub(super) fn has_battle_signal(items: &[SceneItem], joined: &str) -> Vec<String> {
    if is_picker_modal_chrome(items, joined) {
        return Vec::new();
    }
    let mut cues = Vec::new();
    let has_battle_skip = items.iter().any(is_battle_skip_control);
    let top_hud_joined: String = items
        .iter()
        .filter(|e| e.centre()[1] < 0.28)
        .map(|e| clean_text(&e.text))
        .collect::<Vec<_>>()
        .join(" ");
    let has_turns = ["残りター", "残りターン", "残ター数", "残ターン", "残り夕", "残夕数"]
        .iter()
        .any(|&w| top_hud_joined.contains(w));
    let has_lesson_target = ["CLEARまで", "PERFECTまで", "クリア目標", "パーフェクト"]
        .iter()
        .any(|&w| top_hud_joined.contains(w))
        || has_top_hud_lesson_target_re(&top_hud_joined);
    let has_rank_hud = has_battle_rank_re(&top_hud_joined);

    if has_battle_skip && road_in_battle(items) {
        cues.push("road.in_battle".to_string());
    }
    if has_lesson_target && (has_turns || has_battle_skip || joined.contains("レジェンドボーナス"))
    {
        cues.push("battle_target".to_string());
    } else if has_battle_skip
        && (has_turns
            || has_rank_hud
            || ["ターン終了", "手札", "山札"]
                .iter()
                .any(|&w| joined.contains(w))
            || ["CLEAR", "PERFECT"]
                .iter()
                .any(|&w| top_hud_joined.to_uppercase().contains(w)))
    {
        cues.push("battle_hud+skip".to_string());
    } else if has_battle_skip
        && has_rank_hud
        && ["スコア", "ターン", "体力", "Pt"]
            .iter()
            .any(|&w| joined.contains(w))
    {
        cues.push("battle_rank+skip".to_string());
    } else if has_turns
        && [
            "クリア",
            "CLEAR",
            "パーフェクト",
            "PERFECT",
            "スコア",
            "元気",
            "体力",
            "オーディション",
        ]
        .iter()
        .any(|&w| top_hud_joined.contains(w))
    {
        cues.push("battle_turns+hud".to_string());
    } else if has_turns && joined.contains("レジェンドボーナス") {
        cues.push("battle_turns+legend_bonus".to_string());
    }
    cues
}

/// Parse battle HUD cues (`CLEARまで` / `PERFECTまで` targets, remaining turns, rival score).
pub fn parse_battle_hud(items: &[SceneItem]) -> BattleHud {
    let texts = all_clean_texts(items);
    let joined = texts.join(" ");
    let top_hud_joined: String = items
        .iter()
        .filter(|e| e.centre()[1] < 0.28)
        .map(|e| clean_text(&e.text))
        .collect::<Vec<_>>()
        .join(" ");

    let mut clear_score = find_lesson_target_score(&joined, &texts, false);
    let mut perfect_score = find_lesson_target_score(&joined, &texts, true);

    let mut turns_left = find_battle_turns_left_re(&joined);
    if turns_left.is_none() {
        let has_turn_label = items.iter().any(|e| {
            e.centre()[1] < 0.25 && {
                let ct = clean_text(&e.text);
                ct.contains("残りター")
                    || ct.contains("残りターン")
                    || ct.contains("残ター")
                    || ct.contains("残り夕")
                    || ct.contains("残夕")
            }
        });
        if has_turn_label {
            let mut best: Option<i32> = None;
            for e in items {
                let [cx, cy] = e.centre();
                if cy >= 0.22 || cx < 0.70 {
                    continue;
                }
                let ct = clean_text(&e.text);
                if is_pure_int(&ct, 1, 2) {
                    if let Ok(val) = ct.parse::<i32>() {
                        if (1..=25).contains(&val) {
                            best = Some(best.map_or(val, |b| b.max(val)));
                        }
                    }
                }
            }
            turns_left = best;
        }
    }

    let mut rival_score: Option<i64> = None;
    for e in items {
        if e.centre()[1] >= 0.28 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty() || ct.contains('/') {
            continue;
        }
        let up = ct.to_uppercase();
        if up.contains("CLEAR")
            || up.contains("PERFECT")
            || ct.contains("クリア")
            || ct.contains("パーフェクト")
        {
            continue;
        }
        let chars: Vec<char> = ct.chars().collect();
        let mut i = 0;
        while i < chars.len() {
            if chars[i].is_ascii_digit() {
                if let Some((val, end)) = parse_comma_int(&chars, i, 4, 7) {
                    rival_score = Some(rival_score.map_or(val, |b| b.max(val)));
                    i = end;
                    continue;
                }
            }
            i += 1;
        }
    }

    let is_exam_cue = joined.contains("中間試験")
        || joined.contains("最終試験")
        || has_battle_rank_re(&joined);
    if !is_exam_cue {
        if clear_score.is_none_or(|v| v < 20.0) {
            if let Some(recovered) = find_lesson_dial_target(items, false) {
                clear_score = Some(recovered);
            }
        }
        if perfect_score.is_none_or(|v| v < 20.0) {
            if let Some(recovered) = find_lesson_dial_target(items, true) {
                perfect_score = Some(recovered);
            }
        }
    }
    let is_lesson_cue = clear_score.is_some()
        || perfect_score.is_some()
        || [
            "クリア目標",
            "CLEARまで",
            "PERFECTまで",
            "パーフェクト",
            "レッスン",
            "レジェンドボーナス",
        ]
        .iter()
        .any(|&w| joined.contains(w))
        || has_top_hud_lesson_target_re(&top_hud_joined);
    let joined_up = joined.to_uppercase();
    let is_sp = joined_up.contains("SPレッスン") || has_ascii_word(&joined.to_lowercase(), "sp");

    BattleHud {
        clear_score,
        perfect_score,
        turns_left,
        rival_score,
        is_lesson_cue,
        is_exam_cue,
        is_sp,
    }
}

// ───────────────────────────── main screen classifier ─────────────────────────────

pub(super) fn make_screen_info(
    kind: ScreenKind,
    danger: DangerReport,
    in_consult_override: bool,
    cues: Vec<String>,
    summary: String,
) -> ScreenInfo {
    let dangerous = danger.dangerous;
    let in_consult_shop = danger.in_consult_shop || in_consult_override;
    ScreenInfo {
        kind,
        dangerous,
        in_consult_shop,
        danger,
        cues,
        summary,
        setup_step: None,
        modal_title: None,
        acquired_item: None,
        acquired_card: None,
        supply_gift_target: None,
        is_produce_complete: false,
        is_generated_memory_detail: false,
        is_memory_photo_select: false,
        lesson_clear_target: None,
        lesson_perfect_target: None,
        battle_turns_left: None,
    }
}

/// Classify a produce screen from OCR elements with immediate `classify_danger` check.
///
/// Exact Rust port of `server/gk/agent/produce.py:inspect_produce_screen`.
pub fn inspect_produce_screen(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    opts: InspectOptions,
) -> ScreenInfo {
    let danger = classify_danger(items);
    let effective_in_consult = danger.in_consult_shop || opts.in_consult;
    let texts = all_clean_texts(items);
    let joined = texts.join(" ");

    // 1. Hard safety check ALWAYS runs first.
    if danger.dangerous {
        let cues = danger.categories.clone();
        let summary = format!(
            "DANGER ({}): {}",
            danger.categories.join(", "),
            danger.screen_summary
        );
        return make_screen_info(ScreenKind::Danger, danger, opts.in_consult, cues, summary);
    }

    // 1b. Daily reset (`日付変更` / `日付が変わりました` + `タイトルへ`) and server
    //     data-update (`データ更新` / `デタ更新` + `タイトルへ`) modals.
    //     Must ALWAYS win over blurred underlying screens (`consult`, `week_schedule`,
    //     `popup_reward`, `event_choice`, `card_pick`, etc.) while staying below `Danger`.
    let has_title_return = joined.contains("タイトルへ")
        || joined.contains("タイトルヘ")
        || joined.contains("タイトル画面");
    let has_daily_reset_title = joined.contains("日付変更") || joined.contains("日付が変わりました");
    let has_daily_reset_cue = has_title_return
        || joined.contains("日付が変わりました")
        || items.iter().any(|e| {
            let ct = clean_text(&e.text);
            e.kind == "dialog" && ct.contains("日付変更")
        });
    if has_daily_reset_title && has_daily_reset_cue {
        let mut info = make_screen_info(
            ScreenKind::Unknown,
            danger,
            false,
            vec!["日付変更".to_string()],
            "daily reset modal (日付変更)".to_string(),
        );
        info.in_consult_shop = false;
        info.danger.in_consult_shop = false;
        info.modal_title = Some("日付変更".to_string());
        return info;
    }

    let has_data_update_title = joined.contains("データ更新") || joined.contains("デタ更新");
    let has_data_update_cue = has_title_return
        || joined.contains("データ更新があります")
        || joined.contains("デタ更新があります")
        || items.iter().any(|e| {
            let ct = clean_text(&e.text);
            ct == "データ更新" || ct == "デタ更新"
        });
    if has_data_update_title && has_data_update_cue {
        let mut info = make_screen_info(
            ScreenKind::Unknown,
            danger,
            false,
            vec!["データ更新".to_string()],
            "server data update modal (データ更新)".to_string(),
        );
        info.in_consult_shop = false;
        info.danger.in_consult_shop = false;
        info.modal_title = Some("データ更新".to_string());
        return info;
    }

    // 1b-iii. Login bonus (`ログインボーナス` + `LOGIN BONUS` / split `LOGIN` + `BONUS` / `日ログインまで`).
    //         Must stay below `Danger` and modal interrupts (`日付変更`/`データ更新`), and must NEVER
    //         fall through to `ScreenKind::EventChoice` (note: `"ログインボーナス"` contains `"ログ"`
    //         and the milestone card `"150日ログインまで ..."` can be boxed as a button).
    let joined_upper_login = joined.to_uppercase();
    let has_login_bonus_jp = joined.contains("ログインボーナス");
    let has_login_bonus_en = joined_upper_login.contains("LOGINBONUS")
        || (joined_upper_login.contains("LOGIN") && joined_upper_login.contains("BONUS"));
    let has_login_bonus_banner = items.iter().any(|e| {
        let ct = clean_text(&e.text);
        matches!(e.kind.as_str(), "text" | "icon") && ct == "ログインボーナス"
    });
    let has_login_bonus_cue = has_login_bonus_en || joined.contains("日ログインまで");
    let is_login_bonus = ((has_login_bonus_jp && (has_login_bonus_cue || has_login_bonus_banner))
        || (has_login_bonus_en && joined.contains("日ログインまで")))
        && !items.iter().any(|e| e.kind == "dialog");
    if is_login_bonus {
        let mut info = make_screen_info(
            ScreenKind::Unknown,
            danger,
            false,
            vec!["ログインボーナス".to_string()],
            "login bonus (ログインボーナス)".to_string(),
        );
        info.in_consult_shop = false;
        info.danger.in_consult_shop = false;
        return info;
    }

    // The reroll dialog describes 獲得可能 cards. Its controls belong to the
    // offer, even when OCR reads the title as a button instead of a dialog.
    if joined.contains("スキルカード再抽選確認") || joined.contains("再抽選する") {
        return make_screen_info(
            ScreenKind::CardPick,
            danger,
            opts.in_consult,
            vec!["reroll_confirm".to_string()],
            "skill-card reroll confirmation".to_string(),
        );
    }

    let is_bare_home = is_bare_home_scene(items);
    let is_oshigoto_subscreen = is_oshigoto_subscreen_view(items);
    if is_oshigoto_subscreen {
        let summary = format!("non-produce お仕事 screen ({})", danger.screen_summary);
        return make_screen_info(ScreenKind::Unknown, danger, opts.in_consult, Vec::new(), summary);
    }

    // 1c. Challenge P-item picker (`4. 最終確認` -> `チャレンジPアイテム` slot picker).
    //     Must run before `SetupModal`, `DrinkPick`, `CardPick`, and `has_setup_wizard_chrome`.
    if let Some(challenge_title) = detect_challenge_item_picker(items, &joined) {
        let summary = format!("setup challenge item picker ({challenge_title})");
        let mut info = make_screen_info(
            ScreenKind::SetupWizard,
            danger,
            opts.in_consult,
            vec![challenge_title, "challenge_item_picker".to_string()],
            summary,
        );
        info.setup_step = Some("challenge_item_picker".to_string());
        return info;
    }

    // 2. Setup confirmation / settings modals.
    let mut modal_hits: Vec<String> = Vec::new();
    for &w in SETUP_MODAL_TITLES {
        if TURN_END_MODAL_TITLES.contains(&w) {
            let cw = clean_text(w);
            let matched = items.iter().any(|e| {
                let ct = clean_text(&e.text);
                TURN_END_MODAL_TITLES
                    .iter()
                    .any(|&t| ct == clean_text(t))
                    || (e.kind == "dialog" && ct.contains(&cw))
            });
            if matched && !modal_hits.iter().any(|h| h == w) {
                modal_hits.push(w.to_string());
            }
        } else if w == "レンタル可能" {
            if items.iter().any(|e| clean_text(&e.text) == clean_text(w)) {
                modal_hits.push(w.to_string());
            }
        } else if w == "キャンセル確認" {
            // 「キャンセル確認 / チャレンジPアイテムの選択状態を保存せずに戻ります」 over a setup picker.
            if joined.contains(&clean_text(w)) && joined.contains(&clean_text("保存せず")) {
                modal_hits.push(w.to_string());
            }
        } else if joined.contains(&clean_text(w)) {
            modal_hits.push(w.to_string());
        }
    }
    if modal_hits.is_empty()
        && TURN_END_CONFIRM_PHRASES
            .iter()
            .any(|&p| joined.contains(p))
    {
        modal_hits.push("ターン終了".to_string());
    }
    if modal_hits.is_empty()
        && joined.contains("再挑戦が可能ですが本当に終了しますか")
        && (["プロデュース終了", "プロデュス終了", "プロデース終了", "プロデユス終了"]
            .iter()
            .any(|tok| joined.contains(tok))
            || (joined.contains("終了")
                && ["プロデュース", "プロデュス", "プロデース", "プロデユス", "プロデュ-ス"]
                    .iter()
                    .any(|tok| joined.contains(tok))))
    {
        modal_hits.push(RETRY_CONFIRM_MODAL_TITLE.to_string());
    }
    if modal_hits.is_empty()
        && MEMORY_PHOTO_SAVE_PHRASES
            .iter()
            .any(|&p| joined.contains(p))
        && joined.contains("確認")
    {
        modal_hits.push(MEMORY_PHOTO_SAVE_MODAL_TITLE.to_string());
    }
    if modal_hits.is_empty() && is_full_hp_recovery_confirm_modal(items, &joined) {
        modal_hits.push(FULL_HP_RECOVERY_MODAL_TITLE.to_string());
    }
    if modal_hits.is_empty()
        && (FOLLOW_CONFIRM_PHRASES
            .iter()
            .any(|&p| joined.contains(&clean_text(p)))
            || (joined.contains("フォローする")
                && joined.contains("キャンセル")
                && (joined.contains("レンタル")
                    || joined.contains("合計ファン数")
                    || joined.contains("所属サークル"))))
    {
        modal_hits.push(FOLLOW_CONFIRM_MODAL_TITLE.to_string());
    }
    if modal_hits.is_empty() && joined.contains("すでに同名の") {
        modal_hits.push(
            if joined.contains("メモリー") {
                "メモリー入れ替え"
            } else {
                "サポートカード入れ替え"
            }
            .to_string(),
        );
    }
    if modal_hits.is_empty() && is_formation_detail_overlay(items, &joined) {
        modal_hits.push("編成詳細".to_string());
    }
    if !modal_hits.is_empty() {
        let title = modal_hits[0].clone();
        let summary = format!("setup modal ({title})");
        let mut info =
            make_screen_info(ScreenKind::SetupModal, danger, opts.in_consult, modal_hits, summary);
        info.modal_title = Some(title);
        return info;
    }

    // 3. In-battle lesson or exam screen -> hand off to battle loop.
    let battle_cues = has_battle_signal(items, &joined);
    if !battle_cues.is_empty() {
        let hud = parse_battle_hud(items);
        let mut info = make_screen_info(
            ScreenKind::LessonOrExam,
            danger,
            opts.in_consult,
            battle_cues,
            "in-battle lesson/exam".to_string(),
        );
        info.lesson_clear_target = hud.clear_score;
        info.lesson_perfect_target = hud.perfect_score;
        info.battle_turns_left = hud.turns_left;
        return info;
    }

    let rank_rows = items
        .iter()
        .filter(|e| {
            let ct = clean_text(&e.text);
            has_battle_rank_re(&ct) || has_pt_score_re(&ct)
        })
        .count();
    let has_exam_fail = joined.contains("不合格");
    let has_exam_pass = items.iter().any(|e| clean_text(&e.text) == "合格");
    let has_exam_ranking_chrome = find_any(items, &["次へ", "終了"], BUTTON_ONLY_KINDS).is_some()
        || find_any(items, &["ログ", "再挑戦"], BUTTON_TEXT_KINDS).is_some()
        || joined.contains("本日あと")
        || has_exam_fail
        || has_exam_pass;
    if rank_rows >= 2 && has_exam_ranking_chrome {
        let mut rank_cues = vec!["exam_ranking".to_string()];
        if has_exam_fail {
            rank_cues.push("不合格".to_string());
        } else if has_exam_pass {
            rank_cues.push("合格".to_string());
        }
        return make_screen_info(
            ScreenKind::ExamRanking,
            danger,
            opts.in_consult,
            rank_cues,
            "exam ranking result".to_string(),
        );
    }
    if has_exam_fail
        && (rank_rows >= 1
            || ["再挑戦", "ログ", "Pt"]
                .iter()
                .any(|&w| joined.contains(w)))
    {
        return make_screen_info(
            ScreenKind::ExamRanking,
            danger,
            opts.in_consult,
            vec!["exam_ranking".to_string(), "不合格".to_string()],
            "exam ranking result (不合格)".to_string(),
        );
    }

    // 4. Produce result / evaluation / memory generation screen.
    const RESULT_WORDS: &[&str] = &[
        "プロデュース結果",
        "プロデュース完了",
        "最終プロデュース評価",
        "最終評価",
        "総合評価",
        "メモリー生成",
        "メモリー獲得",
        "メモリーにするフォト",
        "このフォトをアルバムに保存",
        "プロデュースリザルト",
        "最終試験結果",
    ];
    let mut res_hits: Vec<String> = RESULT_WORDS
        .iter()
        .filter(|&&w| joined.contains(&clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    if res_hits.is_empty()
        && joined.contains("評価ランク")
        && !joined.contains("P評価ランク")
        && !joined.contains("実績")
        && !joined.contains("定期公演")
    {
        res_hits.push("評価ランク".to_string());
    }
    if res_hits.is_empty()
        && joined.contains("プロデュース終了")
        && !["キャンセル", "再開", "戻る"]
            .iter()
            .any(|&w| joined.contains(w))
    {
        res_hits.push("プロデュース終了".to_string());
    }
    let joined_upper_res = joined.to_uppercase();
    let has_memory_generate_btn = items.iter().any(|e| {
        e.kind == "button" && matches!(clean_text(&e.text).as_str(), "生成" | "生成する")
    });
    if res_hits.is_empty()
        && has_memory_generate_btn
        && (joined_upper_res.contains("MEMORY") || joined.contains("メモリー"))
    {
        res_hits.push("MEMORY".to_string());
        res_hits.push("生成".to_string());
    }
    if res_hits.is_empty()
        && opts.post_produce
        && items
            .iter()
            .any(|e| e.centre()[1] < 0.30 && clean_text(&e.text).to_uppercase() == "MEMORY")
        && !["メモリー選択", "メモリー編成", "定期公演"]
            .iter()
            .any(|&w| joined.contains(w))
    {
        res_hits.push("MEMORY".to_string());
    }
    let is_gen_mem_detail = is_generated_memory_detail_view(items, &joined);
    if res_hits.is_empty() && is_gen_mem_detail {
        res_hits.push("generated_memory_detail".to_string());
        res_hits.push("次へ".to_string());
    }
    let is_prod_complete = is_produce_complete_view(items, &joined);
    if res_hits.is_empty() && is_prod_complete {
        res_hits.push("プロデュース完了".to_string());
    }
    if res_hits.is_empty() {
        let bottom_tap_el = find_bottom_tap_el(items);
        let tap_to_next_res_el = find_tap_to_next_el(items);
        let has_memory_ability_cue = MEMORY_REVEAL_ABILITY_CUES
            .iter()
            .any(|&w| joined_upper_res.contains(&clean_text(w).to_uppercase()));
        let is_non_result_context = is_bare_home
            || is_oshigoto_subscreen
            || items.iter().any(|e| {
                e.kind == "button"
                    && matches!(clean_text(&e.text).as_str(), "プロデュース" | "プロデュース中")
            })
            || joined.contains("行動を選択")
            || joined.contains("定期公演")
            || items.iter().any(is_fast_forward_item);
        if !is_non_result_context {
            if bottom_tap_el.is_some() && (has_memory_ability_cue || opts.post_produce) {
                res_hits.push("TAP".to_string());
                if has_memory_ability_cue {
                    res_hits.push("memory_reveal".to_string());
                }
            } else if let Some(idx) = tap_to_next_res_el {
                if has_memory_ability_cue
                    && !joined.contains("判定")
                    && !POST_PRODUCE_BANNER_MARKERS
                        .iter()
                        .any(|&w| joined.contains(&clean_text(w)))
                {
                    let t = items[idx].text.trim();
                    res_hits.push(if t.is_empty() {
                        "TAPで次へ".to_string()
                    } else {
                        t.to_string()
                    });
                    res_hits.push("memory_reveal".to_string());
                }
            }
        }
    }
    if !res_hits.is_empty() {
        let head = res_hits.iter().take(2).cloned().collect::<Vec<_>>().join(", ");
        let summary = format!("produce result ({head})");
        let is_photo_select = joined.contains("メモリーにするフォト")
            || joined.contains("このフォトをアルバムに保存");
        let mut info =
            make_screen_info(ScreenKind::Result, danger, opts.in_consult, res_hits, summary);
        info.is_produce_complete = is_prod_complete;
        info.is_generated_memory_detail = is_gen_mem_detail;
        info.is_memory_photo_select = is_photo_select;
        return info;
    }

    // 5. Produce setup wizard (`1.アイドル選択`..`4.開始確認`) and friend rental picker.
    if has_setup_wizard_chrome(items, &joined) {
        let (step_label, step_tag) = infer_setup_wizard_step(items, &joined);
        let mut info = make_screen_info(
            ScreenKind::SetupWizard,
            danger,
            opts.in_consult,
            vec![step_label.to_string(), step_tag.to_string()],
            format!("setup wizard ({step_label})"),
        );
        info.setup_step = Some(step_tag.to_string());
        return info;
    }
    if let Some(rental_title) = detect_rental_picker_title(items, &joined) {
        let summary = format!("setup rental picker ({rental_title})");
        let mut info = make_screen_info(
            ScreenKind::SetupWizard,
            danger,
            opts.in_consult,
            vec![rental_title, "rental_picker".to_string()],
            summary,
        );
        info.setup_step = Some("rental_picker".to_string());
        return info;
    }
    if let Some(support_title) = detect_support_picker_title(items, &joined) {
        let summary = format!("setup support picker ({support_title})");
        let mut info = make_screen_info(
            ScreenKind::SetupWizard,
            danger,
            opts.in_consult,
            vec![support_title, "support_picker".to_string()],
            summary,
        );
        info.setup_step = Some("support_picker".to_string());
        return info;
    }
    if let Some(memory_title) = detect_memory_picker_title(items, &joined) {
        let summary = format!("setup memory picker ({memory_title})");
        let mut info = make_screen_info(
            ScreenKind::SetupWizard,
            danger,
            opts.in_consult,
            vec![memory_title, "memory_picker".to_string()],
            summary,
        );
        info.setup_step = Some("memory_picker".to_string());
        return info;
    }

    // 6. Pre-compute weekly schedule cues.
    let week_action_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| is_week_action_item(e, 0.25))
        .collect();
    let mut week_hits: Vec<String> = Vec::new();
    for e in &week_action_els {
        let ct = clean_text(&e.text);
        for &w in WEEK_ACTION_WORDS {
            if ct.contains(&clean_text(w)) && !week_hits.iter().any(|h| h == w) {
                week_hits.push(w.to_string());
            }
        }
    }
    let non_consult_week_hits: Vec<&str> = week_hits
        .iter()
        .map(|s| s.as_str())
        .filter(|&w| w != "相談")
        .collect();
    let has_week_counter = find_exam_weeks_re(&joined, "中間").is_some()
        || find_exam_weeks_re(&joined, "最終").is_some()
        || find_remaining_weeks_re(&joined).is_some()
        || find_week_num_re(&joined).is_some()
        || joined.contains("中間まで")
        || joined.contains("最終まで");
    // An active 授業 tile can lose both its title and SELECT during the glow.
    // Its explanatory bubble is styled as a button and includes 選択肢 and を消費.
    // Keep the schedule context and wait for a readable control.
    let class_preview = has_week_counter
        && joined.contains("選択肢により様々な効果")
        && joined.contains("パラメータを獲得")
        && !items.iter().any(|e| e.kind == "dialog" || is_fast_forward_item(e));
    let has_schedule_prompt = joined.contains("行動を選択")
        || class_preview
        || (has_week_counter
            && items.iter().any(|e| {
                matches!(clean_text(&e.text).as_str(), "SELECT" | "SELEC") && e.centre()[1] >= 0.75
            }));
    let has_fast_forward = items.iter().any(is_fast_forward_item);
    let looks_like_event_choices = has_fast_forward && !parse_event_choices(items).choices.is_empty();

    // 7. Reward / memory / stat-gain / P-item / single-card / post-exam judgement / post-produce banners.
    let mut popup_hits: Vec<String> = POPUP_REWARD_MARKERS
        .iter()
        .filter(|&&w| joined.contains(&clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    let joined_upper = joined.to_uppercase();
    if let Some(idx) = find_tap_to_next_el(items) {
        let t = items[idx].text.trim();
        let tap_cue = if t.is_empty() {
            "TAPで次へ".to_string()
        } else {
            t.to_string()
        };
        if !popup_hits.contains(&tap_cue) {
            popup_hits.insert(0, tap_cue);
        }
    } else if TAP_TO_NEXT_SUBSTRINGS
        .iter()
        .any(|&sub| joined_upper.contains(sub))
    {
        if !popup_hits.iter().any(|h| h == "TAPで次へ") {
            popup_hits.insert(0, "TAPで次へ".to_string());
        }
    }
    if joined.contains("判定")
        && (joined.contains("合格") || joined.contains("不合格"))
        && !has_schedule_prompt
        && week_action_els.is_empty()
    {
        if !popup_hits.iter().any(|h| h == "判定") {
            popup_hits.push("判定".to_string());
        }
        let verdict = if joined.contains("不合格") {
            "不合格"
        } else {
            "合格"
        };
        if !popup_hits.iter().any(|h| h == verdict) {
            popup_hits.push(verdict.to_string());
        }
    }
    let has_home_produce_btn = items.iter().any(|e| {
        e.kind == "button"
            && matches!(clean_text(&e.text).as_str(), "プロデュース" | "プロデュース中")
    });
    let is_post_produce_banner_context = !has_schedule_prompt
        && week_action_els.is_empty()
        && !has_fast_forward
        && !is_picker_modal_chrome(items, &joined)
        && !has_home_produce_btn
        && !is_bare_home
        && !is_oshigoto_subscreen
        && !has_setup_wizard_chrome(items, &joined)
        && !["育成情報", "編成詳細", "Pアイドル設定", "通常・SPレッスン上限"]
            .iter()
            .any(|&w| joined.contains(w))
        && !joined.contains("定期公演")
        && !joined.contains("相談")
        && !["シナリオ選択", "難易度選択"]
            .iter()
            .any(|&w| joined.contains(w));
    if is_post_produce_banner_context {
        if VICTORY_LIVE_CAMERA_MARKERS
            .iter()
            .any(|&w| joined.contains(&clean_text(w)))
        {
            if let Some(idx) = find_tap_to_start_el(items) {
                let t = items[idx].text.trim();
                let cue = if t.is_empty() {
                    "TAP TO START".to_string()
                } else {
                    t.to_string()
                };
                if !popup_hits.contains(&cue) {
                    popup_hits.insert(0, cue);
                }
            }
            if !popup_hits.iter().any(|h| h == "victory_live_start") {
                popup_hits.push("victory_live_start".to_string());
            }
        }
        for &w in POST_PRODUCE_BANNER_MARKERS {
            if joined_upper.contains(&clean_text(w).to_uppercase())
                && !popup_hits.iter().any(|h| h == w)
            {
                popup_hits.push(w.to_string());
            }
        }
    }
    if matches_stat_gain_popup_re(&joined) {
        popup_hits.push("stat_gain".to_string());
    }
    let receive_btn = items.iter().enumerate().find(|(_, e)| {
        let ct = clean_text(&e.text);
        e.kind == "button"
            && ct.contains("受け取る")
            && !ct.contains("受け取らない")
            && !ct.contains("一括")
            && e.centre()[1] >= 0.75
    });
    let has_criteria_hud = ["審査基準", "審查基準", "審査基准", "審查基准"]
        .iter()
        .any(|&w| joined.contains(w));
    let has_stamina_hud =
        find_stamina_re(&joined).is_some() || parse_stamina_from_elements(items).0.is_some();
    let has_produce_hud_bar = has_criteria_hud && has_stamina_hud;
    let is_tokubetsu_shido_chrome = joined.contains("カスタマイズメニュー")
        || joined.contains("カスタマイズ可能スキルカード")
        || joined.contains("カスタマイズするスキルカード")
        || is_tokubetsu_customize_confirm_text(&joined)
        || joined.contains("特別指導終了確認")
        || joined.contains("特別指導を終了")
        || (joined.contains("特別指導")
            && (joined.contains("カスタマイズ") || joined.contains("終了")));
    let has_consult_or_picker_chrome = is_picker_modal_chrome(items, &joined)
        || is_tokubetsu_shido_chrome
        || [
            "相談を終了",
            "相談終了",
            "相談終了確認",
            "交換する",
            "Pポイントと交換",
            "スキルカードが選択されていません",
            "スキルカード選択",
            "スキルカード強化",
            "スキルカード削除",
            "スキルカードチェンジ",
            "強化するスキルカード",
            "削除するスキルカード",
            "チェンジするスキルカード",
            "Pドリンク選択",
            "Pアイテム選択",
        ]
        .iter()
        .any(|&w| contains_acquire_header(&joined, w))
        || matches_receive_pick_prompt(&joined, 12, &["スキルカード", "カード", "ルド", "ド"])
        || matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        || matches_receive_pick_prompt(&joined, 8, &["Pアイテム", "アイテム", "アイテ"])
        || items.iter().any(|e| {
            e.kind == "button" && e.centre()[1] >= 0.78 && {
                let ct = clean_text(&e.text);
                ct.contains("キャンセル")
                    || is_upgrade_confirm_text(&ct)
                    || matches!(
                        ct.as_str(),
                        "削除" | "削除する" | "カスタマイズ" | "カスタマイズする"
                    )
                    || is_change_confirm_text(&ct)
            }
        });
    let has_pitem_reveal_context = popup_hits.is_empty()
        && !has_schedule_prompt
        && !has_fast_forward
        && week_action_els.is_empty()
        && receive_btn.is_none()
        && !has_consult_or_picker_chrome
        && !["キャンセル", "受け取らない", "定期公演"]
            .iter()
            .any(|&w| joined.contains(w));
    let mut extracted_pitem: Option<String> = None;
    if has_pitem_reveal_context {
        let trigger_hit = PITEM_POPUP_TRIGGER_PHRASES
            .iter()
            .any(|&w| joined.contains(w));
        let pitem_name = if trigger_hit || has_produce_hud_bar {
            extract_pitem_popup_name(items, catalog)
        } else {
            None
        };
        if trigger_hit || (has_produce_hud_bar && pitem_name.is_some()) {
            extracted_pitem = pitem_name;
            popup_hits.push("pitem_popup".to_string());
        }
    }
    let has_top_produce_activity = items.iter().any(|e| {
        e.centre()[1] < 0.15 && {
            let ct = clean_text(&e.text);
            [
                "授業",
                "中間まで",
                "最終まで",
                "お出かけ",
                "おでかけ",
                "相談",
                "活動支給",
                "差し入れ",
            ]
            .iter()
            .any(|&w| ct.contains(w))
        }
    });
    let has_top_left_produce_pill = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        cy < 0.15
            && cx < 0.45
            && {
                let ct = clean_text(&e.text);
                [
                    "レッスン",
                    "中間試験",
                    "最終試験",
                    "授業",
                    "お出かけ",
                    "おでかけ",
                    "相談",
                    "活動支給",
                    "差し入れ",
                    "特別指導",
                ]
                .iter()
                .any(|&w| ct.contains(w))
            }
    });
    let has_in_produce_hud = has_produce_hud_bar
        || (has_stamina_hud && has_top_produce_activity)
        || (has_criteria_hud && has_top_left_produce_pill);
    let has_week_action_y20 = !week_action_els.is_empty()
        || items.iter().any(|e| is_week_action_item(e, 0.20));
    const CARD_POPUP_EXACT_CHROME: &[&str] = &[
        "受け取る",
        "受け取らない",
        "獲得",
        "獲得する",
        "決定",
        "決定する",
        "キャンセル",
        "閉じる",
        "強化",
        "強化する",
        "削除",
        "削除する",
        "チェンジ",
        "チェンジする",
        "残す",
        "SELECT",
        "SELEC",
        "SKIP",
        "AUTO",
    ];
    let has_picker_or_battle_chrome = [
        "受け取る",
        "受け取らない",
        "スキルカード選択",
        "スキルカード獲得",
        "スキルカード強化",
        "スキルカード削除",
        "スキルカードチェンジ",
        "Pドリンク選択",
        "Pドリンク獲得",
        "Pアイテム選択",
        "Pアイテム獲得",
        "相談を終了",
        "交換する",
        "定期公演",
        "残りター",
        "残りターン",
        "残ター",
        "早送り",
        "スキップ",
        "オート",
        "ログ",
        "選択肢",
    ]
    .iter()
    .any(|&w| contains_acquire_header(&joined, w))
        || items.iter().any(|e| {
            let ct = clean_text(&e.text);
            let up = ct.to_uppercase();
            let cy = e.centre()[1];
            CARD_POPUP_EXACT_CHROME.contains(&up.as_str())
                || (e.kind == "button"
                    && cy >= 0.78
                    && (["獲得", "決定", "キャンセル", "閉じる", "強化", "削除", "チェンジ"]
                        .iter()
                        .any(|&w| ct.contains(w))
                        || is_change_confirm_text(&ct)))
                || (up.contains("SELECT") && (cy < 0.20 || cy >= 0.75))
                || (matches!(ct.as_str(), "手札" | "山札") && (e.kind == "button" || cy >= 0.80))
        });

    // Passive memory/support/P-item trigger toasts (e.g. `アクティブスキルカード獲得時、ダンス上昇+2`
    // or `メンタルスキルカード獲得時、ビジュアル上昇+2`, optionally accompanied by an unnamed
    // thumbnail tile inside the toast banner) are transient non-interactive overlays, never
    // `event_choice` or `card_pick`.
    const PASSIVE_TOAST_TRIGGER_PHRASES: &[&str] = &[
        "獲得時、",
        "強化時、",
        "削除時、",
        "チェンジ時、",
        "終了時、",
        "開始時、",
        "選択時、",
    ];
    const PASSIVE_TOAST_EFFECT_PHRASES: &[&str] = &[
        "上昇",
        "回復",
        "Pポイント",
        "最大体力",
        "パラメータ",
    ];
    let is_passive_toast_text = |s: &str| {
        PASSIVE_TOAST_TRIGGER_PHRASES
            .iter()
            .any(|&p| s.contains(p))
    };
    let has_passive_toast_cue = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text") && is_passive_toast_text(&clean_text(&e.text))
    }) && PASSIVE_TOAST_EFFECT_PHRASES
        .iter()
        .any(|&eff| joined.contains(eff));
    let all_body_buttons_are_passive_toasts = items.iter().all(|e| {
        if e.kind != "button" || !(0.46..=0.78).contains(&e.centre()[1]) {
            return true;
        }
        let ct = clean_text(&e.text);
        ct.is_empty() || is_passive_toast_text(&ct)
    });
    let is_enclosed_passive_toast_thumbnail = |tile: &SceneItem| {
        if !clean_text(&tile.text).is_empty() {
            return false;
        }
        let Some(tb) = tile.box_xywh else {
            return false;
        };
        let [cx, cy] = tile.centre();
        items.iter().any(|b| {
            b.kind == "button"
                && is_passive_toast_text(&clean_text(&b.text))
                && b.box_xywh.is_some_and(|bb| {
                    cx >= f64::from(bb[0])
                        && cx <= f64::from(bb[0] + bb[2])
                        && cy >= f64::from(bb[1])
                        && cy <= f64::from(bb[1] + bb[3])
                        && tb[2] < bb[2]
                        && tb[3] < bb[3]
                })
        })
    };
    if popup_hits.is_empty()
        && has_pitem_reveal_context
        && !has_picker_or_battle_chrome
        && !["選択してください", "を選んで", "選択肢"]
            .iter()
            .any(|&w| joined.contains(w))
        && !items
            .iter()
            .any(|e| e.kind == "dialog" || e.state == "primary")
        && !items.iter().any(|e| {
            e.kind == "tile"
                && matches!(e.tile_class.as_str(), "card" | "drink" | "item")
                && !is_enclosed_passive_toast_thumbnail(e)
        })
        && has_passive_toast_cue
        && all_body_buttons_are_passive_toasts
    {
        popup_hits.push("pitem_popup".to_string());
    }

    // Class rewards leave the 授業 header behind. An effect row mentioning
    // スキルカード獲得時 is neither an offer nor a button to dismiss.
    if has_in_produce_hud
        && !has_schedule_prompt
        && !has_fast_forward
        && receive_btn.is_none()
        && !items
            .iter()
            .any(|e| e.kind == "dialog" || e.state == "primary")
        && items
            .iter()
            .any(|e| e.kind == "button" && clean_text(&e.text) == "授業")
    {
        if joined.contains("スキルカード獲得時")
            && joined.contains("上昇+")
            && !items.iter().any(|e| e.tile_class == "card")
        {
            return make_screen_info(
                ScreenKind::Unknown,
                danger,
                opts.in_consult,
                vec!["class_effects".to_string()],
                "class reward effects".to_string(),
            );
        }
        // The same title appears under the card and on the secondary
        // description strip. Only the controller can verify the prior pick.
        if joined.contains("授業終") && !has_picker_or_battle_chrome {
            let tiles: Vec<_> = items
                .iter()
                .filter(|e| e.kind == "tile" && e.tile_class == "card")
                .collect();
            if let [tile] = tiles.as_slice() {
                let mut titles: Vec<_> = items
                    .iter()
                    .filter(|e| {
                        let valid_kind =
                            e.kind == "text" || (e.kind == "button" && e.state == "secondary");
                        if !valid_kind
                            || e.centre()[1] <= tile.centre()[1]
                            || tile.box_xywh.is_some_and(|b| {
                                (e.centre()[0] - tile.centre()[0]).abs() > f64::from(b[2]) / 2.0
                            })
                        {
                            return false;
                        }
                        let title = name_key(&e.text, true);
                        catalog.card_entries.iter().any(|(_, key)| *key == title)
                    })
                    .collect();
                titles.sort_by(|a, b| a.centre()[1].total_cmp(&b.centre()[1]));
                let mut info = make_screen_info(
                    ScreenKind::PopupReward,
                    danger,
                    opts.in_consult,
                    vec!["class_card_receipt".to_string()],
                    "class card receipt".to_string(),
                );
                if let [upper, lower] = titles.as_slice() {
                    let name = clean_text(&lower.text);
                    let tile_matches =
                        tile.text.is_empty() || base_card_name(&name) == clean_text(&tile.text);
                    if tile_matches
                        && clean_text(&upper.text) == name
                        && upper.centre()[1] < lower.centre()[1]
                    {
                        info.acquired_card = Some(name);
                    }
                }
                return info;
            }
        }
    }

    let event_choices = parse_event_choices(items).choices;
    let mut extracted_card: Option<String> = None;
    if popup_hits.is_empty()
        && !has_schedule_prompt
        && !has_consult_or_picker_chrome
        && !has_fast_forward
        && !looks_like_event_choices
    {
        if let Some((cue, card_name)) = detect_card_action_announcement(items, &joined, catalog) {
            popup_hits.push(cue);
            extracted_card = card_name;
        }
    }

    let dimmed_card_reveal = is_dimmed_card_reveal_overlay(items, &joined);

    let has_centered_card_tile = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        e.kind == "tile"
            && e.tile_class != "drink"
            && (0.25..=0.75).contains(&cx)
            && (0.32..=0.66).contains(&cy)
    });

    let has_card_reveal_context = popup_hits.is_empty()
        && (has_in_produce_hud || (dimmed_card_reveal && has_criteria_hud))
        && !has_schedule_prompt
        && !has_week_action_y20
        && !has_fast_forward
        && receive_btn.is_none()
        && !is_tokubetsu_shido_chrome
        && !is_picker_modal_chrome(items, &joined)
        && !matches_receive_pick_prompt(&joined, 12, &["スキルカード", "カード", "ルド", "ド"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pアイテム", "アイテム", "アイテ"])
        && !has_picker_or_battle_chrome
        && (dimmed_card_reveal || !matches_event_delta_re(&joined) || has_centered_card_tile);

    if has_card_reveal_context {
        if let Some(card_popup_name) = extract_card_popup_name(items, catalog) {
            let has_centered_tile = items.iter().any(|e| {
                let [cx, cy] = e.centre();
                e.kind == "tile" && (0.25..=0.75).contains(&cx) && (0.32..=0.66).contains(&cy)
            });
            let has_new_badge = items.iter().any(|e| {
                clean_text(&e.text).to_uppercase() == "NEW" && (0.50..=0.82).contains(&e.centre()[1])
            });
            let has_card_effect_cue = items.iter().any(|e| {
                (0.56..=0.85).contains(&e.centre()[1]) && {
                    let ct = clean_text(&e.text);
                    CARD_POPUP_EFFECT_PHRASES.iter().any(|&p| ct.contains(p))
                }
            });
            let choices_are_only_reveal_box = event_choices.is_empty()
                || (has_centered_tile
                    && (has_card_effect_cue || has_new_badge)
                    && event_choices.iter().all(|c| {
                        let icon_stripped = crate::ocr_norm::strip_icon_glyphs(&c.text, false);
                        let ct = clean_text(&icon_stripped);
                        let stripped = strip_card_reveal_flags(&ct);
                        let after_icon_prefix = c
                            .text
                            .trim()
                            .split_once(char::is_whitespace)
                            .and_then(|(head, tail)| {
                                (head.chars().count() <= 2 && !tail.trim().is_empty()).then(|| {
                                    clean_text(&crate::ocr_norm::strip_icon_glyphs(tail, false))
                                })
                            });
                        let folded_choice = crate::ocr_norm::fold_jp_ocr(stripped);
                        let folded_card = crate::ocr_norm::fold_jp_ocr(&card_popup_name);
                        let folded_base =
                            crate::ocr_norm::fold_jp_ocr(base_card_name(&card_popup_name));
                        let prefix_matches_card = after_icon_prefix.as_deref().is_some_and(|tail| {
                            let tail_stripped = strip_card_reveal_flags(tail);
                            let folded_tail = crate::ocr_norm::fold_jp_ocr(tail_stripped);
                            name_key(tail_stripped, true) == name_key(&card_popup_name, false)
                                || name_key(tail_stripped, true)
                                    == name_key(base_card_name(&card_popup_name), false)
                                || folded_tail == folded_card
                                || folded_tail == folded_base
                                || match_trouble_card_name(tail_stripped)
                                    == Some(card_popup_name.as_str())
                        });
                        let ocr_similar_to_card = folded_choice.chars().count() >= 3
                            && (folded_choice.ends_with('+') == folded_card.ends_with('+'))
                            && sequence_matcher_ratio(&folded_choice, &folded_card) >= 0.80;
                        (!ct.is_empty() && stripped.is_empty())
                            || prefix_matches_card
                            || name_key(stripped, true) == name_key(&card_popup_name, false)
                            || name_key(stripped, true)
                                == name_key(base_card_name(&card_popup_name), false)
                            || folded_choice == folded_card
                            || folded_choice == folded_base
                            || ocr_similar_to_card
                            || match_trouble_card_name(stripped)
                                == Some(card_popup_name.as_str())
                    }));
            if choices_are_only_reveal_box
                && (has_centered_tile || has_new_badge || has_card_effect_cue)
            {
                let unique_cands: HashSet<String> = parse_card_offers(items, catalog)
                    .candidates
                    .into_iter()
                    .map(|c| base_card_name(&c.name).to_string())
                    .collect();
                if unique_cands.len() <= 1 {
                    extracted_card = Some(card_popup_name);
                    popup_hits.push("card_popup".to_string());
                }
            }
        } else if dimmed_card_reveal {
            // Even when the revealed card name is absent from `catalog`, a dimmed `獲得ガイド`
            // single-tile SSR reveal with card effect cues below the tile is `popup_reward`,
            // never `card_pick` or `event_choice`.
            let tile_y = items
                .iter()
                .filter(|e| e.kind == "tile" && e.tile_class != "drink")
                .filter_map(|e| e.box_xywh.map(|b| f64::from(b[1]) + f64::from(b[3])))
                .fold(0.0_f64, f64::max);
            let has_effect_below_tile = items.iter().any(|e| {
                e.centre()[1] >= tile_y && {
                    let ct = clean_text(&e.text);
                    CARD_POPUP_EFFECT_PHRASES.iter().any(|&p| ct.contains(p))
                }
            });
            if has_effect_below_tile {
                popup_hits.push("card_popup".to_string());
            }
        }
    }

    if popup_hits.is_empty()
        && has_in_produce_hud
        && !has_schedule_prompt
        && !has_week_action_y20
        && !has_fast_forward
        && receive_btn.is_none()
        && !is_tokubetsu_shido_chrome
        && !is_picker_modal_chrome(items, &joined)
        && !matches_receive_pick_prompt(&joined, 12, &["スキルカード", "カード", "ルド", "ド"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pアイテム", "アイテム", "アイテ"])
        && !has_picker_or_battle_chrome
        && !matches_event_delta_re(&joined)
        && !items.iter().any(|e| e.kind == "dialog")
        && !crate::ocr_norm::contains_ui_select_cue(&joined)
        && ![
            "使う",
            "選んでください",
            "決定",
            "キャンセル",
            "受け取",
            "交換",
            "捨てる",
            "再抽選",
            "獲得Pポ",
            "保持しておく",
            "残す",
            "Pドリンク所持上限",
        ]
        .iter()
        .any(|&w| joined.contains(w))
    {
        if let Some((banner_idx, drink_name)) = extract_drink_popup_match(items, catalog) {
            let banner = &items[banner_idx];
            let has_other_primary = items.iter().enumerate().any(|(i, e)| {
                i != banner_idx && e.kind == "button" && e.state == "primary"
            });
            let body_tiles: Vec<&SceneItem> = items
                .iter()
                .filter(|e| e.kind == "tile" && (0.25..=0.85).contains(&e.centre()[1]))
                .collect();
            let tiles_ok = body_tiles.is_empty()
                || (body_tiles.len() == 1 && banner.centre()[1] > body_tiles[0].centre()[1]);
            let banner_box = banner.box_or_default();
            let banner_bottom = f64::from(banner_box[1] + banner_box[3]);
            let banner_clean =
                clean_text(&crate::ocr_norm::strip_icon_glyphs(&banner.text, false));
            let is_banner_choice = |c: &UiTarget| {
                let icon_stripped = crate::ocr_norm::strip_icon_glyphs(&c.text, false);
                let ct = clean_text(&icon_stripped);
                ct == banner_clean
                    || name_key(&ct, true) == name_key(&drink_name, false)
                    || crate::ocr_norm::fold_jp_ocr(&ct)
                        == crate::ocr_norm::fold_jp_ocr(&drink_name)
            };
            let is_attached_effect_strip = |c: &UiTarget| {
                if c.state == "primary" || !looks_like_effect_desc(&c.text) {
                    return false;
                }
                let cb = c.box_xywh;
                let cy_top = f64::from(cb[1]);
                f64::from(cb[2]) >= 0.35
                    && (f64::from(cb[0]) - f64::from(banner_box[0])).abs() <= 0.08
                    && (f64::from(cb[2]) - f64::from(banner_box[2])).abs() <= 0.12
                    && cy_top >= banner_bottom - 0.015
                    && cy_top <= banner_bottom + 0.025
            };
            let mut saw_effect_strip = false;
            let choices_are_only_banner = event_choices.len() <= 2
                && event_choices.iter().all(|c| {
                    if is_banner_choice(c) {
                        true
                    } else if !saw_effect_strip && is_attached_effect_strip(c) {
                        saw_effect_strip = true;
                        true
                    } else {
                        false
                    }
                });
            let select_only_below_banner = items.iter().all(|e| {
                !clean_text(&e.text).contains("選択")
                    || (e.kind == "text" && e.centre()[1] > banner.centre()[1])
            });
            if !has_other_primary && tiles_ok && choices_are_only_banner && select_only_below_banner
            {
                popup_hits.push("drink_popup".to_string());
            }
        }
    }

    let supply_header: Option<&str> = items.iter().find_map(|e| {
        let [cx, cy] = e.centre();
        if cy < 0.15 && cx < 0.40 {
            let ct = clean_text(&e.text);
            for &w in &["活動支給", "差し入れ"] {
                if ct.contains(w) {
                    return Some(w);
                }
            }
        }
        None
    });
    let has_body_button_or_dialog = items.iter().any(|e| {
        if e.kind == "dialog" {
            return true;
        }
        if e.kind == "button" && (0.25..0.90).contains(&e.centre()[1]) {
            let ct = clean_text(&e.text);
            let is_banner_btn = ct.is_empty()
                || GIFT_REVEAL_BANNER_TITLES
                    .iter()
                    .any(|&m| ct == clean_text(m) || ct.contains(&clean_text(m)));
            return !is_banner_btn;
        }
        false
    });
    let supply_banner_target = find_supply_gift_target(items).filter(|t| t.point[1] >= 0.15);
    let is_explicit_reward_splash = supply_banner_target.as_ref().is_some_and(|t| {
        let ct = clean_text(&t.text);
        GIFT_REVEAL_BANNER_TITLES
            .iter()
            .any(|&m| ct == clean_text(m) || ct.contains(&clean_text(m)))
    });
    let no_picker_or_choice_chrome = popup_hits.is_empty()
        && !has_schedule_prompt
        && !has_fast_forward
        && week_action_els.is_empty()
        && receive_btn.is_none()
        && !has_body_button_or_dialog
        && !is_picker_modal_chrome(items, &joined)
        && !matches_receive_pick_prompt(&joined, 12, &["スキルカード", "カード", "ルド", "ド"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        && !matches_receive_pick_prompt(&joined, 8, &["Pアイテム", "アイテム", "アイテ"])
        && !matches_drink_skip_prompt(&joined)
        && !["受け取らない", "スキップ", "SKIP"]
            .iter()
            .any(|&w| joined.contains(w));
    if no_picker_or_choice_chrome
        && supply_header.is_some()
        && (has_produce_hud_bar
            || (supply_banner_target.is_some()
                && (has_criteria_hud || has_stamina_hud || has_in_produce_hud)))
    {
        if let Some(sh) = supply_header {
            popup_hits.push(sh.to_string());
        }
    } else if no_picker_or_choice_chrome
        && is_explicit_reward_splash
        && (has_produce_hud_bar || has_in_produce_hud || has_criteria_hud || has_stamina_hud)
        && !items
            .iter()
            .any(|e| e.kind == "tile" && (0.25..=0.85).contains(&e.centre()[1]))
        && parse_drink_offers(items, catalog).candidates.is_empty()
    {
        if let Some(ref target) = supply_banner_target {
            let banner_cue = clean_text(&target.text);
            popup_hits.push(if banner_cue.is_empty() {
                "Pドリンク獲得".to_string()
            } else {
                banner_cue
            });
        }
    }
    if !popup_hits.is_empty() && !has_schedule_prompt {
        let first = popup_hits[0].clone();
        let is_supply_gift = matches!(first.as_str(), "活動支給" | "差し入れ");
        let summary = format!("reward popup ({first})");
        let mut info = make_screen_info(
            ScreenKind::PopupReward,
            danger,
            opts.in_consult,
            popup_hits,
            summary,
        );
        info.acquired_item = extracted_pitem;
        info.acquired_card = extracted_card;
        if is_supply_gift || is_explicit_reward_splash {
            info.supply_gift_target = supply_banner_target;
        }
        return info;
    }

    let looks_like_week_schedule = !looks_like_event_choices
        && (has_schedule_prompt
            || (has_week_counter && !non_consult_week_hits.is_empty())
            || (has_week_counter
                && week_hits.iter().any(|w| w == "相談")
                && !joined.contains("相談を終了")
                && !joined.contains("交換する"))
            || non_consult_week_hits.len() >= 2
            || (!non_consult_week_hits.is_empty()
                && week_hits.iter().any(|w| w == "相談")
                && !joined.contains("相談を終了")
                && !joined.contains("交換する"))
            || non_consult_week_hits.iter().any(|&w| {
                matches!(
                    w,
                    "レジェンドレッスン"
                        | "追い込みレッスン"
                        | "おいこみレッスン"
                        | "中間試験"
                        | "最終試験"
                )
            }));

    // 8. Consult hub vs upgrade_pick / delete_pick / change_pick sub-screens & confirm modals.
    let is_consult_exit_confirm = CONSULT_EXIT_CONFIRM_MARKERS
        .iter()
        .any(|&w| joined.contains(w));
    let is_consult_exchange_confirm = joined.contains("交換確認") && joined.contains("Pポイント");
    let is_delete_confirm_modal = joined.contains("スキルカードを削除しますか");
    let is_upgrade_confirm_modal = joined.contains("スキルカードを強化しますか");

    let top_left_texts: Vec<String> = items
        .iter()
        .filter(|e| e.centre()[1] < 0.09 && e.centre()[0] < 0.45)
        .map(|e| clean_text(&e.text))
        .collect();
    let top_left_picker_texts: Vec<String> = items
        .iter()
        .filter(|e| e.centre()[1] < 0.12 && e.centre()[0] < 0.45)
        .map(|e| clean_text(&e.text))
        .collect();
    let bottom_btn_texts: Vec<String> = items
        .iter()
        .filter(|e| e.kind == "button" && e.centre()[1] >= 0.80)
        .map(|e| clean_text(&e.text))
        .collect();
    let has_cancel_bottom = bottom_btn_texts.iter().any(|t| t.contains("キャンセル"));
    let picker_title_upgrade = top_left_texts
        .iter()
        .any(|t| t.contains("強化") && !t.contains("相談"));
    let picker_title_delete = top_left_texts
        .iter()
        .any(|t| t.contains("削除") && !t.contains("相談"));
    let picker_title_change = top_left_picker_texts
        .iter()
        .any(|t| is_change_header_text(t));
    let picker_btn_upgrade = bottom_btn_texts
        .iter()
        .any(|t| is_upgrade_confirm_text(t));
    let picker_btn_delete = bottom_btn_texts
        .iter()
        .any(|t| matches!(t.as_str(), "削除" | "削除する"));
    let picker_btn_change = bottom_btn_texts
        .iter()
        .any(|t| is_change_confirm_text(t));
    let has_deck_tiles = items
        .iter()
        .any(|e| e.kind == "tile" && e.centre()[1] >= 0.25);
    let has_upgrade_picker_body = has_deck_tiles
        || joined.contains("スキルカードが選択されていません")
        || contains_acquire_header(&joined, "スキルカード強化")
        || joined.contains("強化するスキルカード");
    let has_change_picker_body = has_deck_tiles
        || joined.contains("スキルカードが選択されていません")
        || contains_acquire_header(&joined, "スキルカードチェンジ")
        || joined.contains("チェンジするスキルカード");
    let is_forced_upgrade_picker = (picker_title_upgrade || picker_btn_upgrade)
        && has_upgrade_picker_body
        && !effective_in_consult
        && !top_left_picker_texts
            .iter()
            .any(|t| t.contains("相談") || t.contains("特別指導"))
        && !joined.contains("特別指導")
        && !joined.contains("カスタマイズするスキルカード")
        && !joined.contains("Pポイントと交換")
        && !joined.contains("交換する")
        && !is_consult_exchange_confirm
        && !is_consult_exit_confirm;

    if is_delete_confirm_modal
        || (has_cancel_bottom
            && (picker_title_delete || picker_btn_delete)
            && !is_consult_exchange_confirm
            && !is_consult_exit_confirm)
    {
        return make_screen_info(
            ScreenKind::DeletePick,
            danger,
            opts.in_consult,
            vec!["スキルカード削除".to_string()],
            "card delete picker".to_string(),
        );
    }

    if is_upgrade_confirm_modal
        || is_forced_upgrade_picker
        || (has_cancel_bottom
            && (picker_title_upgrade || picker_btn_upgrade)
            && !is_consult_exchange_confirm
            && !is_consult_exit_confirm)
    {
        return make_screen_info(
            ScreenKind::UpgradePick,
            danger,
            opts.in_consult,
            vec!["スキルカード強化".to_string()],
            "card upgrade picker".to_string(),
        );
    }

    if (picker_title_change || picker_btn_change)
        && has_change_picker_body
        && !effective_in_consult
        && !top_left_picker_texts.iter().any(|t| t.contains("相談"))
        && !is_consult_exchange_confirm
        && !is_consult_exit_confirm
    {
        return make_screen_info(
            ScreenKind::ChangePick,
            danger,
            opts.in_consult,
            vec!["スキルカードチェンジ".to_string()],
            "card change picker".to_string(),
        );
    }

    if is_consult_exit_confirm {
        let cue = if joined.contains("特別指導終了確認") || joined.contains("特別指導を終了") {
            "特別指導終了確認"
        } else {
            "相談終了確認"
        };
        return make_screen_info(
            ScreenKind::Consult,
            danger,
            opts.in_consult,
            vec![cue.to_string()],
            format!("in-produce {cue}"),
        );
    }

    if is_consult_exchange_confirm {
        return make_screen_info(
            ScreenKind::Consult,
            danger,
            opts.in_consult,
            vec!["交換確認".to_string()],
            "in-produce 相談 exchange confirmation".to_string(),
        );
    }

    if is_tokubetsu_customize_confirm_text(&joined) {
        return make_screen_info(
            ScreenKind::Consult,
            danger,
            opts.in_consult,
            vec!["カスタマイズ確認".to_string()],
            "in-produce 特別指導 customization confirmation".to_string(),
        );
    }

    if detect_custom_picker(items, &joined, None) {
        return make_screen_info(
            ScreenKind::Consult,
            danger,
            opts.in_consult,
            vec!["カスタマイズ".to_string()],
            "in-produce 特別指導 customization picker".to_string(),
        );
    }

    let has_consult_exchange = joined.contains("Pポイントと交換")
        || joined.contains("カスタマイズするスキルカード")
        || (joined.contains("交換する")
            && (joined.contains("強化") || joined.contains("削除") || joined.contains("リフレッシ")))
        || (joined.contains("特別指導")
            && (joined.contains("カスタマイズ") || joined.contains("終了")))
        || (top_left_texts.iter().any(|t| t.contains("特別指導"))
            && (joined.contains("カスタマイズ") || joined.contains("終了")));

    let flag_upgrade = contains_acquire_header(&joined, "スキルカード強化")
        || (has_consult_exchange && joined.contains("強化"));
    let flag_delete = contains_acquire_header(&joined, "スキルカード削除")
        || (has_consult_exchange && joined.contains("削除"));
    let flag_exchange = ["スキルカード交換", "スキルカードチェンジ", "交換する"]
        .iter()
        .any(|&w| contains_acquire_header(&joined, w));
    let flag_drink_buy = contains_acquire_header(&joined, "Pドリンク購入");
    let flag_card_buy = contains_acquire_header(&joined, "スキルカード購入");
    let flag_exit = joined.contains("相談を終了")
        || joined.contains("相談終了")
        || (has_consult_exchange && joined.contains("終了"));

    let consult_menu_flags: [(&str, bool); 6] = [
        ("upgrade", flag_upgrade),
        ("delete", flag_delete),
        ("exchange", flag_exchange),
        ("drink_buy", flag_drink_buy),
        ("card_buy", flag_card_buy),
        ("exit", flag_exit),
    ];
    let consult_menu_count = consult_menu_flags.iter().filter(|&&(_, on)| on).count();

    let upgrade_explicit = joined.contains("強化するスキルカード")
        || joined.contains("強化対象")
        || (joined.contains("強化確認")
            && !has_consult_exchange
            && !picker_title_delete
            && !picker_btn_delete
            && !top_left_texts.iter().any(|t| t.contains("相談")));
    let delete_explicit = joined.contains("削除するスキルカード")
        || joined.contains("削除対象")
        || joined.contains("削除確認");

    if upgrade_explicit
        || (flag_upgrade && consult_menu_count == 1 && !flag_exit && !has_consult_exchange)
    {
        return make_screen_info(
            ScreenKind::UpgradePick,
            danger,
            opts.in_consult,
            vec!["スキルカード強化".to_string()],
            "card upgrade picker".to_string(),
        );
    }

    if delete_explicit
        || (flag_delete && consult_menu_count == 1 && !flag_exit && !has_consult_exchange)
    {
        return make_screen_info(
            ScreenKind::DeletePick,
            danger,
            opts.in_consult,
            vec!["スキルカード削除".to_string()],
            "card delete picker".to_string(),
        );
    }

    if !looks_like_week_schedule
        && (has_consult_exchange
            || (effective_in_consult
                && (consult_menu_count >= 1
                    || ["購入", "消費P", "スキルカード", "Pドリンク", "交換する"]
                        .iter()
                        .any(|&w| joined.contains(w))))
            || (joined.contains("相談") && (consult_menu_count >= 2 || flag_exit))
            || (consult_menu_count >= 2
                && (joined.contains("Pポイント") || joined.contains("相談"))))
    {
        let mut cues: Vec<String> = consult_menu_flags
            .iter()
            .filter(|&&(_, on)| on)
            .map(|&(k, _)| k.to_string())
            .collect();
        if cues.is_empty() {
            cues.push("相談".to_string());
        }
        return make_screen_info(
            ScreenKind::Consult,
            danger,
            opts.in_consult,
            cues,
            "in-produce 相談 shop".to_string(),
        );
    }

    // 8b. Generic confirmation dialog with side-by-side `キャンセル` (left) + active confirm (right).
    let active_bottom: Vec<&SceneItem> = items
        .iter()
        .filter(|e| e.kind == "button" && e.state != "dim" && e.centre()[1] >= 0.78)
        .collect();
    let modal_cancel_left = active_bottom
        .iter()
        .find(|e| e.centre()[0] < 0.50 && clean_text(&e.text).contains("キャンセル"));
    const MODAL_CONFIRM_RIGHT_LABELS: &[&str] = &[
        "休む",
        "決定",
        "決定する",
        "獲得",
        "獲得する",
        "開始する",
        "挑戦する",
        "交換",
        "交換する",
        "強化",
        "強化する",
        "削除",
        "削除する",
        "チェンジ",
        "チェンジする",
        "実行",
        "実行する",
        "進む",
        "はい",
        "OK",
    ];
    let modal_confirm_right = active_bottom.iter().find(|e| {
        e.centre()[0] >= 0.50 && MODAL_CONFIRM_RIGHT_LABELS.contains(&clean_text(&e.text).as_str())
    });
    if modal_cancel_left.is_some() {
        if let Some(conf) = modal_confirm_right {
            let has_dialog_el = items.iter().any(|e| e.kind == "dialog");
            let has_confirm_copy = ["確認", "しますか", "次回以降表示しない"]
                .iter()
                .any(|&w| joined.contains(w));
            if has_dialog_el || has_confirm_copy || conf.state == "primary" {
                let summary = format!("confirmation modal (キャンセル+{})", conf.text);
                let mut info = make_screen_info(
                    ScreenKind::SetupModal,
                    danger,
                    opts.in_consult,
                    vec!["confirm_dialog".to_string()],
                    summary,
                );
                info.modal_title = Some("confirm_dialog".to_string());
                return info;
            }
        }
    }

    // 9. P-drink / P-item pick / swap / overflow modal.
    if is_drink_overflow_screen(items, &joined) {
        return make_screen_info(
            ScreenKind::DrinkPick,
            danger,
            opts.in_consult,
            vec!["Pドリンク所持上限".to_string()],
            "P-drink overflow (select 3 to keep)".to_string(),
        );
    }

    let has_card_chrome = ["カード除去", "力ード除去", "再抽選"]
        .iter()
        .any(|&w| joined.contains(w))
        || (joined.contains("獲得ガイド") && !dimmed_card_reveal);

    const PITEM_PICK_WORDS: &[&str] = &["受け取るPアイテム", "Pアイテム選択", "Pアイテム獲得"];
    let mut pitem_hits: Vec<String> = PITEM_PICK_WORDS
        .iter()
        .filter(|&&w| contains_acquire_header(&joined, &clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    if pitem_hits.is_empty()
        && matches_receive_pick_prompt(&joined, 8, &["Pアイテム", "アイテム", "アイテ"])
    {
        pitem_hits.push("受け取るPアイテム".to_string());
    }
    if !pitem_hits.is_empty() {
        return make_screen_info(
            ScreenKind::DrinkPick,
            danger,
            opts.in_consult,
            pitem_hits,
            "P-item pick".to_string(),
        );
    }

    const DRINK_PICK_WORDS: &[&str] = &[
        "Pドリンク選択",
        "Pドリンク獲得",
        "Pドリンク交換",
        "獲得するPドリンク",
        "Pドリンク入れ替え",
        "受け取るPドリンク",
    ];
    let mut drink_hits: Vec<String> = DRINK_PICK_WORDS
        .iter()
        .filter(|&&w| contains_acquire_header(&joined, &clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    if drink_hits.is_empty()
        && (matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
            || matches_drink_skip_prompt(&joined))
    {
        drink_hits.push("受け取るPドリンク".to_string());
    }
    if !drink_hits.is_empty() {
        return make_screen_info(
            ScreenKind::DrinkPick,
            danger,
            opts.in_consult,
            drink_hits,
            "P-drink pick".to_string(),
        );
    }
    if receive_btn.is_some() && !has_card_chrome {
        let dp_recv = parse_drink_offers(items, catalog);
        if !dp_recv.candidates.is_empty() || (dp_recv.selected_name.is_some() && !dp_recv.is_pitem) {
            let cp_recv = parse_card_offers(items, catalog);
            if cp_recv.candidates.is_empty() && cp_recv.selected_name.is_none() {
                return make_screen_info(
                    ScreenKind::DrinkPick,
                    danger,
                    opts.in_consult,
                    vec!["受け取る+drink".to_string()],
                    "P-drink pick".to_string(),
                );
            }
        }
    }

    // 10. Card pick modal.
    const CARD_PICK_WORDS: &[&str] = &[
        "スキルカード選択",
        "スキルカード獲得",
        "獲得するスキルカード",
        "スキルカードチェンジ",
        "カード獲得",
        "獲得ガイド",
        "カード除去",
        "力ード除去",
    ];
    let mut card_hits: Vec<String> = CARD_PICK_WORDS
        .iter()
        .filter(|&&w| !(dimmed_card_reveal && w == "獲得ガイド"))
        .filter(|&&w| contains_acquire_header(&joined, &clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    if card_hits.is_empty()
        && matches_receive_pick_prompt(&joined, 12, &["スキルカード", "カード", "ルド", "ド"])
    {
        card_hits.push("受け取るスキルカード".to_string());
    }
    if card_hits.is_empty() && receive_btn.is_some() && joined.contains("再抽選") {
        card_hits.push("受け取る+再抽選".to_string());
    }
    let has_select_acquire_header = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        let ct = clean_text(&e.text);
        cy < 0.10 && cx < 0.45 && ct.to_uppercase().contains("SELECT") && ct.contains("獲得")
    });
    let acquire_btn = items.iter().find(|e| {
        let ct = clean_text(&e.text);
        e.kind == "button"
            && e.centre()[1] >= 0.78
            && is_acquire_confirm_text(&e.text)
            && ct.contains("獲得")
    });
    if card_hits.is_empty() && has_select_acquire_header {
        card_hits.push("SELECT 獲得".to_string());
    }
    if card_hits.is_empty() && acquire_btn.is_some() {
        let cp_check = parse_card_offers(items, catalog);
        if !cp_check.candidates.is_empty() || cp_check.selected_name.is_some() {
            card_hits.push("獲得+card".to_string());
        }
    }
    if !card_hits.is_empty() {
        return make_screen_info(
            ScreenKind::CardPick,
            danger,
            opts.in_consult,
            card_hits,
            "skill card pick".to_string(),
        );
    }

    // 10b. Headerless selected 2-step picker modals.
    if receive_btn.is_some() || (joined.contains("受け取る") && !has_card_chrome) {
        if !has_card_chrome {
            let dp_recv = parse_drink_offers(items, catalog);
            if !dp_recv.candidates.is_empty()
                || (dp_recv.selected_name.is_some() && !dp_recv.is_pitem)
            {
                return make_screen_info(
                    ScreenKind::DrinkPick,
                    danger,
                    opts.in_consult,
                    vec!["受け取る+drink".to_string()],
                    "P-drink pick".to_string(),
                );
            }
        }
        let cp_recv = parse_card_offers(items, catalog);
        if !cp_recv.candidates.is_empty() || cp_recv.selected_name.is_some() {
            return make_screen_info(
                ScreenKind::CardPick,
                danger,
                opts.in_consult,
                vec!["受け取る+card".to_string()],
                "skill card pick".to_string(),
            );
        }
        if let Some((_, rb)) = receive_btn {
            if !has_card_chrome
                && !["プレゼント", "ミッション", "一括"]
                    .iter()
                    .any(|&w| joined.contains(w))
            {
                let has_produce_hud = [
                    "中間試験",
                    "最終試験",
                    "審査基準",
                    "審查基準",
                    "審査基准",
                    "審查基准",
                    "中間まで",
                    "最終まで",
                ]
                .iter()
                .any(|&w| joined.contains(w))
                    || parse_stamina_from_elements(items).0.is_some();
                let has_modal_preview = items.iter().any(|e| {
                    e.kind == "text"
                        && (0.34..=0.62).contains(&e.centre()[1])
                        && clean_text(&e.text).chars().count() >= 2
                });
                if has_produce_hud || (rb.state == "primary" && has_modal_preview) {
                    return make_screen_info(
                        ScreenKind::DrinkPick,
                        danger,
                        opts.in_consult,
                        vec!["受け取る+pitem".to_string()],
                        "P-item pick".to_string(),
                    );
                }
            }
        }
    }

    // 11. Weekly schedule screen.
    if looks_like_week_schedule {
        let mut cues: Vec<String> = Vec::new();
        if has_week_counter {
            cues.push("remaining_weeks".to_string());
        }
        cues.extend(week_hits.iter().take(4).cloned());
        let head = cues.iter().take(3).cloned().collect::<Vec<_>>().join(", ");
        return make_screen_info(
            ScreenKind::WeekSchedule,
            danger,
            opts.in_consult,
            cues,
            format!("weekly schedule ({head})"),
        );
    }

    // Fallback check for unlabelled card/drink pick modals.
    if !dimmed_card_reveal
        && ["スキップ", "再抽選", "獲得", "受け取らない", "受け取る", "決定"]
            .iter()
            .any(|&w| joined.contains(w))
    {
        let card_matches = parse_card_offers(items, catalog).candidates;
        if card_matches.len() >= 2 {
            let cues: Vec<String> = card_matches.iter().take(3).map(|c| c.name.clone()).collect();
            return make_screen_info(
                ScreenKind::CardPick,
                danger,
                opts.in_consult,
                cues,
                "skill card pick (by cards)".to_string(),
            );
        }
        let drink_matches = parse_drink_offers(items, catalog).candidates;
        if drink_matches.len() >= 2 {
            let cues: Vec<String> = drink_matches
                .iter()
                .take(3)
                .map(|d| d.name.clone())
                .collect();
            return make_screen_info(
                ScreenKind::DrinkPick,
                danger,
                opts.in_consult,
                cues,
                "P-drink pick (by drinks)".to_string(),
            );
        }
    }

    // 12. Home with promotional banner (e.g. H.I.F mission banner) must resolve to `Lobby`
    //     before ScenarioSelect matches the banner text.
    if is_home_banner_lobby(items, &joined) {
        return make_screen_info(
            ScreenKind::Lobby,
            danger,
            opts.in_consult,
            vec!["プロデュース".to_string()],
            "home / produce lobby".to_string(),
        );
    }

    // 12b. Scenario selection / difficulty (レジェンド) / produce setup screens.
    let joined_upper_scen = joined.to_uppercase();
    let has_top_left_produce_header = items.iter().any(|e| {
        if clean_text(&e.text) != "プロデュース" {
            return false;
        }
        let Some(b) = e.box_xywh else {
            return false;
        };
        let cx = b[0] as f64 + b[2] as f64 / 2.0;
        let cy = b[1] as f64 + b[3] as f64 / 2.0;
        (b[1] as f64) < 0.15 && cy < 0.15 && cx < 0.45
    });
    let is_hif_scenario = joined_upper_scen.contains("H.I.F")
        || joined_upper_scen.contains("HATSUBOSHI IDOL")
        || joined_upper_scen.contains("HATSUBOSHIIDOL")
        || joined.contains("初星アイドル")
        || joined.contains("選抜試験");
    let is_nia_scenario = joined_upper_scen.contains("N.I.A")
        || joined_upper_scen.contains("NEXT IDOL AUDITION")
        || joined_upper_scen.contains("NEXTIDOLAUDITION")
        || joined.contains("ネクストアイドル");
    let is_hajime_scenario = joined.contains("定期公演")
        || joined.contains("『初』")
        || joined_upper_scen.contains("HAJIME");
    let has_scenario_carousel_chrome = has_top_left_produce_header
        && ["遊び方", "イベントモード", "選抜試験", "P評価ランク"]
            .iter()
            .any(|&w| joined.contains(w));

    const SCENARIO_WORDS: &[&str] = &[
        "定期公演",
        "『初』",
        "HAJIME",
        "レジェンド",
        "LEGEND",
        "シナリオ選択",
        "難易度選択",
        "プロデュース開始",
        "プロデュース再開",
        "サポートカード編成",
        "メモリー編成",
        "フレンド選択",
        "プロデュース設定",
    ];
    let mut scen_hits: Vec<String> = Vec::new();
    if is_hajime_scenario {
        scen_hits.push("定期公演『初』".to_string());
    }
    if is_nia_scenario {
        scen_hits.push("N.I.A".to_string());
    }
    if is_hif_scenario {
        scen_hits.push("H.I.F".to_string());
    }
    for &w in SCENARIO_WORDS {
        let cw = clean_text(w);
        let matched = if cw.is_ascii() {
            joined_upper_scen.contains(&cw.to_uppercase())
        } else {
            joined.contains(&cw)
        };
        if matched && !scen_hits.iter().any(|h| h == w) {
            scen_hits.push(w.to_string());
        }
    }
    if scen_hits.is_empty() && has_scenario_carousel_chrome {
        scen_hits.push("scenario_carousel".to_string());
    }
    if !scen_hits.is_empty() {
        let first = scen_hits[0].clone();
        return make_screen_info(
            ScreenKind::ScenarioSelect,
            danger,
            opts.in_consult,
            scen_hits,
            format!("scenario/setup ({first})"),
        );
    }

    // 13. Home / produce lobby.
    // Never classify the Produce scenario carousel (top-left `プロデュース` header with `遊び方` /
    // `イベントモード`, or `初星アイドル` containing `"アイドル"`) as Home (`Lobby`).
    let has_home_nav_or_widget = [
        "ホーム",
        "コンテスト",
        "ミッション",
        "プレゼント",
        "活動費",
        "お仕事",
    ]
    .iter()
    .any(|&w| joined.contains(w))
        || items.iter().any(|e| clean_text(&e.text) == "アイドル");
    if !is_oshigoto_subscreen
        && !has_top_left_produce_header
        && (is_home_view(items)
            || is_bare_home
            || (joined.contains("プロデュース") && has_home_nav_or_widget))
    {
        return make_screen_info(
            ScreenKind::Lobby,
            danger,
            opts.in_consult,
            vec!["プロデュース".to_string()],
            "home / produce lobby".to_string(),
        );
    }

    // 14. Produce event dialogue / choice screen.
    const EVENT_CONTROL_WORDS: &[&str] = &["早送り", "スキップ", "SKIP", "オート", "AUTO", "ログ"];
    let mut event_controls: Vec<String> = EVENT_CONTROL_WORDS
        .iter()
        .filter(|&&w| joined.contains(&clean_text(w)))
        .map(|&w| w.to_string())
        .collect();
    if has_fast_forward && !event_controls.iter().any(|w| w == "早送り") {
        event_controls.push("早送り".to_string());
    }
    let is_memory_ability_reveal = event_controls.is_empty()
        && !joined.contains("選択肢")
        && MEMORY_ABILITY_ROW_MARKERS
            .iter()
            .any(|&w| joined.contains(&clean_text(w)));
    let has_event_choices = !is_memory_ability_reveal
        && (matches_event_delta_re(&joined)
            || joined.contains("選択肢")
            || !parse_event_choices(items).choices.is_empty());
    let has_non_battle_skip = items.iter().any(|e| {
        let up = clean_text(&e.text).to_uppercase();
        (up.contains("SKIP") || up.contains("スキップ")) && !is_battle_skip_control(e)
    });
    let only_battle_skip = !event_controls.is_empty()
        && event_controls.iter().all(|w| w == "SKIP" || w == "スキップ")
        && items.iter().any(is_battle_skip_control)
        && !has_non_battle_skip
        && !has_event_choices;
    if (!event_controls.is_empty() && !only_battle_skip) || has_event_choices {
        let cues = if !event_controls.is_empty() {
            event_controls
        } else {
            vec!["event_choice".to_string()]
        };
        return make_screen_info(
            ScreenKind::EventChoice,
            danger,
            opts.in_consult,
            cues,
            "produce event / dialogue".to_string(),
        );
    }

    let summary = format!("unclassified scene ({})", danger.screen_summary);
    make_screen_info(ScreenKind::Unknown, danger, opts.in_consult, Vec::new(), summary)
}

/// Convenience wrapper returning only the canonical [`ScreenKind`].
pub fn classify_produce_screen(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    opts: InspectOptions,
) -> ScreenKind {
    inspect_produce_screen(items, catalog, opts).kind
}
