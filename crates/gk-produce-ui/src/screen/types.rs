//! Shared constants and portable screen/UI data structures.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::guard::{DangerReport, SceneItem};
use gk_rules::round4;

// ───────────────────────────── constants ─────────────────────────────

/// Canonical produce screen types (18 types, matching `produce.SCREEN_TYPES`).
pub const SCREEN_TYPES: &[&str] = &[
    "danger",
    "lobby",
    "scenario_select",
    "setup_wizard",
    "setup_modal",
    "popup_reward",
    "week_schedule",
    "card_pick",
    "drink_pick",
    "consult",
    "upgrade_pick",
    "delete_pick",
    "change_pick",
    "event_choice",
    "lesson_or_exam",
    "exam_ranking",
    "result",
    "unknown",
];

/// Standard checkbox tap X on the `Pドリンク所持上限` overflow modal.
pub const OVERFLOW_ROW_TAP_X: f64 = 0.875;

/// Standard fallback Y centers for the 4 rows (1 received + 3 held) on `Pドリンク所持上限`.
pub const OVERFLOW_ROW_FALLBACK_Y: [f64; 4] = [0.367, 0.540, 0.660, 0.785];

pub(super) const DEFAULT_FIND_KINDS: &[&str] = &["icon", "button", "text"];
pub(super) const BUTTON_TEXT_ICON_KINDS: &[&str] = &["button", "text", "icon"];
pub(super) const BUTTON_TEXT_KINDS: &[&str] = &["button", "text"];
pub(super) const BUTTON_ONLY_KINDS: &[&str] = &["button"];

pub(super) const UI_NOISE_EXACT_RAW: &[&str] = &[
    "スキルカード",
    "スキルカード選択",
    "スキルカード獲得",
    "スキルカード強化",
    "スキルカード削除",
    "スキルカード交換",
    "スキルカードチェンジ",
    "スキルカード購入",
    "Pドリンク",
    "Pドリンク選択",
    "Pドリンク獲得",
    "Pドリンク交換",
    "Pドリンク購入",
    "Pドリンク所持上限",
    "受け取ったドリンク",
    "手持ちのドリンク",
    "残す",
    "Pアイテム",
    "Pポイント",
    "所持Pポイント",
    "スキップ",
    "SKIP",
    "再抽選",
    "決定",
    "決定する",
    "確定",
    "獲得",
    "獲得する",
    "受け取らない",
    "破棄",
    "交換",
    "交換する",
    "強化",
    "強化する",
    "削除",
    "削除する",
    "チェンジ",
    "チェンジする",
    "購入",
    "購入する",
    "相談",
    "終了",
    "相談を終了",
    "相談終了",
    "キャンセル",
    "戻る",
    "閉じる",
    "OK",
    "はい",
    "いいえ",
    "次へ",
    "開始する",
    "挑戦する",
    "早送り",
    "オート",
    "AUTO",
    "ログ",
    "メニュー",
    "編成",
    "詳細",
    "確認",
    "NEW",
    "所持中",
    "強化済",
    "アクティブ",
    "メンタル",
    "トラブル",
    "フリー",
    "センス",
    "ロジック",
    "アノマリー",
    "ボーカル",
    "ダンス",
    "ビジュアル",
    "ボーカルレッスン",
    "ダンスレッスン",
    "ビジュアルレッスン",
    "SPレッスン",
    "レジェンドレッスン",
    "追い込みレッスン",
    "おいこみレッスン",
    "特別指導",
    "特别指導",
    "お出かけ",
    "おでかけ",
    "授業",
    "活動支給",
    "休む",
    "中間試験",
    "最終試験",
    "レジェンド",
    "LEGEND",
];

pub(super) const EFFECT_LINE_MARKERS: &[&str] = &[
    "パラメータ",
    "体力回復",
    "体力消費",
    "消費体力",
    "元気+",
    "好印象+",
    "集中+",
    "やる気+",
    "好調",
    "絶好調",
    "全力値",
    "ターン",
    "重複不可",
    "レッスン中",
    "試験中",
    "使用可",
    "手札",
    "山札",
    "捨札",
    "除外",
    "%",
    "％",
    "消費して",
    "選択してください",
    "を選んで",
    "の場合",
    "枚以上",
    "枚以下",
    "開始時",
    "終了時",
];

pub(super) const RANK_TOKEN_EXACT: &[&str] = &[
    "F", "F+", "E", "E+", "D", "D+", "C", "C+", "B", "B+", "A", "A+", "S", "S+", "SS", "SS+",
];

pub(super) const WEEK_NON_ACTION_MARKERS: &[&str] = &[
    "まで",
    "残り",
    "週",
    "ポイント",
    "おすすめ",
    "レッスン中",
    "レッスン終了",
    "重複不可",
    "パラメータ",
    "選択時",
    "終了時",
    "開始時",
    "発生率",
    "の場合",
    "スキルカード",
];

pub(super) const PITEM_POPUP_TRIGGER_PHRASES: &[&str] = &[
    "ターン開始時",
    "ターン終了時",
    "レッスン開始時",
    "レッスン終了時",
    "試験開始時",
    "試験終了時",
    "オーディション開始時",
    "オーディション終了時",
    "営業終了時",
    "授業終了時",
    "お出かけ終了時",
    "選択時",
    "スキルカードチェンジ時",
];

pub(super) const TROUBLE_CARD_NAMES: &[&str] = &[
    "眠気",
    "トラブル",
    "ハプニング",
    "緊張",
    "疲労",
    "困惑",
    "怠惰",
    "スランプ",
];

pub(super) const CARD_POPUP_EFFECT_PHRASES: &[&str] = &[
    "レッスン中1回",
    "レッスン中",
    "重複不可",
    "消去",
    "パラメータ",
    "元気",
    "好調",
    "集中",
    "好印象",
    "やる気",
];

pub(super) const SETUP_MODAL_TITLES: &[&str] = &[
    "レンタル可能",
    "メモリー編成確認",
    "キャンセル確認",
    "ボイス再生確認",
    "コミュ早送り設定",
    "演出スキップ設定",
    "サポートイベント設定",
    "獲得ガイド表示設定",
    "レジェンドスキルカード獲得確認",
    "スキルカード獲得確認",
    "スキルカード強化確認",
    "スキルカード削除確認",
    "スキルカードチェンジ確認",
    "チェンジ確認",
    "Pドリンク獲得確認",
    "Pアイテム獲得確認",
    "スキルカード詳細",
    "Pドリンク詳細",
    "Pアイテム詳細",
    "特別指導開始確認",
    "相談開始確認",
    "休み確認",
    "休む確認",
    "お出かけ確認",
    "おでかけ確認",
    "追い込みレッスン確認",
    "追い込みレッスン開始確認",
    "中間試験開始確認",
    "中間試験確認",
    "最終試験開始確認",
    "最終試験確認",
    "プロデュース再開",
    "報酬スキップ",
    "報酬スキップ確認",
    "スキップ確認",
    "再挑戦確認",
    "ターン終了",
    "夕ーン終了",
    "フォロー確認",
    "サポートカード入れ替え",
    "メモリー入れ替え",
];

pub(super) const TURN_END_MODAL_TITLES: &[&str] = &["ターン終了", "夕ーン終了"];
pub(super) const TURN_END_CONFIRM_PHRASES: &[&str] = &[
    "本当にターン終了しますか",
    "まだスキルカードを使用",
];
pub(super) const RETRY_CONFIRM_MODAL_TITLE: &str = "再挑戦確認";
pub(super) const MEMORY_PHOTO_SAVE_MODAL_TITLE: &str = "メモリーフォト保存確認";
pub(super) const MEMORY_PHOTO_SAVE_PHRASES: &[&str] = &[
    "フォトをメモリーとして保存",
    "選択したフォトをメモリー",
];
pub(super) const FOLLOW_CONFIRM_MODAL_TITLE: &str = "フォロー確認";
pub(super) const FOLLOW_CONFIRM_PHRASES: &[&str] = &[
    "フォローしますか",
    "フォロ-しますか",
];
pub(super) const FULL_HP_RECOVERY_MODAL_TITLE: &str = "体力最大回復確認";
pub(super) const FULL_HP_RECOVERY_MODAL_DISQUALIFIERS: &[&str] = &[
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "購入",
    "課金",
    "ショップ",
    "ガチャ",
    "ガシャ",
    "プロデュースデータの破棄",
    "データを破棄",
    "リタイア",
    "あきらめる",
    "プロデュース中断",
    "中断確認",
    "アカウント",
    "データ削除",
    "データ初期化",
    "メモリー削除",
    "メモリーを削除",
    "メモリー変換",
    "メモリーを変換",
    "メモリー売却",
    "引き継ぎ",
    "退会",
];

pub(super) const SETUP_WIZARD_STEPS: &[(&str, &str)] = &[
    ("1.アイドル選択", "step1_idol"),
    ("2.サポート選択", "step2_support"),
    ("3.メモリー選択", "step3_memory"),
    ("4.開始確認", "step4_confirm"),
    ("4.最終確認", "step4_confirm"),
];

pub(super) const RENTAL_PICKER_TITLES: &[&str] = &[
    "レンタルサポート選択",
    "レンタルサポート",
    "レンタルメモリー選択",
    "レンタルメモリー",
    "サポートカード選択",
    "フレンド選択",
    "フレンドサポート",
];

pub(super) const RENTAL_PICKER_IN_PRODUCE_EXCLUSIONS: &[&str] = &[
    "スキルカード選択",
    "スキルカード獲得",
    "スキルカード強化",
    "スキルカード削除",
    "スキルカードチェンジ",
    "スキルカード購入",
    "受け取るスキルカード",
    "強化するスキルカード",
    "削除するスキルカード",
    "チェンジするスキルカード",
    "Pドリンク選択",
    "Pドリンク獲得",
    "Pドリンク所持上限",
    "相談を終了",
    "相談終了",
    "交換する",
];

pub(super) const POPUP_REWARD_MARKERS: &[&str] = &[
    "メモリー効果",
    "を強化しました",
    "を獲得しました",
    "が強化されました",
    "獲得Pポイント",
    "タップして次",
    "タップで次",
    "合格条件",
];

pub(super) const CARD_ACTION_ANNOUNCEMENT_MARKERS: &[&str] = &[
    "チェンジしました",
    "チェジしました",
    "チエンジしました",
    "を削除しました",
    "が削除されました",
    "を強化しました",
    "が強化されました",
    "を獲得しました",
];

pub(super) const CARD_CHANGE_TO_MARKERS: &[&str] = &[
    "にチェンジ",
    "にチェジ",
    "にチエンジ",
];

pub(super) const MEMORY_ABILITY_ROW_MARKERS: &[&str] = &[
    "センス専用",
    "ロジック専用",
    "アノマリー専用",
    "パラメータボーナス",
    "初期ボーカル",
    "初期ダンス",
    "初期ビジュアル",
    "初期Pポイント",
    "初期体力",
    "獲得スキルカード",
    "獲得可能スキルカード",
];

pub(super) const TAP_TO_NEXT_SUBSTRINGS: &[&str] = &[
    "TAPで次",
    "タップで次",
    "タップして次",
    "TAPTONEXT",
];

pub(super) const POST_PRODUCE_BANNER_MARKERS: &[&str] = &[
    "親愛度",
    "プロデューサーLv",
    "ミッション達成",
    "獲得報酬",
];

pub(super) const VICTORY_LIVE_CAMERA_MARKERS: &[&str] = &[
    "初期カメラ",
    "ライブ撮影中",
    "カメラ設定はライブ",
];

pub(super) const SUPPLY_GIFT_BANNER_MARKERS: &[&str] = &[
    "Pドリンク獲得",
    "スキルカード獲得",
    "Pアイテム獲得",
    "Pポイント獲得",
    "支給品",
    "受け取る",
    "タップ",
];

pub(super) const GIFT_REVEAL_BANNER_TITLES: &[&str] = &[
    "Pドリンク獲得",
    "スキルカード獲得",
    "Pアイテム獲得",
    "Pポイント獲得",
];

pub(super) const CONSULT_EXIT_CONFIRM_MARKERS: &[&str] = &[
    "相談終了確認",
    "相談を終了しますか",
    "相談を終了してよろしいですか",
    "特別指導終了確認",
    "特別指導を終了しますか",
    "特別指導を終了してよろしいですか",
];

pub(super) const MEMORY_REVEAL_ABILITY_CUES: &[&str] = &[
    "パラメータボーナス",
    "初期ボーカル",
    "初期ダンス",
    "初期ビジュアル",
    "初期Pポイント",
    "初期体力",
    "センス専用",
    "ロジック専用",
    "アノマリー専用",
    "レッスン開始",
    "試験開始",
    "の確率で",
    "メモリー",
    "MEMORY",
    "獲得スキルカード",
];

pub(super) const RESULT_TERMINAL_PHRASES: &[&str] = &["プロデュース終了", "プロデュース完了"];

pub(super) const GEN_MEM_MODAL_CANCEL_LABELS: &[&str] = &["キャンセル", "いいえ"];
pub(super) const GEN_MEM_MODAL_CONFIRM_LABELS: &[&str] = &[
    "購入",
    "購入する",
    "開始する",
    "破棄",
    "破棄する",
    "回復",
    "回復する",
    "交換",
    "交換する",
    "決定",
    "決定する",
    "はい",
    "OK",
    "実行",
    "実行する",
    "消費",
    "消費する",
    "削除",
    "削除する",
    "変換",
    "変換する",
];

// POLICY[OFFER-04] Proxy values for drink effects when exact ranking is unavailable.
pub(super) const OVERFLOW_EFFECT_WEIGHTS: &[(&str, f64)] = &[
    ("スキルカード使用数追加", 140.0),
    ("使用数追加", 130.0),
    ("パラメータ上昇量増加", 85.0),
    ("パラメータ上昇量", 80.0),
    ("アイドル固有", 75.0),
    ("手札に移動", 65.0),
    ("絶好調", 60.0),
    ("集中", 55.0),
    ("好印象", 55.0),
    ("やる気", 55.0),
    ("消費体力減少", 45.0),
    ("元気", 40.0),
    ("好調", 35.0),
    ("体力回復", 30.0),
    ("スコア", 30.0),
    ("ドロー", 25.0),
    ("カードを引く", 25.0),
];

pub(super) const SOLD_OUT_MARKERS: &[&str] = &["交換済", "交换済", "SOLDOUT", "SOLD", "売り切れ", "売切"];

pub(super) const PICKER_SKIP_EXACT: &[&str] = &["スキップ", "skip", "受け取らない", "獲得しない"];

pub(super) const EVENT_TOOLTIP_MARKERS: &[&str] = &["を選択して", "トラブル追加", "トラプル追加"];

pub(super) const WEEK_ACTION_WORDS: &[&str] = &[
    "ボーカルレッスン",
    "ダンスレッスン",
    "ビジュアルレッスン",
    "Vo.レッスン",
    "Da.レッスン",
    "Vi.レッスン",
    "Vo.レッス",
    "Da.レッス",
    "Vi.レッス",
    "SPレッスン",
    "レジェンドレッスン",
    "追い込みレッスン",
    "おいこみレッスン",
    "特別指導",
    "特别指導",
    "お出かけ",
    "おでかけ",
    "相談",
    "授業",
    "活動支給",
    "休む",
    "中間試験",
    "最終試験",
];


// ───────────────────────────── public portable types ─────────────────────────────

/// Canonical produce screen kind (`produce.SCREEN_TYPES`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ScreenKind {
    Danger,
    Lobby,
    ScenarioSelect,
    SetupWizard,
    SetupModal,
    PopupReward,
    WeekSchedule,
    CardPick,
    DrinkPick,
    Consult,
    UpgradePick,
    DeletePick,
    ChangePick,
    EventChoice,
    LessonOrExam,
    ExamRanking,
    Result,
    Unknown,
}

impl ScreenKind {
    pub const fn as_str(self) -> &'static str {
        match self {
            ScreenKind::Danger => "danger",
            ScreenKind::Lobby => "lobby",
            ScreenKind::ScenarioSelect => "scenario_select",
            ScreenKind::SetupWizard => "setup_wizard",
            ScreenKind::SetupModal => "setup_modal",
            ScreenKind::PopupReward => "popup_reward",
            ScreenKind::WeekSchedule => "week_schedule",
            ScreenKind::CardPick => "card_pick",
            ScreenKind::DrinkPick => "drink_pick",
            ScreenKind::Consult => "consult",
            ScreenKind::UpgradePick => "upgrade_pick",
            ScreenKind::DeletePick => "delete_pick",
            ScreenKind::ChangePick => "change_pick",
            ScreenKind::EventChoice => "event_choice",
            ScreenKind::LessonOrExam => "lesson_or_exam",
            ScreenKind::ExamRanking => "exam_ranking",
            ScreenKind::Result => "result",
            ScreenKind::Unknown => "unknown",
        }
    }
}

/// Portable UI target reference extracted from a [`SceneItem`] slice.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UiTarget {
    pub index: usize,
    pub text: String,
    pub kind: String,
    pub state: String,
    pub box_xywh: [f32; 4],
    pub point: [f64; 2],
}

impl UiTarget {
    pub fn from_item(index: usize, item: &SceneItem) -> Self {
        let bx = item.box_or_default();
        let [cx, cy] = item.centre();
        Self {
            index,
            text: item.text.clone(),
            kind: item.kind.clone(),
            state: item.state.clone(),
            box_xywh: bx,
            point: [round4(cx), round4(cy)],
        }
    }
}



/// Context flags passed to [`inspect_produce_screen`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct InspectOptions {
    #[serde(default)]
    pub post_produce: bool,
    #[serde(default)]
    pub in_consult: bool,
}

/// Structured screen classification with guardrail report, cues, and screen-specific metadata.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ScreenInfo {
    pub kind: ScreenKind,
    pub dangerous: bool,
    pub in_consult_shop: bool,
    pub danger: DangerReport,
    pub cues: Vec<String>,
    pub summary: String,
    pub setup_step: Option<String>,
    pub modal_title: Option<String>,
    pub acquired_item: Option<String>,
    pub acquired_card: Option<String>,
    pub supply_gift_target: Option<UiTarget>,
    pub is_produce_complete: bool,
    pub is_generated_memory_detail: bool,
    pub is_memory_photo_select: bool,
    pub lesson_clear_target: Option<f64>,
    pub lesson_perfect_target: Option<f64>,
    pub battle_turns_left: Option<i32>,
}

/// Parsed battle HUD fields (`lesson_or_exam`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct BattleHud {
    pub clear_score: Option<f64>,
    pub perfect_score: Option<f64>,
    pub turns_left: Option<i32>,
    pub rival_score: Option<i64>,
    pub is_lesson_cue: bool,
    pub is_exam_cue: bool,
    pub is_sp: bool,
}

/// One actionable weekly schedule option parsed from OCR boxes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ParsedWeekOption {
    pub kind: String,
    pub stat: Option<String>,
    pub sp: bool,
    pub label: String,
    pub box_xywh: [f32; 4],
    pub point: [f64; 2],
    pub element_index: usize,
    pub stamina_cost: Option<i32>,
    pub expected_gain: Option<f64>,
}

/// Optional Vo/Da/Vi stats parsed from the weekly HUD.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ParsedStats {
    pub vo: Option<i32>,
    pub da: Option<i32>,
    pub vi: Option<i32>,
}

/// Parsed weekly HUD stats and available schedule actions (`parse_week_status`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ParsedWeekStatus {
    pub week: Option<u32>,
    pub total_weeks: u32,
    pub midterm_week: u32,
    pub weeks_remaining: Option<u32>,
    pub weeks_to_exam: Option<u32>,
    pub phase: String,
    pub stamina: Option<i32>,
    pub max_stamina: Option<i32>,
    pub p_points: Option<i32>,
    pub stats: ParsedStats,
    pub next_is_oikomi: bool,
    pub next_is_exam: bool,
    pub options: Vec<ParsedWeekOption>,
}

/// One matched skill card or P-drink candidate on screen.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OfferCandidate {
    pub name: String,
    pub raw_text: String,
    pub match_score: f64,
    pub box_xywh: [f32; 4],
    pub point: [f64; 2],
    pub element_index: usize,
    pub price: Option<i32>,
    pub kind: String,
}

/// Parsed card pick screen (`parse_card_offers`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct CardOffers {
    pub candidates: Vec<OfferCandidate>,
    pub preview_candidates: Vec<OfferCandidate>,
    pub skip_el: Option<UiTarget>,
    pub confirm_el: Option<UiTarget>,
    pub reroll_el: Option<UiTarget>,
    pub recommended_el: Option<UiTarget>,
    pub selected_name: Option<String>,
    pub is_select_acquire: bool,
    pub can_skip: bool,
    pub has_confirm: bool,
    pub confirm_enabled: bool,
    pub has_reroll: bool,
    /// Rerolls remaining read from an `あとN回` label on/near the `再抽選` button
    /// (`Some(0)` when the button is dimmed). `None` when no count is visible.
    #[serde(default)]
    pub rerolls_left: Option<u32>,
    pub has_recommended: bool,
}

/// One row of the 4-row `Pドリンク所持上限` overflow modal.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OverflowDrinkRow {
    pub index: usize,
    pub section: String,
    pub text: String,
    pub point: [f64; 2],
    pub selected: bool,
    pub drink_name: Option<String>,
}

/// Parsed P-drink / P-item pick or overflow screen (`parse_drink_offers`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct DrinkOffers {
    pub candidates: Vec<OfferCandidate>,
    pub skip_el: Option<UiTarget>,
    pub confirm_el: Option<UiTarget>,
    pub replace_els: Vec<UiTarget>,
    pub slot_count: usize,
    pub is_pitem: bool,
    pub selected_name: Option<String>,
    pub is_overflow: bool,
    pub overflow_rows: Vec<OverflowDrinkRow>,
    pub remaining_select: Option<i32>,
    pub receive_blocked_by_cap: bool,
    pub can_skip: bool,
    pub has_confirm: bool,
    pub confirm_enabled: bool,
    pub replace_slots: usize,
}

/// Shared structured parser result for `upgrade_pick`, `delete_pick`, and `change_pick`.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct DeckPicker {
    pub kind: String,
    pub candidates: Vec<OfferCandidate>,
    pub selectable_candidates: Vec<OfferCandidate>,
    pub trouble_candidates: Vec<String>,
    pub selected_name: Option<String>,
    pub selected_base_name: Option<String>,
    pub confirm_el: Option<UiTarget>,
    pub confirm_enabled: bool,
    pub skip_el: Option<UiTarget>,
    pub cancel_el: Option<UiTarget>,
    pub can_skip: bool,
    pub has_confirm: bool,
    pub is_confirm_modal: bool,
}

/// Parsed customization option row on the `特別指導` 3-option picker sub-screen.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct CustomOptionRow {
    pub text: String,
    pub cost: Option<i32>,
    pub dimmed: bool,
    pub selected: bool,
    pub box_xywh: [f32; 4],
    pub point: [f64; 2],
    pub element_index: usize,
    pub state: String,
}

/// Parsed in-produce 相談 / 特別指導 shop screen (`parse_consult_shop`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ConsultShop {
    pub p_points: Option<i32>,
    pub cards: Vec<OfferCandidate>,
    pub drinks: Vec<OfferCandidate>,
    pub custom_options: Vec<CustomOptionRow>,
    pub upgrade_el: Option<UiTarget>,
    pub delete_el: Option<UiTarget>,
    pub exchange_el: Option<UiTarget>,
    pub customize_el: Option<UiTarget>,
    pub exit_el: Option<UiTarget>,
    pub cancel_el: Option<UiTarget>,
    pub confirm_el: Option<UiTarget>,
    pub upgrade_cost: Option<i32>,
    pub delete_cost: Option<i32>,
    pub selected_name: Option<String>,
    pub is_exchange_confirm: bool,
    pub is_customize_confirm: bool,
    pub is_exit_confirm: bool,
    pub is_tokubetsu_shido: bool,
    pub is_custom_picker: bool,
    pub can_upgrade: bool,
    pub can_delete: bool,
    pub can_exchange: bool,
    pub can_customize: bool,
    pub can_exit: bool,
    pub has_confirm: bool,
    pub confirm_enabled: bool,
}

/// Parsed event choice / dialogue screen (`parse_event_choices`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct EventChoices {
    pub choices: Vec<UiTarget>,
    pub selected_choice: Option<UiTarget>,
    pub selected_index: Option<usize>,
    pub ambiguous_selection: bool,
    pub choice_tooltips: BTreeMap<usize, String>,
    pub tooltip_text: Option<String>,
    pub skip_el: Option<UiTarget>,
    pub fast_forward_el: Option<UiTarget>,
    pub advance_el: Option<UiTarget>,
    pub has_skip: bool,
    pub has_fast_forward: bool,
    pub has_advance: bool,
}

/// Parsed post-produce result / memory screen (`parse_result_screen`).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ResultScreen {
    pub rank: Option<String>,
    pub score: Option<i64>,
    pub memory_generated: bool,
    pub is_produce_complete: bool,
    pub is_generated_memory_detail: bool,
    pub is_memory_photo_select: bool,
    pub is_memory_generate: bool,
    pub is_memory_reveal: bool,
    pub is_terminal_text: bool,
    pub done_el: Option<UiTarget>,
}
