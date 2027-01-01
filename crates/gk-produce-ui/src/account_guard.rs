//! Independent, reason-free second gate for Produce input. The legacy guard
//! still owns transaction-specific proofs (training receipts, retry, rerolls).
mod controls;

use crate::guard::{self, norm_guard_text, DangerReport, SceneItem};
use crate::ocr_norm::{dialogue_control, lesson_stat};
use crate::screen::{self, ScreenKind};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Capability {
    SelectOffer,
    ConfirmOffer,
    ConfirmChoice { choice_index: usize },
    SkipOffer,
    SpendPPoints,
    ExitVisit,
    Cancel,
    FreeReroll { prior_count: Option<u32> },
    ConfirmFreeReroll,
    SelectSchedule,
    ConfirmSchedule,
    AdvanceReward,
    AdvanceDialogue,
    AdvanceRanking,
    AdvanceResult,
    NavigateSetup,
    EditPreset20,
    StartProduce,
    EnterProduce,
    FreeRetry,
    FinishMemory,
    RecoverTitle,
    RetryNetwork,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Lease {
    None,
    Setup,
    InProduce,
    PostProduce,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct TapTarget {
    pub label: String,
    pub point: [f32; 2],
    pub drag_to: Option<[f32; 2]>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TapRequest {
    pub capability: Option<Capability>,
    pub lease: Lease,
    pub target: TapTarget,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DenyClass {
    AccountDanger,
    Lease,
    Capability,
    Target,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct AccountDecision {
    pub allowed: bool,
    pub deny: Option<DenyClass>,
    pub reason: String,
    pub danger: DangerReport,
}

impl Lease {
    fn permits(self, cap: &Capability) -> bool {
        use Capability::*;
        match cap {
            RetryNetwork | RecoverTitle => true,
            EnterProduce => self == Self::None,
            NavigateSetup | EditPreset20 | StartProduce => self == Self::Setup,
            AdvanceRanking | AdvanceResult | FreeRetry | FinishMemory => self == Self::PostProduce,
            Cancel => self != Self::None,
            AdvanceReward | AdvanceDialogue => matches!(self, Self::InProduce | Self::PostProduce),
            SelectOffer
            | ConfirmOffer
            | ConfirmChoice { .. }
            | SkipOffer
            | SpendPPoints
            | ExitVisit
            | FreeReroll { .. }
            | ConfirmFreeReroll
            | SelectSchedule
            | ConfirmSchedule => self == Self::InProduce,
        }
    }
}

fn on_screen(point: [f32; 2]) -> bool {
    point.iter().all(|v| (0.0..=1.0).contains(v))
}

fn contains(item: &SceneItem, [px, py]: [f32; 2]) -> bool {
    let Some([x, y, w, h]) = item.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    on_screen([x, y])
        && on_screen([x + w, y + h])
        && (x..=x + w).contains(&px)
        && (y..=y + h).contains(&py)
}

fn active(item: &SceneItem) -> bool {
    !matches!(item.state.as_str(), "dim" | "disabled") && item.kind != "dialog"
}

fn bound_item<'a>(
    items: &'a [SceneItem],
    target: &TapTarget,
    label: &str,
    cap: &Capability,
) -> Option<&'a SceneItem> {
    // A passive OCR fragment cannot overrule a differently labelled button beneath it.
    let dialogue = *cap == Capability::AdvanceDialogue && !items.iter().any(|e| e.kind == "dialog");
    let mut bound: Option<&SceneItem> = None;
    for e in items
        .iter()
        .filter(|e| active(e) && contains(e, target.point))
    {
        let observed = norm_guard_text(&e.text);
        if observed != label
            && !(dialogue && dialogue_control(&observed) == dialogue_control(label))
        {
            if e.kind == "button" {
                return None;
            }
        } else if bound.is_some_and(|prior| prior.kind == "button") && e.kind == "button" {
            return None;
        } else if bound.is_none() || e.kind == "button" {
            bound = Some(e);
        }
    }
    bound
}

// The picture detector can find a tile even when OCR reads only its badge.
// Require a unique live badge and a point immediately above it, never another control.
fn selected_tile(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    let badge = |e: &&SceneItem| {
        matches!(
            norm_guard_text(&e.text).as_str(),
            "SELECT" | "SELEC" | "選択中"
        )
    };
    let mut badges = items.iter().filter(badge);
    let Some(e) = badges.next() else { return false };
    if badges.next().is_some()
        || !active(e)
        || items
            .iter()
            .any(|it| it.kind == "dialog" || (it.kind == "button" && contains(it, point)))
    {
        return false;
    }
    let Some([x, y, w, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    if !on_screen([x + w, y + h])
        || !on_screen([x, y])
        || !(x..=x + w).contains(&point[0])
        || point[1] >= y
        || y - point[1] > w.max(3.0 * h)
    {
        return false;
    }
    if norm_guard_text(&e.text) == label {
        return true;
    }
    // A zoomed OCR read may repair a lesson name. Require the same stat on the
    // original frame, at the tap, directly over the unique selection badge.
    let Some(stat) = lesson_stat(label) else {
        return false;
    };
    let mut hits = items.iter().filter(|it| {
        matches!(it.kind.as_str(), "text" | "icon") && active(it) && contains(it, point)
    });
    hits.next()
        .is_some_and(|it| lesson_stat(&norm_guard_text(&it.text)) == Some(stat))
        && hits.next().is_none()
}

fn recognized(items: &[SceneItem], kind: ScreenKind) -> bool {
    screen::classify_produce_screen(items, &Default::default(), Default::default()) == kind
}

fn selected_choice(items: &[SceneItem], item: &SceneItem, index: usize) -> bool {
    let parsed = screen::parse_event_choices(items);
    parsed.has_fast_forward
        && !parsed.ambiguous_selection
        && parsed.choices.len() >= 2
        && parsed.selected_index == Some(index)
        && parsed
            .selected_choice
            .is_some_and(|target| std::ptr::eq(item, &items[target.index]))
        && recognized(items, ScreenKind::EventChoice)
}

// Day-reset already checks the full prompt on two reads. Require independent
// evidence for 決定 here so an ordinary network retry cannot acknowledge a modal.
fn download_confirmation(norm: &[guard::NormItem<'_>], dialogs: &[usize]) -> bool {
    const TITLE: &str = "データダウンロード";
    dialogs.len() <= 1
        && dialogs.iter().all(|&i| norm[i].norm_text == TITLE)
        && norm.iter().any(|it| it.norm_text == TITLE)
        && norm
            .iter()
            .filter(|it| it.norm_text.contains("決定"))
            .count()
            == 1
        && !norm
            .iter()
            .any(|it| it.norm_text.contains("ダウンロード中"))
        && norm
            .iter()
            .any(|it| it.norm_text.contains("ダウンロードを行います"))
}

fn accepts(
    items: &[SceneItem],
    item: &SceneItem,
    label: &str,
    cap: &Capability,
    consult: bool,
    catalog: Option<&screen::ScreenCatalog>,
    req: &TapRequest,
) -> bool {
    use Capability::*;
    let button = item.kind == "button";
    let ack = matches!(label, "OK" | "はい" | "決定" | "決定する");
    let next = matches!(
        label,
        "次へ" | "TAPTONEXT" | "タップで次へ" | "TAPで次へ" | "閉じる" | "完了する"
    );
    let start = matches!(
        label,
        "TAPTOSTART" | "タップしてスタート" | "タップでスタート"
    );
    let offer = matches!(
        label,
        "獲得" | "SELECT獲得" | "獲得する" | "受け取る" | "選択する" | "強化" | "強化する" | "残す"
    ) || guard::CHANGE_CONFIRM_LABELS.contains(&label);
    let (norm, dialogs) = guard::prepare_items(items);
    let preset = guard::is_setup_preset_screen(&norm);
    let edit = guard::is_setup_modification_tap(label, "");
    if label.contains("フォロ")
        || label.contains("破棄")
        || label.contains("購入")
        || (label.contains("削除")
            && !(consult
                && *cap == AdvanceReward
                && item.kind == "text"
                && label.ends_with("を削除しました")))
        || guard::match_forbidden_label(label, consult).is_some()
        || (preset && (edit || item.kind == "tile") && *cap != EditPreset20)
    {
        return false;
    }
    if ack
        && !matches!(cap, RecoverTitle | RetryNetwork | FreeRetry | FinishMemory)
        && !dialogs.iter().all(|&idx| {
            let mut title = &norm[idx];
            if !guard::has_japanese_or_alpha_word(&title.norm_text) {
                let Some(header) = guard::resolve_dialog_header(idx, &norm) else {
                    return false;
                };
                title = header;
            }
            guard::is_safe_dialog_title(&title.norm_text, consult)
        })
    {
        return false;
    }
    if dialogs.is_empty()
        && req.target.drag_to.is_none()
        && (req.lease == Lease::InProduce
            || !matches!(cap, AdvanceReward | AdvanceDialogue | Cancel))
        && controls::accepts(items, item, label, cap, consult, catalog)
    {
        return true;
    }
    match cap {
        SelectOffer => {
            matches!(item.kind.as_str(), "tile" | "text" | "button" | "icon")
                && !ack
                && !next
                && !start
                && !matches!(
                    label,
                    "再挑戦"
                        | "再抽選"
                        | "再抽選する"
                        | "プロデュース開始"
                        | "開始する"
                        | "終了"
                        | "終了する"
                )
                && !guard::is_escape_label(label)
                && (!guard::is_confirm_label(label)
                    || matches!(label, "交換する" | "カスタマイズする"))
                && (!offer || label == "強化")
        }
        ConfirmOffer => button && (ack || offer || label == ">>"),
        ConfirmChoice { choice_index } => {
            button
                && dialogs.is_empty()
                && !guard::is_confirm_label(label)
                && !guard::is_escape_label(label)
                && !offer
                && !next
                && !start
                && selected_choice(items, item, *choice_index)
        }
        SkipOffer => button && (ack || matches!(label, "スキップ" | "受け取らない" | "獲得しない")),
        SpendPPoints => {
            button
                && (consult
                    || norm
                        .iter()
                        .any(|e| e.norm_text.contains("Pポイント") && e.norm_text.contains("消費")))
                && (ack
                    || matches!(
                        label,
                        "交換" | "交換する" | "強化" | "強化する" | "カスタマイズする" | "実行する"
                    ))
        }
        ExitVisit => {
            button && (ack || matches!(label, "終了" | "終了する" | "相談終了" | "特別指導終了"))
        }
        Cancel => {
            (button && guard::is_escape_label(label))
                || guard::is_training_cancel_button(items, label)
                || (item.kind == "icon" && label == "back")
        }
        FreeReroll { prior_count } => {
            button
                && *prior_count != Some(0)
                && label.starts_with("再抽選")
                && guard::check_card_reroll_tap(items, "").allowed
        }
        ConfirmFreeReroll => {
            button
                && label == "再抽選する"
                && item.state == "primary"
                && norm.iter().any(|e| e.norm_text == "スキルカード再抽選確認")
        }
        SelectSchedule => crate::screen::is_week_action_item(item, 0.0),
        ConfirmSchedule => {
            crate::screen::is_week_action_item(item, 0.0)
                || (button && (ack || matches!(label, "開始する" | "挑戦する" | "進む")))
        }
        AdvanceReward => {
            next || label == "OK"
                || matches!(label, "受け取る" | "獲得" | "獲得する")
                || (item.kind == "text"
                    && dialogs.is_empty()
                    && !guard::is_confirm_label(label)
                    && !guard::is_escape_label(label)
                    && recognized(items, ScreenKind::PopupReward))
        }
        AdvanceDialogue => {
            let control = dialogue_control(label);
            if control != label && !dialogs.is_empty() {
                return false;
            }
            next || start
                || matches!(
                    control,
                    "SKIP"
                        | "スキップ"
                        | "早送り"
                        | ">>"
                        | "演出スキップ"
                        | "アニメーションスキップ"
                        | "ライブ開始"
                        | "開始する"
                )
        }
        AdvanceRanking => next || matches!(label, "結果へ" | "終了" | "プロデュース終了"),
        AdvanceResult => {
            next || matches!(
                label,
                "OK" | "終了" | "プロデュース終了" | "プロデュース完了" | "ホームへ"
            )
        }
        NavigateSetup => {
            !edit
                && (guard::is_setup_allowed_nav_label(label)
                    || ack
                    || item.kind == "tile"
                    || matches!(
                        label,
                        "レジェンド"
                            | "LEGEND"
                            | "定期公演『初』"
                            | "開始する"
                            | "再開する"
                            | "完了する"
                            | "更新"
                    ))
        }
        EditPreset20 => {
            preset
                && matches!(guard::detect_setup_preset_counter(&norm), Some((20, 20, _)))
                && (edit || item.kind == "tile")
        }
        StartProduce => button && matches!(label, "プロデュース開始" | "開始する"),
        EnterProduce => matches!(label, "プロデュース" | "プロデュース中"),
        FreeRetry => {
            button
                && (label == "再挑戦"
                    || (ack && norm.iter().any(|e| e.norm_text.contains("再挑戦"))))
        }
        FinishMemory => {
            button && (next || matches!(label, "決定" | "決定する" | "メモリー生成" | "生成する"))
        }
        RecoverTitle => {
            next || start
                || matches!(
                    label,
                    "タイトルへ" | "タイトルへ戻る" | "タイトルに戻る" | "ログインボーナス"
                )
        }
        RetryNetwork => {
            button
                && (matches!(label, "リトライ" | "再接続" | "再試行")
                    || (label == "決定" && download_confirmation(&norm, &dialogs)))
        }
    }
}

pub fn authorize(items: &[SceneItem], req: &TapRequest) -> AccountDecision {
    authorize_with_evidence(items, req, None, None)
}

/// Optional masterdata and layout evidence come from the host's current-frame
/// detectors, separately from the controller request. Missing evidence fails closed.
pub fn authorize_with_evidence(
    items: &[SceneItem],
    req: &TapRequest,
    catalog: Option<&screen::ScreenCatalog>,
    layout: Option<&TapTarget>,
) -> AccountDecision {
    let danger = guard::classify_danger(items);
    let decision = |deny: Option<DenyClass>, reason: &str| AccountDecision {
        allowed: deny.is_none(),
        deny,
        reason: reason.to_owned(),
        danger: danger.clone(),
    };
    let target = &req.target;
    let label = norm_guard_text(&target.label);
    if danger.dangerous
        && !(req.capability == Some(Capability::Cancel)
            && guard::is_escape_label(&label)
            && target.drag_to.is_none()
            && on_screen(target.point)
            && bound_item(items, target, &label, &Capability::Cancel)
                .is_some_and(|e| e.kind == "button"))
    {
        return decision(Some(DenyClass::AccountDanger), "dangerous scene");
    }
    let home = guard::is_bare_home_scene(items);
    let Some(cap) = &req.capability else {
        return decision(Some(DenyClass::Capability), "missing capability");
    };
    if (home && *cap != Capability::EnterProduce) || (!home && !req.lease.permits(cap)) {
        return decision(Some(DenyClass::Lease), "capability outside current lease");
    }
    if label.is_empty()
        || !on_screen(target.point)
        || target.drag_to.is_some_and(|end| {
            *cap != Capability::NavigateSetup || !on_screen(end) || end == target.point
        })
    {
        return decision(Some(DenyClass::Target), "invalid label, point or drag");
    }
    if *cap == Capability::AdvanceDialogue
        && req.lease == Lease::PostProduce
        && label == "MV画面"
        && target.point == [0.5, 0.5]
        && items
            .iter()
            .all(|e| e.kind == "text" && e.text.trim().is_empty())
    {
        return decision(None, "post-final MV reveal");
    }
    if *cap == Capability::ConfirmSchedule && selected_tile(items, &label, target.point) {
        return decision(None, "selected schedule tile");
    }
    if layout.is_some_and(|detected| {
        detected == target
            && guard::match_forbidden_label(&label, false).is_none()
            && controls::layout_matches(items, cap, target)
    }) {
        return decision(None, "verified layout target");
    }
    if *cap == Capability::AdvanceReward
        && req.lease == Lease::InProduce
        && danger.in_consult_shop
        && controls::training_receipt(items, &label, target.point)
    {
        return decision(None, "verified training receipt");
    }
    let Some(item) = bound_item(items, target, &label, cap) else {
        return decision(Some(DenyClass::Target), "no matching active item at point");
    };
    if !accepts(
        items,
        item,
        &label,
        cap,
        danger.in_consult_shop,
        catalog,
        req,
    ) {
        return decision(
            Some(DenyClass::Capability),
            "control incompatible with capability",
        );
    }
    decision(None, "authorized")
}

#[cfg(test)]
mod tests {
    use super::*;
    use Capability::*;
    use Lease::{InProduce, PostProduce, Setup};

    fn button(label: &str) -> SceneItem {
        SceneItem::with_box("button", label, [0.3, 0.7, 0.4, 0.1]).with_state("primary")
    }

    fn request(capability: Capability, lease: Lease, label: &str) -> TapRequest {
        TapRequest {
            capability: Some(capability),
            lease,
            target: TapTarget {
                label: label.into(),
                point: [0.5, 0.75],
                drag_to: None,
            },
        }
    }

    #[test]
    fn danger_first_even_without_authority() {
        let mut req = request(ConfirmOffer, Lease::None, "決定");
        req.capability = None;
        for text in ["ジュエルを消費", "¥1,200", "AP回復"] {
            let d = authorize(&[SceneItem::text(text)], &req);
            assert_eq!(d.deny, Some(DenyClass::AccountDanger), "{text}");
            assert!(d.danger.dangerous);
        }
    }

    #[test]
    fn danger_escape_requires_a_bound_cancel_button() {
        let items = [SceneItem::text("ジュエルを消費"), button("キャンセル")];
        let mut req = request(Cancel, InProduce, "キャンセル");
        assert!(authorize(&items, &req).allowed);
        let overlapping = [items[0].clone(), items[1].clone(), button("購入")];
        assert_eq!(
            authorize(&overlapping, &req).deny,
            Some(DenyClass::AccountDanger)
        );
        req.target.point = [0.1, 0.2];
        assert_eq!(authorize(&items, &req).deny, Some(DenyClass::AccountDanger));
        req.target.point = [0.5, 0.75];
        req.capability = Some(SelectOffer);
        assert_eq!(authorize(&items, &req).deny, Some(DenyClass::AccountDanger));
    }

    #[test]
    fn home_revokes_stale_leases() {
        let items = [
            SceneItem::text("ホーム"),
            SceneItem::text("アイドル"),
            SceneItem::text("コミュ"),
            button("プロデュース"),
        ];
        for lease in [Lease::None, Setup, InProduce, PostProduce] {
            assert!(authorize(&items, &request(EnterProduce, lease, "プロデュース")).allowed);
            assert_eq!(
                authorize(&items, &request(SelectOffer, lease, "プロデュース")).deny,
                Some(DenyClass::Lease)
            );
            assert_eq!(
                authorize(&items, &request(RetryNetwork, lease, "リトライ")).deny,
                Some(DenyClass::Lease)
            );
        }
    }

    #[test]
    fn capability_and_lease_precede_binding() {
        let mut req = request(ConfirmOffer, Setup, "受け取る");
        assert_eq!(authorize(&[], &req).deny, Some(DenyClass::Lease));
        req.capability = None;
        assert_eq!(authorize(&[], &req).deny, Some(DenyClass::Capability));
        assert_eq!(
            authorize(&[], &request(FreeRetry, InProduce, "再挑戦")).deny,
            Some(DenyClass::Lease)
        );
    }

    #[test]
    fn no_invented_controls_or_drags() {
        let mut req = request(ConfirmOffer, InProduce, "受け取る");
        for e in [
            button("決定"),
            button("受け取る").with_state("dim"),
            SceneItem::new("button", "受け取る"),
        ] {
            assert_eq!(authorize(&[e], &req).deny, Some(DenyClass::Target));
        }
        let items = [button("受け取る")];
        assert!(authorize(&items, &req).allowed);
        req.target.drag_to = Some([0.4, 0.6]);
        assert_eq!(authorize(&items, &req).deny, Some(DenyClass::Target));
        req.target.drag_to = None;
        req.target.point = [0.1, 0.3];
        assert_eq!(authorize(&items, &req).deny, Some(DenyClass::Target));
    }

    #[test]
    fn confirm_rejects_effect_prose_and_unknown_dialog() {
        for label in [
            "Pドリンク獲得時、ダンス上昇",
            "獲得ガイド",
            "受け取らない",
            "再挑戦",
        ] {
            assert_eq!(
                authorize(&[button(label)], &request(ConfirmOffer, InProduce, label)).deny,
                Some(DenyClass::Capability)
            );
        }
        let items = [button("決定"), SceneItem::new("dialog", "不明")];
        assert_eq!(
            authorize(&items, &request(ConfirmOffer, InProduce, "決定")).deny,
            Some(DenyClass::Capability)
        );
    }

    #[test]
    fn slot_edit_requires_both_setup_and_twenty_of_twenty() {
        let mut items = vec![button("外す"), SceneItem::text("メモリー選択")];
        let req = request(EditPreset20, Setup, "外す");
        assert!(!authorize(&items, &req).allowed);
        items.push(SceneItem::with_box("text", "19/20", [0.1, 0.5, 0.2, 0.05]));
        assert!(!authorize(&items, &req).allowed);
        items[2].text = "20/20".into();
        assert!(authorize(&items, &req).allowed);
        assert!(!authorize(&items, &request(NavigateSetup, Setup, "外す")).allowed);
        items[0].kind = "tile".into();
        items[0].text = "カード".into();
        assert!(!authorize(&items, &request(NavigateSetup, Setup, "カード")).allowed);
        assert!(authorize(&items, &request(EditPreset20, Setup, "カード")).allowed);
        items[0] = button("外す");
        items.remove(1);
        assert!(!authorize(&items, &req).allowed);
    }

    #[test]
    fn only_post_final_empty_mv_can_reveal() {
        let mut req = request(AdvanceDialogue, PostProduce, "MV画面");
        assert!(!authorize(&[], &req).allowed);
        req.target.point = [0.5, 0.5];
        assert!(authorize(&[], &req).allowed);
        assert!(!authorize(&[button("OK")], &req).allowed);
        req.lease = InProduce;
        assert!(!authorize(&[], &req).allowed);
    }

    #[test]
    fn passive_reward_does_not_override_control_or_dialog() {
        let req = request(AdvanceReward, InProduce, "メモリー効果");
        let text = SceneItem::with_box("text", &req.target.label, [0.3, 0.7, 0.4, 0.1]);
        assert!(authorize(std::slice::from_ref(&text), &req).allowed);
        for extra in [
            button(&text.text),
            button("決定"),
            SceneItem::new("dialog", ""),
            SceneItem::text("ジュエルを消費"),
        ] {
            assert!(!authorize(&[extra, text.clone()], &req).allowed);
        }
    }

    #[test]
    fn selected_choice_requires_the_controller_index() {
        let a = SceneItem::with_box("button", "英語", [0.1, 0.5, 0.8, 0.06]);
        let b =
            SceneItem::with_box("button", "スポーツ", [0.1, 0.6, 0.8, 0.06]).with_state("primary");
        let mut req = request(ConfirmChoice { choice_index: 1 }, InProduce, &b.text);
        req.target.point = [0.5, 0.63];
        let items = [a, b, SceneItem::text("早送り")];
        assert!(authorize(&items, &req).allowed);
        req.capability = Some(ConfirmChoice { choice_index: 0 });
        assert!(!authorize(&items, &req).allowed);
    }

    #[test]
    fn schedule_picture_requires_one_aligned_badge() {
        let req = request(ConfirmSchedule, InProduce, "SELECT");
        let badge = SceneItem::with_box("text", "SELECT", [0.44, 0.82, 0.12, 0.035]);
        assert!(authorize(std::slice::from_ref(&badge), &req).allowed);
        assert!(!authorize(&[badge.clone(), badge.clone()], &req).allowed);
        assert!(!authorize(&[badge.clone(), button("決定")], &req).allowed);
        let mut offset = req;
        offset.target.point[0] = 0.2;
        assert!(!authorize(&[badge], &offset).allowed);
    }
}
