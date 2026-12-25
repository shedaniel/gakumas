//! Pure, portable OCR-box → structured-screen classification and parsing for
//! 定期公演『初』 レジェンド produce runs (`gk-produce::screen`).
//!
//! Zero Python dependencies and zero external regex crates — reuses [`crate::guard::SceneItem`]
//! and [`crate::guard::classify_danger`] directly so desktop PyO3 (`gk-py`) and future
//! untethered Android advisors (JNI / UniFFI) share a single screen representation.

use std::collections::{BTreeMap, HashMap, HashSet};

use gk_rules::{Card, CardType, Drink, ItemRule, RuleAliases};
use serde::{Deserialize, Serialize};

use crate::guard::{
    DangerReport, SceneItem, classify_danger, compose_dakuten, compose_handakuten, fix_ocr_char,
    halfwidth_kana_to_full, is_bare_home_scene, norm_guard_text,
};
use gk_produce::master::{LEGEND_MIDTERM_WEEK, LEGEND_TOTAL_WEEKS, ProduceMaster, sequence_matcher_ratio};
use gk_produce::pick::DEFAULT_MAX_DRINK_SLOTS;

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

const DEFAULT_FIND_KINDS: &[&str] = &["icon", "button", "text"];
const BUTTON_TEXT_ICON_KINDS: &[&str] = &["button", "text", "icon"];
const BUTTON_TEXT_KINDS: &[&str] = &["button", "text"];
const BUTTON_ONLY_KINDS: &[&str] = &["button"];

const UI_NOISE_EXACT_RAW: &[&str] = &[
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

const EFFECT_LINE_MARKERS: &[&str] = &[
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

const RANK_TOKEN_EXACT: &[&str] = &[
    "F", "F+", "E", "E+", "D", "D+", "C", "C+", "B", "B+", "A", "A+", "S", "S+", "SS", "SS+",
];

const WEEK_NON_ACTION_MARKERS: &[&str] = &[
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

const PITEM_POPUP_TRIGGER_PHRASES: &[&str] = &[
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

const TROUBLE_CARD_NAMES: &[&str] = &[
    "眠気",
    "トラブル",
    "ハプニング",
    "緊張",
    "疲労",
    "困惑",
    "怠惰",
    "スランプ",
];

const CARD_POPUP_EFFECT_PHRASES: &[&str] = &[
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

const SETUP_MODAL_TITLES: &[&str] = &[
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

const TURN_END_MODAL_TITLES: &[&str] = &["ターン終了", "夕ーン終了"];
const TURN_END_CONFIRM_PHRASES: &[&str] = &[
    "本当にターン終了しますか",
    "まだスキルカードを使用",
];
const RETRY_CONFIRM_MODAL_TITLE: &str = "再挑戦確認";
const MEMORY_PHOTO_SAVE_MODAL_TITLE: &str = "メモリーフォト保存確認";
const MEMORY_PHOTO_SAVE_PHRASES: &[&str] = &[
    "フォトをメモリーとして保存",
    "選択したフォトをメモリー",
];
const FOLLOW_CONFIRM_MODAL_TITLE: &str = "フォロー確認";
const FOLLOW_CONFIRM_PHRASES: &[&str] = &[
    "フォローしますか",
    "フォロ-しますか",
];
const FULL_HP_RECOVERY_MODAL_TITLE: &str = "体力最大回復確認";
const FULL_HP_RECOVERY_MODAL_DISQUALIFIERS: &[&str] = &[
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

const SETUP_WIZARD_STEPS: &[(&str, &str)] = &[
    ("1.アイドル選択", "step1_idol"),
    ("2.サポート選択", "step2_support"),
    ("3.メモリー選択", "step3_memory"),
    ("4.開始確認", "step4_confirm"),
    ("4.最終確認", "step4_confirm"),
];

const RENTAL_PICKER_TITLES: &[&str] = &[
    "レンタルサポート選択",
    "レンタルサポート",
    "レンタルメモリー選択",
    "レンタルメモリー",
    "サポートカード選択",
    "フレンド選択",
    "フレンドサポート",
];

const RENTAL_PICKER_IN_PRODUCE_EXCLUSIONS: &[&str] = &[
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

const POPUP_REWARD_MARKERS: &[&str] = &[
    "メモリー効果",
    "を強化しました",
    "を獲得しました",
    "が強化されました",
    "獲得Pポイント",
    "タップして次",
    "タップで次",
    "合格条件",
];

const CARD_ACTION_ANNOUNCEMENT_MARKERS: &[&str] = &[
    "チェンジしました",
    "チェジしました",
    "チエンジしました",
    "を削除しました",
    "が削除されました",
    "を強化しました",
    "が強化されました",
    "を獲得しました",
];

const CARD_CHANGE_TO_MARKERS: &[&str] = &[
    "にチェンジ",
    "にチェジ",
    "にチエンジ",
];

const MEMORY_ABILITY_ROW_MARKERS: &[&str] = &[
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

const TAP_TO_NEXT_SUBSTRINGS: &[&str] = &[
    "TAPで次",
    "タップで次",
    "タップして次",
    "TAPTONEXT",
];

const POST_PRODUCE_BANNER_MARKERS: &[&str] = &[
    "親愛度",
    "プロデューサーLv",
    "ミッション達成",
    "獲得報酬",
];

const VICTORY_LIVE_CAMERA_MARKERS: &[&str] = &[
    "初期カメラ",
    "ライブ撮影中",
    "カメラ設定はライブ",
];

const SUPPLY_GIFT_BANNER_MARKERS: &[&str] = &[
    "Pドリンク獲得",
    "スキルカード獲得",
    "Pアイテム獲得",
    "Pポイント獲得",
    "支給品",
    "受け取る",
    "タップ",
];

const GIFT_REVEAL_BANNER_TITLES: &[&str] = &[
    "Pドリンク獲得",
    "スキルカード獲得",
    "Pアイテム獲得",
    "Pポイント獲得",
];

const CONSULT_EXIT_CONFIRM_MARKERS: &[&str] = &[
    "相談終了確認",
    "相談を終了しますか",
    "相談を終了してよろしいですか",
    "特別指導終了確認",
    "特別指導を終了しますか",
    "特別指導を終了してよろしいですか",
];

const MEMORY_REVEAL_ABILITY_CUES: &[&str] = &[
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

const RESULT_TERMINAL_PHRASES: &[&str] = &["プロデュース終了", "プロデュース完了"];

const GEN_MEM_MODAL_CANCEL_LABELS: &[&str] = &["キャンセル", "いいえ"];
const GEN_MEM_MODAL_CONFIRM_LABELS: &[&str] = &[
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
const OVERFLOW_EFFECT_WEIGHTS: &[(&str, f64)] = &[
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

const SOLD_OUT_MARKERS: &[&str] = &["交換済", "交换済", "SOLDOUT", "SOLD", "売り切れ", "売切"];

const PICKER_SKIP_EXACT: &[&str] = &["スキップ", "skip", "受け取らない", "獲得しない"];

const EVENT_TOOLTIP_MARKERS: &[&str] = &["を選択して", "トラブル追加", "トラプル追加"];

const WEEK_ACTION_WORDS: &[&str] = &[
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

/// Normalized `source_text` entry used for joint `(OCR name + OCR description)` DB matching.
#[derive(Debug, Clone, Default)]
struct DescEntry {
    norm: String,
    nums: Vec<String>,
    bigrams: Vec<(char, char)>,
}

const DESC_EFFECT_MARKERS: &[&str] = &[
    "パラメータ",
    "スコア",
    "体力",
    "元気",
    "好印象",
    "集中",
    "やる気",
    "好調",
    "絶好調",
    "全力",
    "ターン",
    "重複不可",
    "レッスン",
    "試験",
    "オーディション",
    "使用",
    "手札",
    "山札",
    "捨札",
    "除外",
    "生成",
    "引く",
    "%",
    "％",
    "消費",
    "上昇",
    "増加",
    "回復",
    "強化",
    "削除",
    "チェンジ",
    "開始時",
    "終了時",
    "選択時",
    "移動",
    "指針",
    "温存",
    "強気",
    "熱意",
    "低下",
    "軽減",
    "無効",
    "ランダム",
    "スキルカード",
    "Pポイント",
    "ほしのきらめき",
    "ドリンク",
    "アイテム",
    "営業",
    "授業",
    "お出かけ",
];

fn looks_like_effect_desc(text: &str) -> bool {
    let ct = clean_text(text);
    if ct.chars().count() < 3 {
        return false;
    }
    if is_ui_noise_exact(&ct) {
        return false;
    }
    DESC_EFFECT_MARKERS.iter().any(|&m| ct.contains(m))
}

fn norm_desc_text(text: &str) -> String {
    let mut s = clean_text(text);
    s = s.replace("試験・ステージ", "レッスン");
    s = s.replace("スコア", "パラメータ");
    // Strip card-flag phrases that appear in OCR but are stored as flags (not source_text) in cards.json.
    for pat in ["レッスン中1回", "レッスン中2回", "重複不可"] {
        s = s.replace(pat, "");
    }
    let chars: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    for (i, &c) in chars.iter().enumerate() {
        let is_decimal_dot = c == '.'
            && i > 0
            && i + 1 < chars.len()
            && chars[i - 1].is_ascii_digit()
            && chars[i + 1].is_ascii_digit();
        if is_decimal_dot {
            out.push(c);
            continue;
        }
        if c.is_whitespace()
            || matches!(
                c,
                '、' | '。'
                    | ','
                    | '.'
                    | '・'
                    | '（'
                    | '）'
                    | '('
                    | ')'
                    | '「'
                    | '」'
                    | '『'
                    | '』'
                    | '：'
                    | ':'
                    | '！'
                    | '!'
                    | '？'
                    | '?'
                    | '['
                    | ']'
                    | '【'
                    | '】'
                    | '…'
                    | '　'
            )
        {
            continue;
        }
        out.push(c);
    }
    out
}

fn extract_desc_nums(norm: &str) -> Vec<String> {
    let chars: Vec<char> = norm.chars().collect();
    let mut nums = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_ascii_digit() {
            let start = i;
            i += 1;
            while i < chars.len()
                && (chars[i].is_ascii_digit()
                    || (chars[i] == '.'
                        && i + 1 < chars.len()
                        && chars[i + 1].is_ascii_digit()))
            {
                i += 1;
            }
            nums.push(chars[start..i].iter().collect());
        } else {
            i += 1;
        }
    }
    nums
}

fn sorted_bigrams(s: &str) -> Vec<(char, char)> {
    let chars: Vec<char> = s.chars().collect();
    if chars.len() < 2 {
        return Vec::new();
    }
    let mut out: Vec<(char, char)> = chars.windows(2).map(|w| (w[0], w[1])).collect();
    out.sort_unstable();
    out
}

fn bigram_dice(a: &[(char, char)], b: &[(char, char)]) -> f64 {
    if a.is_empty() || b.is_empty() {
        return 0.0;
    }
    let (mut i, mut j, mut common) = (0usize, 0usize, 0usize);
    while i < a.len() && j < b.len() {
        match a[i].cmp(&b[j]) {
            std::cmp::Ordering::Equal => {
                common += 1;
                i += 1;
                j += 1;
            }
            std::cmp::Ordering::Less => i += 1,
            std::cmp::Ordering::Greater => j += 1,
        }
    }
    (2.0 * common as f64) / ((a.len() + b.len()) as f64)
}

fn num_overlap_ratio(a: &[String], b: &[String]) -> f64 {
    if a.is_empty() || b.is_empty() {
        return 0.0;
    }
    let m = a.len();
    let n = b.len();
    let mut prev = vec![0usize; n + 1];
    let mut curr = vec![0usize; n + 1];
    for x in a {
        for (j, y) in b.iter().enumerate() {
            curr[j + 1] = if x == y {
                prev[j] + 1
            } else {
                prev[j + 1].max(curr[j])
            };
        }
        std::mem::swap(&mut prev, &mut curr);
    }
    let lcs = prev[n];
    (2.0 * lcs as f64) / ((m + n) as f64)
}

impl DescEntry {
    fn from_text(text: &str) -> Option<Self> {
        let norm = norm_desc_text(text);
        if norm.chars().count() < 2 {
            return None;
        }
        let nums = extract_desc_nums(&norm);
        let bigrams = sorted_bigrams(&norm);
        Some(Self {
            norm,
            nums,
            bigrams,
        })
    }

    fn from_lines(lines: &[String]) -> Option<Self> {
        if lines.is_empty() {
            return None;
        }
        Self::from_text(&lines.join(""))
    }
}

fn desc_similarity(ocr: &DescEntry, db: &DescEntry) -> f64 {
    if ocr.norm.chars().count() < 4 || db.norm.is_empty() {
        return 0.0;
    }
    let dice = bigram_dice(&ocr.bigrams, &db.bigrams);
    let seq = sequence_matcher_ratio(&ocr.norm, &db.norm);
    let text_sim = 0.55 * dice + 0.45 * seq;
    if !ocr.nums.is_empty() && !db.nums.is_empty() {
        let n_sim = num_overlap_ratio(&ocr.nums, &db.nums);
        0.76 * text_sim + 0.24 * n_sim
    } else {
        text_sim
    }
}

/// Optional catalogue of known card, P-drink, and P-item names plus metadata
/// (rarities, trouble-card flags, and `source_text` descriptions) used for fuzzy OCR matching.
#[derive(Debug, Clone, Default)]
pub struct ScreenCatalog {
    card_entries: Vec<(String, String)>,
    drink_entries: Vec<(String, String)>,
    item_entries: Vec<(String, String)>,
    card_descs: HashMap<String, DescEntry>,
    drink_descs: HashMap<String, DescEntry>,
    item_descs: HashMap<String, DescEntry>,
    trouble_cards: HashSet<String>,
    card_rarities: HashMap<String, String>,
    drink_rarities: HashMap<String, String>,
}

impl ScreenCatalog {
    /// Build a [`ScreenCatalog`] directly from loaded `gk-rules` tables.
    pub fn from_rules(
        cards: &BTreeMap<String, Card>,
        drinks: &BTreeMap<String, Drink>,
        items: &BTreeMap<String, ItemRule>,
    ) -> Self {
        let card_names: Vec<String> = cards.keys().cloned().collect();
        let drink_names: Vec<String> = drinks.keys().cloned().collect();
        let item_names: Vec<String> = items.keys().cloned().collect();
        let mut cat = Self::from_names(&card_names, &drink_names, &item_names);
        for (name, card) in cards {
            if card.card_type == CardType::Trouble {
                cat.trouble_cards.insert(name.clone());
                cat.trouble_cards
                    .insert(base_card_name(name).to_string());
            }
            if !card.rarity.is_empty() {
                cat.card_rarities
                    .insert(name.clone(), card.rarity.to_uppercase());
            }
            if let Some(desc) = DescEntry::from_lines(card.source_text()) {
                cat.card_descs.insert(name.clone(), desc);
            }
        }
        for (name, drink) in drinks {
            if !drink.rarity.is_empty() {
                cat.drink_rarities
                    .insert(name.clone(), drink.rarity.to_uppercase());
            }
            if let Some(desc) = DescEntry::from_lines(drink.source_text()) {
                cat.drink_descs.insert(name.clone(), desc);
            }
        }
        for (name, item) in items {
            if let Some(desc) = DescEntry::from_lines(&item.source_text) {
                cat.item_descs.insert(name.clone(), desc);
            }
        }
        cat
    }

    /// Build a [`ScreenCatalog`] from plain name slices (useful in tests or lightweight clients).
    pub fn from_names(
        card_names: &[String],
        drink_names: &[String],
        item_names: &[String],
    ) -> Self {
        let card_entries: Vec<(String, String)> = card_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();

        // Deduplicate OCR-alias drink entries (`アイスコーヒ一` vs `アイスコーヒー`), preferring katakana `ー`.
        let mut drink_by_key: HashMap<String, usize> = HashMap::new();
        let mut dedup_drinks: Vec<(String, String)> = Vec::new();
        for name in drink_names {
            let key = name_key(name, false);
            if let Some(&idx) = drink_by_key.get(&key) {
                let prev = &dedup_drinks[idx].0;
                if prev.contains('一') && !name.contains('一') {
                    dedup_drinks[idx].0 = name.clone();
                }
            } else {
                let idx = dedup_drinks.len();
                drink_by_key.insert(key.clone(), idx);
                dedup_drinks.push((name.clone(), key));
            }
        }

        let item_entries: Vec<(String, String)> = item_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();

        Self {
            card_entries,
            drink_entries: dedup_drinks,
            item_entries,
            card_descs: HashMap::new(),
            drink_descs: HashMap::new(),
            item_descs: HashMap::new(),
            trouble_cards: HashSet::new(),
            card_rarities: HashMap::new(),
            drink_rarities: HashMap::new(),
        }
    }

    pub fn with_card_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.card_descs.insert(name, d);
            }
        }
        self
    }

    pub fn with_drink_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.drink_descs.insert(name, d);
            }
        }
        self
    }

    pub fn with_item_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.item_descs.insert(name, d);
            }
        }
        self
    }

    /// Make every matched name the canonical (master) spelling: an OCR-alias key of the rule DB
    /// (`POW!`, `ハッピー♪ +`, `步`) still matches what the screen shows, but the catalogue returns the
    /// name it is an alias of (`POW！`, `ハッピー♪+`, `一歩`), the one spelling produce state, battle specs
    /// and the resolver use.
    pub fn with_aliases(mut self, aliases: &RuleAliases) -> Self {
        for (name, _) in &mut self.card_entries {
            if let Some(c) = aliases.cards.get(name.as_str()) {
                *name = c.clone();
            }
        }
        for (name, _) in &mut self.drink_entries {
            if let Some(c) = aliases.drinks.get(name.as_str()) {
                *name = c.clone();
            }
        }
        for (name, _) in &mut self.item_entries {
            if let Some(c) = aliases.items.get(name.as_str()) {
                *name = c.clone();
            }
        }
        self
    }

    pub fn with_card_names(mut self, card_names: &[String]) -> Self {
        self.card_entries = card_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();
        self
    }

    pub fn with_drink_names(mut self, drink_names: &[String]) -> Self {
        let other = Self::from_names(&[], drink_names, &[]);
        self.drink_entries = other.drink_entries;
        self
    }

    pub fn with_item_names(mut self, item_names: &[String]) -> Self {
        self.item_entries = item_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();
        self
    }

    /// Match an OCR'd card name against this catalogue (as the pickers do).
    pub fn match_card(&self, text: &str, min_score: f64) -> Option<(String, f64)> {
        match_catalogue_name(text, &self.card_entries, min_score)
    }

    pub fn card_rarity(&self, name: &str) -> &str {
        self.card_rarities
            .get(name)
            .map(|s| s.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("SR")
    }

    pub fn drink_rarity(&self, name: &str) -> &str {
        self.drink_rarities
            .get(name)
            .map(|s| s.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("SR")
    }

    pub fn is_trouble_card(&self, name: &str) -> bool {
        let base = base_card_name(name);
        if base.is_empty() {
            return false;
        }
        if TROUBLE_CARD_NAMES.contains(&base) {
            return true;
        }
        self.trouble_cards.contains(base) || self.trouble_cards.contains(name)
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

// ───────────────────────────── rounding & text helpers ─────────────────────────────

#[inline]
fn round2(v: f64) -> f64 {
    (v * 100.0).round_ties_even() / 100.0
}

#[inline]
fn round3(v: f64) -> f64 {
    (v * 1_000.0).round_ties_even() / 1_000.0
}

#[inline]
fn round4(v: f64) -> f64 {
    (v * 10_000.0).round_ties_even() / 10_000.0
}

/// Normalize OCR text matching Python `produce._clean` = `norm(fix_ocr(text))`.
pub fn clean_text(text: &str) -> String {
    norm_guard_text(text)
}

/// Normalize scene text matching Python `scene.norm(text)` (NFKC + `OCR_FIXES`, strip spaces, no `KATA_TA`).
pub fn norm_scene_text(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        let mapped = match c {
            '\u{FF01}'..='\u{FF5E}' => char::from_u32((c as u32) - 0xFEE0).unwrap_or(c),
            ' ' | '\u{3000}' | '\u{00A0}' => continue,
            '\u{FFE0}' => '¢',
            '\u{FFE1}' => '£',
            '\u{FFE2}' => '¬',
            '\u{FFE3}' => '¯',
            '\u{FFE4}' => '¦',
            '\u{FFE5}' => '¥',
            '\u{FFE6}' => '₩',
            '\u{FF9E}' | '\u{3099}' => {
                if let Some(prev) = out.chars().next_back() {
                    if let Some(comp) = compose_dakuten(prev) {
                        out.pop();
                        out.push(comp);
                        continue;
                    }
                }
                '゛'
            }
            '\u{FF9F}' | '\u{309A}' => {
                if let Some(prev) = out.chars().next_back() {
                    if let Some(comp) = compose_handakuten(prev) {
                        out.pop();
                        out.push(comp);
                        continue;
                    }
                }
                '゜'
            }
            _ => {
                if let Some(fk) = halfwidth_kana_to_full(c) {
                    fk
                } else {
                    fix_ocr_char(c)
                }
            }
        };
        let fixed = fix_ocr_char(mapped);
        if fixed != ' ' {
            out.push(fixed);
        }
    }
    out
}

/// Canonical comparison key matching Python `road.name_key(text)`.
pub fn name_key(text: &str, apply_fix_ocr: bool) -> String {
    let base = if apply_fix_ocr {
        clean_text(text)
    } else {
        norm_scene_text(text)
    };
    let upper = base.replace('！', "!").replace('＋', "+").to_uppercase();
    let chars: Vec<char> = upper.chars().collect();
    let mut out = String::with_capacity(upper.len());
    for (i, &c) in chars.iter().enumerate() {
        if matches!(c, '一' | '—' | '―' | '−')
            && i > 0
            && ('\u{30A1}'..='\u{30F6}').contains(&chars[i - 1])
        {
            out.push('ー');
        } else {
            out.push(c);
        }
    }
    out
}

/// OCR-tolerant substring/similarity check matching `gk.agent.scene.like(text, word)`.
pub fn like_text(text: &str, word: &str) -> bool {
    let t = norm_scene_text(text);
    let w = norm_scene_text(word);
    !t.is_empty() && (t.contains(&w) || sequence_matcher_ratio(&t, &w) >= 0.7)
}

fn ascii_digits(s: &str) -> String {
    norm_scene_text(s)
        .chars()
        .filter(|c| c.is_ascii_digit())
        .collect()
}

fn char_edit_distance(a: &[char], b: &[char]) -> usize {
    let m = b.len();
    let mut prev: Vec<usize> = (0..=m).collect();
    let mut cur = vec![0; m + 1];
    for &ca in a {
        cur[0] = prev[0] + 1;
        for (j, &cb) in b.iter().enumerate() {
            let cost = usize::from(ca != cb);
            cur[j + 1] = (prev[j + 1] + 1).min(cur[j] + 1).min(prev[j] + cost);
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    prev[m]
}

/// Digit-strict OCR similarity over [`gk_produce::resolve::fold_key`], keeping `< 5`-char labels exact.
pub fn ocr_similar(a: &str, b: &str) -> bool {
    if ascii_digits(a) != ascii_digits(b) {
        return false;
    }
    let fa = gk_produce::resolve::fold_key(a);
    let fb = gk_produce::resolve::fold_key(b);
    if fa.is_empty() || fb.is_empty() {
        return false;
    }
    if fa == fb {
        return true;
    }
    let ac: Vec<char> = fa.chars().collect();
    let bc: Vec<char> = fb.chars().collect();
    let min_len = ac.len().min(bc.len());
    let max_len = ac.len().max(bc.len());
    if max_len < 5 || min_len < 4 {
        return false;
    }
    let d = char_edit_distance(&ac, &bc);
    (max_len <= 8 && d <= 1) || (max_len >= 9 && d <= 2 && sequence_matcher_ratio(&fa, &fb) >= 0.80)
}

/// Digit-strict 1-edit tolerance for whole `>= 4`-char UI tile labels over [`gk_produce::resolve::fold_key`].
pub fn ocr_close_label(text: &str, expected: &str) -> bool {
    if ascii_digits(text) != ascii_digits(expected) {
        return false;
    }
    let ft = gk_produce::resolve::fold_key(text);
    let fe = gk_produce::resolve::fold_key(expected);
    if ft.is_empty() || fe.is_empty() {
        return false;
    }
    if ft == fe {
        return true;
    }
    let tc: Vec<char> = ft.chars().collect();
    let ec: Vec<char> = fe.chars().collect();
    ec.len() >= 4 && tc.len().abs_diff(ec.len()) <= 1 && char_edit_distance(&tc, &ec) <= 1
}

/// Strip trailing upgrade `+` / `＋` markers for tile-vs-preview card matching.
pub fn base_card_name(name: &str) -> &str {
    name.trim().trim_end_matches(&['+', '＋'][..]).trim()
}

/// Return true if `name` refers to a Trouble card (`眠気`, etc. or `CardType::Trouble`).
pub fn is_trouble_card(name: &str, catalog: &ScreenCatalog) -> bool {
    catalog.is_trouble_card(name)
}

fn find_el(items: &[SceneItem], word: &str, kinds: &[&str]) -> Option<usize> {
    let target = norm_scene_text(word);
    let mut first: Option<usize> = None;
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        if like_text(&e.text, word) {
            if norm_scene_text(&e.text) == target {
                return Some(i);
            }
            if first.is_none() {
                first = Some(i);
            }
        }
    }
    first
}

fn find_any(items: &[SceneItem], words: &[&str], kinds: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &w in words {
        if let Some(idx) = find_el(items, w, kinds) {
            return Some(idx);
        }
    }
    None
}

fn find_exact_or_contains(items: &[SceneItem], words: &[&str], kinds: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    None
}

/// Find the active consult / 特別指導 exit button, never matching dimmed `…終了確認` modal headers.
///
/// Falls back to a dimmed bottom-right footer button (`cx >= 0.65 && cy >= 0.78`, e.g. `×終了`
/// behind a post-purchase item-acquired overlay scrim on Android) when no active exit button is
/// present, still excluding `…終了確認` modal headers.
pub fn find_consult_exit(items: &[SceneItem], words: &[&str]) -> Option<UiTarget> {
    find_consult_exit_idx(items, words).map(|i| UiTarget::from_item(i, &items[i]))
}

fn find_consult_exit_idx(items: &[SceneItem], words: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    let eligible: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            BUTTON_TEXT_ICON_KINDS.contains(&e.kind.as_str())
                && e.state != "dim"
                && !clean_text(&e.text).contains("終了確認")
        })
        .map(|(i, _)| i)
        .collect();
    for &i in &eligible {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &i in &eligible {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    // Fallback: bottom-right consult footer `×終了` / `終了` button that is temporarily dimmed
    // (e.g. behind a post-purchase drink/card reveal scrim or low-contrast Android pill).
    let dimmed_footer: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let [cx, cy] = e.centre();
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.state == "dim"
                && cx >= 0.65
                && cy >= 0.78
                && !ct.contains("終了確認")
                && ct.chars().count() <= 10
        })
        .map(|(i, _)| i)
        .collect();
    for &i in &dimmed_footer {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &i in &dimmed_footer {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    None
}

/// Return an explicit reward/gift banner element in the main body (`0.25 <= cy <= 0.80`).
///
/// Never matches top-left header pills (`cy < 0.15`) or negative labels like `受け取らない`.
pub fn find_supply_gift_target(items: &[SceneItem]) -> Option<UiTarget> {
    let candidates: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "button" | "text" | "icon" | "tile")
                && e.state != "dim"
                && (0.25..=0.80).contains(&cy)
                && !clean_text(&e.text).contains("受け取らない")
        })
        .collect();
    for &marker in SUPPLY_GIFT_BANNER_MARKERS {
        let cm = clean_text(marker);
        for &(i, e) in &candidates {
            if clean_text(&e.text) == cm {
                return Some(UiTarget::from_item(i, e));
            }
        }
    }
    for &marker in SUPPLY_GIFT_BANNER_MARKERS {
        let cm = clean_text(marker);
        for &(i, e) in &candidates {
            if clean_text(&e.text).contains(&cm) {
                return Some(UiTarget::from_item(i, e));
            }
        }
    }
    None
}

fn is_oshigoto_subscreen_view(items: &[SceneItem]) -> bool {
    let has_oshigoto_header = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        let b = e.box_or_default();
        (cy < 0.10 || (b[1] as f64) < 0.10) && cx < 0.45 && clean_text(&e.text).contains("お仕事")
    });
    if !has_oshigoto_header {
        return false;
    }
    items.iter().any(|e| {
        let cy = e.centre()[1];
        let b = e.box_or_default();
        if cy < 0.85 && (b[1] as f64) < 0.85 {
            return false;
        }
        let low = clean_text(&e.text).to_lowercase();
        matches!(low.as_str(), "home" | "back" | "ホーム" | "戻る")
    })
}

fn all_clean_texts(items: &[SceneItem]) -> Vec<String> {
    items
        .iter()
        .map(|e| clean_text(&e.text))
        .filter(|s| !s.is_empty())
        .collect()
}

fn is_home_view(items: &[SceneItem]) -> bool {
    if items.iter().any(|e| e.kind == "dialog") {
        return false;
    }
    find_el(items, "プロデュース", DEFAULT_FIND_KINDS).is_some()
        && (find_el(items, "ミッション", DEFAULT_FIND_KINDS).is_some()
            || find_el(items, "プレゼント", DEFAULT_FIND_KINDS).is_some())
}

fn is_battle_skip_control(item: &SceneItem) -> bool {
    let up = clean_text(&item.text).to_uppercase();
    let trimmed = up.trim();
    if trimmed.is_empty() || trimmed.chars().count() > 8 {
        return false;
    }
    let [cx, cy] = item.centre();
    if !(cx >= 0.70 && (0.45..=0.80).contains(&cy)) {
        return false;
    }
    let first = trimmed.split_whitespace().next().unwrap_or("");
    matches!(trimmed, "SKIP" | "スキップ")
        || matches!(first, "SKIP" | "スキップ")
        || (trimmed.starts_with("SKIP") && trimmed.chars().count() <= 6)
}

fn road_in_battle(items: &[SceneItem]) -> bool {
    let text: String = items.iter().map(|e| norm_scene_text(&e.text)).collect();
    let has_skip = items.iter().any(is_battle_skip_control)
        || find_el(items, "SKIP", DEFAULT_FIND_KINDS).is_some();
    has_skip
        && (text.contains("残りター")
            || text.contains("残り夕")
            || text.contains("残ター")
            || text.contains("残夕")
            || has_battle_rank_re(&text))
}

// ───────────────────────────── pure-Rust pattern matchers ─────────────────────────────

fn is_pure_int(s: &str, min_digits: usize, max_digits: usize) -> bool {
    let len = s.len();
    len >= min_digits && len <= max_digits && s.bytes().all(|b| b.is_ascii_digit())
}

/// Matches `\d(st|nd|rd|th)` (case-insensitive).
fn has_battle_rank_re(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.len() < 3 {
        return false;
    }
    for i in 0..bytes.len() - 2 {
        if bytes[i].is_ascii_digit() {
            let a = bytes[i + 1].to_ascii_lowercase();
            let b = bytes[i + 2].to_ascii_lowercase();
            if matches!((a, b), (b's', b't') | (b'n', b'd') | (b'r', b'd') | (b't', b'h')) {
                return true;
            }
        }
    }
    false
}

/// Matches `\d[\d,]*\s*Pt` (case-insensitive).
fn has_pt_score_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        let mut j = i + 1;
        while j < n && (chars[j].is_ascii_digit() || chars[j] == ',') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j + 1 < n
            && chars[j].eq_ignore_ascii_case(&'p')
            && chars[j + 1].eq_ignore_ascii_case(&'t')
        {
            return true;
        }
    }
    false
}

/// Matches `(?:CLEAR|PERFECT)\s*.{0,2}で` (case-insensitive).
fn has_top_hud_lesson_target_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let kw_len = if starts_with_ascii_ci(&chars, i, "CLEAR") {
            5
        } else if starts_with_ascii_ci(&chars, i, "PERFECT") {
            7
        } else {
            continue;
        };
        let mut j = i + kw_len;
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        for skip in 0..=2 {
            if j + skip < n && chars[j + skip] == 'で' {
                return true;
            }
        }
    }
    false
}

fn starts_with_ascii_ci(chars: &[char], idx: usize, kw: &str) -> bool {
    let kb = kw.as_bytes();
    if idx + kb.len() > chars.len() {
        return false;
    }
    for (k, &b) in kb.iter().enumerate() {
        if !chars[idx + k].eq_ignore_ascii_case(&(b as char)) {
            return false;
        }
    }
    true
}

fn starts_with_str(chars: &[char], idx: usize, pat: &str) -> Option<usize> {
    let mut j = idx;
    for pc in pat.chars() {
        if j >= chars.len() || chars[j] != pc {
            return None;
        }
        j += 1;
    }
    Some(j)
}

fn read_uint_digits(chars: &[char], start: usize, min_d: usize, max_d: usize) -> Option<(i32, usize)> {
    let mut j = start;
    let mut val: i32 = 0;
    let mut count = 0usize;
    while j < chars.len() && chars[j].is_ascii_digit() && count < max_d {
        val = val * 10 + (chars[j] as u8 - b'0') as i32;
        j += 1;
        count += 1;
    }
    if count >= min_d {
        Some((val, j))
    } else {
        None
    }
}

/// Matches `(?<!\d)(\d{1,4})\s*(?:Pポイント|Ppt|P)(?![A-Za-z])`.
/// Returns `Some((value, start_char, end_char))`.
fn find_price_p_re(s: &str) -> Option<(i32, usize, usize)> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        if i > 0 && chars[i - 1].is_ascii_digit() {
            continue;
        }
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        let dcount = j - i;
        if !(1..=4).contains(&dcount) {
            continue;
        }
        let val: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        for unit in ["Pポイント", "Ppt", "P"] {
            if let Some(end) = starts_with_str(&chars, k, unit) {
                if end == n || !chars[end].is_ascii_alphabetic() {
                    return Some((val, i, end));
                }
            }
        }
    }
    None
}

fn fullmatch_price_p_re(s: &str) -> bool {
    let len = s.chars().count();
    matches!(find_price_p_re(s), Some((_, 0, end)) if end == len)
}

/// Matches `(?:所持)?Pポイント\s*[:：]?\s*(\d{1,5})`.
fn find_ppoint_label_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let after = starts_with_str(&chars, i, "所持Pポイント")
            .or_else(|| starts_with_str(&chars, i, "Pポイント"));
        let Some(mut j) = after else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], ':' | '：') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, _)) = read_uint_digits(&chars, j, 1, 5) {
            return Some(val);
        }
    }
    None
}

/// Matches `(?<!\d)(\d{1,5})\s*(?:Pポイント|Ppt)(?![A-Za-z])`, excluding shortfall/cost/delta
/// phrases such as `5Pポイント不足`, `50Pポイント消費`, `100Pポイント獲得`, or `+50Pポイント`.
fn find_ppoint_trailing_re(s: &str) -> Option<i32> {
    const NON_BALANCE_SUFFIXES: [&str; 12] = [
        "不足",
        "消費",
        "を消費",
        "必要",
        "獲得",
        "を獲得",
        "使用",
        "を使用",
        "減少",
        "増加",
        "アップ",
        "ダウン",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit()
            || (i > 0
                && (chars[i - 1].is_ascii_digit()
                    || matches!(chars[i - 1], '+' | '-' | '＋' | '－')))
        {
            continue;
        }
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if !(1..=5).contains(&(j - i)) {
            continue;
        }
        let val: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        for unit in ["Pポイント", "Ppt"] {
            if let Some(mut end) = starts_with_str(&chars, k, unit) {
                if end < n && chars[end].is_ascii_alphabetic() {
                    continue;
                }
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if NON_BALANCE_SUFFIXES
                    .iter()
                    .any(|suf| starts_with_str(&chars, end, suf).is_some())
                {
                    continue;
                }
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(?:^|[^A-Za-z0-9])P\s*[:：]?\s*(\d{1,5})(?!\d)`.
fn find_ppoint_short_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if chars[i] != 'P' {
            continue;
        }
        if i > 0 && chars[i - 1].is_ascii_alphanumeric() {
            continue;
        }
        let mut j = i + 1;
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], ':' | '：') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, end)) = read_uint_digits(&chars, j, 1, 5) {
            if end == n || !chars[end].is_ascii_digit() {
                return Some(val);
            }
        }
    }
    None
}

/// Normalize fullwidth ASCII/currency symbols to ASCII while preserving whitespace boundaries.
fn nfkc_preserve_spaces(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for c in raw.chars() {
        let mapped = match c {
            '\u{FF01}'..='\u{FF5E}' => char::from_u32((c as u32) - 0xFEE0).unwrap_or(c),
            '\u{3000}' | '\u{00A0}' => ' ',
            '\u{FFE5}' => '¥',
            _ => c,
        };
        out.push(mapped);
    }
    out.trim().to_string()
}

/// Parses a merged top-HUD stamina + P-point pill (e.g. `'45/45 370'`).
fn parse_merged_hud_stamina_pp(raw: &str) -> Option<(i32, i32, i32)> {
    let norm = nfkc_preserve_spaces(raw);
    let toks: Vec<&str> = norm.split_whitespace().collect();
    let (stam_tok, pp_tok) = match toks.as_slice() {
        [a, b] => (*a, *b),
        [a, mid, b] if matches!(*mid, "P" | "℗" | "©" | "®") => (*a, *b),
        _ => return None,
    };
    let (cur_s, mx_s) = stam_tok.split_once('/')?;
    if !is_pure_int(cur_s, 1, 3) || !is_pure_int(mx_s, 1, 3) {
        return None;
    }
    let cur: i32 = cur_s.parse().ok()?;
    let mx: i32 = mx_s.parse().ok()?;
    if !(0 <= cur && cur <= mx && (10..=250).contains(&mx)) {
        return None;
    }
    let pp_stem = pp_tok
        .strip_prefix("Pポイント")
        .or_else(|| pp_tok.strip_prefix("Ppt"))
        .or_else(|| pp_tok.strip_prefix('P'))
        .or_else(|| pp_tok.strip_suffix("Pポイント"))
        .or_else(|| pp_tok.strip_suffix("Ppt"))
        .or_else(|| pp_tok.strip_suffix('P'))
        .unwrap_or(pp_tok);
    if !is_pure_int(pp_stem, 1, 4) {
        return None;
    }
    let pp: i32 = pp_stem.parse().ok()?;
    Some((cur, mx, pp))
}

/// Recovers top-HUD stamina when OCR misreads `/` as `1`/`7`/`I`/`l`/`|` (e.g. `'33745'` -> `33/45`).
fn parse_slash_misread_stamina(raw: &str) -> Option<(i32, i32)> {
    let norm = nfkc_preserve_spaces(raw);
    if norm.chars().any(char::is_whitespace) {
        return None;
    }
    let chars: Vec<char> = norm.chars().collect();
    if !(4..=5).contains(&chars.len()) {
        return None;
    }
    let sep = chars.len() - 3;
    if !matches!(chars[sep], '1' | '7' | 'I' | 'l' | '|') {
        return None;
    }
    if !chars[..sep].iter().all(char::is_ascii_digit)
        || !chars[sep + 1..].iter().all(char::is_ascii_digit)
    {
        return None;
    }
    if sep == 2 && chars[0] == '0' {
        return None;
    }
    let cur: i32 = chars[..sep].iter().collect::<String>().parse().ok()?;
    let cap: i32 = chars[sep + 1..].iter().collect::<String>().parse().ok()?;
    if (30..=85).contains(&cap) && (0..=cap).contains(&cur) {
        Some((cur, cap))
    } else {
        None
    }
}

/// Anchor-relative top-HUD bar check (zero hardcoded coordinates).
///
/// When `upper_half_only` is true, requires `item` to lie in the upper stamina row
/// of the top HUD bar (above the P-point row directly underneath it).
fn is_top_hud_bar_item(item: &SceneItem, items: &[SceneItem], upper_half_only: bool) -> bool {
    let Some([ix, iy, iw, ih]) = item.box_xywh.map(|b| b.map(f64::from)) else {
        return !upper_half_only;
    };
    if iw <= 0.0 || ih <= 0.0 {
        return false;
    }
    let icx = ix + iw / 2.0;
    let icy = iy + ih / 2.0;

    let mut hud_top = f64::INFINITY;
    let mut hud_bot = f64::NEG_INFINITY;
    let mut left_anchor_right: Option<f64> = None;
    let mut right_anchor_left: Option<f64> = None;

    for other in items {
        let Some([ox, oy, ow, oh]) = other.box_xywh.map(|b| b.map(f64::from)) else {
            continue;
        };
        if ow <= 0.0 || oh <= 0.0 {
            continue;
        }
        let ct = clean_text(&other.text);
        let is_criteria = ct.contains("審査基準")
            || ct.contains("審查基準")
            || ct.contains("審査基准")
            || ct.contains("審查基准");
        let is_left_hdr = other.kind == "button"
            && (ct == "相談"
                || ct.contains("特別指導")
                || ct.contains("中間まで")
                || ct.contains("最終まで")
                || ct == "授業"
                || ct == "お出かけ"
                || ct == "おでかけ"
                || ct == "活動支給"
                || ct.contains("レッスン"));
        if is_criteria {
            hud_top = hud_top.min(oy);
            hud_bot = hud_bot.max(oy + oh);
            right_anchor_left = Some(right_anchor_left.map_or(ox, |r| r.min(ox)));
        } else if is_left_hdr {
            // Only consider a header button aligned near the top of the scene, not lower schedule cards.
            let is_top_btn = !items.iter().any(|above| {
                above.box_xywh.is_some_and(|ab| {
                    let ay = f64::from(ab[1]);
                    let ah = f64::from(ab[3]);
                    ah > 0.0 && ay + ah < oy - oh * 0.5
                })
            });
            if is_top_btn {
                hud_top = hud_top.min(oy);
                hud_bot = hud_bot.max(oy + oh);
                left_anchor_right = Some(left_anchor_right.map_or(ox + ow, |l| l.max(ox + ow)));
            }
        }
    }

    let has_pp_below = || {
        items.iter().any(|other| {
            if std::ptr::eq(item, other) {
                return false;
            }
            let Some([ox, oy, ow, oh]) = other.box_xywh.map(|b| b.map(f64::from)) else {
                return false;
            };
            if ow <= 0.0 || oh <= 0.0 {
                return false;
            }
            let oct = clean_text(&other.text);
            let ocx = ox + ow / 2.0;
            let ocy = oy + oh / 2.0;
            is_pure_int(&oct, 1, 4)
                && (ocx - icx).abs() <= iw.max(ow) * 0.75
                && ocy > icy
                && ocy - icy <= ih.max(oh) * 3.0
        })
    };

    if hud_top.is_finite() && hud_bot > hud_top {
        let hud_h = hud_bot - hud_top;
        let horiz_ok = right_anchor_left.is_none_or(|rx| icx < rx)
            && left_anchor_right.is_none_or(|lx| icx > lx - iw * 0.25);
        if !horiz_ok {
            return false;
        }
        if upper_half_only {
            if icy >= hud_top && icy <= hud_top + hud_h * 0.68 {
                return true;
            }
            // When the only flanking HUD anchor is a single-line text label (e.g. `審査基準`
            // read as `text` rather than the full 2-row HUD button), `hud_bot` only reaches
            // the bottom of that top caption, whereas the stamina row sits slightly lower
            // (overlapping `hud_top..=hud_bot`) with the P-point integer directly underneath.
            return hud_h < ih * 1.5 && iy <= hud_bot && icy >= hud_top && has_pp_below();
        }
        return iy <= hud_bot && icy >= hud_top && icy <= hud_bot + hud_h * 0.25;
    }

    // Fallback without flanking header anchors: must sit at the top of the scene
    // (no non-HUD element strictly above it).
    let has_element_strictly_above = items.iter().any(|other| {
        other.box_xywh.is_some_and(|ob| {
            let oy = f64::from(ob[1]);
            let oh = f64::from(ob[3]);
            oh > 0.0 && oy + oh < iy - ih * 0.25
        })
    });
    if has_element_strictly_above {
        return false;
    }
    if !upper_half_only {
        return true;
    }
    // For slash-misread stamina without flanking HUD anchors, corroborate with an adjacent
    // P-point integer directly underneath or a multi-row scene where `item` is at the top.
    has_pp_below()
}

/// Matches `(?:体力\s*[:：]?\s*)?(\d{1,3})\s*[/／]\s*(\d{1,3})`.
fn find_stamina_re(s: &str) -> Option<(i32, i32)> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        // Check greedily (1..=3 digits)
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() && j - i < 3 {
            j += 1;
        }
        let cur: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if k >= n || !matches!(chars[k], '/' | '／') {
            continue;
        }
        k += 1;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if let Some((mx, _)) = read_uint_digits(&chars, k, 1, 3) {
            return Some((cur, mx));
        }
    }
    None
}

/// Matches `(?:<prefix>(?:試験)?まで(?:あと|残り)?\s*(\d{1,2})\s*週|(\d{1,2})\s*週\s*<prefix>(?:試験)?まで)`.
fn find_exam_weeks_re(s: &str, prefix: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        // Branch 1: prefix + optional 試験 + まで + optional (あと|残り) + \s* + (\d{1,2}) + \s* + 週
        if let Some(mut j) = starts_with_str(&chars, i, prefix) {
            if let Some(after_shiken) = starts_with_str(&chars, j, "試験") {
                j = after_shiken;
            }
            if let Some(mut k) = starts_with_str(&chars, j, "まで") {
                if let Some(after_rem) = starts_with_str(&chars, k, "あと")
                    .or_else(|| starts_with_str(&chars, k, "残り"))
                {
                    k = after_rem;
                }
                while k < n && chars[k].is_whitespace() {
                    k += 1;
                }
                if let Some((val, mut end)) = read_uint_digits(&chars, k, 1, 2) {
                    while end < n && chars[end].is_whitespace() {
                        end += 1;
                    }
                    if end < n && chars[end] == '週' {
                        return Some(val as u32);
                    }
                }
            }
        }
        // Branch 2: (\d{1,2})\s*週\s*prefix(?:試験)?まで
        if chars[i].is_ascii_digit() {
            if let Some((val, mut j)) = read_uint_digits(&chars, i, 1, 2) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < n && chars[j] == '週' {
                    j += 1;
                    while j < n && chars[j].is_whitespace() {
                        j += 1;
                    }
                    if let Some(mut k) = starts_with_str(&chars, j, prefix) {
                        if let Some(after_shiken) = starts_with_str(&chars, k, "試験") {
                            k = after_shiken;
                        }
                        if starts_with_str(&chars, k, "まで").is_some() {
                            return Some(val as u32);
                        }
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?:残り|あと)\s*(\d{1,2})\s*週`.
fn find_remaining_weeks_re(s: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "残り")
            .or_else(|| starts_with_str(&chars, i, "あと"))
        else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 2) {
            while end < n && chars[end].is_whitespace() {
                end += 1;
            }
            if end < n && chars[end] == '週' {
                return Some(val as u32);
            }
        }
    }
    None
}

/// Matches `(?:(\d{1,2})\s*週目|WEEK\s*(\d{1,2}))` (case-insensitive).
fn find_week_num_re(s: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if chars[i].is_ascii_digit() {
            if let Some((val, mut j)) = read_uint_digits(&chars, i, 1, 2) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if starts_with_str(&chars, j, "週目").is_some() {
                    return Some(val as u32);
                }
            }
        }
        if starts_with_ascii_ci(&chars, i, "WEEK") {
            let mut j = i + 4;
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, _)) = read_uint_digits(&chars, j, 1, 2) {
                return Some(val as u32);
            }
        }
    }
    None
}

/// Matches `受け取る.{0,max_gap}(?:targets...).*選`.
fn matches_receive_pick_prompt(s: &str, max_gap: usize, targets: &[&str]) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(after_recv) = starts_with_str(&chars, i, "受け取る") else {
            continue;
        };
        let limit = (after_recv + max_gap).min(n);
        for j in after_recv..=limit {
            for &tgt in targets {
                if let Some(after_tgt) = starts_with_str(&chars, j, tgt) {
                    if chars[after_tgt..].contains(&'選') {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// Matches `(?:Pドリンク|Pドリン|ドリンク).*受け取らない`.
fn matches_drink_skip_prompt(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for pat in ["Pドリンク", "Pドリン", "ドリンク"] {
            if let Some(after) = starts_with_str(&chars, i, pat) {
                let tail: String = chars[after..].iter().collect();
                if tail.contains("受け取らない") {
                    return true;
                }
            }
        }
    }
    false
}

/// Matches `(?:Vo|Da|Vi)\.?が\d+上昇`.
fn matches_stat_gain_popup_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "Vo")
            .or_else(|| starts_with_str(&chars, i, "Da"))
            .or_else(|| starts_with_str(&chars, i, "Vi"))
        else {
            continue;
        };
        if j < n && chars[j] == '.' {
            j += 1;
        }
        if j >= n || chars[j] != 'が' {
            continue;
        }
        j += 1;
        let dstart = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j > dstart && starts_with_str(&chars, j, "上昇").is_some() {
            return true;
        }
    }
    false
}

/// Matches `(?:体力|Vo|Da|Vi|ボーカル|ダンス|ビジュアル|Pポイント|やる気|好印象|集中)\s*[+\-＋－]\s*\d+`.
fn matches_event_delta_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    const KEYS: &[&str] = &[
        "体力",
        "Vo",
        "Da",
        "Vi",
        "ボーカル",
        "ダンス",
        "ビジュアル",
        "Pポイント",
        "やる気",
        "好印象",
        "集中",
    ];
    for i in 0..n {
        for &kw in KEYS {
            if let Some(mut j) = starts_with_str(&chars, i, kw) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < n && matches!(chars[j], '+' | '-' | '＋' | '－') {
                    j += 1;
                    while j < n && chars[j].is_whitespace() {
                        j += 1;
                    }
                    if j < n && chars[j].is_ascii_digit() {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// Matches `あと\s*(\d+)\s*(?:個|つ)?\s*選択`.
fn find_overflow_remaining_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "あと") else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        let dstart = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j == dstart {
            continue;
        }
        let val: i32 = chars[dstart..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], '個' | 'つ') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if starts_with_str(&chars, j, "選択").is_some() {
            return Some(val);
        }
    }
    None
}

/// Matches `(?:Vo|VO|ボーカル)\s*[:：]?\s*(\d{1,4})(?!\s*[%％])` (or Da/Vi variants).
fn find_stat_inline(s: &str, labels: &[&str]) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &lbl in labels {
            let Some(mut j) = starts_with_str(&chars, i, lbl) else {
                continue;
            };
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 4) {
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if end < n && matches!(chars[end], '%' | '％') {
                    continue;
                }
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(?<![a-z])<tok>(?![a-z])` on lowercase ASCII.
fn has_ascii_word(low: &str, tok: &str) -> bool {
    let bytes = low.as_bytes();
    let tb = tok.as_bytes();
    if bytes.len() < tb.len() {
        return false;
    }
    for i in 0..=bytes.len() - tb.len() {
        if &bytes[i..i + tb.len()] == tb {
            let prev_ok = i == 0 || !bytes[i - 1].is_ascii_lowercase();
            let next_ok = i + tb.len() == bytes.len() || !bytes[i + tb.len()].is_ascii_lowercase();
            if prev_ok && next_ok {
                return true;
            }
        }
    }
    false
}

/// Matches `(?:評価ランク|最終評価|総合評価|ランク)\s*[:：]?\s*(SS\+|...|F)(?![A-Za-z])`.
fn find_rank_labeled_re(s: &str) -> Option<String> {
    const PREFIXES: &[&str] = &["評価ランク", "最終評価", "総合評価", "ランク"];
    const RANKS: &[&str] = &[
        "SS+", "SS", "S+", "S", "A+", "A", "B+", "B", "C+", "C", "D+", "D", "E+", "E", "F+", "F",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &pref in PREFIXES {
            let Some(mut j) = starts_with_str(&chars, i, pref) else {
                continue;
            };
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            for &rk in RANKS {
                if let Some(end) = starts_with_str(&chars, j, rk) {
                    if end == n || !chars[end].is_ascii_alphabetic() {
                        return Some(rk.to_string());
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?<![A-Za-z])(SS\+|SS|S\+|S|A\+|A|B\+|B|C\+|C)(?![A-Za-z])`.
fn find_rank_re(s: &str) -> Option<String> {
    const RANKS: &[&str] = &["SS+", "SS", "S+", "S", "A+", "A", "B+", "B", "C+", "C"];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if i > 0 && chars[i - 1].is_ascii_alphabetic() {
            continue;
        }
        for &rk in RANKS {
            if let Some(end) = starts_with_str(&chars, i, rk) {
                if end == n || !chars[end].is_ascii_alphabetic() {
                    return Some(rk.to_string());
                }
            }
        }
    }
    None
}

fn parse_comma_int(chars: &[char], start: usize, min_tail: usize, max_tail: usize) -> Option<(i64, usize)> {
    let n = chars.len();
    if start >= n || !chars[start].is_ascii_digit() {
        return None;
    }
    let mut j = start + 1;
    while j < n && (chars[j].is_ascii_digit() || chars[j] == ',') && (j - start - 1) < max_tail {
        j += 1;
    }
    let tail_len = j - start - 1;
    if tail_len < min_tail {
        return None;
    }
    let digits: String = chars[start..j].iter().filter(|&&c| c != ',').collect();
    digits.parse::<i64>().ok().map(|v| (v, j))
}

/// Matches `(?:最終プロデュース評価|最終評価|総合評価|評価値|スコア|Pt)\D{0,6}(\d[\d,]{2,7})`.
fn find_score_re(s: &str) -> Option<i64> {
    const PREFIXES: &[&str] = &[
        "最終プロデュース評価",
        "最終評価",
        "総合評価",
        "評価値",
        "スコア",
        "Pt",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &pref in PREFIXES {
            let Some(after) = starts_with_str(&chars, i, pref) else {
                continue;
            };
            let mut j = after;
            let mut skipped = 0usize;
            while j < n && !chars[j].is_ascii_digit() && skipped < 6 {
                j += 1;
                skipped += 1;
            }
            if let Some((val, _)) = parse_comma_int(&chars, j, 2, 7) {
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(\d[\d,]{2,7})\s*Pt` (case-insensitive).
fn find_pt_score_value(s: &str) -> Option<i64> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        if let Some((val, mut end)) = parse_comma_int(&chars, i, 2, 7) {
            while end < n && chars[end].is_whitespace() {
                end += 1;
            }
            if end + 1 < n
                && chars[end].eq_ignore_ascii_case(&'p')
                && chars[end + 1].eq_ignore_ascii_case(&'t')
            {
                return Some(val);
            }
        }
    }
    None
}

/// Matches `^(?:\d{1,3},\d{3}|\d{3,6})$`.
fn is_standalone_score_re(s: &str) -> bool {
    let bytes = s.as_bytes();
    if (3..=6).contains(&bytes.len()) && bytes.iter().all(|b| b.is_ascii_digit()) {
        return true;
    }
    if let Some(comma) = bytes.iter().position(|&b| b == b',') {
        let left = &bytes[..comma];
        let right = &bytes[comma + 1..];
        return (1..=3).contains(&left.len())
            && right.len() == 3
            && left.iter().all(|b| b.is_ascii_digit())
            && right.iter().all(|b| b.is_ascii_digit());
    }
    false
}

/// Returns true when the parsed integer ending at `end` is immediately followed by
/// a fraction slash (`/` / `／`), a percentage sign (`%` / `％`), a decimal percentage
/// (e.g. `31.4%`), or a turn/week/count unit (e.g. `3ターン後`, `3週`), so stamina
/// fractions, percentages, and turn timers are never mistaken for a lesson target score.
fn is_rejected_lesson_target_suffix(chars: &[char], end: usize) -> bool {
    let n = chars.len();
    if end >= n {
        return false;
    }
    if matches!(chars[end], '/' | '／' | '%' | '％') {
        return true;
    }
    if chars[end] == '.' {
        let mut j = end + 1;
        let start = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j > start && j < n && matches!(chars[j], '%' | '％') {
            return true;
        }
    }
    let mut k = end;
    while k < n && chars[k].is_whitespace() {
        k += 1;
    }
    if k < n
        && (starts_with_str(chars, k, "ターン").is_some()
            || starts_with_str(chars, k, "夕ーン").is_some()
            || matches!(chars[k], '週' | '回' | '枚' | '位'))
    {
        return true;
    }
    false
}

/// Anchor-relative recovery for a pure multi-digit (`>= 20`) `CLEARまで` / `PERFECTまで`
/// dial target aligned with or enclosing the label element (zero hardcoded coordinates).
fn find_lesson_dial_target(items: &[SceneItem], is_perfect: bool) -> Option<f64> {
    let en_kw = if is_perfect { "PERFECT" } else { "CLEAR" };
    let is_target_label = |e: &SceneItem| {
        let ct = clean_text(&e.text);
        let chars: Vec<char> = ct.chars().collect();
        let n = chars.len();
        for i in 0..n {
            if starts_with_ascii_ci(&chars, i, en_kw) {
                let j = i + en_kw.len();
                for skip in 0..=2 {
                    if j + skip < n && chars[j + skip] == 'で' {
                        return true;
                    }
                }
            }
        }
        false
    };
    let labels: Vec<usize> = items
        .iter()
        .enumerate()
        .filter_map(|(idx, e)| is_target_label(e).then_some(idx))
        .collect();
    if labels.len() != 1 {
        return None;
    }
    let lbl_idx = labels[0];
    let Some([lx, ly, lw, lh]) = items[lbl_idx].box_xywh.map(|b| b.map(f64::from)) else {
        return None;
    };
    if lw <= 0.0 || lh <= 0.0 {
        return None;
    }
    let lcx = lx + lw / 2.0;
    let lbot = ly + lh;

    let mut best: Option<(f64, i32)> = None;
    for (idx, e) in items.iter().enumerate() {
        if idx == lbl_idx {
            continue;
        }
        let ct = clean_text(&e.text);
        if !is_pure_int(&ct, 2, 4) {
            continue;
        }
        let Ok(val) = ct.parse::<i32>() else {
            continue;
        };
        if val < 20 {
            continue;
        }
        let Some([ex, ey, ew, eh]) = e.box_xywh.map(|b| b.map(f64::from)) else {
            continue;
        };
        if ew <= 0.0 || eh <= 0.0 {
            continue;
        }
        let ecx = ex + ew / 2.0;
        let ecy = ey + eh / 2.0;
        let horiz_aligned = (ecx - lcx).abs() <= lw.max(ew) * 0.75;
        let encloses_label = ey <= ly && ey + eh >= lbot;
        let below_label = ey <= lbot + lw.max(eh) * 0.75;
        if horiz_aligned && ecy > ly && (encloses_label || below_label) {
            let dist = (ecx - lcx).abs() + (ecy - lbot).abs();
            if best.is_none_or(|(bd, _)| dist < bd) {
                best = Some((dist, val));
            }
        }
    }
    best.map(|(_, val)| val as f64)
}

/// Matches `(?:クリア(?:目標)?|CLEAR.{0,2}で)\s*[:：]?\s*(\d[\d,]*)` (case-insensitive)
/// and `(\d[\d,]*)\s*CLEAR.{0,2}で`.
fn find_lesson_target_score(joined: &str, texts: &[String], is_perfect: bool) -> Option<f64> {
    let chars: Vec<char> = joined.chars().collect();
    let n = chars.len();
    let jp_kw = if is_perfect { "パーフェクト" } else { "クリア" };
    let en_kw = if is_perfect { "PERFECT" } else { "CLEAR" };

    // Forward form on joined
    for i in 0..n {
        let after = if let Some(mut j) = starts_with_str(&chars, i, jp_kw) {
            if let Some(after_mok) = starts_with_str(&chars, j, "目標") {
                j = after_mok;
            }
            Some(j)
        } else if starts_with_ascii_ci(&chars, i, en_kw) {
            let j = i + en_kw.len();
            if is_perfect {
                if let Some(after_mok) = starts_with_str(&chars, j, "目標") {
                    Some(after_mok)
                } else {
                    let mut found_de = None;
                    for skip in 0..=2 {
                        if j + skip < n && chars[j + skip] == 'で' {
                            found_de = Some(j + skip + 1);
                            break;
                        }
                    }
                    Some(found_de.unwrap_or(j))
                }
            } else {
                let mut found_de = None;
                for skip in 0..=2 {
                    if j + skip < n && chars[j + skip] == 'で' {
                        found_de = Some(j + skip + 1);
                        break;
                    }
                }
                found_de
            }
        } else {
            None
        };
        let Some(mut k) = after else {
            continue;
        };
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if k < n && matches!(chars[k], ':' | '：') {
            k += 1;
        }
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if let Some((val, end)) = parse_comma_int(&chars, k, 0, 12) {
            if !is_rejected_lesson_target_suffix(&chars, end) {
                return Some(val as f64);
            }
        }
    }

    // Prefix form on individual elements: `(\d[\d,]*)\s*(?:CLEAR|PERFECT).{0,2}で`
    for t in texts {
        let tc: Vec<char> = t.chars().collect();
        let tn = tc.len();
        for i in 0..tn {
            if !tc[i].is_ascii_digit() {
                continue;
            }
            if i > 0 && (tc[i - 1].is_ascii_digit() || matches!(tc[i - 1], '/' | '／')) {
                continue;
            }
            if let Some((val, mut end)) = parse_comma_int(&tc, i, 0, 12) {
                if is_rejected_lesson_target_suffix(&tc, end) {
                    continue;
                }
                while end < tn && tc[end].is_whitespace() {
                    end += 1;
                }
                if starts_with_ascii_ci(&tc, end, en_kw) {
                    let j = end + en_kw.len();
                    for skip in 0..=2 {
                        if j + skip < tn && tc[j + skip] == 'で' {
                            return Some(val as f64);
                        }
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?:残り?\s*(\d{1,2})\s*ターン|残り?ター(?:ン|数)?\s*[:：]?\s*(\d{1,2}))`.
fn find_battle_turns_left_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(after_zan) = starts_with_str(&chars, i, "残り")
            .or_else(|| starts_with_str(&chars, i, "残"))
        else {
            continue;
        };
        // Branch 1: 残り?\s*(\d{1,2})\s*ターン
        {
            let mut j = after_zan;
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 2) {
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if starts_with_str(&chars, end, "ターン").is_some() {
                    return Some(val);
                }
            }
        }
        // Branch 2: 残り?(?:ター|夕ー|夕)(?:ン|数)?\s*[:：]?\s*(\d{1,2})
        if let Some(mut j) = starts_with_str(&chars, after_zan, "ター")
            .or_else(|| starts_with_str(&chars, after_zan, "夕ー"))
            .or_else(|| starts_with_str(&chars, after_zan, "夕"))
        {
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && chars[j] == 'ン' {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && chars[j] == '数' {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, _)) = read_uint_digits(&chars, j, 1, 2) {
                return Some(val);
            }
        }
    }
    None
}

// ───────────────────────────── catalogue matching ─────────────────────────────

fn is_ui_noise_exact(cleaned: &str) -> bool {
    UI_NOISE_EXACT_RAW.iter().any(|&raw| clean_text(raw) == cleaned)
}

fn is_ui_or_effect_text(text: &str) -> bool {
    let cleaned = clean_text(text);
    if cleaned.is_empty() || cleaned.chars().count() < 2 {
        return true;
    }
    if is_ui_noise_exact(&cleaned) {
        return true;
    }
    if is_pure_int(&cleaned, 1, 4) || fullmatch_price_p_re(&cleaned) {
        return true;
    }
    if cleaned.ends_with('、') || cleaned.ends_with('。') {
        return true;
    }
    if EFFECT_LINE_MARKERS.iter().any(|&m| cleaned.contains(m)) {
        return true;
    }
    false
}

fn strip_trailing_badge_suffix(s: &str) -> &str {
    let trimmed = s.trim_end();
    for suf in ["NEW", "所持中", "強化済"] {
        if let Some(rest) = trimmed.strip_suffix(suf) {
            return rest.trim_end();
        }
    }
    s
}

/// Fuzzy-match OCR `text` against catalogue `(canonical_name, name_key)` pairs.
///
/// Exact match to Python `produce.match_catalogue_name`.
pub fn match_catalogue_name(
    text: &str,
    entries: &[(String, String)],
    min_score: f64,
) -> Option<(String, f64)> {
    let raw = text.trim();
    if raw.is_empty() || is_ui_or_effect_text(raw) {
        return None;
    }
    let stripped = raw.trim_matches(&['「', '」', '『', '』', '[', ']', '(', ')', ' '][..]);
    let stripped = strip_trailing_badge_suffix(stripped);
    if stripped.is_empty() || is_ui_or_effect_text(stripped) {
        return None;
    }

    let key = name_key(stripped, true);
    if key.chars().count() < 2 {
        return None;
    }
    let want_plus = key.ends_with('+');

    let mut best: Option<&str> = None;
    let mut best_score = 0.0f64;
    for (name, nkey) in entries {
        if key == *nkey {
            return Some((name.clone(), 1.0));
        }
        let mut ratio = sequence_matcher_ratio(&key, nkey);
        if want_plus != nkey.ends_with('+') {
            ratio -= 0.12;
        }
        let needed = if nkey.chars().count() <= 3 {
            0.85
        } else {
            min_score
        };
        if ratio >= needed && ratio > best_score {
            best = Some(name.as_str());
            best_score = ratio;
        }
    }
    best.map(|name| (name.to_string(), round4(best_score)))
}

/// Joint `(OCR name + OCR description)` DB matching against `gakumasu-diff` `source_text`.
///
/// - Never remaps an exact clean name to an unrelated entry (only checks its own `+` upgrade
///   counterpart when the title omitted `+` and the description clearly matches the `+` entry).
/// - Disambiguates base vs `+` when title OCR drops `+` or clips a prefix (e.g. `発勝負` → `一発勝負+`).
/// - Recovers a severely clipped/garbled title when `desc_sim >= 0.72` with a clear margin over
///   the runner-up.
fn match_catalogue_with_desc(
    text: &str,
    desc_text: Option<&str>,
    entries: &[(String, String)],
    descs: &HashMap<String, DescEntry>,
    min_score: f64,
) -> Option<(String, f64)> {
    let raw = text.trim();
    if raw.is_empty() || is_ui_or_effect_text(raw) {
        return None;
    }
    let stripped = raw.trim_matches(&['「', '」', '『', '』', '[', ']', '(', ')', ' '][..]);
    let stripped = strip_trailing_badge_suffix(stripped);
    if stripped.is_empty() || is_ui_or_effect_text(stripped) {
        return None;
    }

    let key = name_key(stripped, true);
    if key.chars().count() < 2 {
        return None;
    }

    let ocr_desc = desc_text
        .and_then(DescEntry::from_text)
        .filter(|d| d.norm.chars().count() >= 4);
    let Some(ocr_desc) = ocr_desc else {
        return match_catalogue_name(text, entries, min_score);
    };
    if descs.is_empty() {
        return match_catalogue_name(text, entries, min_score);
    }

    let want_plus = key.ends_with('+');

    // 1. Exact name match: never remap to an unrelated entry; only check its own `+` pair
    //    when OCR title omitted `+` and description matches the `+` entry significantly better.
    if let Some((exact_name, _)) = entries.iter().find(|(_, nkey)| key == *nkey) {
        if !want_plus {
            let plus_name = format!("{exact_name}+");
            if entries.iter().any(|(n, _)| *n == plus_name) {
                if let (Some(base_d), Some(plus_d)) =
                    (descs.get(exact_name.as_str()), descs.get(plus_name.as_str()))
                {
                    let base_sim = desc_similarity(&ocr_desc, base_d);
                    let plus_sim = desc_similarity(&ocr_desc, plus_d);
                    if plus_sim >= 0.60 && plus_sim >= base_sim + 0.04 {
                        return Some((plus_name, 1.0));
                    }
                }
            }
        }
        return Some((exact_name.clone(), 1.0));
    }

    // 2. Evaluate all entries for name-eligible candidates and desc-recovered candidates.
    let mut name_cands: Vec<(&str, f64)> = Vec::new();
    let mut desc_cands: Vec<(&str, f64, f64, f64, bool)> = Vec::new();

    for (name, nkey) in entries {
        let nkey_base = nkey.trim_end_matches('+');
        let is_plus_entry = nkey.ends_with('+');
        let raw_ratio = sequence_matcher_ratio(&key, nkey);
        let base_ratio = if !want_plus && is_plus_entry {
            sequence_matcher_ratio(&key, nkey_base)
        } else {
            raw_ratio
        };
        let penalized_ratio = if want_plus != is_plus_entry {
            raw_ratio - 0.12
        } else {
            raw_ratio
        };
        let needed = if nkey.chars().count() <= 3 {
            0.85
        } else {
            min_score
        };
        let d_sim = descs
            .get(name.as_str())
            .map(|d| desc_similarity(&ocr_desc, d))
            .unwrap_or(0.0);

        let key_len = key.chars().count();
        let base_len = nkey_base.chars().count();
        let is_clipped_sub =
            key_len >= 2 && base_len >= key_len && nkey_base.contains(&key) && key_len * 2 >= base_len;

        let name_eligible = penalized_ratio >= needed
            || (!want_plus && is_plus_entry && base_ratio >= needed && d_sim >= 0.55)
            || (is_clipped_sub && d_sim >= 0.60);

        if name_eligible {
            let combined = if d_sim > 0.0 {
                let eff_name = if !want_plus && is_plus_entry && d_sim >= 0.55 {
                    base_ratio - 0.015
                } else if is_clipped_sub && d_sim >= 0.60 {
                    base_ratio - if !want_plus && is_plus_entry { 0.015 } else { 0.0 }
                } else {
                    penalized_ratio
                };
                0.55 * eff_name + 0.45 * d_sim
            } else {
                penalized_ratio
            };
            name_cands.push((name.as_str(), combined));
        }

        if d_sim >= 0.72 && ocr_desc.norm.chars().count() >= 8 {
            let eff_name = if !want_plus && is_plus_entry {
                base_ratio - 0.015
            } else {
                raw_ratio
            };
            let combined = 0.25 * eff_name + 0.75 * d_sim;
            let has_name_link = base_ratio >= 0.45 || (key_len >= 2 && nkey_base.contains(&key));
            desc_cands.push((name.as_str(), combined, d_sim, base_ratio, has_name_link));
        }
    }

    if let Some(&(best_name, best_score)) = name_cands
        .iter()
        .max_by(|a, b| a.1.total_cmp(&b.1))
    {
        return Some((best_name.to_string(), round4(best_score.min(1.0))));
    }

    if !desc_cands.is_empty() {
        desc_cands.sort_by(|a, b| b.1.total_cmp(&a.1));
        let (best_name, best_combined, best_d, _best_n, has_link) = desc_cands[0];
        let margin_ok = desc_cands
            .get(1)
            .map_or(true, |second| best_combined - second.1 >= 0.04);
        if best_d >= 0.72 && margin_ok && has_link {
            return Some((best_name.to_string(), round4(best_combined.min(1.0))));
        }
    }

    None
}

#[derive(Debug, Clone, Copy)]
enum DescRegion {
    /// Preview banner at the top (`y < 0.30`) of card/deck/consult screens.
    TopPreview,
    /// Preview banner in the middle (`y in 0.34..=0.58`) of drink/P-item pick screens.
    MidPreview,
    /// Single offer box in a grid (`y >= 0.30`).
    OfferBox,
    /// Single-card / P-item reward popup (`y in 0.50..=0.88`).
    RewardPopup,
}

fn collect_nearby_desc(items: &[SceneItem], title_idx: usize, region: DescRegion) -> Option<String> {
    let [cx, cy] = items[title_idx].centre();
    let mut lines: Vec<(f64, f64, &str)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if i == title_idx || e.kind == "dialog" {
            continue;
        }
        let [ex, ey] = e.centre();
        let in_region = match region {
            DescRegion::TopPreview => {
                matches!(e.kind.as_str(), "text" | "button")
                    && ey >= cy - 0.01
                    && ey <= 0.31
                    && (ex - cx).abs() <= 0.50
            }
            DescRegion::MidPreview => {
                e.kind == "text" && ey > cy + 0.005 && ey <= 0.60 && (ex - cx).abs() <= 0.45
            }
            DescRegion::OfferBox => {
                e.kind == "text"
                    && ey > cy + 0.005
                    && ey <= cy + 0.24
                    && (ex - cx).abs() <= 0.16
            }
            DescRegion::RewardPopup => {
                matches!(e.kind.as_str(), "text" | "button")
                    && ey > cy + 0.005
                    && ey <= 0.88
                    && !is_dialogue_prose_text(e, &clean_text(&e.text))
            }
        };
        if !in_region {
            continue;
        }
        if looks_like_effect_desc(&e.text) {
            lines.push((ey, ex, e.text.trim()));
        }
    }
    if lines.is_empty() {
        return None;
    }
    lines.sort_by(|a, b| round2(a.0).total_cmp(&round2(b.0)).then_with(|| a.1.total_cmp(&b.1)));
    let joined: String = lines.into_iter().map(|(_, _, s)| s).collect();
    if joined.is_empty() {
        None
    } else {
        Some(joined)
    }
}

fn is_pitem_title_trim_char(c: char) -> bool {
    c.is_whitespace()
        || matches!(
            c,
            '?' | '？'
                | '!'
                | '！'
                | '✦'
                | '★'
                | '☆'
                | '◆'
                | '◇'
                | '・'
                | '•'
                | '·'
                | '|'
                | '/'
                | '\\'
                | '['
                | ']'
                | '('
                | ')'
                | '「'
                | '」'
                | '『'
                | '』'
                | '.'
                | ','
                | ':'
                | ';'
                | '~'
                | '～'
                | '_'
        )
}

fn extract_pitem_popup_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let mut best_name: Option<String> = None;
    let mut best_score = 0.0f64;
    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.50..=0.78).contains(&cy) {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        let stripped = raw.trim_matches(is_pitem_title_trim_char).trim();
        if stripped.chars().count() < 2 {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::RewardPopup);
        if let Some((matched, score)) = match_catalogue_with_desc(
            stripped,
            desc.as_deref(),
            &catalog.item_entries,
            &catalog.item_descs,
            0.75,
        ) {
            if score > best_score {
                best_name = Some(matched);
                best_score = score;
            }
        }
    }
    best_name
}

fn extract_drink_popup_match(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<(usize, String)> {
    let mut best: Option<(usize, String, f64)> = None;
    for (idx, e) in items.iter().enumerate() {
        // Only match the wide primary reveal banner (same geometry as SSR card reveals) so
        // non-button text reveals continue through their existing receipt verification path.
        if e.kind != "button" || e.state != "primary" {
            continue;
        }
        let Some([_, _, w, _]) = e.box_xywh else {
            continue;
        };
        if f64::from(w) < 0.40 {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.56..=0.75).contains(&cy) {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        // Require corroborating effect description lines below the banner so bare drink names
        // in event choices never trigger `drink_popup`.
        let Some(desc) = collect_nearby_desc(items, idx, DescRegion::RewardPopup) else {
            continue;
        };
        let icon_stripped = crate::ocr_norm::strip_icon_glyphs(raw, false);
        let stripped = icon_stripped.trim_matches(is_pitem_title_trim_char).trim();
        let after_first_char = stripped
            .char_indices()
            .nth(1)
            .map(|(byte_idx, _)| stripped[byte_idx..].trim());
        for cand_str in [Some(stripped), after_first_char].into_iter().flatten() {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some((matched, score)) = match_catalogue_with_desc(
                cand_str,
                Some(desc.as_str()),
                &catalog.drink_entries,
                &catalog.drink_descs,
                0.75,
            ) {
                if best.as_ref().is_none_or(|(_, _, prev)| score > *prev) {
                    best = Some((idx, matched, score));
                }
                break;
            }
        }
    }
    best.map(|(idx, name, _)| (idx, name))
}

fn match_trouble_card_name(stripped: &str) -> Option<&'static str> {
    let key = name_key(stripped, true);
    if let Some(&cand) = TROUBLE_CARD_NAMES
        .iter()
        .find(|&&t| name_key(t, false) == key)
    {
        return Some(cand);
    }
    let key_len = key.chars().count();
    TROUBLE_CARD_NAMES
        .iter()
        .copied()
        .find(|&t| {
            let tk = name_key(t, false);
            let tk_len = tk.chars().count();
            key_len > tk_len && key_len <= tk_len + 2 && key.ends_with(&tk)
        })
}

fn is_dialogue_prose_text(e: &SceneItem, ct: &str) -> bool {
    if e.kind != "text" {
        return false;
    }
    const PROSE_MARKERS: &[&str] = &[
        "。", "、", "？", "！", "…", "「", "」",
        "って", "の", "は", "が", "を", "に", "も",
        "かな", "だよ", "だね", "ですね", "ます",
    ];
    PROSE_MARKERS.iter().any(|&m| ct.contains(m))
}

fn is_week_action_item(e: &SceneItem, min_y: f64) -> bool {
    let ct = clean_text(&e.text);
    e.centre()[1] >= min_y
        && !is_dialogue_prose_text(e, &ct)
        && !WEEK_NON_ACTION_MARKERS.iter().any(|&w| ct.contains(w))
        && WEEK_ACTION_WORDS
            .iter()
            .any(|&w| ct.contains(&clean_text(w)))
}

const CARD_REVEAL_FLAG_TOKENS: &[&str] = &[
    "レッスン中1回",
    "レッスン中2回",
    "重複不可",
    "使用時、消去",
    "使用時消去",
    "消去",
];

fn strip_card_reveal_flags(s: &str) -> &str {
    let mut cur = s.trim_matches(is_pitem_title_trim_char).trim();
    loop {
        let mut changed = false;
        let next = strip_trailing_badge_suffix(cur)
            .trim_matches(is_pitem_title_trim_char)
            .trim();
        if next.len() != cur.len() {
            cur = next;
            changed = true;
        }
        for &tok in CARD_REVEAL_FLAG_TOKENS {
            if let Some(rest) = cur.strip_suffix(tok) {
                cur = rest.trim_matches(is_pitem_title_trim_char).trim();
                changed = true;
                break;
            }
            if let Some(rest) = cur.strip_prefix(tok) {
                cur = rest.trim_matches(is_pitem_title_trim_char).trim();
                changed = true;
                break;
            }
        }
        if !changed {
            break;
        }
    }
    cur
}

fn extract_card_popup_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let mut best_name: Option<String> = None;
    let mut best_score = 0.0f64;
    let mut fallback_trouble: Option<String> = None;

    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.56..=0.82).contains(&cy) {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        let icon_stripped = crate::ocr_norm::strip_icon_glyphs(raw, false);
        let stripped = icon_stripped.trim_matches(is_pitem_title_trim_char).trim();
        let stripped = strip_trailing_badge_suffix(stripped).trim();
        let cleaned = clean_text(&icon_stripped);
        let flag_stripped = strip_card_reveal_flags(&cleaned);
        let desc = collect_nearby_desc(items, idx, DescRegion::RewardPopup);

        let mut matched_catalog = false;
        for cand_str in [stripped, flag_stripped] {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some((matched, score)) = match_catalogue_with_desc(
                cand_str,
                desc.as_deref(),
                &catalog.card_entries,
                &catalog.card_descs,
                0.75,
            ) {
                if score > best_score {
                    best_name = Some(matched);
                    best_score = score;
                }
                matched_catalog = true;
                break;
            }
        }
        if matched_catalog {
            continue;
        }
        for cand_str in [stripped, flag_stripped] {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some(cand) = match_trouble_card_name(cand_str) {
                if fallback_trouble.is_none()
                    || (fallback_trouble.as_deref() == Some("トラブル") && cand != "トラブル")
                {
                    fallback_trouble = Some(cand.to_string());
                }
                break;
            }
        }
    }
    best_name.or(fallback_trouble)
}

fn extract_changed_card_name(
    before_marker: &str,
    items: &[SceneItem],
    catalog: &ScreenCatalog,
) -> Option<String> {
    if let Some((_, after_wo)) = before_marker.rsplit_once('を') {
        let cand = after_wo.trim_matches(is_pitem_title_trim_char).trim();
        let cand = strip_trailing_badge_suffix(cand).trim();
        if cand.chars().count() >= 2 {
            if let Some((matched, _)) = match_catalogue_name(cand, &catalog.card_entries, 0.75) {
                return Some(matched);
            }
            return Some(cand.to_string());
        }
    }
    extract_card_popup_name(items, catalog)
}

fn detect_card_action_announcement(
    items: &[SceneItem],
    joined: &str,
    catalog: &ScreenCatalog,
) -> Option<(String, Option<String>)> {
    let joined_compact: String = joined.chars().filter(|c| !c.is_whitespace()).collect();
    let has_mashita = joined_compact.contains("ました");

    // 1. `...を<card>にチェ[ン]?ジ` (+ `ました` or `を` in the same element).
    for &marker in CARD_CHANGE_TO_MARKERS {
        let mut matched_before: Option<String> = None;
        for e in items {
            let ct = clean_text(&e.text);
            let compact: String = ct.chars().filter(|c| !c.is_whitespace()).collect();
            if let Some(pos) = compact.find(marker) {
                let before = &compact[..pos];
                if (before.contains('を') || has_mashita)
                    && !before.contains("を選択して")
                    && !before.contains("異なる")
                    && !(e.kind == "button" && !has_mashita)
                {
                    matched_before = Some(before.to_string());
                    break;
                }
            }
        }
        if matched_before.is_none() && has_mashita {
            if let Some(pos) = joined_compact.find(marker) {
                matched_before = Some(joined_compact[..pos].to_string());
            }
        }
        if let Some(before) = matched_before {
            let acquired_card = extract_changed_card_name(&before, items, catalog);
            return Some((marker.to_string(), acquired_card));
        }
    }

    // 2. Explicit past-tense card change / delete / upgrade / acquire banners
    //    (matched on whitespace-stripped text so line-wrapped `...を削除` + `しました` match).
    for &marker in CARD_ACTION_ANNOUNCEMENT_MARKERS {
        let cm = clean_text(marker);
        if joined_compact.contains(&cm) {
            let acquired_card = if marker.contains("削除") {
                None
            } else {
                extract_card_popup_name(items, catalog)
            };
            return Some((marker.to_string(), acquired_card));
        }
    }

    None
}

// ───────────────────────────── screen classifier helpers ─────────────────────────────

fn is_fast_forward_item(e: &SceneItem) -> bool {
    let ct = clean_text(&e.text);
    ct.contains("早送り")
        || (e.kind == "button"
            && ct == "早送"
            && (e.centre()[1] >= 0.85 || e.centre()[1] <= 0.15))
}

fn has_picker_bottom_cancel_confirm(items: &[SceneItem]) -> (bool, bool) {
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

fn has_produce_start_cue(items: &[SceneItem], joined: &str) -> bool {
    items
        .iter()
        .any(|e| clean_text(&e.text) == "プロデュース開始")
        || (joined.contains("プロデュース開始")
            && !joined.contains("プロデュース開始時から所持"))
}

fn is_formation_detail_overlay(items: &[SceneItem], joined: &str) -> bool {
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

fn has_setup_wizard_chrome(items: &[SceneItem], joined: &str) -> bool {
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

fn infer_setup_wizard_step(items: &[SceneItem], joined: &str) -> (&'static str, &'static str) {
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

fn has_plv_token(text: &str) -> bool {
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

fn is_memory_picker_header(items: &[SceneItem], joined: &str) -> bool {
    let (has_cancel, has_confirm) = has_picker_bottom_cancel_confirm(items);
    (has_cancel || has_confirm)
        && !items.iter().any(|e| e.kind == "dialog")
        && joined.contains(&clean_text("所持メモリ"))
        && !joined.contains(&clean_text("フォロー"))
}

fn detect_rental_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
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

fn is_non_rental_support_slot_picker(items: &[SceneItem], joined: &str) -> bool {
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

fn detect_challenge_item_picker(items: &[SceneItem], joined: &str) -> Option<String> {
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

fn detect_support_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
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

fn detect_memory_picker_title(items: &[SceneItem], joined: &str) -> Option<String> {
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

fn find_tap_to_next_el(items: &[SceneItem]) -> Option<usize> {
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

fn find_tap_to_start_el(items: &[SceneItem]) -> Option<usize> {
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

fn find_bottom_tap_el(items: &[SceneItem]) -> Option<usize> {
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

fn find_bottom_next_el(items: &[SceneItem]) -> Option<usize> {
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

fn is_generated_memory_detail_view(items: &[SceneItem], joined: &str) -> bool {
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

fn is_produce_complete_view(items: &[SceneItem], joined: &str) -> bool {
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
fn contains_acquire_header(haystack: &str, needle: &str) -> bool {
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

fn is_acquire_confirm_text(text: &str) -> bool {
    let ct = clean_text(text);
    if ct.is_empty() || ct.contains("ガイド") || ct.contains("ない") || ct.contains("獲得時") {
        return false;
    }
    ct.contains("受け取る") || ct.contains("獲得する") || ct.contains("獲得")
}

fn is_drink_overflow_screen(items: &[SceneItem], joined: &str) -> bool {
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

fn is_upgrade_confirm_text(clean: &str) -> bool {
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

fn is_change_header_text(clean: &str) -> bool {
    !clean.contains("相談")
        && (clean.contains("チェンジ")
            || clean.contains("チエンジ")
            || clean.contains("チェン")
            || clean.contains("チエン"))
}

fn is_change_confirm_text(clean: &str) -> bool {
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
fn is_dimmed_card_reveal_overlay(items: &[SceneItem], joined: &str) -> bool {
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

fn is_home_produce_button_label(ct: &str) -> bool {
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
fn is_home_banner_lobby(items: &[SceneItem], joined: &str) -> bool {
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

fn is_picker_modal_chrome(items: &[SceneItem], joined: &str) -> bool {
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

fn has_battle_signal(items: &[SceneItem], joined: &str) -> Vec<String> {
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

fn make_screen_info(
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
    let has_in_produce_hud = has_produce_hud_bar
        || (has_stamina_hud
            && items.iter().any(|e| {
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
            }));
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
    if has_pitem_reveal_context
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
        && ![
            "使う",
            "選択",
            "決定",
            "キャンセル",
            "受け取",
            "交換",
            "捨てる",
            "再抽選",
            "獲得Pポ",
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
            let choices_are_only_banner = event_choices.is_empty()
                || (event_choices.len() == 1 && {
                    let c = &event_choices[0];
                    let icon_stripped = crate::ocr_norm::strip_icon_glyphs(&c.text, false);
                    let ct = clean_text(&icon_stripped);
                    let banner_clean =
                        clean_text(&crate::ocr_norm::strip_icon_glyphs(&banner.text, false));
                    ct == banner_clean
                        || name_key(&ct, true) == name_key(&drink_name, false)
                        || crate::ocr_norm::fold_jp_ocr(&ct)
                            == crate::ocr_norm::fold_jp_ocr(&drink_name)
                });
            if !has_other_primary && tiles_ok && choices_are_only_banner {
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

// ───────────────────────────── weekly schedule parser ─────────────────────────────

fn detect_stat_token(text: &str) -> Option<&'static str> {
    let ct = clean_text(text);
    let low = ct.to_lowercase();
    if ct.contains("ボーカル")
        || has_ascii_word(&low, "vo")
        || has_ascii_word(&low, "spvo")
        || has_ascii_word(&low, "vosp")
    {
        return Some("vo");
    }
    if ct.contains("ダンス")
        || has_ascii_word(&low, "da")
        || has_ascii_word(&low, "spda")
        || has_ascii_word(&low, "dasp")
    {
        return Some("da");
    }
    if ct.contains("ビジュアル")
        || has_ascii_word(&low, "vi")
        || has_ascii_word(&low, "spvi")
        || has_ascii_word(&low, "visp")
    {
        return Some("vi");
    }
    None
}

fn parse_ppoints_from_elements(items: &[SceneItem]) -> Option<i32> {
    // 1. Explicit `所持Pポイント 180` / `Pポイント 180` / `180 Pポイント`.
    for e in items {
        let ct = clean_text(&e.text);
        if let Some(v) = find_ppoint_label_re(&ct) {
            return Some(v);
        }
        if let Some(v) = find_ppoint_trailing_re(&ct) {
            return Some(v);
        }
    }

    // 2. Separate label (`Pポイント`) + adjacent numeric box.
    for (i, e) in items.iter().enumerate() {
        let ct = clean_text(&e.text);
        if matches!(ct.as_str(), "Pポイント" | "所持Pポイント" | "Ppt") {
            let [ex, ey] = e.centre();
            let mut best: Option<(f64, i32)> = None;
            for (j, other) in items.iter().enumerate() {
                if j == i || !e.near(other, 0.16) {
                    continue;
                }
                let oct = clean_text(&other.text);
                if !is_pure_int(&oct, 1, 4) {
                    continue;
                }
                if let Ok(val) = oct.parse::<i32>() {
                    let [ox, oy] = other.centre();
                    let dist = (ox - ex).abs() + (oy - ey).abs();
                    if best.is_none_or(|(bd, _)| dist < bd) {
                        best = Some((dist, val));
                    }
                }
            }
            if let Some((_, val)) = best {
                return Some(val);
            }
        }
    }

    // 3. Top-center P-coin HUD counter directly under stamina bar (or merged `'45/45 370'` pill).
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((_, _, pp)) = parse_merged_hud_stamina_pp(&e.text) {
                return Some(pp);
            }
        }
    }

    // On DMM PC this sits around cy ≈ 0.0875; on Android ADB (cutout_top ≈ 135px)
    // the top HUD shifts down so P-points sit around cy ≈ 0.122..0.145.
    // Widening to 0.06..=0.165 covers both while staying safely above body stats (y > 0.17).
    let mut stamina_anchor: Option<(f64, i32, i32)> = items
        .iter()
        .filter_map(|e| {
            let cy = e.centre()[1];
            if cy >= 0.16 {
                return None;
            }
            let (cur, mx) = find_stamina_re(&clean_text(&e.text))?;
            if 0 <= cur && cur <= mx && mx <= 250 && mx >= 10 {
                Some((cy, cur, mx))
            } else {
                None
            }
        })
        .min_by(|a, b| a.0.total_cmp(&b.0));
    if stamina_anchor.is_none() {
        stamina_anchor = items
            .iter()
            .filter_map(|e| {
                if !is_top_hud_bar_item(e, items, true) {
                    return None;
                }
                let (cur, mx) = parse_slash_misread_stamina(&e.text)?;
                Some((e.centre()[1], cur, mx))
            })
            .min_by(|a, b| a.0.total_cmp(&b.0));
    }

    let mut hud_p_cands: Vec<(u8, f64, i32)> = Vec::new();
    for e in items {
        let ct = clean_text(&e.text);
        if !is_pure_int(&ct, 1, 4) {
            continue;
        }
        let [cx, cy] = e.centre();
        if !(0.38..=0.63).contains(&cx) || !(0.06..=0.165).contains(&cy) {
            continue;
        }
        let Ok(val) = ct.parse::<i32>() else {
            continue;
        };
        if let Some((scy, cur, mx)) = stamina_anchor {
            // Never confuse a duplicate/split stamina readout on the stamina row with P-points.
            if (cy - scy).abs() < 0.015
                && (val == cur || val == mx || parse_slash_misread_stamina(&ct) == Some((cur, mx)))
            {
                continue;
            }
            let dy = cy - scy;
            if dy > 0.008 && dy <= 0.095 {
                // Directly under the stamina bar (ideal anchor match for both DMM PC and Android).
                hud_p_cands.push((0, (dy - 0.038).abs() + (cx - 0.50).abs() * 0.25, val));
            } else {
                hud_p_cands.push((1, (cy - 0.105).abs() + (cx - 0.50).abs() * 0.25, val));
            }
        } else {
            hud_p_cands.push((1, (cy - 0.105).abs() + (cx - 0.50).abs() * 0.25, val));
        }
    }
    if !hud_p_cands.is_empty() {
        hud_p_cands.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
        return Some(hud_p_cands[0].2);
    }

    // 4. Compact HUD `180P` or `P 180` in the top bar (y < 0.35).
    let mut by_y: Vec<&SceneItem> = items.iter().collect();
    by_y.sort_by(|a, b| a.centre()[1].total_cmp(&b.centre()[1]));
    for e in by_y {
        if e.centre()[1] >= 0.35 {
            continue;
        }
        let ct = clean_text(&e.text);
        let up = ct.to_uppercase();
        if up.contains("PLV") || up.contains("AP") || up.contains("SP") || up.contains("PT") {
            continue;
        }
        if let Some((v, _, _)) = find_price_p_re(&ct) {
            return Some(v);
        }
        if let Some(v) = find_ppoint_short_re(&ct) {
            return Some(v);
        }
    }
    None
}

fn parse_stamina_from_elements(items: &[SceneItem]) -> (Option<i32>, Option<i32>) {
    let mut candidates: Vec<(i32, i32, i32)> = Vec::new();
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((cur, mx, _)) = parse_merged_hud_stamina_pp(&e.text) {
                candidates.push((2, cur, mx));
                continue;
            }
        }
        let ct = clean_text(&e.text);
        let Some((cur, mx)) = find_stamina_re(&ct) else {
            continue;
        };
        if !(0 <= cur && cur <= mx && mx <= 250 && mx >= 10) {
            continue;
        }
        let prio = if ct.contains("体力") {
            3
        } else if e.centre()[1] < 0.35 {
            2
        } else {
            1
        };
        candidates.push((prio, cur, mx));
    }
    if !candidates.is_empty() {
        candidates.sort_by(|a, b| b.0.cmp(&a.0));
        let (_, cur, mx) = candidates[0];
        return (Some(cur), Some(mx));
    }

    // Separate `体力` label + adjacent `cur/max` element.
    for (i, e) in items.iter().enumerate() {
        if clean_text(&e.text).contains("体力") {
            for (j, other) in items.iter().enumerate() {
                if j == i || !e.near(other, 0.18) {
                    continue;
                }
                if let Some((cur, mx)) = find_stamina_re(&clean_text(&other.text)) {
                    if 0 <= cur && cur <= mx && mx <= 250 && mx >= 10 {
                        return (Some(cur), Some(mx));
                    }
                }
            }
        }
    }

    // Fallback: top-HUD stamina slash misread (e.g. `'33745'` -> `33/45`) when no `/`
    // stamina token was read in the top HUD.
    for e in items {
        if is_top_hud_bar_item(e, items, true) {
            if let Some((cur, mx)) = parse_slash_misread_stamina(&e.text) {
                return (Some(cur), Some(mx));
            }
        }
    }
    (None, None)
}

fn parse_stats_from_elements(items: &[SceneItem]) -> [Option<i32>; 3] {
    let mut stats: [Option<i32>; 3] = [None, None, None];
    const INLINE_LABELS: [&[&str]; 3] = [
        &["Vo", "VO", "ボーカル"],
        &["Da", "DA", "ダンス"],
        &["Vi", "VI", "ビジュアル"],
    ];
    const EXACT_LABELS: [&[&str]; 3] = [
        &["VO", "ボーカル"],
        &["DA", "ダンス"],
        &["VI", "ビジュアル"],
    ];

    // Pass 1: inline `Vo 350` / `ボーカル 350`.
    for e in items {
        let ct = clean_text(&e.text);
        if ct.contains("レッスン") || ct.contains("試験") {
            continue;
        }
        for k in 0..3 {
            if stats[k].is_none() {
                if let Some(val) = find_stat_inline(&ct, INLINE_LABELS[k]) {
                    if (0..=3500).contains(&val) {
                        stats[k] = Some(val);
                    }
                }
            }
        }
    }

    // Pass 2: label element + nearby numeric box (respecting neighbor columns and avoiding duplicate claims).
    let mut used_num_indices: [Option<usize>; 3] = [None, None, None];
    let mut label_positions: Vec<(usize, f64, f64)> = Vec::new();
    for (k, labels) in EXACT_LABELS.iter().enumerate() {
        for e in items {
            let ct_up = clean_text(&e.text).to_uppercase();
            if labels.contains(&ct_up.as_str()) {
                let [ex, ey] = e.centre();
                label_positions.push((k, ex, ey));
                break;
            }
        }
    }
    // Collect `/cap` x-anchors so Pass 2 does not reach across a stat-ring column boundary.
    let mut ring_cap_anchors: Vec<(f64, f64)> = Vec::new();
    for e in items {
        let [cx, cy] = e.centre();
        if !(0.24..=0.68).contains(&cy) {
            continue;
        }
        let ct = clean_text(&e.text);
        if ["/3000", "13000", "/1500", "/1800"]
            .iter()
            .any(|&tok| ct.contains(tok))
        {
            ring_cap_anchors.push((cx, cy));
        }
    }
    for k in 0..3 {
        if stats[k].is_some() {
            continue;
        }
        for (i, e) in items.iter().enumerate() {
            let ct_up = clean_text(&e.text).to_uppercase();
            if !EXACT_LABELS[k].contains(&ct_up.as_str()) {
                continue;
            }
            let [ex, ey] = e.centre();
            // Cap rightward reach at the midpoint to any right-hand neighbor label or `/cap` column.
            let mut max_right_x = ex + 0.22;
            for &(k2, lx, ly) in &label_positions {
                if k2 != k && lx > ex + 0.08 && (ly - ey).abs() <= 0.10 {
                    max_right_x = max_right_x.min((ex + lx) / 2.0);
                }
            }
            for &(ax, ay) in &ring_cap_anchors {
                if ax > ex + 0.08 && (ay - ey).abs() <= 0.14 {
                    max_right_x = max_right_x.min((ex + ax) / 2.0);
                }
            }
            let mut near_nums: Vec<(f64, usize, i32)> = Vec::new();
            for (j, other) in items.iter().enumerate() {
                if j == i || used_num_indices.contains(&Some(j)) {
                    continue;
                }
                let oct = clean_text(&other.text);
                if !is_pure_int(&oct, 1, 4) {
                    continue;
                }
                let Ok(val) = oct.parse::<i32>() else {
                    continue;
                };
                if !(0..=3500).contains(&val) {
                    continue;
                }
                let [ox, oy] = other.centre();
                let dx = ox - ex;
                let dy = oy - ey;
                if (-0.04..=0.22).contains(&dx) && ox <= max_right_x && (-0.03..=0.08).contains(&dy)
                {
                    near_nums.push((dx.abs() + dy.abs(), j, val));
                }
            }
            if !near_nums.is_empty() {
                near_nums.sort_by(|a, b| a.0.total_cmp(&b.0));
                used_num_indices[k] = Some(near_nums[0].1);
                stats[k] = Some(near_nums[0].2);
                break;
            }
        }
    }

    // Pass 3: 3-column Vo/Da/Vi stat rings above `/3000` or `13000` cap
    // (including tall circular ring `icon` detections such as `icon '/3000'` or `icon '734/3000'`).
    if stats.iter().any(|s| s.is_none()) {
        let parse_stat_cap = |raw: &str| -> Option<(Option<i32>, i32)> {
            let norm = nfkc_preserve_spaces(raw).replace(',', "");
            let compact: String = norm.chars().filter(|c| !c.is_whitespace()).collect();
            if let Some((lhs, rhs)) = compact.split_once('/') {
                if is_pure_int(rhs, 3, 4) {
                    if let Ok(cap) = rhs.parse::<i32>() {
                        if (1000..=3500).contains(&cap) {
                            let inline_stat = if lhs.is_empty() {
                                None
                            } else if is_pure_int(lhs, 1, 4)
                                && !(lhs.len() >= 2 && lhs.starts_with('0'))
                            {
                                lhs.parse::<i32>().ok().filter(|&v| (0..=3500).contains(&v))
                            } else {
                                return None;
                            };
                            return Some((inline_stat, cap));
                        }
                    }
                }
            }
            let ct = clean_text(raw);
            if ["/3000", "13000", "3000", "/1500", "/1800"]
                .iter()
                .any(|&tok| ct.contains(tok))
            {
                return Some((None, 3000));
            }
            None
        };

        let mut cap_anchors: Vec<(f64, f64, Option<i32>)> = Vec::new();
        for e in items {
            let [cx, cy] = e.centre();
            if !(0.24..=0.68).contains(&cy) {
                continue;
            }
            let Some((inline_stat, _cap)) = parse_stat_cap(&e.text) else {
                continue;
            };
            // A full stat-ring `icon` spans the circular ring (`h > 0.45 * w`), so its `/cap`
            // footer sits near the bottom edge (`y + 0.88 * h`) rather than the ring midpoint.
            let eff_y = if e.kind == "icon" {
                match e.box_xywh {
                    Some([_, y, w, h]) if w > 0.0 && h > w * 0.45 => {
                        f64::from(y) + 0.88 * f64::from(h)
                    }
                    _ => cy,
                }
            } else {
                cy
            };
            cap_anchors.push((cx, eff_y, inline_stat));
        }
        if !cap_anchors.is_empty() {
            let cap_y =
                cap_anchors.iter().map(|a| a.1).sum::<f64>() / cap_anchors.len() as f64;
            let mut distinct_xs: Vec<f64> = cap_anchors.iter().map(|a| a.0).collect();
            distinct_xs.sort_by(|a, b| a.total_cmp(b));
            distinct_xs.dedup_by(|a, b| (*a - *b).abs() < 0.06);
            let col_bounds: [(usize, f64, f64); 3] = if distinct_xs.len() == 3 {
                let g01 = distinct_xs[1] - distinct_xs[0];
                let g12 = distinct_xs[2] - distinct_xs[1];
                if g01 >= 0.10 && g12 >= 0.10 && (g01 - g12).abs() <= 0.35 * g01.max(g12) {
                    let m01 = (distinct_xs[0] + distinct_xs[1]) / 2.0;
                    let m12 = (distinct_xs[1] + distinct_xs[2]) / 2.0;
                    let half = (m12 - m01) / 2.0;
                    [
                        (0, distinct_xs[0] - half, m01),
                        (1, m01, m12),
                        (2, m12, distinct_xs[2] + half),
                    ]
                } else {
                    [(0usize, 0.15, 0.39), (1, 0.39, 0.60), (2, 0.60, 0.85)]
                }
            } else {
                [(0usize, 0.15, 0.39), (1, 0.39, 0.60), (2, 0.60, 0.85)]
            };
            for (k, x_lo, x_hi) in col_bounds {
                if stats[k].is_some() {
                    continue;
                }
                let mut cands: Vec<(f64, i32)> = Vec::new();
                for &(cx, _, inline_stat) in &cap_anchors {
                    if cx >= x_lo && cx < x_hi {
                        if let Some(val) = inline_stat {
                            cands.push((0.0, val));
                        }
                    }
                }
                for (j, e) in items.iter().enumerate() {
                    if used_num_indices.contains(&Some(j)) {
                        continue;
                    }
                    let [cx, cy] = e.centre();
                    if !(cx >= x_lo && cx < x_hi && cy >= cap_y - 0.14 && cy <= cap_y - 0.01) {
                        continue;
                    }
                    let ct = clean_text(&e.text);
                    if ct.contains('%') || ct.contains('％') {
                        continue;
                    }
                    let chars: Vec<char> = ct.chars().collect();
                    let mut idx = 0;
                    while idx < chars.len() {
                        if !chars[idx].is_ascii_digit() {
                            idx += 1;
                            continue;
                        }
                        let start = idx;
                        while idx < chars.len() && chars[idx].is_ascii_digit() {
                            idx += 1;
                        }
                        let dlen = idx - start;
                        if !(1..=4).contains(&dlen) {
                            continue;
                        }
                        let tok: String = chars[start..idx].iter().collect();
                        let Ok(val) = tok.parse::<i32>() else {
                            continue;
                        };
                        if matches!(val, 3000 | 1500 | 1800) || val > 3500 {
                            continue;
                        }
                        if dlen >= 2 && tok.starts_with('0') {
                            continue;
                        }
                        if start > 0 && matches!(chars[start - 1], '/' | '／') {
                            continue;
                        }
                        // `+16` is a gain preview, not the stat (live run 20261211-115758 read Vi 938 -> 16).
                        if start > 0 && matches!(chars[start - 1], '+' | '＋') {
                            continue;
                        }
                        cands.push(((cy - (cap_y - 0.05)).abs(), val));
                    }
                }
                if !cands.is_empty() {
                    cands.sort_by(|a, b| a.0.total_cmp(&b.0));
                    stats[k] = Some(cands[0].1);
                }
            }
        }
    }

    stats
}

fn is_sp_badge_item(e: &SceneItem) -> bool {
    if e.centre()[1] < 0.20 {
        return false;
    }
    let up = clean_text(&e.text).to_uppercase();
    if up.is_empty() || up.chars().count() > 14 {
        return false;
    }
    if up.contains("率")
        || up.contains("確率")
        || up.contains("おすすめ")
        || up.contains("上限")
        || up.contains('%')
        || up.contains("UP")
        || up.contains("上昇")
        || up.contains("終了")
    {
        return false;
    }
    let trimmed = up.trim_matches(|c: char| {
        matches!(
            c,
            '!' | '！' | '.' | '・' | '+' | '★' | '☆' | '◆' | '◇' | '[' | ']' | '【' | '】'
                | '(' | ')' | '（' | '）'
        )
    });
    if trimmed == "SP"
        || matches!(
            trimmed,
            "SP発生"
                | "SP発生中"
                | "SPレッスン"
                | "SPレッス"
                | "SPレジェンド"
                | "SPレジェンドレッスン"
        )
    {
        return true;
    }
    if let Some(rest) = trimmed.strip_prefix("SP") {
        let rest = rest.trim_start_matches(|c: char| matches!(c, '.' | '・' | ':' | '：' | '-'));
        if matches!(
            rest,
            "VO" | "DA" | "VI" | "ボーカル" | "ダンス" | "ビジュアル" | "発生" | "発生中"
        ) || rest.contains("レッスン")
            || rest.contains("レッス")
            || rest.contains("発生")
        {
            return true;
        }
    }
    if let Some(prefix) = trimmed.strip_suffix("SP") {
        let prefix = prefix.trim_end_matches(|c: char| matches!(c, '.' | '・' | ':' | '：' | '-'));
        if matches!(
            prefix,
            "VO" | "DA" | "VI" | "ボーカル" | "ダンス" | "ビジュアル"
        ) {
            return true;
        }
    }
    false
}

fn sp_badge_matches_tile(tile: &SceneItem, badge: &SceneItem) -> Option<f64> {
    let [tx, ty, tw, th] = tile.box_or_default();
    let [cx, cy] = tile.centre();
    let [bcx, bcy] = badge.centre();
    let x_lo = (tx as f64) - 0.06;
    let x_hi = (tx as f64) + (tw as f64) + 0.06;
    let y_lo = (ty as f64) - 0.20;
    let y_hi = (ty as f64) + (th as f64) + 0.10;
    let in_tile_band = ((bcx >= x_lo && bcx <= x_hi) || (bcx - cx).abs() <= 0.18)
        && bcy >= y_lo
        && bcy <= y_hi;
    if in_tile_band || tile.near(badge, 0.14) {
        Some((bcx - cx).abs() + (bcy - cy).abs() * 0.5)
    } else {
        None
    }
}

fn find_explicit_gain(ct: &str) -> Option<f64> {
    let chars: Vec<char> = ct.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c != '+' {
            continue;
        }
        let mut j = i + 1;
        let start = j;
        while j < chars.len() && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j == start || (j - start) > 4 {
            continue;
        }
        if j < chars.len() && matches!(chars[j], '%' | '％') {
            continue;
        }
        let num: String = chars[start..j].iter().collect();
        if let Ok(v) = num.parse::<i32>() {
            if (20..=2000).contains(&v) {
                return Some(v as f64);
            }
        }
    }
    None
}

fn classify_week_button(
    idx: usize,
    e: &SceneItem,
    all_els: &[SceneItem],
) -> Option<ParsedWeekOption> {
    let ct = clean_text(&e.text);
    if ct.is_empty() {
        return None;
    }
    let [cx, cy] = e.centre();
    if cy < 0.25 {
        return None;
    }
    if WEEK_NON_ACTION_MARKERS.iter().any(|&w| ct.contains(w)) {
        return None;
    }
    let low = ct.to_lowercase();
    let mut stat = detect_stat_token(&ct).map(|s| s.to_string());
    let is_legend_lesson = ct.contains("レジェンドレッスン");
    let mut sp = is_legend_lesson || low.contains("sp");

    let kind: &'static str;
    if ct.contains("中間試験")
        || ct.contains("最終試験")
        || ocr_close_label(&ct, "中間試験")
        || ocr_close_label(&ct, "最終試験")
    {
        kind = "exam";
        stat = None;
        sp = false;
    } else if ct.contains("追い込み") || ct.contains("おいこみ") || ocr_close_label(&ct, "追い込み")
    {
        kind = "oikomi";
        sp = false;
    } else if ct.contains("レッスン") || ct.contains("レッス") {
        kind = "lesson";
    } else if ocr_close_label(&ct, "特別指導") {
        kind = "special_guidance";
        stat = None;
        sp = false;
    } else if ct.contains("お出かけ")
        || ct.contains("おでかけ")
        || ocr_close_label(&ct, "おでかけ")
        || ocr_close_label(&ct, "お出かけ")
    {
        kind = "outing";
        stat = None;
        sp = false;
    } else if ct.trim() == "相談" {
        kind = "consult";
        stat = None;
        sp = false;
    } else if ct.contains("授業") {
        kind = "class";
        sp = false;
    } else if ct.contains("活動支給") || ocr_close_label(&ct, "活動支給") {
        kind = "allowance";
        stat = None;
        sp = false;
    } else if ct.contains("休む") {
        kind = "rest";
        stat = None;
        sp = false;
    } else {
        return None;
    }

    if matches!(kind, "lesson" | "oikomi") && stat.is_none() {
        for (j, other) in all_els.iter().enumerate() {
            if j == idx || !e.near(other, 0.14) {
                continue;
            }
            if let Some(st) = detect_stat_token(&other.text) {
                stat = Some(st.to_string());
                break;
            }
        }
    }

    let cost = match kind {
        "rest" | "consult" | "special_guidance" | "allowance" | "outing" | "exam" | "oikomi" => Some(0),
        "class" => Some(4),
        "lesson" => Some(if is_legend_lesson {
            10
        } else if sp {
            8
        } else {
            7
        }),
        _ => None,
    };
    // Leave expected_gain as None on lessons when OCR didn't read an explicit `+NNN` gain so
    // `pick::recommend_week_action` uses `ProduceMaster::lesson_spec(week, sp)` tier gains.
    let expected_gain = if kind == "lesson" {
        find_explicit_gain(&ct)
    } else if kind == "oikomi" {
        find_explicit_gain(&ct).or(Some(260.0))
    } else {
        None
    };

    Some(ParsedWeekOption {
        kind: kind.to_string(),
        stat,
        sp,
        label: e.text.trim().to_string(),
        box_xywh: e.box_or_default(),
        point: [round4(cx), round4(cy)],
        element_index: idx,
        stamina_cost: cost,
        expected_gain,
    })
}

/// A final-week price needs a unique label or a number just below
/// the detected HP fraction. Never use a screen-position-only guess.
fn visit_budget(items: &[SceneItem], stamina: Option<(i32, i32)>) -> Option<i32> {
    let mut values = std::collections::BTreeSet::new();
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((cur, mx, pp)) = parse_merged_hud_stamina_pp(&e.text) {
                if stamina == Some((cur, mx)) {
                    values.insert(pp);
                    continue;
                }
            }
        }
        let text = clean_text(&e.text);
        if let Some(n) = find_ppoint_label_re(&text).or_else(|| find_ppoint_trailing_re(&text)) {
            values.insert(n);
        }
        let hp = stamina.is_some()
            && (find_stamina_re(&text) == stamina
                || (is_top_hud_bar_item(e, items, true)
                    && parse_slash_misread_stamina(&e.text) == stamina));
        if !hp && !matches!(text.as_str(), "Pポイント" | "所持Pポイント" | "Ppt") {
            continue;
        }
        let [x, y] = e.centre();
        let Some(b) = e.box_xywh else { continue };
        let [_, _, w, h] = b.map(f64::from);
        for num in items {
            let [nx, ny] = num.centre();
            let label = clean_text(&num.text);
            if !is_pure_int(&label, 1, 4) {
                continue;
            }
            let adjacent = if hp {
                (nx - x).abs() <= w / 2.0 && ny > y && ny - y <= 2.5 * h
            } else {
                (nx - x).abs() <= w && (ny - y).abs() <= h
            };
            if adjacent {
                values.insert(label.parse().ok()?);
            }
        }
    }
    (values.len() == 1).then(|| *values.first().unwrap())
}

/// Parse weekly HUD counters (week, stamina, P-points, Vo/Da/Vi) and schedule buttons.
pub fn parse_week_status(
    items: &[SceneItem],
    total_weeks: u32,
    midterm_week: u32,
) -> ParsedWeekStatus {
    let total_weeks = if total_weeks == 0 {
        LEGEND_TOTAL_WEEKS
    } else {
        total_weeks
    };
    let midterm_week = if midterm_week == 0 {
        LEGEND_MIDTERM_WEEK
    } else {
        midterm_week
    };

    let joined = all_clean_texts(items).join(" ");
    let mut top_left_items: Vec<(f64, f64, String)> = items
        .iter()
        .filter(|e| {
            matches!(e.kind.as_str(), "button" | "text")
                && e.centre()[0] < 0.30
                && e.centre()[1] < 0.16
        })
        .filter_map(|e| {
            let ct = clean_text(&e.text);
            if ct.is_empty() {
                None
            } else {
                Some((e.centre()[1], e.box_or_default()[0] as f64, ct))
            }
        })
        .collect();
    top_left_items.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
    let top_left_joined = top_left_items
        .into_iter()
        .map(|(_, _, t)| t)
        .collect::<Vec<_>>()
        .join(" ");
    let mut week: Option<u32> = None;
    let mut weeks_remaining: Option<u32> = None;
    let mut weeks_to_exam: Option<u32> = None;
    let mut phase = "unknown".to_string();

    if let Some(rem_exam) = find_exam_weeks_re(&joined, "中間")
        .or_else(|| find_exam_weeks_re(&top_left_joined, "中間"))
    {
        phase = "midterm".to_string();
        weeks_to_exam = Some(rem_exam);
        let wk = midterm_week.saturating_sub(rem_exam).max(1);
        week = Some(wk);
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    } else if let Some(rem_exam) = find_exam_weeks_re(&joined, "最終")
        .or_else(|| find_exam_weeks_re(&top_left_joined, "最終"))
    {
        phase = "final".to_string();
        weeks_to_exam = Some(rem_exam);
        let wk = total_weeks.saturating_sub(rem_exam).max(1);
        week = Some(wk);
        weeks_remaining = Some(rem_exam);
    } else if let Some(rem) = find_remaining_weeks_re(&joined) {
        weeks_remaining = Some(rem);
        let wk = total_weeks.saturating_sub(rem).max(1);
        week = Some(wk);
        phase = if wk <= midterm_week {
            "midterm"
        } else {
            "final"
        }
        .to_string();
        weeks_to_exam = Some(if wk < midterm_week {
            midterm_week - wk
        } else {
            total_weeks.saturating_sub(wk)
        });
    } else if let Some(wk) = find_week_num_re(&joined) {
        week = Some(wk);
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
        phase = if wk <= midterm_week {
            "midterm"
        } else {
            "final"
        }
        .to_string();
        weeks_to_exam = Some(if wk < midterm_week {
            midterm_week - wk
        } else {
            total_weeks.saturating_sub(wk)
        });
    } else if joined.contains("明日は最終試験") {
        phase = "final".to_string();
        let wk = total_weeks.saturating_sub(1).max(1);
        week = Some(wk);
        weeks_to_exam = Some(total_weeks.saturating_sub(wk));
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    } else if joined.contains("明日は中間試験") {
        phase = "midterm".to_string();
        let wk = midterm_week.saturating_sub(1).max(1);
        week = Some(wk);
        weeks_to_exam = Some(midterm_week.saturating_sub(wk));
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    }

    let (stamina, max_stamina) = parse_stamina_from_elements(items);
    let p_points = if total_weeks == LEGEND_TOTAL_WEEKS && week == Some(17) {
        visit_budget(items, stamina.zip(max_stamina))
    } else {
        parse_ppoints_from_elements(items)
    };
    let [vo, da, vi] = parse_stats_from_elements(items);

    let sp_badges: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| is_sp_badge_item(e))
        .collect();

    let mut raw_opts: Vec<ParsedWeekOption> = Vec::new();
    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text" | "icon") {
            continue;
        }
        if let Some(opt) = classify_week_button(idx, e, items) {
            raw_opts.push(opt);
        }
    }

    raw_opts.sort_by_key(|o| {
        let el = &items[o.element_index];
        let is_pure_sp_badge_text = o.kind == "lesson"
            && el.kind != "button"
            && is_sp_badge_item(el)
            && detect_stat_token(&el.text).is_none();
        (
            el.kind != "button",
            is_pure_sp_badge_text,
            !o.sp,
            o.stat.is_none(),
        )
    });

    let mut dedup: Vec<ParsedWeekOption> = Vec::new();
    for opt in raw_opts {
        let opt_el = &items[opt.element_index];
        let [ox, oy] = opt_el.centre();
        let is_sp_badge_text = opt.kind == "lesson"
            && opt_el.kind != "button"
            && is_sp_badge_item(opt_el);
        let mut merged_into: Option<usize> = None;
        for (pi, prev) in dedup.iter().enumerate() {
            let [px, py] = items[prev.element_index].centre();
            let same_spot = (ox - px).abs() < 0.08 && (oy - py).abs() < 0.08;
            let same_action = opt.kind == prev.kind && opt.stat == prev.stat && opt.sp == prev.sp;
            // A distinct venue or a second disjoint copy must survive for
            // the desktop ambiguity check. Only collapse co-located OCR.
            if matches!(opt.kind.as_str(), "consult" | "special_guidance")
                || matches!(prev.kind.as_str(), "consult" | "special_guidance")
            {
                let prev_el = &items[prev.element_index];
                let co_located = opt_el.box_xywh.zip(prev_el.box_xywh).is_some_and(|(a, b)| {
                    (ox - px).abs() <= f64::from(a[2].max(b[2])) / 2.0
                        && (oy - py).abs() <= f64::from(a[3].max(b[3])) / 2.0
                });
                if same_action && co_located && opt_el.state == prev_el.state {
                    merged_into = Some(pi);
                    break;
                }
                continue;
            }
            let badge_over_tile = is_sp_badge_text
                && prev.kind == "lesson"
                && (ox - px).abs() < 0.10
                && (oy - py).abs() < 0.14;
            if same_spot || badge_over_tile || (same_action && !matches!(opt.kind.as_str(), "lesson" | "oikomi")) {
                merged_into = Some(pi);
                break;
            }
        }
        if let Some(pi) = merged_into {
            let prev = &mut dedup[pi];
            if prev.kind == "lesson" && opt.kind == "lesson" {
                if opt.sp && !prev.sp {
                    prev.sp = true;
                    if prev.stamina_cost == Some(7) {
                        prev.stamina_cost = Some(8);
                    }
                }
                if prev.stat.is_none() {
                    prev.stat = opt.stat;
                }
                if prev.expected_gain.is_none() {
                    prev.expected_gain = opt.expected_gain;
                }
            }
        } else {
            dedup.push(opt);
        }
    }

    // Attach floating SP badges (`SP`, `ＳＰ`, `SP発生`, `SPレッスン`, etc.) to their nearest
    // matching lesson tile so badges never miss on Android or leak onto adjacent tiles.
    for (badge_idx, badge) in &sp_badges {
        if dedup.iter().any(|o| o.element_index == *badge_idx) {
            continue;
        }
        let mut best: Option<(usize, f64)> = None;
        for (di, opt) in dedup.iter().enumerate() {
            if opt.kind != "lesson" {
                continue;
            }
            if let Some(dist) = sp_badge_matches_tile(&items[opt.element_index], badge) {
                if best.is_none_or(|(_, bd)| dist < bd) {
                    best = Some((di, dist));
                }
            }
        }
        if let Some((di, _)) = best {
            let opt = &mut dedup[di];
            if !opt.sp {
                opt.sp = true;
                if opt.stamina_cost == Some(7) {
                    opt.stamina_cost = Some(8);
                }
            }
        }
    }

    dedup.sort_by(|a, b| {
        let [ax, ay] = items[a.element_index].centre();
        let [bx, by] = items[b.element_index].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });

    let mut next_is_exam = false;
    let mut next_is_oikomi = false;
    if let Some(wte) = weeks_to_exam {
        next_is_exam = wte == 1 && !dedup.iter().any(|o| o.kind == "exam");
        // In 初 レジェンド (total_weeks >= 18), Week 9 and Week 17 (wte == 1) are 特別指導
        // (0 stamina cost), NOT 追い込みレッスン. Only Regular/Pro/Master (total_weeks <= 16)
        // have an 追い込み week directly before exams.
        next_is_oikomi = total_weeks < LEGEND_TOTAL_WEEKS
            && wte == 2
            && !dedup.iter().any(|o| o.kind == "oikomi");
    }

    ParsedWeekStatus {
        week,
        total_weeks,
        midterm_week,
        weeks_remaining,
        weeks_to_exam,
        phase,
        stamina,
        max_stamina,
        p_points,
        stats: ParsedStats { vo, da, vi },
        next_is_oikomi,
        next_is_exam,
        options: dedup,
    }
}

// ───────────────────────────── card / drink / deck / consult / event / result parsers ─────────────────────────────

/// P-coin icon glyphs emitted by OCR before `相談` tile and service prices.
const CONSULT_COIN_PREFIXES: &[char] = &['P', '?', '℗', '©', '®', '$', '¥', '☃', '○', '●', '◎'];

fn strip_consult_coin_prefix(s: &str) -> &str {
    let s = s.trim_start();
    if let Some(rest) = s
        .strip_prefix("Pポイント")
        .or_else(|| s.strip_prefix("Ppt"))
    {
        return rest.trim_start();
    }
    let mut chars = s.chars();
    if let Some(first) = chars.next() {
        if CONSULT_COIN_PREFIXES.contains(&first) {
            return chars.as_str().trim_start();
        }
    }
    s
}

/// Parses a single unambiguous consult P-point price (`10..=500`), stripping an optional
/// leading coin-icon glyph (`[P?℗©®$¥☃○●◎]`) and/or trailing `P`/`Ppt`/`Pポイント`.
fn parse_single_consult_price(raw_tok: &str) -> Option<i32> {
    let s = strip_consult_coin_prefix(raw_tok).trim();
    let stem = s
        .strip_suffix("Pポイント")
        .or_else(|| s.strip_suffix("Ppt"))
        .or_else(|| s.strip_suffix('P'))
        .unwrap_or(s)
        .trim();
    if !is_pure_int(stem, 2, 3) || stem.starts_with('0') {
        return None;
    }
    stem.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n))
}

/// Parses a `相談` tile price pill (single price like `'©100'` / `'P 110'` / `'50P'` or a
/// two-token SALE pill `'P 75 52'` / `'? 100 70'` where `sale < orig`), rejecting ambiguous
/// or malformed numbers (`'P 10070'`, `'© 100 200'`, `'12.5'`, `'50%'`, `'©100abc'`).
fn parse_consult_price_pill(raw: &str) -> Option<i32> {
    let norm = nfkc_preserve_spaces(raw);
    if norm.is_empty() {
        return None;
    }
    let stripped = strip_consult_coin_prefix(&norm);
    let toks: Vec<&str> = stripped.split_whitespace().collect();
    match toks.as_slice() {
        [only] => parse_single_consult_price(only),
        [num, unit] if matches!(*unit, "P" | "Ppt" | "Pポイント") => {
            parse_single_consult_price(num)
        }
        [orig_s, sale_s] => {
            let orig = parse_single_consult_price(orig_s)?;
            let sale = parse_single_consult_price(sale_s)?;
            (sale < orig).then_some(sale)
        }
        _ => None,
    }
}

/// Parses an inline price from a `相談` service button (`'強化 100'`, `'削除 ©100'`,
/// `'☃ 強化 100'`, `'強化 ℗ 50'`, `'削除 100P'`) while rejecting ambiguous or malformed
/// numbers (`'削除 10070'`, `'削除 100 200'`, `'強化 50%'`, `'削除 12.5'`).
fn inline_price(target: &SceneItem) -> Option<i32> {
    let norm = nfkc_preserve_spaces(&target.text);
    if norm.is_empty() {
        return None;
    }
    if let Some(v) = parse_consult_price_pill(&norm) {
        return Some(v);
    }
    let toks: Vec<&str> = norm.split_whitespace().collect();
    if toks.len() >= 2 {
        // Two-token trailing price: `... © 100` or `... 100 P`.
        if toks.len() >= 3 {
            let prefix_has_digit = toks[..toks.len() - 2]
                .iter()
                .any(|t| t.chars().any(|c| c.is_ascii_digit()));
            if !prefix_has_digit {
                let a = toks[toks.len() - 2];
                let b = toks[toks.len() - 1];
                let is_coin_tok = {
                    let mut cs = a.chars();
                    matches!((cs.next(), cs.next()), (Some(c), None) if CONSULT_COIN_PREFIXES.contains(&c))
                };
                if is_coin_tok {
                    if let Some(v) = parse_single_consult_price(b) {
                        return Some(v);
                    }
                }
                if matches!(b, "P" | "Ppt" | "Pポイント") {
                    if let Some(v) = parse_single_consult_price(a) {
                        return Some(v);
                    }
                }
            }
        }
        // Single-token trailing price: `... ©100`, `... 100`, `... 100P`.
        let prefix_has_digit = toks[..toks.len() - 1]
            .iter()
            .any(|t| t.chars().any(|c| c.is_ascii_digit()));
        if !prefix_has_digit {
            if let Some(v) = parse_single_consult_price(toks[toks.len() - 1]) {
                return Some(v);
            }
        }
        return None;
    }

    // Single unspaced token such as `強化©100` or `削除100P`.
    let only = toks[0];
    let first_digit_byte = only.find(|c: char| c.is_ascii_digit())?;
    let tail = &only[first_digit_byte..];
    // Reject if a malformed non-coin punctuation char (e.g. `.` or `/`) immediately precedes digits.
    if let Some(prev) = only[..first_digit_byte].chars().next_back() {
        if matches!(prev, '.' | '/' | '%' | '％' | '-' | '+') {
            return None;
        }
    }
    parse_single_consult_price(tail)
}

fn nearby_price(items: &[SceneItem], target_idx: usize) -> Option<i32> {
    let target = &items[target_idx];
    if let Some(p) = inline_price(target) {
        return Some(p);
    }
    let [tx, ty] = target.centre();
    let tbox = target.box_xywh.map(|b| b.map(f64::from));
    let mut best: Option<(f64, f64, i32)> = None;
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let Some(val) = parse_consult_price_pill(&other.text) else {
            continue;
        };
        let [ox, oy] = other.centre();
        let dx = (ox - tx).abs();
        let dy = oy - ty;
        let same_row_adjacent = match (tbox, other.box_xywh.map(|b| b.map(f64::from))) {
            (Some([tbx, tby, tbw, tbh]), Some([obx, oby, obw, obh]))
                if tbw > 0.0 && tbh > 0.0 && obw > 0.0 && obh > 0.0 =>
            {
                let horiz_gap = obx - (tbx + tbw);
                (oby - tby).abs() <= tbh.max(obh) * 0.6
                    && horiz_gap >= -tbh * 0.5
                    && horiz_gap <= tbh.max(obh) * 1.5
            }
            _ => false,
        };
        if (dx <= 0.16 && (-0.04..=0.14).contains(&dy)) || same_row_adjacent {
            let k0 = round2(dy.abs());
            let k1 = if dx <= 0.12 { -ox } else { dx };
            let better = match best {
                None => true,
                Some((b0, b1, _)) => (k0, k1) < (b0, b1),
            };
            if better {
                best = Some((k0, k1, val));
            }
        }
    }
    best.map(|(_, _, v)| v)
}

fn extract_offers(
    items: &[SceneItem],
    entries: &[(String, String)],
    descs: &HashMap<String, DescEntry>,
    other_entries: &[&[(String, String)]],
    kind: &str,
    with_prices: bool,
) -> Vec<OfferCandidate> {
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });

    let mut found: Vec<OfferCandidate> = Vec::new();
    let mut seen_spots: Vec<[f64; 2]> = Vec::new();
    for idx in order {
        let e = &items[idx];
        if e.kind == "dialog" {
            continue;
        }
        // Respect detector tile classification: e.g. a `drink` or `item` tile
        // must never be extracted as a skill card offer (and vice versa).
        if e.kind == "tile" && !e.tile_class.is_empty() && e.tile_class != kind {
            continue;
        }
        let pt = e.centre();
        // Exclude top screen header chrome (`cy < 0.065`, or top-left header `button`)
        // and bottom HUD / held-drinks bar (`cy >= 0.88`): never a selectable offer or card title.
        // Prevents clipped headers like `チェン` / `チェンジ` from fuzzy-matching cards (`イメチェン`).
        if pt[1] < 0.065 || pt[1] >= 0.88 || (e.kind == "button" && pt[1] < 0.12 && pt[0] < 0.45) {
            continue;
        }
        // Exclude deck-picker chrome headers/toggles in the upper preview band from card matching.
        if kind == "card" && pt[1] < 0.30 {
            let ct = clean_text(&e.text);
            if matches!(
                ct.as_str(),
                "チェンジ"
                    | "チェン"
                    | "チエンジ"
                    | "チエン"
                    | "スキルカードチェンジ"
                    | "削除"
                    | "強化"
                    | "強化確認"
                    | "カスタマイズ確認"
            ) {
                continue;
            }
        }
        let region = if kind == "card" && pt[1] < 0.30 {
            DescRegion::TopPreview
        } else if kind == "drink" && e.kind == "text" && (0.34..=0.48).contains(&pt[1]) {
            DescRegion::MidPreview
        } else {
            DescRegion::OfferBox
        };
        let desc = collect_nearby_desc(items, idx, region);
        let Some((matched, score)) =
            match_catalogue_with_desc(&e.text, desc.as_deref(), entries, descs, 0.68)
        else {
            continue;
        };
        // Reject cross-catalog fuzzy collisions: e.g. known P-drink `ブーストエキス`
        // must never substring-match the shorter skill card `ブースト` (0.7273).
        if score < 1.0
            && other_entries.iter().any(|other| {
                match_catalogue_name(&e.text, other, 0.85)
                    .is_some_and(|(_, other_score)| other_score > score)
            })
        {
            continue;
        }
        if seen_spots
            .iter()
            .any(|s| (pt[0] - s[0]).abs() < 0.05 && (pt[1] - s[1]).abs() < 0.05)
        {
            continue;
        }
        seen_spots.push(pt);
        let price = if with_prices {
            nearby_price(items, idx)
        } else {
            None
        };
        found.push(OfferCandidate {
            name: matched,
            raw_text: e.text.trim().to_string(),
            match_score: score,
            box_xywh: e.box_or_default(),
            point: [round4(pt[0]), round4(pt[1])],
            element_index: idx,
            price,
            kind: kind.to_string(),
        });
    }
    found
}

fn is_sold_out_el(items: &[SceneItem], target_idx: usize) -> bool {
    let target = &items[target_idx];
    if target.state == "dim" {
        return true;
    }
    let ct = clean_text(&target.text).to_uppercase();
    if SOLD_OUT_MARKERS.iter().any(|&m| ct.contains(m)) {
        return true;
    }
    let [tx, ty] = target.centre();
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let oct = clean_text(&other.text).to_uppercase();
        if !SOLD_OUT_MARKERS.iter().any(|&m| oct.contains(m)) {
            continue;
        }
        let [ox, oy] = other.centre();
        if (ox - tx).abs() <= 0.10 && (oy - ty).abs() <= 0.08 {
            return true;
        }
    }
    false
}

fn find_bottom_cancel(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let cleaned = clean_text(&e.text);
        let stripped = cleaned
            .trim_start_matches(&['×', '✕', 'X', 'x', ' '][..])
            .trim();
        if stripped == "キャンセル" {
            return Some(i);
        }
    }
    None
}

fn find_picker_skip(items: &[SceneItem], extra: &[&str]) -> Option<usize> {
    let mut exact: HashSet<String> = PICKER_SKIP_EXACT
        .iter()
        .map(|w| clean_text(w).to_lowercase())
        .collect();
    for &w in extra {
        exact.insert(clean_text(w).to_lowercase());
    }

    let mut matches: Vec<(u8, u8, u8, i64, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let raw_clean = clean_text(&e.text);
        let stripped = raw_clean
            .trim_start_matches(&['×', '✕', 'X', 'x', '□', '☐', '☑', '✓', '✔', '[', ']', ' '][..])
            .trim();
        let low = stripped.to_lowercase();
        if low.is_empty() {
            continue;
        }
        let is_exact = exact.contains(&low);
        let is_short_btn = e.kind == "button"
            && stripped.chars().count() <= 8
            && exact.iter().any(|w| low.contains(w.as_str()))
            && !["ターン", "以降", "効果", "使用"]
                .iter()
                .any(|&m| raw_clean.contains(m));
        let is_decline_checkbox = e.kind == "text"
            && (0.74..=0.81).contains(&e.centre()[1])
            && stripped.chars().count() <= 8
            && low.contains("受け取らない");
        if is_exact || is_short_btn || is_decline_checkbox {
            let state_rank = if e.state == "primary" {
                0
            } else if e.state != "dim" {
                1
            } else {
                2
            };
            let neg_y = -(round3(e.centre()[1]) * 1000.0).round() as i64;
            matches.push((
                if is_exact { 0 } else { 1 },
                if e.kind == "button" { 0 } else { 1 },
                state_rank,
                neg_y,
                i,
            ));
        }
    }
    matches.sort_by_key(|t| (t.0, t.1, t.2, t.3));
    matches.first().map(|t| t.4)
}

/// Parse candidate skill cards and action buttons on a card-pick / upgrade / delete / change screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_card_offers`.
pub fn parse_card_offers(items: &[SceneItem], catalog: &ScreenCatalog) -> CardOffers {
    let all_cands = extract_offers(
        items,
        &catalog.card_entries,
        &catalog.card_descs,
        &[&catalog.drink_entries, &catalog.item_entries],
        "card",
        false,
    );
    let preview_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].centre()[1] < 0.30)
        .cloned()
        .collect();
    let grid_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].centre()[1] >= 0.30)
        .cloned()
        .collect();

    let bottom_btns: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| e.kind == "button" && e.centre()[1] >= 0.78)
        .map(|(i, _)| i)
        .collect();
    const CONFIRM_WORDS_EXACT: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "強化する",
        "+強化する",
        "削除する",
        "チェンジする",
        "チエンジする",
        "決定する",
        "決定",
        "強化",
        "+強化",
        "削除",
        "チェンジ",
        "チエンジ",
        "チェン",
        "チエン",
    ];
    let mut confirm_idx: Option<usize> = None;
    'exact_loop: for &w in CONFIRM_WORDS_EXACT {
        let cw = clean_text(w);
        for &bi in &bottom_btns {
            if clean_text(&items[bi].text) == cw {
                confirm_idx = Some(bi);
                break 'exact_loop;
            }
        }
    }
    const CONFIRM_WORDS_CONTAINS: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "強化する",
        "削除する",
        "チェンジする",
        "チエンジする",
        "チェンジ",
        "チエンジ",
        "チェン",
        "チエン",
        "決定する",
        "決定",
    ];
    if confirm_idx.is_none() {
        for &bi in &bottom_btns {
            let ct = clean_text(&items[bi].text);
            if is_upgrade_confirm_text(&ct) {
                confirm_idx = Some(bi);
                break;
            }
        }
    }
    if confirm_idx.is_none() {
        'contains_loop: for &w in CONFIRM_WORDS_CONTAINS {
            let cw = clean_text(w);
            for &bi in &bottom_btns {
                let ct = clean_text(&items[bi].text);
                if ct.contains(&cw) && !ct.contains("ガイド") && !ct.contains("ない") {
                    confirm_idx = Some(bi);
                    break 'contains_loop;
                }
            }
        }
    }
    if confirm_idx.is_none() {
        let non_header_btns: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                e.kind == "button" && !(e.centre()[1] < 0.12 && e.centre()[0] < 0.45)
            })
            .map(|(i, _)| i)
            .collect();
        'fallback_loop: for &w in CONFIRM_WORDS_CONTAINS {
            let cw = clean_text(w);
            for &bi in &non_header_btns {
                if clean_text(&items[bi].text) == cw {
                    confirm_idx = Some(bi);
                    break 'fallback_loop;
                }
            }
        }
    }

    let selected_name = if let Some(first) = preview_cands.first() {
        Some(first.name.clone())
    } else if let Some(ci) = confirm_idx {
        if items[ci].state == "primary" && grid_cands.len() == 1 {
            Some(grid_cands[0].name.clone())
        } else {
            None
        }
    } else {
        None
    };

    let candidates = if !grid_cands.is_empty() {
        grid_cands
    } else if confirm_idx.is_some_and(|ci| items[ci].centre()[1] >= 0.78) {
        Vec::new()
    } else {
        all_cands
    };

    let is_select_acquire = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        let ct = clean_text(&e.text);
        cy < 0.10 && cx < 0.45 && ct.to_uppercase().contains("SELECT") && ct.contains("獲得")
    });

    let skip_el = find_picker_skip(items, &[]).map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let reroll_el = find_any(items, &["再抽選", "引き直す"], BUTTON_TEXT_KINDS)
        .map(|i| UiTarget::from_item(i, &items[i]));
    let recommended_el =
        find_any(items, &["おすすめ"], BUTTON_TEXT_KINDS).map(|i| UiTarget::from_item(i, &items[i]));

    let can_skip = skip_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state != "dim");
    let has_reroll = reroll_el.is_some();
    let rerolls_left = parse_rerolls_left(items, reroll_el.as_ref());
    let has_recommended = recommended_el.is_some();

    CardOffers {
        candidates,
        preview_candidates: preview_cands,
        skip_el,
        confirm_el,
        reroll_el,
        recommended_el,
        selected_name,
        is_select_acquire,
        can_skip,
        has_confirm,
        confirm_enabled,
        has_reroll,
        rerolls_left,
        has_recommended,
    }
}

/// Count of rerolls left: `0` when the button is dim, else the `あとN回` text inside the button
/// or within a small box around it (the card-removal counter sits on the other side of the screen).
fn parse_rerolls_left(items: &[SceneItem], reroll: Option<&UiTarget>) -> Option<u32> {
    let rr = reroll?;
    if rr.state == "dim" {
        return Some(0);
    }
    let parse = |text: &str| -> Option<u32> {
        let t = clean_text(text);
        let idx = t.find("あと")?;
        let digits: String = t[idx + "あと".len()..]
            .chars()
            .skip_while(|c| !c.is_ascii_digit())
            .take_while(|c| c.is_ascii_digit())
            .collect();
        if !t[idx..].contains('回') {
            return None;
        }
        digits.parse().ok()
    };
    if let Some(n) = parse(&rr.text) {
        return Some(n);
    }
    let [rx, ry] = rr.point;
    items
        .iter()
        .filter(|e| {
            let [cx, cy] = e.centre();
            (cx - rx).abs() < 0.2 && (cy - ry).abs() < 0.12
        })
        .find_map(|e| parse(&e.text))
}

fn extract_picker_selected_title(items: &[SceneItem]) -> Option<String> {
    extract_picker_selected_title_idx(items).map(|i| items[i].text.trim().to_string())
}

fn extract_picker_selected_title_idx(items: &[SceneItem]) -> Option<usize> {
    let mut cands: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let [cx, cy] = e.centre();
            e.kind == "text" && (0.35..=0.43).contains(&cy) && (0.20..=0.80).contains(&cx)
        })
        .collect();
    cands.sort_by(|(_, a), (_, b)| {
        let [ax, ay] = a.centre();
        let [bx, by] = b.centre();
        ay.total_cmp(&by)
            .then_with(|| (ax - 0.5).abs().total_cmp(&(bx - 0.5).abs()))
    });
    for (i, e) in cands {
        let txt = e.text.trim();
        if !txt.is_empty() && !is_ui_or_effect_text(txt) {
            return Some(i);
        }
    }
    None
}

fn extract_picker_selected_pitem_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let idx = extract_picker_selected_title_idx(items)?;
    let txt = items[idx].text.trim();
    let desc = collect_nearby_desc(items, idx, DescRegion::MidPreview);
    if let Some((matched, _)) = match_catalogue_with_desc(
        txt,
        desc.as_deref(),
        &catalog.item_entries,
        &catalog.item_descs,
        0.70,
    ) {
        if name_key(txt, false) == name_key(&matched, false) {
            return Some(txt.to_string());
        }
        return Some(matched);
    }
    Some(txt.to_string())
}

// POLICY[OFFER-04] Add keyword points instead of simulating the retained set.
/// Heuristic priority score for a `Pドリンク所持上限` row's effect description.
pub fn score_overflow_row_text(text: &str) -> f64 {
    let ct = clean_text(text);
    if ct.is_empty() {
        return 0.0;
    }
    let mut score = 0.0;
    let mut matched_extra_play = false;
    for &(kw, weight) in OVERFLOW_EFFECT_WEIGHTS {
        if ct.contains(kw) {
            if kw == "使用数追加" && matched_extra_play {
                continue;
            }
            if kw == "パラメータ上昇量" && ct.contains("パラメータ上昇量増加") {
                continue;
            }
            if kw == "スキルカード使用数追加" {
                matched_extra_play = true;
            }
            score += weight;
        }
    }
    score
}

fn parse_overflow_drink_rows(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    confirm_idx: Option<usize>,
) -> Vec<OverflowDrinkRow> {
    let recv_hdr = find_any(items, &["受け取ったドリンク"], BUTTON_TEXT_KINDS);
    let held_hdr = find_any(items, &["手持ちのドリンク"], BUTTON_TEXT_KINDS);

    let recv_bottom = recv_hdr.map_or(0.295, |i| {
        let b = items[i].box_or_default();
        b[1] as f64 + b[3] as f64
    });
    let held_top = held_hdr.map_or(0.445, |i| items[i].box_or_default()[1] as f64);
    let held_bottom = held_hdr.map_or(0.473, |i| {
        let b = items[i].box_or_default();
        b[1] as f64 + b[3] as f64
    });
    let bottom_limit = confirm_idx.map_or(0.855, |i| items[i].box_or_default()[1] as f64 - 0.01);

    let mut selected_bands: Vec<(f64, f64, Vec<String>)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        let b = e.box_or_default();
        let cy = e.centre()[1];
        if e.kind == "button"
            && b[2] as f64 >= 0.65
            && cy >= recv_bottom - 0.02
            && cy <= bottom_limit
        {
            let y1 = b[1] as f64;
            let y2 = b[1] as f64 + b[3] as f64;
            let mut texts = Vec::new();
            let ct = clean_text(&e.text);
            if !ct.is_empty() {
                texts.push(ct);
            }
            for (j, other) in items.iter().enumerate() {
                if j == i || !matches!(other.kind.as_str(), "text" | "button") {
                    continue;
                }
                if (other.box_or_default()[0] as f64) < 0.15 {
                    continue;
                }
                let ocy = other.centre()[1];
                if ocy >= y1 - 0.005 && ocy <= y2 + 0.005 {
                    let ot = clean_text(&other.text);
                    if !ot.is_empty() && !texts.contains(&ot) {
                        texts.push(ot);
                    }
                }
            }
            selected_bands.push((y1, y2, texts));
        }
    }

    let in_selected_band = |cy: f64| -> bool {
        selected_bands
            .iter()
            .any(|&(y1, y2, _)| cy >= y1 - 0.005 && cy <= y2 + 0.005)
    };

    let mut raw_rows: Vec<(f64, &'static str, String, bool)> = Vec::new();
    for (y1, y2, texts) in &selected_bands {
        let cy = (y1 + y2) / 2.0;
        let section = if cy < held_top { "received" } else { "held" };
        raw_rows.push((cy, section, texts.join(" "), true));
    }

    // Unselected received drink row.
    let mut recv_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "text" | "button")
                && (e.box_or_default()[0] as f64) >= 0.15
                && cy >= recv_bottom
                && cy < held_top - 0.005
                && !in_selected_band(cy)
                && !clean_text(&e.text).is_empty()
        })
        .collect();
    if !recv_els.is_empty() {
        recv_els.sort_by(|a, b| {
            let ab = a.box_or_default();
            let bb = b.box_or_default();
            let a_line = ((ab[1] as f64 + ab[3] as f64 * 0.5) / 0.015).round() as i32;
            let b_line = ((bb[1] as f64 + bb[3] as f64 * 0.5) / 0.015).round() as i32;
            a_line.cmp(&b_line).then_with(|| ab[0].total_cmp(&bb[0]))
        });
        let y1 = recv_els
            .iter()
            .map(|e| e.box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let y2 = recv_els
            .iter()
            .map(|e| {
                let b = e.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let text = recv_els
            .iter()
            .map(|e| clean_text(&e.text))
            .collect::<Vec<_>>()
            .join(" ");
        raw_rows.push(((y1 + y2) / 2.0, "received", text, false));
    }

    // Unselected held drink rows.
    let mut held_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "text" | "button")
                && (e.box_or_default()[0] as f64) >= 0.15
                && cy >= held_bottom
                && cy < bottom_limit
                && !in_selected_band(cy)
                && !clean_text(&e.text).is_empty()
        })
        .collect();
    held_els.sort_by(|a, b| {
        let ab = a.box_or_default();
        let bb = b.box_or_default();
        let a_line = ((ab[1] as f64 + ab[3] as f64 * 0.5) / 0.015).round() as i32;
        let b_line = ((bb[1] as f64 + bb[3] as f64 * 0.5) / 0.015).round() as i32;
        a_line.cmp(&b_line).then_with(|| ab[0].total_cmp(&bb[0]))
    });
    let mut clusters: Vec<Vec<&SceneItem>> = Vec::new();
    for e in held_els {
        if clusters.is_empty() {
            clusters.push(vec![e]);
            continue;
        }
        let prev_bottom = clusters
            .last()
            .unwrap()
            .iter()
            .map(|item| {
                let b = item.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        if (e.box_or_default()[1] as f64) - prev_bottom > 0.030 {
            clusters.push(vec![e]);
        } else {
            clusters.last_mut().unwrap().push(e);
        }
    }
    for cl in clusters {
        let y1 = cl
            .iter()
            .map(|e| e.box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let y2 = cl
            .iter()
            .map(|e| {
                let b = e.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let text = cl
            .iter()
            .map(|e| clean_text(&e.text))
            .collect::<Vec<_>>()
            .join(" ");
        raw_rows.push(((y1 + y2) / 2.0, "held", text, false));
    }

    for (idx, &fy) in OVERFLOW_ROW_FALLBACK_Y.iter().enumerate() {
        if !raw_rows.iter().any(|(cy, _, _, _)| (cy - fy).abs() < 0.055) {
            raw_rows.push((
                fy,
                if idx == 0 { "received" } else { "held" },
                String::new(),
                false,
            ));
        }
    }

    raw_rows.sort_by(|a, b| a.0.total_cmp(&b.0));
    raw_rows
        .into_iter()
        .enumerate()
        .map(|(i, (cy, section, text, selected))| {
            let drink_name = if text.is_empty() {
                None
            } else {
                match_catalogue_with_desc(
                    &text,
                    Some(&text),
                    &catalog.drink_entries,
                    &catalog.drink_descs,
                    0.68,
                )
                .map(|(n, _)| n)
            };
            OverflowDrinkRow {
                index: i,
                section: section.to_string(),
                text,
                point: [OVERFLOW_ROW_TAP_X, round4(cy)],
                selected,
                drink_name,
            }
        })
        .collect()
}

/// Parse candidate P-drinks (or P-items) and action buttons on a P-drink / P-item pick / swap / overflow screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_drink_offers`.
pub fn parse_drink_offers(items: &[SceneItem], catalog: &ScreenCatalog) -> DrinkOffers {
    let joined = all_clean_texts(items).join(" ");
    let is_overflow = is_drink_overflow_screen(items, &joined);
    if is_overflow {
        let confirm_idx = find_any(
            items,
            &["残す", "決定する", "決定", "交換する", "交換"],
            BUTTON_ONLY_KINDS,
        )
        .or_else(|| {
            let held_y = find_any(items, &["手持ちのドリンク"], BUTTON_TEXT_KINDS)
                .map_or(0.0, |i| items[i].box_or_default()[1] as f64);
            let words = ["残す", "決定する", "決定", "交換する", "交換"];
            items
                .iter()
                .enumerate()
                .filter(|(_, e)| {
                    e.kind == "text"
                        && (e.box_or_default()[1] as f64) > held_y
                        && words.iter().any(|w| clean_text(&e.text) == *w)
                })
                .max_by(|(_, a), (_, b)| a.centre()[1].total_cmp(&b.centre()[1]))
                .map(|(i, _)| i)
        });
        let remaining_select = find_overflow_remaining_re(&joined);
        let overflow_rows = parse_overflow_drink_rows(items, catalog, confirm_idx);
        let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| {
            c.state != "dim" && (c.kind == "button" || remaining_select == Some(0))
        });
        let slot_count = overflow_rows.len();
        return DrinkOffers {
            candidates: extract_offers(
                items,
                &catalog.drink_entries,
                &catalog.drink_descs,
                &[&catalog.card_entries, &catalog.item_entries],
                "drink",
                false,
            ),
            skip_el: None,
            confirm_el,
            replace_els: Vec::new(),
            slot_count,
            is_pitem: false,
            selected_name: None,
            is_overflow: true,
            overflow_rows,
            remaining_select,
            receive_blocked_by_cap: false,
            can_skip: false,
            has_confirm,
            confirm_enabled,
            replace_slots: 0,
        };
    }

    let replace_els: Vec<UiTarget> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            e.kind == "button" && {
                let ct = clean_text(&e.text);
                ["入れ替え", "交換", "破棄して獲得"]
                    .iter()
                    .any(|&w| ct.contains(w))
            }
        })
        .map(|(i, e)| UiTarget::from_item(i, e))
        .collect();

    let new_badges: Vec<&SceneItem> = items
        .iter()
        .filter(|e| clean_text(&e.text) == "NEW" && (0.58..=0.66).contains(&e.centre()[1]))
        .collect();
    let slot_count = if new_badges.len() == 2
        && new_badges
            .iter()
            .all(|b| (0.32..=0.68).contains(&b.centre()[0]))
    {
        2
    } else {
        3
    };

    let all_cands = extract_offers(
        items,
        &catalog.drink_entries,
        &catalog.drink_descs,
        &[&catalog.card_entries, &catalog.item_entries],
        "drink",
        false,
    );
    let bottom_btns: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| e.kind == "button" && e.centre()[1] >= 0.78)
        .map(|(i, _)| i)
        .collect();
    const CONFIRM_WORDS: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "交換する",
        "交換",
        "決定する",
        "決定",
    ];
    let mut confirm_idx: Option<usize> = None;
    'exact_loop: for &w in CONFIRM_WORDS {
        let cw = clean_text(w);
        for &bi in &bottom_btns {
            if clean_text(&items[bi].text) == cw {
                confirm_idx = Some(bi);
                break 'exact_loop;
            }
        }
    }
    if confirm_idx.is_none() {
        'contains_loop: for &w in CONFIRM_WORDS {
            let cw = clean_text(w);
            for &bi in &bottom_btns {
                let ct = clean_text(&items[bi].text);
                if contains_acquire_header(&ct, &cw) && !ct.contains("ガイド") && !ct.contains("ない")
                {
                    confirm_idx = Some(bi);
                    break 'contains_loop;
                }
            }
        }
    }
    if confirm_idx.is_none() {
        if let Some(cand) = find_any(items, CONFIRM_WORDS, BUTTON_ONLY_KINDS) {
            let ct = clean_text(&items[cand].text);
            if !ct.contains("ない") && !ct.contains("獲得時") {
                confirm_idx = Some(cand);
            }
        }
    }
    if confirm_idx.is_none() {
        confirm_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "text"
                && e.centre()[1] >= 0.78
                && ct.contains("受け取る")
                && !ct.contains("受け取らない")
            {
                Some(i)
            } else {
                None
            }
        });
    }

    let has_receive_confirm = confirm_idx.is_some_and(|ci| {
        let ct = clean_text(&items[ci].text);
        ct.contains("受け取る") && !ct.contains("受け取らない") && items[ci].centre()[1] >= 0.75
    });

    let tile_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].kind == "tile")
        .cloned()
        .collect();
    let preview_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| {
            let e = &items[c.element_index];
            e.kind == "text" && (0.34..=0.56).contains(&e.centre()[1])
        })
        .cloned()
        .collect();

    let candidates = if !tile_cands.is_empty() {
        tile_cands.clone()
    } else if has_receive_confirm && !preview_cands.is_empty() {
        all_cands
            .iter()
            .filter(|c| !preview_cands.contains(c))
            .cloned()
            .collect()
    } else {
        all_cands.clone()
    };

    let joined_no_passive_pitem = joined.replace("Pアイテム獲得時", "");
    let explicit_pitem = ["受け取るPアイテム", "Pアイテム選択", "Pアイテム獲得", "Pアイテム"]
        .iter()
        .any(|&w| joined_no_passive_pitem.contains(w))
        || matches_receive_pick_prompt(
            &joined_no_passive_pitem,
            8,
            &["Pアイテム", "アイテム", "アイテ"],
        );
    let explicit_drink = ["Pドリンク", "Pドリン", "ドリンク"]
        .iter()
        .any(|&w| joined.contains(w))
        || matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        || matches_drink_skip_prompt(&joined);

    let confirm_receive_primary =
        has_receive_confirm && confirm_idx.is_some_and(|ci| items[ci].state == "primary");
    let confirm_receive_enabled = has_receive_confirm
        && confirm_idx.is_some_and(|ci| {
            items[ci].state == "primary"
                || (items[ci].state != "dim" && !preview_cands.is_empty())
        });
    let has_bottom_cap_pill = items
        .iter()
        .any(|e| clean_text(&e.text).contains("Pドリンク所持上限") && e.centre()[1] >= 0.80);
    let receive_blocked_by_cap = has_receive_confirm
        && confirm_idx.is_some_and(|ci| items[ci].state == "dim")
        && has_bottom_cap_pill;
    let is_pitem =
        explicit_pitem || (!explicit_drink && all_cands.is_empty() && confirm_receive_primary);

    let mut selected_name: Option<String> =
        if !preview_cands.is_empty() && (!tile_cands.is_empty() || has_receive_confirm) {
            Some(preview_cands[0].name.clone())
        } else {
            None
        };
    if selected_name.is_none() && confirm_receive_enabled {
        selected_name = if is_pitem {
            extract_picker_selected_pitem_name(items, catalog)
        } else if let Some(first) = candidates.first() {
            Some(first.name.clone())
        } else {
            extract_picker_selected_title(items)
        };
    }

    let skip_el = find_picker_skip(items, &["破棄"]).map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let can_skip = skip_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state != "dim");
    let replace_slots = replace_els.len();

    DrinkOffers {
        candidates: if explicit_pitem { Vec::new() } else { candidates },
        skip_el,
        confirm_el,
        replace_els,
        slot_count,
        is_pitem,
        selected_name,
        is_overflow: false,
        overflow_rows: Vec::new(),
        remaining_select: None,
        receive_blocked_by_cap,
        can_skip,
        has_confirm,
        confirm_enabled,
        replace_slots,
    }
}

/// Shared structured parser for `upgrade_pick`, `delete_pick`, and `change_pick`.
pub fn parse_deck_picker(items: &[SceneItem], catalog: &ScreenCatalog, kind: &str) -> DeckPicker {
    let canonical_kind = match kind {
        "upgrade" | "upgrade_pick" => "upgrade_pick",
        "delete" | "delete_pick" => "delete_pick",
        "change" | "change_pick" => "change_pick",
        other => other,
    };
    let is_change = canonical_kind == "change_pick";
    let cp = parse_card_offers(items, catalog);
    let cancel_el = find_bottom_cancel(items).map(|i| UiTarget::from_item(i, &items[i]));
    let skip_el = cp.skip_el.clone().or_else(|| cancel_el.clone());
    let joined = all_clean_texts(items).join(" ");

    let mut trouble_candidates: Vec<String> = Vec::new();
    let mut selectable_candidates: Vec<OfferCandidate> = Vec::new();
    for c in &cp.candidates {
        let trouble = catalog.is_trouble_card(&c.name);
        if trouble && !trouble_candidates.contains(&c.name) {
            trouble_candidates.push(c.name.clone());
        }
        if is_change && (trouble || items[c.element_index].state == "dim") {
            continue;
        }
        selectable_candidates.push(c.clone());
    }

    let no_card_selected = joined.contains("スキルカードが選択されていません");
    let selected_name = if no_card_selected {
        None
    } else {
        cp.selected_name
    };
    let selected_base_name = selected_name
        .as_deref()
        .map(|s| base_card_name(s).to_string());
    let confirm_enabled = cp
        .confirm_el
        .as_ref()
        .is_some_and(|c| c.state != "dim")
        && !no_card_selected;
    let is_confirm_modal = match canonical_kind {
        "upgrade_pick" => joined.contains("スキルカードを強化しますか"),
        "delete_pick" => joined.contains("スキルカードを削除しますか"),
        "change_pick" => {
            joined.contains("スキルカードをチェンジしますか")
                || joined.contains("スキルカードチェンジ確認")
                || joined.contains("チェンジ確認")
        }
        _ => false,
    };

    DeckPicker {
        kind: canonical_kind.to_string(),
        candidates: cp.candidates,
        selectable_candidates,
        trouble_candidates,
        selected_name,
        selected_base_name,
        confirm_el: cp.confirm_el,
        confirm_enabled,
        can_skip: skip_el.is_some(),
        has_confirm: cp.has_confirm,
        skip_el,
        cancel_el,
        is_confirm_modal,
    }
}

fn fallback_consult_item_price(
    kind: &str,
    name: &str,
    catalog: &ScreenCatalog,
    master: Option<&ProduceMaster>,
) -> Option<i32> {
    let m = master?;
    let rarity = if kind == "drink" {
        catalog.drink_rarity(name)
    } else {
        catalog.card_rarity(name)
    };
    let mut cost = m.consult_cost(kind, 0, Some(rarity));
    if cost.is_none() && rarity == "N" {
        cost = m.consult_cost(kind, 0, Some("R"));
    }
    cost
}

const CUSTOM_OPTION_KEYWORDS: &[&str] = &[
    "パラメータ",
    "元気",
    "消費体力",
    "体力消費",
    "開始時手札",
    "好印象",
    "集中",
    "やる気",
    "好調",
    "絶好調",
    "全力値",
    "強気",
    "温存",
    "コスト値",
    "保留追加",
    "スキルカード使用数",
    "スキルカード強化追加",
    "レッスン中1回の制限",
    "制限削除",
    "持続効果",
    "効果追加",
    "効果変更",
    "条件変更",
    "成長追加",
    "成長変更",
    "上昇回数",
];

fn is_tokubetsu_customize_confirm_text(joined: &str) -> bool {
    (joined.contains("カスタマイズ確認")
        || joined.contains("スキルカードカスタマイズ確認")
        || joined.contains("カスタマイズしますか"))
        && joined.contains("Pポイント")
}

fn is_custom_option_label(ct: &str) -> bool {
    if ct.is_empty() || ct.chars().count() > 60 {
        return false;
    }
    if [
        "キャンセル",
        "戻る",
        "終了",
        "カスタマイズするスキルカード",
        "カスタマイズ確認",
        "詳細",
        "閉じる",
        "ガイド",
        "特別指導",
        "強化確認",
        "スキルカード強化",
        "スキルカード削除",
    ]
    .iter()
    .any(|&bad| ct.contains(bad))
    {
        return false;
    }
    CUSTOM_OPTION_KEYWORDS.iter().any(|&kw| ct.contains(kw))
}

fn parse_p_prefixed_price(ct: &str) -> Option<i32> {
    for prefix in ["Pポイント", "Ppt", "P"] {
        if let Some(rest) = ct.strip_prefix(prefix) {
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            if (2..=4).contains(&digits.len()) && digits.len() == rest.chars().count() {
                return digits.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n));
            }
        }
    }
    None
}

fn custom_option_price_in_text(raw: &str) -> Option<i32> {
    let ct = clean_text(raw);
    if let Some((v, _, _)) = find_price_p_re(&ct) {
        return Some(v);
    }
    if let Some(v) = parse_p_prefixed_price(&ct) {
        return Some(v);
    }
    let toks: Vec<&str> = raw.split_whitespace().collect();
    if let Some(last) = toks.last() {
        let lt = clean_text(last);
        if let Some(v) = parse_p_prefixed_price(&lt) {
            return Some(v);
        }
        if is_pure_int(&lt, 2, 3) {
            return lt.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n));
        }
    }
    None
}

fn nearby_custom_option_price(items: &[SceneItem], target_idx: usize) -> Option<i32> {
    if let Some(v) = custom_option_price_in_text(&items[target_idx].text) {
        return Some(v);
    }
    let [tx, ty] = items[target_idx].centre();
    let mut best: Option<(u8, f64, i32)> = None;
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let [ox, oy] = other.centre();
        let dy = (oy - ty).abs();
        if dy > 0.045 || oy >= 0.82 || (ox - tx).abs() > 0.75 {
            continue;
        }
        let oct = clean_text(&other.text);
        if let Some((v, _, _)) = find_price_p_re(&oct) {
            let key = (0, dy);
            if best.is_none_or(|b| key < (b.0, b.1)) {
                best = Some((0, dy, v));
            }
        } else if let Some(v) = parse_p_prefixed_price(&oct) {
            let key = (0, dy);
            if best.is_none_or(|b| key < (b.0, b.1)) {
                best = Some((0, dy, v));
            }
        } else if ox >= tx && is_pure_int(&oct, 2, 3) {
            if let Ok(v) = oct.parse::<i32>() {
                if (10..=500).contains(&v) {
                    let key = (1, dy);
                    if best.is_none_or(|b| key < (b.0, b.1)) {
                        best = Some((1, dy, v));
                    }
                }
            }
        }
    }
    best.map(|(_, _, v)| v)
}

fn find_custom_picker_cancel_idx(items: &[SceneItem]) -> Option<usize> {
    if let Some(idx) = find_bottom_cancel(items) {
        return Some(idx);
    }
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.contains("終了確認") || ct.chars().count() > 10 {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['×', '✕', 'X', 'x', '←', 'メ', '・', ' '][..])
            .trim();
        if matches!(stripped, "キャンセル" | "戻る") || ct.ends_with("キャンセル") {
            return Some(i);
        }
    }
    None
}

fn find_custom_picker_confirm_idx(items: &[SceneItem]) -> Option<usize> {
    let bottom: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.centre()[1] >= 0.78
                && !ct.contains("キャンセル")
                && !ct.contains("戻る")
                && !ct.contains("終了")
                && !ct.contains("確認")
                && !ct.contains("ガイド")
        })
        .map(|(i, _)| i)
        .collect();
    const WORDS: &[&str] = &["カスタマイズする", "カスタマイズ", "決定する", "決定"];
    for &w in WORDS {
        let cw = clean_text(w);
        for &bi in &bottom {
            let stripped = clean_text(&items[bi].text)
                .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
                .trim()
                .to_string();
            if stripped == cw {
                return Some(bi);
            }
        }
    }
    for &w in WORDS {
        let cw = clean_text(w);
        for &bi in &bottom {
            let ct = clean_text(&items[bi].text);
            if items[bi].centre()[0] >= 0.40 && ct.chars().count() <= 12 && ct.contains(&cw) {
                return Some(bi);
            }
        }
    }
    None
}

fn extract_custom_options(items: &[SceneItem], p_points: Option<i32>) -> Vec<CustomOptionRow> {
    let mut rows: Vec<(u8, CustomOptionRow)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.28 || cy > 0.82 || (cy < 0.12 && cx < 0.45) {
            continue;
        }
        let b = e.box_or_default();
        let mut label_text = e.text.trim().to_string();
        let mut ct = clean_text(&label_text);
        if e.kind == "button" && !is_custom_option_label(&ct) && b[2] >= 0.35 {
            let bx1 = b[0] as f64 - 0.02;
            let bx2 = (b[0] + b[2]) as f64 + 0.02;
            let by1 = b[1] as f64 - 0.015;
            let by2 = (b[1] + b[3]) as f64 + 0.015;
            for other in items {
                if other.kind != "text" {
                    continue;
                }
                let [ox, oy] = other.centre();
                if (bx1..=bx2).contains(&ox) && (by1..=by2).contains(&oy) {
                    let oct = clean_text(&other.text);
                    if is_custom_option_label(&oct) {
                        label_text = other.text.trim().to_string();
                        ct = oct;
                        break;
                    }
                }
            }
        }
        if !is_custom_option_label(&ct) {
            continue;
        }
        let cost = nearby_custom_option_price(items, i);
        if e.kind == "text" && (cy < 0.32 || cost.is_none()) {
            continue;
        }
        let mut has_maxed_marker = false;
        for (j, other) in items.iter().enumerate() {
            let [ox, oy] = other.centre();
            if (oy - cy).abs() > 0.045 || ox < 0.04 || ox > 0.96 {
                continue;
            }
            let oct = clean_text(&other.text).to_uppercase();
            if ["カスタマイズ済", "取得済", "MAX", "上限", "選択不可", "購入済", "SOLD"]
                .iter()
                .any(|&m| oct.contains(m))
            {
                has_maxed_marker = true;
                break;
            }
            if j != i && e.kind == "text" && other.kind == "button" && other.state == "dim" {
                has_maxed_marker = true;
                break;
            }
        }
        let unaffordable = p_points.is_some_and(|p| cost.is_some_and(|c| c > p));
        let dimmed = e.state == "dim" || has_maxed_marker || unaffordable;
        let selected = e.state == "primary";
        let kind_rank = if e.kind == "button" { 0 } else { 1 };
        rows.push((
            kind_rank,
            CustomOptionRow {
                text: label_text,
                cost,
                dimmed,
                selected,
                box_xywh: b,
                point: [round4(cx), round4(cy)],
                element_index: i,
                state: e.state.clone(),
            },
        ));
    }
    rows.sort_by(|a, b| {
        round2(a.1.point[1])
            .total_cmp(&round2(b.1.point[1]))
            .then_with(|| a.0.cmp(&b.0))
            .then_with(|| a.1.point[0].total_cmp(&b.1.point[0]))
    });
    let mut dedup: Vec<CustomOptionRow> = Vec::new();
    for (_, row) in rows {
        if let Some(prev) = dedup
            .iter_mut()
            .find(|p| (p.point[1] - row.point[1]).abs() < 0.04)
        {
            if prev.cost.is_none() && row.cost.is_some() {
                prev.cost = row.cost;
            }
            if row.dimmed {
                prev.dimmed = true;
            }
            if row.selected {
                prev.selected = true;
            }
            continue;
        }
        dedup.push(row);
    }
    dedup
}

fn is_full_hp_recovery_confirm_modal(items: &[SceneItem], joined: &str) -> bool {
    let has_confirm_header = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text" | "dialog") && clean_text(&e.text) == "確認"
    });
    let has_full_hp_copy = (joined.contains("体力が最大")
        || joined.contains("最大なので")
        || joined.contains("最大のため"))
        && joined.contains("回復効果は発動しません")
        && joined.contains("次に進みますか");
    let has_cancel_left = items.iter().any(|e| {
        e.kind == "button"
            && e.state != "dim"
            && e.centre()[0] < 0.50
            && e.centre()[1] >= 0.75
            && clean_text(&e.text).contains("キャンセル")
    });
    let has_select_right = items.iter().any(|e| {
        e.kind == "button"
            && e.state != "dim"
            && e.centre()[0] >= 0.50
            && e.centre()[1] >= 0.75
            && clean_text(&e.text) == "選択する"
    });
    let has_disqualifier = FULL_HP_RECOVERY_MODAL_DISQUALIFIERS
        .iter()
        .any(|&bad| joined.contains(bad));
    has_confirm_header
        && has_full_hp_copy
        && has_cancel_left
        && has_select_right
        && !has_disqualifier
}

fn detect_custom_picker(items: &[SceneItem], joined: &str, p_points: Option<i32>) -> bool {
    if joined.contains("カスタマイズするスキルカード")
        || is_tokubetsu_customize_confirm_text(joined)
        || CONSULT_EXIT_CONFIRM_MARKERS
            .iter()
            .any(|&w| joined.contains(w))
    {
        return false;
    }
    let has_cancel = find_custom_picker_cancel_idx(items).is_some();
    if !has_cancel {
        return false;
    }
    let has_confirm = find_custom_picker_confirm_idx(items).is_some();
    let options = extract_custom_options(items, p_points);
    !options.is_empty()
        || (has_confirm && (joined.contains("特別指導") || joined.contains("カスタマイズ")))
}

fn find_modal_confirm_idx(
    items: &[SceneItem],
    words: &[&str],
    min_y: f64,
) -> Option<usize> {
    let mut bottom: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.centre()[1] >= min_y
                && e.state != "dim"
                && !ct.contains("確認")
                && !ct.contains("キャンセル")
                && !ct.contains("いいえ")
        })
        .map(|(i, _)| i)
        .collect();
    if bottom.is_empty() {
        bottom = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                let ct = clean_text(&e.text);
                e.kind == "button"
                    && e.state != "dim"
                    && !ct.contains("確認")
                    && !ct.contains("キャンセル")
                    && !ct.contains("いいえ")
                    && !ct.contains("特別指導")
            })
            .map(|(i, _)| i)
            .collect();
    }
    for &w in words {
        let cw = clean_text(w);
        for &bi in &bottom {
            if clean_text(&items[bi].text) == cw {
                return Some(bi);
            }
        }
    }
    for &w in words {
        let cw = clean_text(w);
        for &bi in &bottom {
            if clean_text(&items[bi].text).contains(&cw) {
                return Some(bi);
            }
        }
    }
    bottom
        .iter()
        .copied()
        .find(|&bi| items[bi].state == "primary")
}

fn find_tokubetsu_hub_customize_idx(items: &[SceneItem]) -> Option<usize> {
    let mut candidates: Vec<(u8, u8, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !BUTTON_TEXT_KINDS.contains(&e.kind.as_str()) {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.12 && cx < 0.45 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty()
            || ct.contains("カスタマイズするスキルカード")
            || ct.contains("確認")
            || ct.contains("済")
        {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
            .trim();
        let exact_rank = match stripped {
            "スキルカードをカスタマイズ" | "カスタマイズする" | "カスタマイズ" => Some(0u8),
            _ if cy >= 0.55 && ct.chars().count() <= 14 && ct.contains("カスタマイズ") => {
                Some(1u8)
            }
            _ => None,
        };
        if let Some(rank) = exact_rank {
            let kind_rank = if e.kind == "button" { 0 } else { 1 };
            candidates.push((kind_rank, rank, i));
        }
    }
    candidates.sort_by_key(|t| (t.0, t.1));
    candidates.first().map(|t| t.2)
}

fn find_tokubetsu_hub_upgrade_idx(items: &[SceneItem]) -> Option<usize> {
    let mut candidates: Vec<(u8, u8, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if e.kind != "button" || e.state == "dim" || is_sold_out_el(items, i) {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.12 && cx < 0.45 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty()
            || ct.contains("確認")
            || ct.contains("できません")
            || ct.contains("追加")
            || ct.contains("カスタマイズ")
            || ct.contains("終了")
        {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
            .trim();
        let exact_rank = match stripped {
            "スキルカードを強化" | "スキルカード強化" | "強化する" | "強化" => Some(0u8),
            _ if cy >= 0.55 && ct.chars().count() <= 12 && ct.contains("強化") => Some(1u8),
            _ => None,
        };
        if let Some(rank) = exact_rank {
            let kind_rank = if e.kind == "button" { 0 } else { 1 };
            candidates.push((kind_rank, rank, i));
        }
    }
    candidates.sort_by_key(|t| (t.0, t.1));
    candidates.first().map(|t| t.2)
}

fn extract_top_preview_card_name(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    max_y: f64,
) -> Option<String> {
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        (items[a].kind != "text")
            .cmp(&(items[b].kind != "text"))
            .then_with(|| round2(ay).total_cmp(&round2(by)))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    for idx in order {
        let e = &items[idx];
        let [cx, cy] = e.centre();
        if cy >= max_y || e.kind == "dialog" {
            continue;
        }
        if cy < 0.12 && cx < 0.45 && e.kind == "button" {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.contains("カスタマイズするスキルカード") || ct.contains("特別指導") {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::TopPreview);
        if let Some((c_match, _)) = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        ) {
            return Some(c_match);
        }
    }
    None
}

/// Parse the in-produce 相談 / 特別指導 shop screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_consult_screen`.
pub fn parse_consult_shop(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    master: Option<&ProduceMaster>,
    upgrade_count: i32,
    delete_count: i32,
) -> ConsultShop {
    let joined = all_clean_texts(items).join(" ");
    let p_points = parse_ppoints_from_elements(items);
    let is_exit_confirm = CONSULT_EXIT_CONFIRM_MARKERS
        .iter()
        .any(|&w| joined.contains(w));
    let is_exchange_confirm = joined.contains("交換確認") && joined.contains("Pポイント");
    let is_customize_confirm = is_tokubetsu_customize_confirm_text(&joined);

    if is_exit_confirm {
        let mut bottom: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                let ct = clean_text(&e.text);
                e.kind == "button"
                    && e.centre()[1] >= 0.82
                    && e.centre()[0] >= 0.45
                    && e.state != "dim"
                    && !ct.contains("終了確認")
                    && !ct.contains("キャンセル")
                    && !ct.contains("いいえ")
            })
            .map(|(i, _)| i)
            .collect();
        bottom.sort_by(|&a, &b| {
            (items[a].state != "primary")
                .cmp(&(items[b].state != "primary"))
                .then_with(|| items[b].centre()[0].total_cmp(&items[a].centre()[0]))
        });
        let mut confirm_idx: Option<usize> = None;
        'exit_loop: for &w in &["終了する", "決定", "決定する", "はい", "終了"] {
            let cw = clean_text(w);
            for &bi in &bottom {
                if clean_text(&items[bi].text) == cw {
                    confirm_idx = Some(bi);
                    break 'exit_loop;
                }
            }
        }
        if confirm_idx.is_none() {
            confirm_idx = bottom
                .iter()
                .copied()
                .find(|&bi| items[bi].state == "primary");
        }
        let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            confirm_el,
            is_exit_confirm: true,
            is_tokubetsu_shido: joined.contains("特別指導"),
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if is_customize_confirm {
        let confirm_el = find_modal_confirm_idx(
            items,
            &["カスタマイズする", "カスタマイズ", "決定", "決定する", "はい"],
            0.78,
        )
        .map(|i| UiTarget::from_item(i, &items[i]));
        let cancel_el = find_custom_picker_cancel_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        let selected_name = extract_top_preview_card_name(items, catalog, 0.40);
        return ConsultShop {
            p_points,
            cancel_el,
            confirm_el,
            selected_name,
            is_customize_confirm: true,
            is_tokubetsu_shido: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if is_exchange_confirm {
        let confirm_el = find_modal_confirm_idx(
            items,
            &["交換", "交換する", "購入", "決定", "はい"],
            0.78,
        )
        .map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            confirm_el,
            is_exchange_confirm: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if detect_custom_picker(items, &joined, p_points) {
        let custom_options = extract_custom_options(items, p_points);
        let cancel_el =
            find_custom_picker_cancel_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let confirm_el =
            find_custom_picker_confirm_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let selected_name = extract_top_preview_card_name(items, catalog, 0.40);
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            custom_options,
            cancel_el,
            confirm_el,
            selected_name,
            is_tokubetsu_shido: true,
            is_custom_picker: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if joined.contains("カスタマイズするスキルカード")
        || (joined.contains("特別指導")
            && (joined.contains("カスタマイズ") || joined.contains("終了")))
    {
        let dp = parse_deck_picker(items, catalog, "upgrade_pick");
        let cards: Vec<OfferCandidate> = dp
            .candidates
            .into_iter()
            .filter(|c| items[c.element_index].centre()[1] >= 0.30 || items[c.element_index].kind == "tile")
            .collect();
        let no_card_selected = joined.contains("スキルカードが選択されていません")
            || joined.contains("カスタマイズするスキルカードを");
        let selected_name = if no_card_selected {
            None
        } else {
            dp.selected_name
                .or_else(|| extract_top_preview_card_name(items, catalog, 0.30))
        };
        let customize_el =
            find_tokubetsu_hub_customize_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let upgrade_idx = find_tokubetsu_hub_upgrade_idx(items);
        let mut up_price = upgrade_idx.and_then(|i| nearby_price(items, i));
        if upgrade_idx.is_some() && up_price.is_none() {
            up_price = master.and_then(|m| m.consult_cost("upgrade", upgrade_count, None));
        }
        let upgrade_el = upgrade_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let exit_el = find_consult_exit(items, &["終了", "戻る"]);
        let can_customize = customize_el.is_some();
        let can_upgrade = upgrade_el.is_some();
        let can_exit = exit_el.is_some();
        return ConsultShop {
            p_points,
            cards,
            upgrade_el,
            customize_el,
            exit_el,
            upgrade_cost: up_price,
            selected_name,
            is_tokubetsu_shido: true,
            can_upgrade,
            can_customize,
            can_exit,
            ..ConsultShop::default()
        };
    }

    let mut upgrade_idx = find_exact_or_contains(items, &["スキルカード強化"], BUTTON_TEXT_KINDS);
    if upgrade_idx.is_none() {
        upgrade_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "button"
                && (0.65..=0.82).contains(&e.centre()[1])
                && ct.contains("強化")
                && !ct.contains("削除")
            {
                Some(i)
            } else {
                None
            }
        });
    }
    if upgrade_idx.is_some_and(|i| is_sold_out_el(items, i)) {
        upgrade_idx = None;
    }

    let mut delete_idx = find_exact_or_contains(items, &["スキルカード削除"], BUTTON_TEXT_KINDS);
    if delete_idx.is_none() {
        delete_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "button"
                && (0.65..=0.82).contains(&e.centre()[1])
                && ct.contains("削除")
                && !ct.contains("強化")
            {
                Some(i)
            } else {
                None
            }
        });
    }
    if delete_idx.is_some_and(|i| is_sold_out_el(items, i)) {
        delete_idx = None;
    }

    let exchange_idx = find_exact_or_contains(
        items,
        &["スキルカード交換", "スキルカードチェンジ"],
        BUTTON_TEXT_KINDS,
    );
    let exit_idx = find_consult_exit_idx(items, &["相談を終了", "相談終了", "終了", "戻る"]);
    let confirm_idx = find_exact_or_contains(
        items,
        &["交換する", "購入する", "購入", "決定する", "決定", "はい"],
        BUTTON_ONLY_KINDS,
    );

    // Top preview box (y < 0.27).
    let mut preview_order: Vec<usize> = (0..items.len()).collect();
    preview_order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        (items[a].kind != "text")
            .cmp(&(items[b].kind != "text"))
            .then_with(|| round2(ay).total_cmp(&round2(by)))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    let mut selected_name: Option<String> = None;
    for idx in preview_order {
        let e = &items[idx];
        if e.centre()[1] >= 0.27 || e.kind == "dialog" {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::TopPreview);
        let c_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        );
        let d_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.drink_entries,
            &catalog.drink_descs,
            0.68,
        );
        let c_score = c_hit.as_ref().map_or(0.0, |(_, s)| *s);
        if let Some((d_match, d_score)) = d_hit {
            if d_score >= c_score {
                selected_name = Some(d_match);
                break;
            }
        }
        if let Some((c_match, _)) = c_hit {
            selected_name = Some(c_match);
            break;
        }
    }

    // Shop grid items (y >= 0.27).
    let mut grid_order: Vec<usize> = (0..items.len()).collect();
    grid_order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    let mut cards: Vec<OfferCandidate> = Vec::new();
    let mut drinks: Vec<OfferCandidate> = Vec::new();
    let mut seen_spots: Vec<[f64; 2]> = Vec::new();
    for idx in grid_order {
        let e = &items[idx];
        if e.kind == "dialog" || e.centre()[1] < 0.27 {
            continue;
        }
        if is_sold_out_el(items, idx) {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::OfferBox);
        let c_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        );
        let d_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.drink_entries,
            &catalog.drink_descs,
            0.68,
        );
        if c_hit.is_none() && d_hit.is_none() {
            continue;
        }
        let pt = e.centre();
        if seen_spots
            .iter()
            .any(|s| (pt[0] - s[0]).abs() < 0.05 && (pt[1] - s[1]).abs() < 0.05)
        {
            continue;
        }
        seen_spots.push(pt);
        let price = nearby_price(items, idx);
        let c_score = c_hit.as_ref().map_or(0.0, |(_, s)| *s);
        if let Some((d_match, d_score)) = d_hit {
            if d_score >= c_score {
                let eff_price = price.or_else(|| {
                    fallback_consult_item_price("drink", &d_match, catalog, master)
                });
                drinks.push(OfferCandidate {
                    name: d_match,
                    raw_text: e.text.trim().to_string(),
                    match_score: d_score,
                    box_xywh: e.box_or_default(),
                    point: [round4(pt[0]), round4(pt[1])],
                    element_index: idx,
                    price: eff_price,
                    kind: "drink".to_string(),
                });
                continue;
            }
        }
        if let Some((c_match, c_score)) = c_hit {
            let eff_price =
                price.or_else(|| fallback_consult_item_price("card", &c_match, catalog, master));
            cards.push(OfferCandidate {
                name: c_match,
                raw_text: e.text.trim().to_string(),
                match_score: c_score,
                box_xywh: e.box_or_default(),
                point: [round4(pt[0]), round4(pt[1])],
                element_index: idx,
                price: eff_price,
                kind: "card".to_string(),
            });
        }
    }

    let mut up_price = upgrade_idx.and_then(|i| nearby_price(items, i));
    if upgrade_idx.is_some() && up_price.is_none() {
        up_price = master.and_then(|m| m.consult_cost("upgrade", upgrade_count, None));
    }
    let mut del_price = delete_idx.and_then(|i| nearby_price(items, i));
    if delete_idx.is_some() && del_price.is_none() {
        del_price = master.and_then(|m| m.consult_cost("delete", delete_count, None));
    }

    let upgrade_el = upgrade_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let delete_el = delete_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let exchange_el = exchange_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let exit_el = exit_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));

    let can_upgrade = upgrade_el.is_some();
    let can_delete = delete_el.is_some();
    let can_exchange = exchange_el.is_some();
    let can_exit = exit_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");

    ConsultShop {
        p_points,
        cards,
        drinks,
        custom_options: Vec::new(),
        upgrade_el,
        delete_el,
        exchange_el,
        customize_el: None,
        exit_el,
        cancel_el: None,
        confirm_el,
        upgrade_cost: up_price,
        delete_cost: del_price,
        selected_name,
        is_exchange_confirm: false,
        is_customize_confirm: false,
        is_exit_confirm: false,
        is_tokubetsu_shido: false,
        is_custom_picker: false,
        can_upgrade,
        can_delete,
        can_exchange,
        can_customize: false,
        can_exit,
        has_confirm,
        confirm_enabled,
    }
}

const EVENT_CONTROL_WORDS: &[&str] = &[
    "スキップ",
    "SKIP",
    "早送り",
    "オート",
    "AUTO",
    "ログ",
    "メニュー",
    "非表示",
    "次へ",
    "OK",
    "閉じる",
];

const CHOICE_EFFECT_KEYWORDS: &[&str] = &[
    "体力",
    "回復",
    "上昇",
    "獲得",
    "Pドリンク",
    "スキルカード",
    "Pポイント",
    "チェンジ",
];

fn is_japanese_char(c: char) -> bool {
    matches!(c, '\u{3040}'..='\u{30FF}' | '\u{4E00}'..='\u{9FFF}')
}

fn assemble_loose_event_tooltip(
    items: &[SceneItem],
    choice_indices: &[usize],
    control_indices: &HashSet<usize>,
) -> Option<String> {
    let min_choice_top = choice_indices
        .iter()
        .map(|&ci| items[ci].box_or_default()[1] as f64)
        .fold(f64::INFINITY, f64::min);
    if !min_choice_top.is_finite() {
        return None;
    }
    let mut top_bound = 0.32_f64;
    for e in items {
        if e.kind != "text" {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.24..=0.33).contains(&cy) {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.starts_with('/') || ct == "13000" || ct.ends_with("3000") {
            let b = e.box_or_default();
            top_bound = top_bound.max((b[1] as f64) + (b[3] as f64) + 0.005);
        }
    }

    let mut collected: Vec<usize> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if control_indices.contains(&i) || e.kind != "text" {
            continue;
        }
        let ct = clean_text(&e.text);
        let char_count = ct.chars().count();
        let is_single_jp = char_count == 1 && ct.chars().next().is_some_and(is_japanese_char);
        if ct.is_empty()
            || EVENT_CONTROL_WORDS.contains(&ct.as_str())
            || (char_count <= 1 && !is_single_jp)
            || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
            || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
            || is_pure_int(&ct, 1, 4)
            || ct.starts_with('/')
            || MEMORY_ABILITY_ROW_MARKERS
                .iter()
                .any(|&m| ct.contains(&clean_text(m)))
        {
            continue;
        }
        let cy = e.centre()[1];
        if cy < top_bound || cy > min_choice_top - 0.015 {
            continue;
        }
        let b = e.box_or_default();
        if (b[0] as f64) >= 0.48
            && (b[2] as f64) <= 0.48
            && (b[3] as f64) <= 0.055
            && (cy - min_choice_top).abs() < 0.04
        {
            continue;
        }
        collected.push(i);
    }
    if collected.is_empty() {
        return None;
    }

    collected.sort_by(|&a, &b| {
        items[a]
            .centre()[1]
            .total_cmp(&items[b].centre()[1])
            .then_with(|| items[a].box_or_default()[0].total_cmp(&items[b].box_or_default()[0]))
    });

    let mut rows: Vec<(f64, f64, Vec<usize>)> = Vec::new();
    for idx in collected {
        let cy = items[idx].centre()[1];
        let h = items[idx].box_or_default()[3] as f64;
        if let Some((row_cy, row_h, group)) = rows.last_mut() {
            if (cy - *row_cy).abs() <= 0.6 * h.max(*row_h).max(1e-6) {
                let n = group.len() as f64;
                *row_cy = (*row_cy * n + cy) / (n + 1.0);
                *row_h = row_h.max(h);
                group.push(idx);
                continue;
            }
        }
        rows.push((cy, h, vec![idx]));
    }

    let mut line_texts: Vec<String> = Vec::new();
    let mut prev_row_bottom: Option<f64> = None;
    for (_, _, mut group) in rows {
        group.sort_by(|&a, &b| {
            items[a].box_or_default()[0].total_cmp(&items[b].box_or_default()[0])
        });
        if (items[group[0]].box_or_default()[0] as f64) >= 0.48 {
            continue;
        }
        let row_top = group
            .iter()
            .map(|&idx| items[idx].box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let row_bottom = group
            .iter()
            .map(|&idx| {
                let b = items[idx].box_or_default();
                (b[1] as f64) + (b[3] as f64)
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let row_chars: usize = group
            .iter()
            .map(|&idx| clean_text(&items[idx].text).chars().count())
            .sum();
        if row_chars <= 1 {
            // Only keep a single-character wrapped line (e.g. trailing `ジ` in
            // `...にチェン` + `ジ`) when it directly continues a preceding line.
            if prev_row_bottom.is_none_or(|pb| row_top - pb > 0.06) {
                continue;
            }
        }
        prev_row_bottom = Some(row_bottom);
        for idx in group {
            let t = items[idx].text.trim();
            if !t.is_empty() {
                line_texts.push(t.to_string());
            }
        }
    }
    let joined = line_texts.join(" ");
    if joined.is_empty() {
        return None;
    }
    let norm = clean_text(&joined);
    if EVENT_TOOLTIP_MARKERS.iter().any(|&m| norm.contains(m))
        || CHOICE_EFFECT_KEYWORDS.iter().any(|&k| norm.contains(k))
    {
        Some(joined)
    } else {
        None
    }
}

/// Parse produce dialogue / event options, two-tap preview state, and skip controls.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_event_screen`.
pub fn parse_event_choices(items: &[SceneItem]) -> EventChoices {
    let skip_idx = find_any(items, &["スキップ", "SKIP"], BUTTON_TEXT_ICON_KINDS);
    let fast_idx = items.iter().position(is_fast_forward_item);
    let advance_idx = find_any(items, &["次へ", "OK", "閉じる"], BUTTON_ONLY_KINDS);

    let mut control_indices: HashSet<usize> = HashSet::new();
    for idx in [skip_idx, fast_idx, advance_idx].into_iter().flatten() {
        control_indices.insert(idx);
    }

    let arrow_ys: Vec<f64> = items
        .iter()
        .filter(|e| {
            matches!(clean_text(&e.text).as_str(), ">>" | ">" | "»" | "》")
                && (0.46..=0.78).contains(&e.centre()[1])
        })
        .map(|e| e.centre()[1])
        .collect();

    let centered_reveal_tile: Option<([f64; 4], String)> = items.iter().find_map(|e| {
        let [cx, cy] = e.centre();
        (e.kind == "tile"
            && e.tile_class != "drink"
            && (0.25..=0.75).contains(&cx)
            && (0.32..=0.66).contains(&cy))
        .then(|| {
            (
                e.box_or_default().map(f64::from),
                base_card_name(&clean_text(&e.text)).to_string(),
            )
        })
    });

    let mut raw_choices: Vec<usize> = Vec::new();
    let mut tooltip_indices: Vec<usize> = Vec::new();
    let mut right_badge_indices: Vec<usize> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if control_indices.contains(&i) || e.kind != "button" {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty() || EVENT_CONTROL_WORDS.contains(&ct.as_str()) {
            continue;
        }
        if ct.chars().count() <= 1
            || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
            || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
            || is_pure_int(&ct, 1, 4)
            || MEMORY_ABILITY_ROW_MARKERS
                .iter()
                .any(|&m| ct.contains(&clean_text(m)))
        {
            continue;
        }
        let cy = e.centre()[1];
        if let Some((tile_box, ref tile_base)) = centered_reveal_tile {
            if (0.56..=0.78).contains(&cy) {
                let stripped = strip_trailing_badge_suffix(
                    ct.trim_matches(is_pitem_title_trim_char).trim(),
                )
                .trim();
                let is_non_primary_reveal = e.state != "primary"
                    && (matches!(ct.as_str(), "レッスン中1回" | "重複不可" | "消去")
                        || match_trouble_card_name(stripped).is_some());
                let matches_tile_card = !tile_base.is_empty() && base_card_name(stripped) == tile_base;
                let matches_reveal_title_text = items.iter().any(|t| {
                    t.kind == "text"
                        && clean_text(&t.text) == ct
                        && t.centre()[1] >= tile_box[1] + tile_box[3] * 0.5
                        && t.centre()[1] < cy
                });
                if is_non_primary_reveal || matches_tile_card || matches_reveal_title_text {
                    continue;
                }
            }
        }
        let b = e.box_or_default();
        if e.state != "primary"
            && (0.44..=0.78).contains(&cy)
            && (b[0] as f64) >= 0.48
            && (b[2] as f64) <= 0.48
            && (b[3] as f64) <= 0.055
        {
            right_badge_indices.push(i);
            continue;
        }
        if EVENT_TOOLTIP_MARKERS.iter().any(|&m| ct.contains(m)) {
            if (0.35..=0.78).contains(&cy) {
                tooltip_indices.push(i);
            }
            continue;
        }
        if (0.46..=0.78).contains(&cy) {
            raw_choices.push(i);
        }
    }

    let has_left_aligned_pill = raw_choices
        .iter()
        .any(|&i| (items[i].box_or_default()[0] as f64) < 0.18);

    let mut choice_indices: Vec<usize> = Vec::new();
    for &i in &raw_choices {
        let e = &items[i];
        let b = e.box_or_default();
        if has_left_aligned_pill && (b[0] as f64) >= 0.25 {
            tooltip_indices.push(i);
            continue;
        }
        let ct = clean_text(&e.text);
        let cy = e.centre()[1];
        let has_arrow = arrow_ys.iter().any(|&ay| (ay - cy).abs() < 0.04);
        let is_speaker_zone = (0.68..=0.78).contains(&cy)
            && (b[0] as f64) < 0.25
            && ((b[2] as f64) < 0.55 || (e.state == "dim" && (b[3] as f64) <= 0.045))
            && !has_arrow
            && !matches_event_delta_re(&ct)
            && !CHOICE_EFFECT_KEYWORDS.iter().any(|&k| ct.contains(k));
        if is_speaker_zone {
            let has_dialogue_below = items.iter().enumerate().any(|(j, t)| {
                j != i
                    && t.kind == "text"
                    && {
                        let tcy = t.centre()[1];
                        tcy >= cy + 0.01 && tcy <= 0.90
                    }
                    && clean_text(&t.text).chars().count() >= 2
            });
            if has_dialogue_below || (raw_choices.len() == 1 && ct.chars().count() <= 10) {
                continue;
            }
        }
        choice_indices.push(i);
    }

    // Recover unaffordable/dimmed choice pills emitted as `kind == "text"` (e.g. `-80 P`
    // `おでかけ` or stamina-cost `授業` choices when greyed out) so scheduled 3-choice
    // activity menus keep a stable 3-row layout with `state = "dim"` on disabled rows.
    let mut recovered_dim_indices: HashSet<usize> = HashSet::new();
    if fast_idx.is_some() && !choice_indices.is_empty() && choice_indices.len() < 3 {
        let anchor_cys: Vec<f64> = choice_indices
            .iter()
            .filter_map(|&ci| {
                let b = items[ci].box_or_default();
                ((b[0] as f64) < 0.18 && (b[2] as f64) >= 0.50).then(|| items[ci].centre()[1])
            })
            .collect();
        if !anchor_cys.is_empty() {
            let is_scheduled_activity_event = items.iter().any(|e| {
                e.centre()[1] < 0.16
                    && matches!(clean_text(&e.text).as_str(), "授業" | "おでかけ" | "お出かけ")
            });
            let mut dim_candidates: Vec<(f64, usize)> = Vec::new();
            for (i, e) in items.iter().enumerate() {
                if control_indices.contains(&i) || e.kind != "text" {
                    continue;
                }
                let ct = clean_text(&e.text);
                if ct.is_empty()
                    || ct.chars().count() < 2
                    || EVENT_CONTROL_WORDS.contains(&ct.as_str())
                    || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
                    || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
                    || is_pure_int(&ct, 1, 4)
                    || ct.starts_with('/')
                    || MEMORY_ABILITY_ROW_MARKERS
                        .iter()
                        .any(|&m| ct.contains(&clean_text(m)))
                    || EVENT_TOOLTIP_MARKERS.iter().any(|&m| ct.contains(m))
                    || CHOICE_EFFECT_KEYWORDS.iter().any(|&k| ct.contains(k))
                    || matches_event_delta_re(&ct)
                {
                    continue;
                }
                let b = e.box_or_default();
                let bx = b[0] as f64;
                let by = b[1] as f64;
                let bw = b[2] as f64;
                let bh = b[3] as f64;
                let cy = e.centre()[1];
                if !(0.06..=0.22).contains(&bx)
                    || !(0.08..=0.85).contains(&bw)
                    || !(0.015..=0.055).contains(&bh)
                    || !(0.50..=0.735).contains(&cy)
                {
                    continue;
                }
                if choice_indices
                    .iter()
                    .any(|&ci| (cy - items[ci].centre()[1]).abs() < 0.055)
                {
                    continue;
                }
                let pitch_aligned = anchor_cys.iter().any(|&acy| {
                    let dy = (cy - acy).abs();
                    (0.060..=0.100).contains(&dy) || (0.140..=0.180).contains(&dy)
                });
                if !pitch_aligned {
                    continue;
                }
                let has_row_cost_badge = items.iter().any(|badge| {
                    let bb = badge.box_or_default();
                    let [bcx, bcy] = badge.centre();
                    if bcx < 0.68 {
                        return false;
                    }
                    let bct = clean_text(&badge.text);
                    let is_cost_tok = matches!(bct.as_str(), "P" | "p")
                        || bct
                            .strip_prefix('P')
                            .or_else(|| bct.strip_prefix('p'))
                            .unwrap_or(&bct)
                            .strip_prefix('-')
                            .is_some_and(|d| !d.is_empty() && d.chars().all(|c| c.is_ascii_digit()));
                    if !is_cost_tok {
                        return false;
                    }
                    let badge_top = bb[1] as f64;
                    let badge_bot = (bb[1] + bb[3]) as f64;
                    (bcy >= by - 0.05 && bcy <= by + 0.025)
                        || (badge_bot >= by - 0.02 && badge_top <= by + 0.02)
                });
                if !is_scheduled_activity_event && !has_row_cost_badge {
                    continue;
                }
                dim_candidates.push((cy, i));
            }
            dim_candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
            let mut kept_cys: Vec<f64> = Vec::new();
            for (cy, idx) in dim_candidates {
                if choice_indices.len() >= 3 {
                    break;
                }
                if kept_cys.iter().any(|&prev_cy| (cy - prev_cy).abs() < 0.035) {
                    continue;
                }
                kept_cys.push(cy);
                recovered_dim_indices.insert(idx);
                choice_indices.push(idx);
            }
        }
    }
    choice_indices.sort_by(|&a, &b| items[a].centre()[1].total_cmp(&items[b].centre()[1]));

    let mut ambiguous_selection = false;
    let mut selected_choice: Option<UiTarget> = None;
    let mut selected_index: Option<usize> = None;
    for (pos, &ci) in choice_indices.iter().enumerate() {
        if recovered_dim_indices.contains(&ci) {
            continue;
        }
        let e = &items[ci];
        let cy = e.centre()[1];
        let has_arrow = arrow_ys.iter().any(|&ay| (ay - cy).abs() < 0.04);
        if e.state == "primary" || has_arrow {
            if selected_index.is_some() {
                ambiguous_selection = true;
                break;
            }
            selected_choice = Some(UiTarget::from_item(ci, e));
            selected_index = Some(pos);
        }
    }

    let loose_tip = if tooltip_indices.is_empty()
        && !ambiguous_selection
        && !choice_indices.is_empty()
    {
        selected_index
            .and_then(|_| assemble_loose_event_tooltip(items, &choice_indices, &control_indices))
    } else {
        None
    };

    if let Some(sel_pos) = selected_index {
        let sel_box = items[choice_indices[sel_pos]].box_or_default();
        for &bi in &right_badge_indices {
            let be = &items[bi];
            let bb = be.box_or_default();
            let [bcx, bcy] = be.centre();
            let bct = clean_text(&be.text);
            let rest = bct
                .strip_prefix('P')
                .or_else(|| bct.strip_prefix('p'))
                .unwrap_or(&bct);
            let is_cost_badge = rest
                .strip_prefix('-')
                .is_some_and(|d| !d.is_empty() && d.chars().all(|c| c.is_ascii_digit()));
            if is_cost_badge
                && (sel_box[0] as f64) <= bcx
                && bcx <= (sel_box[0] + sel_box[2]) as f64
                && (bcy - sel_box[1] as f64).abs() < (bb[3] as f64)
            {
                tooltip_indices.push(bi);
            }
        }
    }

    let mut choice_tooltips: BTreeMap<usize, String> = BTreeMap::new();
    let mut tip_parts: Vec<String> = Vec::new();
    if let (Some(sel_pos), Some(loose)) = (selected_index, loose_tip) {
        choice_tooltips.insert(sel_pos, loose.clone());
        tip_parts.push(loose);
    }
    for &ti in &tooltip_indices {
        let tip = &items[ti];
        let tip_txt = tip.text.trim();
        if tip_txt.is_empty() {
            continue;
        }
        let mut target_idx = selected_index;
        if target_idx.is_none() && !choice_indices.is_empty() {
            let tip_y = tip.centre()[1];
            let mut below: Vec<(f64, usize)> = choice_indices
                .iter()
                .enumerate()
                .filter_map(|(pos, &ci)| {
                    let dy = items[ci].centre()[1] - tip_y;
                    if (0.0..=0.14).contains(&dy) {
                        Some((dy, pos))
                    } else {
                        None
                    }
                })
                .collect();
            if !below.is_empty() {
                below.sort_by(|a, b| a.0.total_cmp(&b.0));
                target_idx = Some(below[0].1);
            }
        }
        if let Some(pos) = target_idx {
            choice_tooltips
                .entry(pos)
                .and_modify(|prev| {
                    prev.push_str(" / ");
                    prev.push_str(tip_txt);
                })
                .or_insert_with(|| tip_txt.to_string());
        }
    }

    tip_parts.extend(
        tooltip_indices
            .iter()
            .map(|&ti| items[ti].text.trim())
            .filter(|s| !s.is_empty())
            .map(str::to_string),
    );
    let tooltip_text = if tip_parts.is_empty() {
        None
    } else {
        Some(tip_parts.join(" / "))
    };

    let choices: Vec<UiTarget> = choice_indices
        .iter()
        .map(|&ci| {
            let mut target = UiTarget::from_item(ci, &items[ci]);
            if recovered_dim_indices.contains(&ci) {
                target.state = "dim".to_string();
            }
            target
        })
        .collect();
    let skip_el = skip_idx.map(|i| {
        let mut target = UiTarget::from_item(i, &items[i]);
        let [bx, by, bw, bh] = target.box_xywh;
        let cy = (by as f64) + (bh as f64) / 2.0;
        if bw >= 0.25 && cy >= 0.85 {
            let ct_up = clean_text(&target.text).to_uppercase();
            let pill_w = 0.16_f32.min(bw);
            let at_end = !ct_up.starts_with("SKIP")
                && !ct_up.starts_with("スキップ")
                && (ct_up.ends_with("SKIP") || ct_up.ends_with("スキップ"));
            let new_x = if at_end { bx + bw - pill_w } else { bx };
            target.box_xywh = [new_x, by, pill_w, bh];
            target.point = [
                round4((new_x as f64) + (pill_w as f64) / 2.0),
                round4(cy),
            ];
            target.text = if ct_up.contains("スキップ") {
                "スキップ".to_string()
            } else {
                "SKIP".to_string()
            };
        }
        target
    });
    let fast_forward_el = fast_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let advance_el = advance_idx.map(|i| UiTarget::from_item(i, &items[i]));

    EventChoices {
        choices,
        selected_choice,
        selected_index,
        ambiguous_selection,
        choice_tooltips,
        tooltip_text,
        has_skip: skip_el.is_some(),
        has_fast_forward: fast_forward_el.is_some(),
        has_advance: advance_el.is_some(),
        skip_el,
        fast_forward_el,
        advance_el,
    }
}

/// Extract final rank, score, memory generation flags, and exit/next button from a result screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_result_screen`.
pub fn parse_result_screen(items: &[SceneItem]) -> ResultScreen {
    let joined = all_clean_texts(items).join(" ");
    let mut rank = find_rank_labeled_re(&joined);
    if rank.is_none() {
        for e in items {
            let ct = clean_text(&e.text).to_uppercase();
            if RANK_TOKEN_EXACT.contains(&ct.as_str()) {
                rank = Some(ct);
                break;
            }
        }
    }
    if rank.is_none() {
        for e in items {
            let ct = clean_text(&e.text);
            if let Some(r) = find_rank_re(&ct) {
                rank = Some(r);
                break;
            }
        }
    }

    let is_memory_photo_select = joined.contains("メモリーにするフォト")
        || joined.contains("このフォトをアルバムに保存");
    let joined_upper = joined.to_uppercase();
    let is_memory_generate = joined.contains("メモリー生成")
        || (items
            .iter()
            .any(|e| e.kind == "button" && matches!(clean_text(&e.text).as_str(), "生成" | "生成する"))
            && (joined_upper.contains("MEMORY") || joined.contains("メモリー")));

    let tap_to_next_idx = find_tap_to_next_el(items);
    let bottom_tap_idx = find_bottom_tap_el(items);
    let has_memory_ability_cue = MEMORY_REVEAL_ABILITY_CUES
        .iter()
        .any(|&w| joined_upper.contains(&clean_text(w).to_uppercase()));
    let is_memory_reveal = (bottom_tap_idx.is_some() || tap_to_next_idx.is_some()) && has_memory_ability_cue;
    let is_generated_memory_detail = is_generated_memory_detail_view(items, &joined);
    let is_produce_complete = is_produce_complete_view(items, &joined);
    let is_terminal_text = RESULT_TERMINAL_PHRASES
        .iter()
        .any(|&w| joined.contains(&clean_text(w)));

    let mut score = find_score_re(&joined).or_else(|| find_pt_score_value(&joined));
    if score.is_none()
        && !(is_memory_photo_select
            || is_memory_generate
            || is_memory_reveal
            || is_generated_memory_detail
            || is_produce_complete)
    {
        let mut best: Option<i64> = None;
        for e in items {
            if e.kind == "button" {
                continue;
            }
            let ct = clean_text(&e.text);
            if is_standalone_score_re(&ct) {
                if let Ok(v) = ct.replace(',', "").parse::<i64>() {
                    best = Some(best.map_or(v, |b| b.max(v)));
                }
            }
        }
        score = best;
    }

    // The animated grade emblem is artwork and can be absent from OCR. Infer
    // it only on the final evaluation panel with one unambiguous point total.
    if rank.is_none()
        && items.iter().any(|e| e.kind == "text" && clean_text(&e.text) == "最終プロデュース評価")
        && !is_memory_photo_select && !is_memory_generate && !is_generated_memory_detail
        && !is_produce_complete && !is_memory_reveal
    {
        let mut totals = items.iter().filter(|e| e.kind == "text")
            .map(|e| clean_text(&e.text))
            .filter(|t| is_standalone_score_re(t))
            .filter_map(|t| t.replace(',', "").parse::<i32>().ok());
        if let (Some(value), None) = (totals.next(), totals.next()) {
            if score == Some(i64::from(value)) {
                rank = Some(gk_produce::rating::grade_for_eval(value).to_owned());
            }
        }
    }

    let done_idx = if is_generated_memory_detail {
        find_bottom_next_el(items)
    } else {
        const RESULT_BTN_WORDS: &[&str] = &[
            "生成",
            "生成する",
            "完了",
            "終了",
            "プロデュース終了",
            "次へ",
            "ホームへ",
            "プロデュースへ",
            "決定",
            "OK",
            "閉じる",
        ];
        let result_btn_clean: Vec<String> = RESULT_BTN_WORDS.iter().map(|w| clean_text(w)).collect();
        let bottom_btns: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| e.kind == "button" && e.state != "dim" && e.centre()[1] >= 0.65)
            .map(|(i, _)| i)
            .collect();
        let mut found: Option<usize> = None;
        'bot_loop: for w in &result_btn_clean {
            for &bi in &bottom_btns {
                if clean_text(&items[bi].text) == *w {
                    found = Some(bi);
                    break 'bot_loop;
                }
            }
        }
        if found.is_none() {
            let active_btns: Vec<usize> = items
                .iter()
                .enumerate()
                .filter(|(_, e)| e.kind == "button" && e.state != "dim")
                .map(|(i, _)| i)
                .collect();
            'act_loop: for w in &result_btn_clean {
                for &bi in &active_btns {
                    if clean_text(&items[bi].text) == *w {
                        found = Some(bi);
                        break 'act_loop;
                    }
                }
            }
        }
        if found.is_none() && is_produce_complete {
            const COMPLETE_TEXT_WORDS: &[&str] =
                &["終了", "完了", "次へ", "ホームへ", "プロデュースへ", "OK"];
            let bottom_texts: Vec<usize> = items
                .iter()
                .enumerate()
                .filter(|(_, e)| e.kind == "text" && e.centre()[1] >= 0.78)
                .map(|(i, _)| i)
                .collect();
            'txt_loop: for &w in COMPLETE_TEXT_WORDS {
                let cw = clean_text(w);
                for &bi in &bottom_texts {
                    if clean_text(&items[bi].text) == cw {
                        found = Some(bi);
                        break 'txt_loop;
                    }
                }
            }
        }
        found.or(tap_to_next_idx).or(bottom_tap_idx)
    };

    let memory_generated = is_memory_photo_select
        || is_memory_generate
        || is_memory_reveal
        || is_generated_memory_detail
        || joined.contains("メモリー獲得");

    ResultScreen {
        rank,
        score,
        memory_generated,
        is_produce_complete,
        is_generated_memory_detail,
        is_memory_photo_select,
        is_memory_generate,
        is_memory_reveal,
        is_terminal_text,
        done_el: done_idx.map(|i| UiTarget::from_item(i, &items[i])),
    }
}

/// Extract held P-drink names from bottom-bar `tile` elements (up to 3 slots).
///
/// Exact Rust port of `server/gk/agent/produce.py:extract_bottom_bar_drinks`.
pub fn extract_bottom_bar_drinks(items: &[SceneItem], catalog: &ScreenCatalog) -> Vec<String> {
    let mut found: Vec<(f64, String)> = Vec::new();
    for e in items {
        if e.kind != "tile" {
            continue;
        }
        if !e.tile_class.is_empty() && e.tile_class != "drink" {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.88 || cx > 0.42 {
            continue;
        }
        if let Some((matched, _)) = match_catalogue_name(&e.text, &catalog.drink_entries, 0.72) {
            found.push((cx, matched));
        }
    }
    found.sort_by(|a, b| a.0.total_cmp(&b.0));
    found
        .into_iter()
        .take(DEFAULT_MAX_DRINK_SLOTS)
        .map(|(_, name)| name)
        .collect()
}
