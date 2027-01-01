//! Evidence for controls which cannot be identified by a generic button label.
use super::{
    active, contains, guard, norm_guard_text, recognized, screen, Capability, Lease, SceneItem,
    ScreenKind, TapRequest, TapTarget,
};
use crate::ocr_norm::{has_plv_token, lesson_stat, strip_icon_glyphs};

fn rental_picker(items: &[SceneItem]) -> bool {
    let (norm, dialogs) = guard::prepare_items(items);
    let joined = norm
        .iter()
        .map(|e| e.norm_text.as_str())
        .collect::<Vec<_>>()
        .join(" ");
    guard::is_rental_picker_screen(&norm, &dialogs, &joined)
}

fn unique(items: &[SceneItem], label: &str) -> bool {
    items
        .iter()
        .filter(|e| norm_guard_text(&e.text) == label)
        .count()
        == 1
}

fn setup_step(items: &[SceneItem], step: &str) -> bool {
    let info = screen::inspect_produce_screen(items, &Default::default(), Default::default());
    info.kind == ScreenKind::SetupWizard && info.setup_step.as_deref() == Some(step)
}

pub(super) fn layout_matches(items: &[SceneItem], cap: &Capability, target: &TapTarget) -> bool {
    let label = target.label.as_str();
    let point = target.point;
    let filter = label.ends_with("適正");
    let mut buttons = items
        .iter()
        .filter(|e| e.kind == "button" && contains(e, point));
    if items.iter().any(|e| e.kind == "dialog")
        || buttons.next().is_some_and(|e| {
            !filter
                || !active(e)
                || !(matches!(e.text.as_str(), "✔" | "✓" | "√") || e.text == label)
        })
        || buttons.next().is_some()
    {
        return false;
    }
    if *cap == Capability::FinishMemory && label == "自動撮影" {
        return items
            .iter()
            .any(|e| e.text.contains("メモリーにするフォト"))
            && items
                .iter()
                .filter(|e| e.text == label && active(e))
                .count()
                >= 2;
    }
    if *cap == Capability::FinishMemory && matches!(label, "<" | ">") {
        if target.drag_to.is_some() || !is_memory_comparison(items) {
            return false;
        }
        let mut anchors = items
            .iter()
            .filter(|e| active(e) && is_reroll_carousel_anchor(&norm_guard_text(&e.text)));
        let Some(anchor) = anchors.next() else {
            return false;
        };
        if anchors.next().is_some() {
            return false;
        }
        let Some([ax, ay, aw, ah]) = anchor.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        let offset = if label == "<" { -0.65 * aw } else { 1.65 * aw };
        let expected_x = (ax + offset).clamp(0.05, 0.95);
        let expected_y = (ay + ah).clamp(0.05, 0.95);
        let tol_x = (0.35 * aw).max(0.04);
        let tol_y = (1.5 * ah).max(0.04);
        return (point[0] - expected_x).abs() <= tol_x && (point[1] - expected_y).abs() <= tol_y;
    }
    if *cap != Capability::NavigateSetup {
        return false;
    }
    if let Some([x, y]) = target.drag_to {
        let (lo, hi) = (y.min(point[1]), y.max(point[1]));
        return label == "フレンドリスト"
            && x == point[0]
            && rental_picker(items)
            && items.iter().filter(|e| has_plv_token(&e.text)).count() >= 2
            && !items.iter().any(|e| {
                if e.kind != "button" {
                    return false;
                }
                let Some([left, top, w, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))
                else {
                    return true;
                };
                (left..=left + w).contains(&x) && top <= hi && top + h >= lo
            });
    }
    match label {
        "前のアイドル" | "次のアイドル" => setup_step(items, "step1_idol"),
        "リスト更新" => rental_picker(items),
        _ => {
            filter
                && rental_picker(items)
                && items
                    .iter()
                    .any(|e| active(e) && e.text == label && contains(e, point))
        }
    }
}

pub(super) fn training_receipt(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    if !label.ends_with(crate::TRAINING_SUCCESS_SUFFIX)
        || guard::match_forbidden_label(label, false).is_some()
        || !items.iter().any(|e| norm_guard_text(&e.text) == "特別指導")
        || items
            .iter()
            .any(|e| e.kind == "dialog" || (e.kind == "button" && contains(e, point)))
    {
        return false;
    }
    let matches = crate::extract_training_success_matches(items);
    let [(idx, joined)] = matches.as_slice() else {
        return false;
    };
    let e = &items[*idx];
    active(e)
        && e.kind == "text"
        && contains(e, point)
        && norm_guard_text(joined.as_ref().unwrap_or(&e.text)) == label
}

fn is_reroll_carousel_anchor(text: &str) -> bool {
    let Some(pos) = text.find("再生成") else {
        return false;
    };
    let rest = &text[pos + "再生成".len()..];
    let digits = rest.bytes().take_while(|b| b.is_ascii_digit()).count();
    digits > 0 && rest[digits..].starts_with("回目")
}

fn is_memory_comparison(items: &[SceneItem]) -> bool {
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    has("獲得するメモリーを選択")
        && has("再生成")
        && !has("再生成確認")
        && !has("再生成しますか")
        && !has("再生成する")
        && !has("メモリー確定確認")
        && !has("メモリー確定")
}

fn is_memory_contest_reveal(items: &[SceneItem], tap_item: &SceneItem) -> bool {
    const DISQUALIFIERS: &[&str] = &[
        "ホーム",
        "ガシャ",
        "ショップ",
        "アイドル",
        "コミュ",
        "対戦",
        "シーズン",
        "編成",
        "報酬",
        "購入",
        "削除",
        "再生成",
        "キャンセル",
        "決定",
        "OK",
        "はい",
        "閉じる",
    ];
    let has_contest = items
        .iter()
        .any(|e| e.kind == "text" && norm_guard_text(&e.text) == "コンテスト");
    if !has_contest {
        return false;
    }
    if items.iter().any(|e| {
        let nt = norm_guard_text(&e.text);
        DISQUALIFIERS.iter().any(|bad| nt.contains(bad))
    }) {
        return false;
    }
    items
        .iter()
        .filter(|e| {
            !std::ptr::eq(*e, tap_item) && {
                let nt = norm_guard_text(&e.text);
                !nt.is_empty() && nt != "コンテスト"
            }
        })
        .count()
        >= 2
}

fn is_memory_sparkle_reveal(items: &[SceneItem], tap_item: &SceneItem) -> bool {
    if items.iter().any(|e| e.kind == "button") {
        return false;
    }
    let mut sparkles = 0usize;
    for e in items {
        if std::ptr::eq(e, tap_item) {
            continue;
        }
        let nt = norm_guard_text(&e.text);
        if nt.is_empty() {
            continue;
        }
        if nt.chars().all(|c| c == '■') {
            sparkles += 1;
            continue;
        }
        if guard::has_japanese_or_alpha_word(&nt)
            && !matches!(nt.as_str(), "プロデュース" | "コンテスト")
        {
            return false;
        }
    }
    sparkles >= 3
}

pub(super) fn is_verified_ranking_next(
    items: &[SceneItem],
    item: &SceneItem,
    label: &str,
) -> bool {
    if item.kind != "button"
        || item.state != "primary"
        || !matches!(label, "次" | "次ヘ" | "刁" | "7")
        || !recognized(items, ScreenKind::ExamRanking)
    {
        return false;
    }
    let Some([_, _, w, _]) = item.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let [cx, cy] = item.centre();
    if w < 0.25 || !(0.35..=0.65).contains(&cx) || cy < 0.80 {
        return false;
    }
    let mut primaries = items
        .iter()
        .filter(|e| e.kind == "button" && e.state == "primary" && active(e));
    if !primaries.next().is_some_and(|e| std::ptr::eq(e, item)) || primaries.next().is_some() {
        return false;
    }
    items.iter().any(|e| {
        !std::ptr::eq(e, item)
            && e.centre()[1] < cy
            && {
                let nt = norm_guard_text(&e.text);
                nt.contains("ログ")
                    || nt.contains("Pt")
                    || nt.contains("pt")
                    || ["1st", "2nd", "3rd", "4th", "5th"]
                        .iter()
                        .any(|rank| nt.contains(rank))
            }
    })
}

pub(super) fn selected_consult_tile(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    if label != "相談"
        || items.iter().any(|e| e.kind == "dialog")
        || !recognized(items, ScreenKind::WeekSchedule)
    {
        return false;
    }
    let has_tooltip = items.iter().any(|e| {
        if !active(e) {
            return false;
        }
        let nt = norm_guard_text(&e.text);
        if !(nt.contains("Pポイントを消費し") && nt.contains("メリット効果")) {
            return false;
        }
        let Some([tx, ty, tw, th]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        ty + th <= point[1] + 0.02 && (tx..=tx + tw).contains(&point[0])
    });
    if !has_tooltip {
        return false;
    }
    let mut buttons = items
        .iter()
        .filter(|e| e.kind == "button" && active(e) && contains(e, point));
    buttons
        .next()
        .is_some_and(|e| matches!(norm_guard_text(&e.text).as_str(), "相談" | "旧談"))
        && buttons.next().is_none()
}

pub(super) fn dialogs_are_safe(
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    consult: bool,
) -> bool {
    dialogs.iter().all(|&idx| {
        let mut title = &norm[idx];
        if !guard::has_japanese_or_alpha_word(&title.norm_text) {
            let Some(header) = guard::resolve_dialog_header(idx, norm) else {
                return false;
            };
            title = header;
        }
        guard::is_safe_dialog_title(&title.norm_text, consult)
    })
}

/// Strictly fail-closed gate for labels containing `削除`.
/// Permits ONLY verified in-produce `相談` skill-card deletion controls and passive deletion
/// receipts; memory/account/setup/post-produce `削除` controls remain unconditionally denied.
pub(super) fn is_verified_consult_delete(
    items: &[SceneItem],
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    item: &SceneItem,
    label: &str,
    cap: &Capability,
    consult: bool,
    req: &TapRequest,
) -> bool {
    use Capability::*;
    if req.lease != Lease::InProduce
        || !consult
        || req.target.drag_to.is_some()
        || guard::has_consult_delete_disqualifier(norm)
    {
        return false;
    }
    let has = |text: &str| norm.iter().any(|e| e.norm_text.contains(text));
    match cap {
        AdvanceReward => {
            dialogs.is_empty()
                && item.kind == "text"
                && label.ends_with("を削除しました")
                && has("相談")
                && unique(items, label)
        }
        SelectOffer => {
            if !dialogs.is_empty() || item.kind != "button" {
                return false;
            }
            let stripped = strip_icon_glyphs(label, true);
            let Some(cost) = stripped.strip_prefix("削除") else {
                return false;
            };
            let cost_ok = cost.is_empty()
                || ((1..=4).contains(&cost.len()) && cost.bytes().all(|b| b.is_ascii_digit()));
            cost_ok
                && has("相談")
                && (has("スキルカードの強化や削除")
                    || (has("Pポイントと交換するものを選んでください") && has("交換する")))
                && !has("削除確認")
                && !has("削除しますか")
        }
        ConfirmOffer => {
            dialogs.is_empty()
                && item.kind == "button"
                && item.state == "primary"
                && matches!(label, "削除" | "削除する")
                && guard::is_consult_delete_picker_items(norm, dialogs)
                && guard::is_bottom_right_delete_confirm_item(item)
        }
        SpendPPoints => {
            item.kind == "button"
                && item.state == "primary"
                && matches!(label, "削除" | "削除する")
                && guard::is_bottom_right_delete_confirm_item(item)
                && dialogs_are_safe(norm, dialogs, true)
                && has("スキルカード削除")
                && has("Pポイント")
                && (has("Pポイントを使用してスキルカードを削除")
                    || has("Pポイントを消費してスキルカードを削除"))
                && items.iter().any(|e| {
                    e.kind == "button" && active(e) && norm_guard_text(&e.text).contains("キャンセル")
                })
        }
        _ => false,
    }
}

fn memory(items: &[SceneItem], item: &SceneItem, label: &str) -> bool {
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    let comparison = is_memory_comparison(items);
    let detail = comparison
        || screen::inspect_produce_screen(items, &Default::default(), Default::default())
            .is_generated_memory_detail;
    if !unique(items, label) {
        return false;
    }
    match label {
        "TAP" => {
            item.kind == "text"
                && screen::find_bottom_tap_el(items).is_some_and(|i| std::ptr::eq(item, &items[i]))
                && (has("メモリー生成完")
                    || has("オーディション後に獲得")
                    || has("開始時に獲得")
                    || screen::inspect_produce_screen(
                        items,
                        &Default::default(),
                        Default::default(),
                    )
                    .cues
                    .iter()
                    .any(|c| c == "memory_reveal")
                    || is_memory_contest_reveal(items, item)
                    || is_memory_sparkle_reveal(items, item))
        }
        "生成" | "生成する" => {
            matches!(item.kind.as_str(), "button" | "text")
                && !has("再生成")
                && (has("メモリー生成")
                    || items
                        .iter()
                        .any(|e| norm_guard_text(&e.text).eq_ignore_ascii_case("MEMORY")))
        }
        "次" => {
            item.kind == "button"
                && item.state == "primary"
                && (has("メモリーにするフォト") || detail)
        }
        "ステージ" | "プロデュース" => {
            detail
                && item.kind == "button"
                && item.state == "secondary"
                && ["ステージ", "プロデュース"]
                    .iter()
                    .all(|tab| items.iter().any(|e| e.kind == "button" && e.text == *tab))
        }
        "<" | ">" => comparison && item.kind == "button" && item.state == "secondary",
        _ => false,
    }
}

fn navigation(items: &[SceneItem], item: &SceneItem, label: &str) -> bool {
    let primary = item.kind == "button" && item.state == "primary";
    match label {
        "次" => primary && unique(items, label) && recognized(items, ScreenKind::SetupWizard),
        "×切り替えない" => {
            item.kind == "button"
                && item.state == "secondary"
                && items.iter().any(|e| e.text == "プロデュースアイドル変更")
                && items
                    .iter()
                    .any(|e| e.text == "切り替える" && e.state == "primary")
        }
        "emptyrentalslot" => {
            item.kind == "icon"
                && unique(items, label)
                && setup_step(items, "step2_support")
                && matches!(
                    guard::detect_setup_preset_counter(&guard::prepare_items(items).0),
                    Some((20, 20, _))
                )
        }
        _ if label.contains("LEGEND") => {
            primary
                && recognized(items, ScreenKind::ScenarioSelect)
                && label.split_once("LEGEND").is_some_and(|(prefix, suffix)| {
                    matches!(prefix, "レジエンド" | "レジェンド")
                        && suffix
                            .strip_prefix('B')
                            .is_some_and(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
                })
        }
        // Friend names are not stable labels. Require a unique adjacent PLv field
        // to the right in the same row, away from the follow controls.
        _ => {
            item.kind == "text"
                && !guard::is_confirm_label(label)
                && !guard::is_escape_label(label)
                && !guard::is_setup_modification_tap(label, "")
                && rental_picker(items)
                && items
                    .iter()
                    .filter(|e| {
                        let Some([x, y, _, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))
                        else {
                            return false;
                        };
                        let Some([left, top, w, height]) = item.box_xywh else {
                            return false;
                        };
                        e.kind == "text"
                            && active(e)
                            && has_plv_token(&e.text)
                            && left + w < x
                            && y >= top
                            && y - top <= 2.0 * height.max(h)
                    })
                    .count()
                    == 1
        }
    }
}

pub(super) fn accepts(
    items: &[SceneItem],
    item: &SceneItem,
    label: &str,
    cap: &Capability,
    consult: bool,
    catalog: Option<&screen::ScreenCatalog>,
) -> bool {
    use Capability::*;
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    let primary = item.kind == "button" && item.state == "primary";
    let secondary = item.kind == "button" && item.state == "secondary";
    match cap {
        FinishMemory => memory(items, item, label),
        NavigateSetup => navigation(items, item, label),
        StartProduce => setup_step(items, "step4_confirm")
            && (item.kind == "text" && label == "プロデュース開始" ||
                primary && label.strip_prefix("プロデュース開始").and_then(|s| s.split_once('→'))
                    .is_some_and(|(a,b)| matches!((a.parse::<u32>(),b.parse::<u32>()), (Ok(from),Ok(to)) if from > to))),
        AdvanceRanking => is_verified_ranking_next(items, item, label),
        AdvanceResult => item.kind == "text" && label == "TAPで次" && has("最終プロデュース評価"),
        AdvanceDialogue => matches!(label,"立SKIP" | "KIP" | "SKIF") && item.kind == "text"
            && has("早送り") && has("AUTO") && recognized(items, ScreenKind::EventChoice)
            && screen::parse_event_choices(items).choices.is_empty(),
        ExitVisit => consult && secondary && label == "×終了",
        Cancel => consult && secondary && label == "一覧に戻る" && has("特別指導") && has("カスタマイズメニュー"),
        SkipOffer => item.kind == "text" && label == "受け取らない" && has("Pドリンク所持上限")
            && recognized(items, ScreenKind::DrinkPick),
        ConfirmOffer => item.kind == "text" && label == "残す" && has("Pドリンク所持上限")
            && has("あと0個選択") && has("保持しておくドリンクを選んでください") && recognized(items, ScreenKind::DrinkPick),
        SelectSchedule => item.kind == "text" && lesson_stat(label).is_some() && recognized(items, ScreenKind::WeekSchedule),
        AdvanceReward => match label {
            "支給ボックス" => item.kind == "icon" && unique(items, label) && (has("活動支給") || has("差し入れ"))
                && recognized(items, ScreenKind::PopupReward),
            "メモリー効果" => primary && unique(items, label) && recognized(items, ScreenKind::PopupReward)
                && items.iter().any(|e| e.kind == "button" && active(e) && e.centre()[1] > item.centre()[1]),
            "決定" => primary && unique(items, label) && has("レジェンドスキルカード獲得確認")
                && has("獲得しますか") && has("キャンセル") && recognized(items, ScreenKind::SetupModal),
            _ => !guard::is_confirm_label(label) && !guard::is_escape_label(label)
                && catalog.is_some_and(|c| screen::reward_banner(items, item, c)),
        },
        _ => false,
    }
}
