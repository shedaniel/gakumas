//! Evidence for controls which cannot be identified by a generic button label.
use super::{
    active, contains, guard, norm_guard_text, recognized, screen, Capability, SceneItem,
    ScreenKind, TapTarget,
};
use crate::ocr_norm::{has_plv_token, lesson_stat};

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

fn memory(items: &[SceneItem], item: &SceneItem, label: &str) -> bool {
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    let comparison = has("獲得するメモリーを選択") && has("再生成");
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
                    || screen::inspect_produce_screen(
                        items,
                        &Default::default(),
                        Default::default(),
                    )
                    .cues
                    .iter()
                    .any(|c| c == "memory_reveal"))
        }
        "生成" => {
            matches!(item.kind.as_str(), "button" | "text") && has("メモリー生成") && !has("再生成")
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
        AdvanceRanking => primary && label == "次" && recognized(items, ScreenKind::ExamRanking),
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
            _ if label.ends_with("を削除しました") => consult && item.kind == "text" && has("相談") && unique(items, label),
            _ => !guard::is_confirm_label(label) && !guard::is_escape_label(label)
                && catalog.is_some_and(|c| screen::reward_banner(items, item, c)),
        },
        _ => false,
    }
}
