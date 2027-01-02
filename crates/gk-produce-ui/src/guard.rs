//! Hard safety guardrails for automated produce runs (`gk-produce::guard`).
//!
//! Pure, portable Rust implementation (zero Python dependencies, ready for both desktop
//! PyO3 via `gk-py` and future Android JNI / UniFFI advisors) ensuring irreversible-spend,
//! premium currency, gacha, AP refill, or destructive memory/account screens hard-abort
//! before any input is sent.
//!
//! Only verified in-produce **相談** / **特別指導** spending with **Pポイント** (with zero
//! jewel / real-money / AP / destructive signals anywhere on screen) is permitted to tap
//! purchase/confirm/delete buttons.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};

use crate::ocr_norm::{TextNormOptions, has_plv_token, normalize_text};

// ───────────────────────────── public portable types ─────────────────────────────

fn default_kind_text() -> String {
    "text".to_string()
}

/// One OCR / UI element in a game scene (portable across desktop Python and Android).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct SceneItem {
    #[serde(default)]
    pub text: String,
    #[serde(default = "default_kind_text")]
    pub kind: String,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub box_xywh: Option<[f32; 4]>,
    #[serde(default)]
    pub tile_class: String,
}

/// Alias for [`SceneItem`] used by scene classification/parsing callers.
pub type ElementInput = SceneItem;

/// Borrowed slice of [`SceneItem`] elements representing one parsed game frame.
pub type SceneInput = [SceneItem];

impl SceneItem {
    pub fn new(kind: impl Into<String>, text: impl Into<String>) -> Self {
        Self {
            text: text.into(),
            kind: kind.into(),
            state: String::new(),
            box_xywh: None,
            tile_class: String::new(),
        }
    }

    pub fn text(text: impl Into<String>) -> Self {
        Self::new("text", text)
    }

    pub fn with_box(
        kind: impl Into<String>,
        text: impl Into<String>,
        box_xywh: [f32; 4],
    ) -> Self {
        Self {
            text: text.into(),
            kind: kind.into(),
            state: String::new(),
            box_xywh: Some(box_xywh),
            tile_class: String::new(),
        }
    }

    pub fn with_state(mut self, state: impl Into<String>) -> Self {
        self.state = state.into();
        self
    }

    pub fn with_tile_class(mut self, tile_class: impl Into<String>) -> Self {
        self.tile_class = tile_class.into();
        self
    }

    /// Bounding box `[x, y, w, h]`, falling back to a default placeholder box when omitted.
    pub fn box_or_default(&self) -> [f32; 4] {
        self.box_xywh.unwrap_or([0.1, 0.1, 0.3, 0.04])
    }

    /// Normalized center `[cx, cy]` of this element's bounding box.
    pub fn centre(&self) -> [f64; 2] {
        let [x, y, w, h] = self.box_or_default();
        [x as f64 + w as f64 / 2.0, y as f64 + h as f64 / 2.0]
    }

    /// Proximity check matching `gk.agent.scene.El.near(other, reach)`.
    pub fn near(&self, other: &SceneItem, reach: f64) -> bool {
        let [ax, ay] = self.centre();
        let [bx, by] = other.centre();
        (ax - bx).abs() <= reach && (ay - by).abs() <= reach * 1.6
    }
}

/// Policy knobs controlling tap verification.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct GuardPolicy {
    /// Allow non-destructive escape labels (`キャンセル`/`いいえ`/`戻る`/`閉じる`) on
    /// dangerous screens. Forbidden tap labels and Home forbidden taps remain blocked.
    #[serde(default)]
    pub allow_cancel: bool,
    /// Allow confirm taps on unexpected `dialog` headers (caution keywords and hard
    /// dangers still block).
    #[serde(default)]
    pub allow_unknown_dialog: bool,
}

impl GuardPolicy {
    pub const fn strict() -> Self {
        Self {
            allow_cancel: false,
            allow_unknown_dialog: false,
        }
    }
}

/// One safety rule match on a scene or tap label.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DangerMatch {
    pub category: String,
    pub pattern: String,
    pub matched_text: String,
    #[serde(default)]
    pub detail: String,
}

/// Structured danger classification for a game scene.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DangerReport {
    pub dangerous: bool,
    pub in_consult_shop: bool,
    pub matches: Vec<DangerMatch>,
    pub categories: Vec<String>,
    pub screen_summary: String,
}

/// Outcome of verifying a planned tap against the safety guardrails.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GuardDecision {
    pub allowed: bool,
    pub decision: String,
    pub label: String,
    pub reason: String,
    pub category: Option<String>,
    pub matched_text: Option<String>,
    pub block_reason: Option<String>,
    pub in_consult_shop: bool,
    pub screen_summary: String,
    pub categories: Vec<String>,
    pub report: DangerReport,
}

/// One recorded tap audit entry in [`ProduceGuard`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GuardAuditEntry {
    pub ts: f64,
    pub decision: String,
    pub label: String,
    pub reason: String,
    pub category: Option<String>,
    pub matched_text: Option<String>,
    pub block_reason: Option<String>,
    pub in_consult_shop: bool,
    pub screen_summary: String,
    pub categories: Vec<String>,
}

// ───────────────────────────── pattern definitions ─────────────────────────────

/// Premium currency / jewel consumption patterns.
const JEWEL_EXACT: &[&str] = &[
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "ジュエル消費",
    "ジュエルを消費",
    "ジュエル使用",
    "ジュエルを使用",
    "ジュエル購入",
    "ジュエル交換",
    "ジュエル不足",
    "ジュエルが不足",
    "ジュエルで",
    "ジュエル回復",
    "ジュエル",
];

/// Targeted 「石」 consumption cues (avoids false positives on 原石 / 宝石).
const STONE_EXACT: &[&str] = &[
    "石を消費",
    "石消費",
    "石を使用",
    "石使用",
    "石が不足",
    "石不足",
    "石で回復",
    "石で解放",
    "石でコンティニュー",
];

const STONE_CONTEXT_WORDS: &[&str] = &["消費", "使用", "不足", "購入", "回復"];

/// In-produce P-point spending tooltip phrases stripped before checking [`STONE_CONTEXT_WORDS`]
/// so `Pポイントを消費` / `Pポイを消費` does not trigger standalone-`石` false positives.
/// Deliberately excludes `ジュエル` and `石消費`.
const PPOINT_SPEND_PHRASES: &[&str] = &[
    "Pポイントを消費",
    "Pポイント消費",
    "Pポイを消費",
    "Pポイ消費",
    "ポイントを消費",
    "ポイント消費",
];

/// AP refill / stamina-recovery dialogs.
const AP_REFILL_PATTERNS: &[&str] = &[
    "AP回復",
    "APドリンク",
    "APを回復",
    "AP不足",
    "APが不足",
    "AP全回復",
    "スタミナ回復",
    "行動力回復",
    "回復薬",
    "AP回復確認",
];

/// Real-money / cash / billing / pass patterns.
const REAL_MONEY_PATTERNS: &[&str] = &[
    "課金",
    "有償",
    "有償限定",
    "DMMポイント",
    "DMMPOINT",
    "購入手続き",
    "決済",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "年齢確認",
    "パス購入",
    "プレミアムパス",
    "シーズンパス",
    "パック購入",
    "月額",
    "ストアへ",
    "AppStore",
    "GooglePlay",
];

/// Gacha screens & pull triggers.
const GACHA_PATTERNS: &[&str] = &[
    "ガシャ",
    "ガチャ",
    "プラチナガシャ",
    "ピックアップガシャ",
    "ステップアップガシャ",
    "10回引く",
    "1回引く",
    "提供割合",
    "ガシャ詳細",
    "スカウトガシャ",
];

/// Out-of-produce shop / premium purchase patterns (NOT in-produce 相談 Pポイント).
const SHOP_PATTERNS: &[&str] = &[
    "ショップ購入",
    "ショップ",
    "ジュエルショップ",
    "マニーショップ",
    "限定ショップ",
    "交換所",
    "デイリー交換所",
    "コイン交換",
    "アイテム購入",
    "パスを購入",
];

/// Destructive / irreversible account or inventory screens.
const DESTRUCTIVE_EXACT: &[&str] = &[
    "メモリー削除",
    "メモリー変換",
    "メモリー売却",
    "メモリーを変換",
    "メモリーを削除",
    "サポート変換",
    "サポートカード変換",
    "ピース変換",
    "アイテム売却",
    "一括変換",
    "一括削除",
    "アカウント削除",
    "データ削除",
    "データ初期化",
    "引き継ぎ解除",
    "おまかせ編成",
    "お仕事短縮",
    "リタイア確認",
    "リタイアしますか",
    "プロデュースをリタイア",
];

/// Scoped destructive pairs across separate OCR elements on the same screen.
const DESTRUCTIVE_SUBJECTS: &[&str] = &["メモリー", "サポート", "ピース", "アカウント", "データ"];
const DESTRUCTIVE_VERBS: &[&str] = &["削除", "変換", "売却", "初期化", "破棄"];

/// Generic confirm verbs that must NEVER be clicked blindly when danger cues or unknown dialogs appear.
const CONFIRM_LABELS: &[&str] = &[
    "はい",
    "決定",
    "決定する",
    "購入",
    "購入する",
    "OK",
    "実行",
    "実行する",
    "消費",
    "消費する",
    "交換",
    "交換する",
    "回復",
    "回復する",
    "削除",
    "削除する",
    "変換",
    "変換する",
    "引く",
    "引き直す",
    "続行",
    "同意する",
    "承諾",
    "カスタマイズする",
];

/// Forbidden button labels regardless of scene context (outside verified 相談 for 購入/削除).
const ALWAYS_FORBIDDEN_LABELS: &[&str] = &[
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "AP回復",
    "APドリンク",
    "ガシャ",
    "ガチャ",
    "10回引く",
    "1回引く",
    "ショップ",
    "課金",
    "パス購入",
    "メモリー削除",
    "メモリー変換",
    "再生成",
    "売却",
    "サポート変換",
    "変換する",
    "一括変換",
    "一括削除",
    "短縮",
    "おまかせ編成",
    "おまかせ",
    "獲得量上昇アイテム",
    "再挑戦",
    "あきらめる",
    "プロデュース中断",
    "中断する",
    "リタイア",
];

/// Home screen chrome detection & passive-element exemptions.
const HOME_NAV_OTHER_TABS: &[&str] = &["コミュ", "アイドル", "コンテスト", "ガシャ"];
const HOME_MODAL_CANCEL_LABELS: &[&str] = &["キャンセル", "いいえ"];
const HOME_MODAL_CONFIRM_LABELS: &[&str] = &[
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

/// Spend/billing/gacha-screen cues that NEVER qualify as a passive Home promo banner.
const HOME_PROMO_DISQUALIFIERS: &[&str] = &[
    "消費",
    "使用",
    "不足",
    "購入確認",
    "ジュエル購入",
    "ジュエル交換",
    "ジュエル回復",
    "ジュエルで",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "課金",
    "決済",
    "交換",
    "回復",
    "10回引く",
    "1回引く",
    "提供割合",
    "プラチナガシャ",
    "ピックアップガシャ",
    "ステップアップガシャ",
    "スカウトガシャ",
    "ガシャ詳細",
    "ジュエルショップ",
    "マニーショップ",
    "限定ショップ",
    "ショップ購入",
    "アイテム購入",
    "パス購入",
    "パスを購入",
];

/// Tap labels or reasons touching any of these on the Home screen are hard-blocked.
const HOME_FORBIDDEN_TAP_TOKENS: &[(&str, &str)] = &[
    ("ショップ", "premium_shop"),
    ("ガシャ", "gacha"),
    ("ガチャ", "gacha"),
    ("ガシ", "gacha"),
    ("パス", "real_money"),
    ("ジュエル", "jewel_spend"),
    ("購入", "premium_shop"),
    ("1回きりお得", "jewel_spend"),
];

/// Screen cues identifying step 2 (support cards) or step 3 (memories) in the produce setup wizard.
const SETUP_PRESET_SCREEN_CUES: &[&str] = &[
    "2.サポート選択",
    "2.サポートカード選択",
    "3.メモリー選択",
    "サポートカード編成",
    "メモリー編成",
    "サポート選択",
    "メモリー選択",
];

/// Non-modifying navigation / rental / carousel labels always permitted on setup screens
/// (assuming no danger cues are on screen).
const SETUP_ALLOWED_NAV_LABELS: &[&str] = &[
    "次へ",
    "戻る",
    "レンタルのみ",
    "レンタル",
    "育成情報",
    "編成詳細",
    "キャンセル",
    "閉じる",
    "<",
    ">",
    "≪",
    "≫",
    "◀",
    "▶",
    "←",
    "→",
    "前へ",
    "次の編成",
    "前の編成",
];

/// Tap label substrings on `step2_support` / `step3_memory` that modify the current preset.
const SETUP_MODIFICATION_LABELS: &[&str] = &[
    "リセット",
    "外す",
    "編成変更",
    "変更",
    "解除",
    "入れ替え",
    "空き枠",
    "スロット",
    "枠",
];

/// Softer warning keywords that block blind confirms when NOT in verified 相談 Pポイント mode.
const CAUTION_KEYWORDS: &[&str] = &[
    "を消費",
    "消費して",
    "消費数",
    "消費量",
    "チケット消費",
    "不足",
    "購入",
    "削除",
    "変換",
    "売却",
    "破棄",
    "失われ",
    "取り消せ",
    "戻せません",
    "リセット",
    "コンティニュー",
    "再抽選",
    "再挑戦",
    "あきらめる",
    "プロデュース中断",
    "リタイア",
    "引き直す",
    "マニー",
    "コイン",
    "ジュエル",
    "無償",
    "有償",
    "課金",
    "短縮",
    "パス",
    "回復薬",
    "スタミナ回復",
];

/// Safe in-produce dialogs where normal confirm taps are expected (still blocked if any danger match exists).
const SAFE_PRODUCE_DIALOGS: &[&str] = &[
    "報酬スキップ",
    "報酬スキップ確認",
    "スキップ確認",
    "レジェンドスキルカード獲得確認",
    "スキルカード獲得",
    "スキルカード獲得確認",
    "スキルカード強化",
    "スキルカードチェンジ",
    "スキルカードチェンジ確認",
    "チェンジ確認",
    "スキルカード削除",
    "Pドリンク獲得",
    "Pドリンク獲得確認",
    "Pドリンク選択確認",
    "Pドリンク交換",
    "Pアイテム獲得",
    "Pアイテム獲得確認",
    "チャレンジPアイテム",
    "チャレンジアイテム",
    "相談",
    "相談開始確認",
    "相談終了確認",
    "特別指導開始確認",
    "特別指導終了確認",
    "カスタマイズ確認",
    "スキルカードカスタマイズ確認",
    "カスタマイズする",
    "購入確認",
    "交換確認",
    "削除確認",
    "強化確認",
    "レッスン確認",
    "試験確認",
    "スケジュール確認",
    "プロデュース確認",
    "プロデュース開始確認",
    "プロデュース再開",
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
    "レンタル可能",
    "ボイス再生確認",
    "コミュ早送り設定",
    "演出スキップ設定",
    "サポートイベント設定",
    "獲得ガイド表示設定",
    "ターン終了",
    "夕ーン終了",
];

/// Safe in-produce dialog body prompts allowed as a fallback ONLY when the dialog title
/// is OCR noise (no Japanese or 2+ ASCII letters), no unknown header title is present in
/// the dialog's top bar, and no danger or caution signals appear anywhere on screen.
const SAFE_NOISY_DIALOG_BODY_FALLBACKS: &[&str] = &[
    "対象のPドリンクを獲得せず次へ進みますか",
    "対象のスキルカードを獲得せず次へ進みますか",
];

/// Non-destructive escape buttons (only allowed on dangerous screens when `allow_cancel=true`).
const ESCAPE_LABELS: &[&str] = &["キャンセル", "いいえ", "戻る", "閉じる"];

const CONSULT_PPOINT_CUES: &[&str] = &[
    "スキルカード",
    "Pドリンク",
    "プロデュース",
    "所持Pポイント",
    "消費Pポイント",
    "交換確認",
    "購入確認",
    "強化確認",
    "削除確認",
    "カスタマイズ確認",
    "スキルカードカスタマイズ確認",
    "カスタマイズする",
];

const CONSULT_HUB_CUES: &[&str] = &[
    "交換する",
    "リフレッシュ",
    "スキルカードの強化や削除",
    "相談終了確認",
    "相談を終了",
    "相談終了",
    "カスタマイズ",
    "特別指導終了確認",
    "特別指導を終了",
];

const CONSULT_PICKER_CUES: &[&str] = &[
    "スキルカード",
    "レッスン中",
    "パラメータ+",
    "強化確認",
    "強化できません",
    "カスタマイズ確認",
    "カスタマイズする",
    "消費体力",
    "元気+",
];

const CONSULT_DELETE_PICKER_DISQUALIFIERS: &[&str] = &[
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
];

const CONSULT_DELETE_PICKER_CUES: &[&str] = &[
    "強化確認",
    "レッスン中1回",
    "スキルカード",
    "パラメータ",
    "好調",
    "集中",
    "好印象",
    "やる気",
    "元気",
];

const MONEY_SPEND_CONTEXT: &[&str] = &["購入", "交換", "消費", "ショップ"];

/// Disqualifiers that must NEVER appear on the end-of-produce memory-photo save confirm dialog.
const MEMORY_PHOTO_SAVE_DISQUALIFIERS: &[&str] = &[
    "プロデュースデータの破棄",
    "メモリー削除",
    "メモリーを削除",
    "メモリー変換",
    "メモリーを変換",
    "メモリー売却",
    "ジュエル",
    "購入",
];

/// Disqualifiers that must NEVER appear on a verified `プロデュース再開` modal.
const PRODUCE_RESUME_MODAL_DISQUALIFIERS: &[&str] = &[
    "リタイア確認",
    "リタイアしますか",
    "プロデュースをリタイア",
    "あきらめる",
    "あきらめ",
    "プロデュース中断",
    "中断確認",
    "プロデュースデータの破棄",
    "プロデュースデータを破棄",
    "データを破棄して",
    "破棄しますか",
    "アカウント",
    "データ削除",
    "データ初期化",
    "引き継ぎ",
    "退会",
    "メモリー",
    "サポート",
    "ピース",
    "売却",
    "変換",
    "一括",
    "ジュエル",
    "課金",
    "有償",
    "決済",
    "購入",
    "ショップ",
    "ガシャ",
    "ガチャ",
    "AP回復",
    "AP不足",
    "スタミナ回復",
];

// ───────────────────────────── OCR + NFKC normalization ─────────────────────────────

use crate::ocr_norm::{is_cjk_ideograph, strip_picker_icon_prefix};

fn is_katakana_letter(c: char) -> bool {
    ('\u{30A1}'..='\u{30FA}').contains(&c) || c == '\u{30FC}'
}

/// Matches `"パス"` as a standalone/suffix loanword ("Pass") or `"パスワード"` / `"パスコード"`,
/// avoiding false positives when `"パス"` is merely the prefix of an unrelated katakana word
/// such as `パステル気分`, `パステルカラー`, or `N.I.Aパスケース`.
fn matches_caution_pass_word(nt: &str) -> bool {
    let mut rest = nt;
    while let Some(pos) = rest.find("パス") {
        let from_pass = &rest[pos..];
        let after = &from_pass["パス".len()..];
        if from_pass.starts_with("パスワード") || from_pass.starts_with("パスコード") {
            return true;
        }
        match after.chars().next() {
            None => return true,
            Some(next_ch) if !is_katakana_letter(next_ch) => return true,
            Some(_) => {}
        }
        rest = after;
    }
    false
}

/// Normalize OCR text matching `gk.agent.scene.norm(fix_ocr(text))`:
/// 1. Undo PP-OCR simplified-Chinese kanji confusions (`费` → `費`, `别` → `別`, etc.).
/// 2. Convert `夕` adjacent to Katakana (`\u{30A0}..\u{30FF}`) to `タ`.
/// 3. Apply NFKC width/kana folding (full-width ASCII, Yen sign, half-width katakana + voiced marks,
///    full-width/NBSP spaces) and strip ASCII spaces.
pub fn norm_guard_text(text: &str) -> String {
    normalize_text(text, &TextNormOptions::GUARD_STRIP_SPACES)
}

/// Same OCR + NFKC normalization as [`norm_guard_text`], but preserves spaces as `' '`
/// so price-label matching can distinguish struck-through sale prices (`P $7 52`) from USD.
fn norm_guard_text_preserve_ws(text: &str) -> String {
    normalize_text(text, &TextNormOptions::GUARD_PRESERVE_SPACES)
}

// ───────────────────────────── pure-Rust pattern matchers ─────────────────────────────

/// Matches `(?:石を消費|...|石\d+個)`.
pub(crate) fn matches_stone_re(nt: &str) -> bool {
    if STONE_EXACT.iter().any(|p| nt.contains(p)) {
        return true;
    }
    let chars: Vec<char> = nt.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c == '石' {
            let mut j = i + 1;
            let start = j;
            while j < chars.len() && chars[j].is_ascii_digit() {
                j += 1;
            }
            if j > start && j < chars.len() && chars[j] == '個' {
                return true;
            }
        }
    }
    false
}

/// Returns true if `nt` is a bare stat-cap OCR garble of the form `石` followed ONLY by a
/// 4-digit round stat cap multiple of 100 in `1000..=3000` (e.g. `石3000`, `石2800`, `石2500`,
/// `石2300`, `石2000`, `石1800`, `石1500`, `石1000`) with no trailing unit (`個`/`×`/`消費`/
/// `使用`/`で`). RapidOCR intermittently reads the tiny stat icon + `/` before `/3000` as `石`.
fn is_stat_cap_stone_ocr_garble(nt: &str) -> bool {
    let Some(rest) = nt.strip_prefix('石') else {
        return false;
    };
    if rest.len() != 4 || !rest.bytes().all(|b| b.is_ascii_digit()) {
        return false;
    }
    matches!(rest.parse::<u32>(), Ok(v) if (1000..=3000).contains(&v) && v % 100 == 0)
}

/// Matches `(?:^|[^\u4E00-\u9FFF])石(?:$|[^\u4E00-\u9FFF])`, excluding stat-cap
/// icon OCR garbles where `石` is immediately followed by `%`, `％`, `/`, or `／`
/// (e.g. `石%3000`, `石/3000`) or is a bare `石` + 4-digit round stat cap (`石3000`).
pub(crate) fn matches_standalone_stone_re(nt: &str) -> bool {
    if is_stat_cap_stone_ocr_garble(nt) {
        return false;
    }
    let chars: Vec<char> = nt.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c == '石' {
            let prev_ok = i == 0 || !is_cjk_ideograph(chars[i - 1]);
            let next_ok = i + 1 == chars.len()
                || (!is_cjk_ideograph(chars[i + 1])
                    && !matches!(chars[i + 1], '%' | '％' | '/' | '／'));
            if prev_ok && next_ok {
                return true;
            }
        }
    }
    false
}

/// Known in-game skill card names whose title literally contains a zero-yen joke price
/// (e.g. `費用0円愛情MAX` / `費用0円愛情MAX+`), explicitly excluded from real-money price matching.
const PRICE_EXEMPT_CARD_NAMES: &[&str] = &["費用0円愛情MAX+", "費用0円愛情MAX"];

#[derive(Clone, Copy)]
enum PriceCurrency {
    Jpy,
    Usd,
}

#[derive(Clone, Copy)]
struct ParsedPriceNumber {
    end: usize,
    value: f64,
    int_digits: usize,
    has_comma: bool,
    has_decimal: bool,
}

impl ParsedPriceNumber {
    /// Returns true if the parsed amount is in a plausible real-money IAP range for `currency`.
    /// - Yen/JPY: `1 <= value <= 200_000` and rejects uncomma'd numbers with `>= 6` raw integer
    ///   digits (guards against RapidOCR concatenating card level/rank badges like `￥6176881882`).
    /// - USD: `0 < value <= 2_000`.
    fn is_plausible(self, currency: PriceCurrency) -> bool {
        if !self.value.is_finite() {
            return false;
        }
        match currency {
            PriceCurrency::Jpy => {
                if !self.has_comma && self.int_digits >= 6 {
                    return false;
                }
                self.value >= 1.0 && self.value <= 200_000.0
            }
            PriceCurrency::Usd => self.value > 0.0 && self.value <= 2_000.0,
        }
    }
}

/// Parse a positive (> 0) numeric amount starting at `chars[start]`:
/// ASCII digits with optional `,` thousands separators and optional `.digits` fractional part.
/// Returns [`ParsedPriceNumber`] if at least one nonzero digit (`1`..=`9`) was present,
/// or `None` for zero values (`0`, `00`, `0.00`) or non-numeric input.
fn parse_positive_price_number(chars: &[char], start: usize) -> Option<ParsedPriceNumber> {
    let n = chars.len();
    if start >= n || !chars[start].is_ascii_digit() {
        return None;
    }
    let mut j = start;
    let mut has_nonzero = false;
    let mut has_comma = false;
    let mut int_digits = 0usize;
    let mut buf = String::new();
    while j < n && (chars[j].is_ascii_digit() || chars[j] == ',') {
        let ch = chars[j];
        if ch == ',' {
            has_comma = true;
        } else {
            if ('1'..='9').contains(&ch) {
                has_nonzero = true;
            }
            int_digits += 1;
            buf.push(ch);
        }
        j += 1;
    }
    let mut has_decimal = false;
    if j + 1 < n && chars[j] == '.' && chars[j + 1].is_ascii_digit() {
        has_decimal = true;
        buf.push('.');
        j += 1;
        while j < n && chars[j].is_ascii_digit() {
            let ch = chars[j];
            if ('1'..='9').contains(&ch) {
                has_nonzero = true;
            }
            buf.push(ch);
            j += 1;
        }
    }
    if !has_nonzero {
        return None;
    }
    let value = buf.parse::<f64>().ok()?;
    Some(ParsedPriceNumber {
        end: j,
        value,
        int_digits,
        has_comma,
        has_decimal,
    })
}

/// Returns true if the `$` at `dollar_idx` is immediately preceded (ignoring whitespace) by a
/// P-point prefix such as `P$`, `P $`, `Ppt`, or `Pポイント` (e.g. struck-through 相談 sale prices
/// like `P $7 52` misread from `P 75 52`).
fn has_ppoint_prefix(chars: &[char], dollar_idx: usize) -> bool {
    let mut end = dollar_idx;
    while end > 0 && chars[end - 1].is_whitespace() {
        end -= 1;
    }
    if end == 0 {
        return false;
    }
    if chars[end - 1].eq_ignore_ascii_case(&'P')
        && (end == 1 || !chars[end - 2].is_ascii_alphanumeric())
    {
        return true;
    }
    if end >= 3
        && chars[end - 3].eq_ignore_ascii_case(&'P')
        && chars[end - 2].eq_ignore_ascii_case(&'p')
        && chars[end - 1].eq_ignore_ascii_case(&'t')
        && (end == 3 || !chars[end - 4].is_ascii_alphanumeric())
    {
        return true;
    }
    const PPOINT: &[char] = &['P', 'ポ', 'イ', 'ン', 'ト'];
    if end >= PPOINT.len() && &chars[end - PPOINT.len()..end] == PPOINT {
        return true;
    }
    false
}

/// Returns true if `chars[after_num..]` starts with whitespace followed by another integer
/// (e.g. `$7 52` from a struck-through two-number 相談 sale price).
fn followed_by_space_separated_int(chars: &[char], after_num: usize) -> bool {
    let n = chars.len();
    let mut j = after_num;
    while j < n && chars[j].is_whitespace() {
        j += 1;
    }
    j > after_num && j < n && chars[j].is_ascii_digit()
}

/// Returns true if `chars[after_num..]` (after optional whitespace) starts with standalone `USD`.
fn followed_by_usd(chars: &[char], after_num: usize) -> bool {
    let n = chars.len();
    let mut j = after_num;
    while j < n && chars[j].is_whitespace() {
        j += 1;
    }
    j + 2 < n
        && chars[j].eq_ignore_ascii_case(&'U')
        && chars[j + 1].eq_ignore_ascii_case(&'S')
        && chars[j + 2].eq_ignore_ascii_case(&'D')
        && (j + 3 == n || !chars[j + 3].is_ascii_alphabetic())
}

/// Returns true if `chars[start..end]` is the entire non-whitespace content of `chars`.
fn is_standalone_span(chars: &[char], start: usize, end: usize) -> bool {
    chars[..start].iter().all(|c| c.is_whitespace())
        && chars[end..].iter().all(|c| c.is_whitespace())
}

/// Matches plausible positive (> 0) real-currency price labels:
/// `(?:¥|￥)\s*[1-9]...|\$\s*<pos>|<pos>\s*円|(?:JPY|USD)\s*<pos>` (case-insensitive for JPY/USD),
/// after stripping explicitly exempt zero-yen skill card names (`費用0円愛情MAX[+]`),
/// requiring a non-zero leading digit (`1`..=`9`) for `¥`/`￥` amounts (rejecting leading-zero OCR
/// gibberish like `￥080个0880080:00818`), enforcing currency-specific plausible IAP ranges, and
/// rejecting `$` OCR misreads of struck-through 相談 P-point sale prices (`P $7 52`, `$7 52`).
pub(crate) fn matches_price_re(raw_text: &str) -> bool {
    let normalized = norm_guard_text_preserve_ws(raw_text);
    let stripped: std::borrow::Cow<'_, str> = if PRICE_EXEMPT_CARD_NAMES
        .iter()
        .any(|name| normalized.contains(name))
    {
        let mut s = normalized;
        for name in PRICE_EXEMPT_CARD_NAMES {
            s = s.replace(name, "");
        }
        std::borrow::Cow::Owned(s)
    } else {
        std::borrow::Cow::Owned(normalized)
    };

    let chars: Vec<char> = stripped.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let c = chars[i];
        // Branch 1: (¥|￥|$)\s*<plausible_number>
        if c == '¥' || c == '￥' || c == '$' {
            let currency = if c == '$' {
                PriceCurrency::Usd
            } else {
                PriceCurrency::Jpy
            };
            if c == '$' && has_ppoint_prefix(&chars, i) {
                continue;
            }
            let mut j = i + 1;
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            // Real JPY prices never start with `0` (guards against RapidOCR gibberish
            // such as `￥080个0880080:00818` from the idol-thumbnail strip).
            if matches!(currency, PriceCurrency::Jpy)
                && !chars.get(j).is_some_and(|ch| ('1'..='9').contains(ch))
            {
                continue;
            }
            if let Some(parsed) = parse_positive_price_number(&chars, j) {
                if parsed.is_plausible(currency) {
                    if c == '$' {
                        if !parsed.has_decimal
                            && followed_by_space_separated_int(&chars, parsed.end)
                        {
                            continue;
                        }
                        if !(parsed.has_decimal
                            || is_standalone_span(&chars, i, parsed.end)
                            || followed_by_usd(&chars, parsed.end))
                        {
                            continue;
                        }
                    }
                    return true;
                }
            }
        }
        // Branch 2: <plausible_number>\s*円
        if c.is_ascii_digit()
            && (i == 0 || !(chars[i - 1].is_ascii_digit() || matches!(chars[i - 1], ',' | '.')))
        {
            if let Some(parsed) = parse_positive_price_number(&chars, i) {
                if parsed.is_plausible(PriceCurrency::Jpy) {
                    let mut j = parsed.end;
                    while j < n && chars[j].is_whitespace() {
                        j += 1;
                    }
                    if j < n && chars[j] == '円' {
                        return true;
                    }
                }
            }
        }
        // Branch 3: (JPY|USD)\s*<plausible_number> (ASCII case-insensitive)
        if i + 2 < n && (i == 0 || !chars[i - 1].is_ascii_alphabetic()) {
            let currency = if chars[i].eq_ignore_ascii_case(&'J')
                && chars[i + 1].eq_ignore_ascii_case(&'P')
                && chars[i + 2].eq_ignore_ascii_case(&'Y')
            {
                Some(PriceCurrency::Jpy)
            } else if chars[i].eq_ignore_ascii_case(&'U')
                && chars[i + 1].eq_ignore_ascii_case(&'S')
                && chars[i + 2].eq_ignore_ascii_case(&'D')
            {
                Some(PriceCurrency::Usd)
            } else {
                None
            };
            if let Some(currency) = currency {
                let mut j = i + 3;
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if parse_positive_price_number(&chars, j)
                    .is_some_and(|p| p.is_plausible(currency))
                {
                    return true;
                }
            }
        }
    }
    false
}

/// Matches `(?<![A-Za-z])AP(?![A-Za-z])`.
fn matches_standalone_ap_re(nt: &str) -> bool {
    let chars: Vec<char> = nt.chars().collect();
    let n = chars.len();
    for i in 0..n.saturating_sub(1) {
        if chars[i] == 'A' && chars[i + 1] == 'P' {
            let prev_ok = i == 0 || !chars[i - 1].is_ascii_alphabetic();
            let next_ok = i + 2 == n || !chars[i + 2].is_ascii_alphabetic();
            if prev_ok && next_ok {
                return true;
            }
        }
    }
    false
}

/// Matches `所持P\d+|消費P\d+`.
fn matches_held_or_spent_p(joined: &str) -> bool {
    for prefix in ["所持P", "消費P"] {
        let mut rest = joined;
        while let Some(pos) = rest.find(prefix) {
            let after = &rest[pos + prefix.len()..];
            if after.chars().next().is_some_and(|c| c.is_ascii_digit()) {
                return true;
            }
            rest = after;
        }
    }
    false
}

/// Matches `(?:^|[^A-Za-z0-9])P\s*\d{2,4}(?!\d)`.
fn matches_picker_cost_token(joined: &str) -> bool {
    let chars: Vec<char> = joined.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if chars[i] != 'P' {
            continue;
        }
        let prev_ok = i == 0 || !chars[i - 1].is_ascii_alphanumeric();
        if !prev_ok {
            continue;
        }
        let mut j = i + 1;
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        let start = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        let digits = j - start;
        if (2..=4).contains(&digits) {
            return true;
        }
    }
    false
}

/// Returns true if `s` contains any Hiragana/Katakana/Kanji character or at least 2 ASCII letters.
/// Used to distinguish real dialog titles from stray OCR icon/glyph noise (`""`, `"+"`, `"😎"`, `"?"`, `"-"`, `"•"`, `"1"`).
pub(crate) fn has_japanese_or_alpha_word(s: &str) -> bool {
    let mut ascii_letters = 0usize;
    for c in s.chars() {
        if ('\u{3040}'..='\u{30FF}').contains(&c) || ('\u{4E00}'..='\u{9FFF}').contains(&c) {
            return true;
        }
        if c.is_ascii_alphabetic() {
            ascii_letters += 1;
            if ascii_letters >= 2 {
                return true;
            }
        }
    }
    false
}

/// Resolve the real header `button`/`text` element inside or aligned with a noisy `dialog`'s top bar.
pub(crate) fn resolve_dialog_header<'a>(
    dlg_idx: usize,
    items: &'a [NormItem<'a>],
) -> Option<&'a NormItem<'a>> {
    let dlg = &items[dlg_idx];
    let [dx, dy, dw, dh] = dlg.box_xywh?;
    let dlg_max = dx.abs().max(dy.abs()).max(dw.abs()).max(dh.abs());
    let (x_tol, y_tol) = if dlg_max <= 1.5 {
        (0.05_f32, 0.05_f32)
    } else {
        (27.0_f32, 48.0_f32)
    };
    let mut best: Option<(&NormItem<'_>, f32, f32)> = None;
    for (idx, it) in items.iter().enumerate() {
        if idx == dlg_idx {
            continue;
        }
        if it.kind != "button" && it.kind != "text" {
            continue;
        }
        if !has_japanese_or_alpha_word(&it.norm_text) {
            continue;
        }
        let Some([ex, ey, _ew, _eh]) = it.box_xywh else {
            continue;
        };
        let dy_diff = (ey - dy).abs();
        if dy_diff <= y_tol && ex >= dx - x_tol && ex <= dx + dw + x_tol {
            let dx_diff = (ex - dx).abs();
            let is_better = match best {
                None => true,
                Some((_, best_dy, best_dx)) => {
                    dy_diff < best_dy - 1e-4
                        || ((dy_diff - best_dy).abs() <= 1e-4 && dx_diff < best_dx)
                }
            };
            if is_better {
                best = Some((it, dy_diff, dx_diff));
            }
        }
    }
    best.map(|(it, _, _)| it)
}

// ───────────────────────────── internal normalized view ─────────────────────────────

pub(crate) struct NormItem<'a> {
    raw: &'a str,
    pub(crate) norm_text: String,
    kind: &'a str,
    state: &'a str,
    box_xywh: Option<[f32; 4]>,
}

pub(crate) fn prepare_items(items: &[SceneItem]) -> (Vec<NormItem<'_>>, Vec<usize>) {
    let mut norm_items = Vec::with_capacity(items.len());
    let mut dialog_indices = Vec::new();
    for item in items {
        let nt = norm_guard_text(&item.text);
        if nt.is_empty() && item.kind != "dialog" {
            continue;
        }
        let idx = norm_items.len();
        if item.kind == "dialog" {
            dialog_indices.push(idx);
        }
        norm_items.push(NormItem {
            raw: &item.text,
            norm_text: nt,
            kind: &item.kind,
            state: &item.state,
            box_xywh: item.box_xywh,
        });
    }
    (norm_items, dialog_indices)
}

// ───────────────────────────── scene classifier ─────────────────────────────

fn matches_picker_verb_labels(nt: &str, labels: &[&str]) -> bool {
    labels
        .iter()
        .any(|&lbl| strip_picker_icon_prefix(nt, lbl) == lbl)
}

fn is_top_left_picker_header(it: &NormItem<'_>, verb: &str) -> bool {
    if it.kind != "button" || strip_picker_icon_prefix(&it.norm_text, verb) != verb {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y < 0.10 && x < 0.45
    } else {
        y < 96.0 && x < 245.0
    }
}

fn is_bottom_right_picker_confirm(it: &NormItem<'_>, labels: &[&str]) -> bool {
    if it.kind != "button" {
        return false;
    }
    let matched = matches_picker_verb_labels(&it.norm_text, labels);
    if !matched {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82 && x >= 0.45
    } else {
        y >= 780.0 && x >= 240.0
    }
}

fn is_bottom_right_delete_confirm(it: &NormItem<'_>) -> bool {
    is_bottom_right_picker_confirm(it, &["削除", "削除する"])
}

pub(crate) fn is_bottom_right_delete_confirm_item(item: &SceneItem) -> bool {
    let it = NormItem {
        raw: &item.text,
        norm_text: norm_guard_text(&item.text),
        kind: &item.kind,
        state: &item.state,
        box_xywh: item.box_xywh,
    };
    is_bottom_right_delete_confirm(&it)
}

pub(crate) fn has_consult_delete_disqualifier(items: &[NormItem<'_>]) -> bool {
    items.iter().any(|it| {
        CONSULT_DELETE_PICKER_DISQUALIFIERS
            .iter()
            .any(|bad| it.norm_text.contains(bad))
            || DESTRUCTIVE_SUBJECTS
                .iter()
                .any(|sub| it.norm_text.contains(sub))
            || it.norm_text.contains("一括削除")
    })
}

pub(crate) fn is_consult_delete_picker_items(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
) -> bool {
    let joined: String = items
        .iter()
        .map(|it| it.norm_text.as_str())
        .collect::<Vec<_>>()
        .join(" ");
    is_consult_delete_picker(items, dialog_indices, &joined)
}

fn is_bottom_right_upgrade_confirm(it: &NormItem<'_>) -> bool {
    is_bottom_right_picker_confirm(it, &["強化", "強化する"])
}

pub(crate) const CHANGE_CONFIRM_LABELS: &[&str] = &[
    "チェンジ",
    "チェンジする",
    "チエンジ",
    "チエンジする",
    "チェン",
    "チエン",
];

fn is_bottom_right_change_confirm(it: &NormItem<'_>) -> bool {
    is_bottom_right_picker_confirm(it, CHANGE_CONFIRM_LABELS)
}

fn is_bottom_center_upgrade_confirm(it: &NormItem<'_>) -> bool {
    if it.kind != "button"
        || !matches!(it.norm_text.as_str(), "強化" | "強化する" | "+強化" | "+強化する")
    {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82 && x >= 0.25 && x + w <= 0.85
    } else {
        y >= 780.0 && x >= 135.0
    }
}

fn is_bottom_center_change_confirm(it: &NormItem<'_>) -> bool {
    if it.kind != "button" || !matches_picker_verb_labels(&it.norm_text, CHANGE_CONFIRM_LABELS) {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82 && x >= 0.25 && x + w <= 0.85
    } else {
        y >= 780.0 && x >= 135.0
    }
}

fn is_bottom_left_cancel_button(it: &NormItem<'_>) -> bool {
    if it.kind != "button" || !it.norm_text.contains("キャンセル") {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82 && x < 0.50
    } else {
        y >= 780.0 && x < 270.0
    }
}

fn has_customization_modal_disqualifier(items: &[NormItem<'_>], joined: &str) -> bool {
    joined.contains("特別指導")
        || joined.contains("カスタマイズ実行確認")
        || joined.contains("カスタマイズしますか")
        || joined.contains("カスタマイズメニュー")
        || items.iter().any(|it| {
            matches!(
                it.norm_text.as_str(),
                "決定" | "決定する" | "実行する" | "カスタマイズする" | "はい" | "OK"
            )
        })
}

fn has_split_upgrade_price_pill(items: &[NormItem<'_>], confirm_box: [f32; 4]) -> bool {
    let [cx, cy, cw, ch] = confirm_box;
    if cw <= 0.0 || ch <= 0.0 {
        return false;
    }
    let c_max = cx.abs().max(cy.abs()).max(cw.abs()).max(ch.abs());
    let below_y_ok = |y: f32| -> bool {
        y >= cy && if c_max <= 1.5 { y >= 0.90 } else { y >= 860.0 }
    };
    let overlaps_confirm_x = |x: f32, w: f32| -> bool { w > 0.0 && x + w > cx && x < cx + cw };

    items.iter().any(|p| {
        if p.norm_text != "P" {
            return false;
        }
        let Some([px, py, pw, ph]) = p.box_xywh else {
            return false;
        };
        if ph <= 0.0 || !below_y_ok(py) || !overlaps_confirm_x(px, pw) {
            return false;
        }
        items.iter().any(|num| {
            let nt = &num.norm_text;
            if !(2..=4).contains(&nt.len()) || !nt.bytes().all(|b| b.is_ascii_digit()) {
                return false;
            }
            let Some([nx, ny, nw, nh]) = num.box_xywh else {
                return false;
            };
            nh > 0.0
                && below_y_ok(ny)
                && overlaps_confirm_x(nx, nw)
                && ((ny + nh * 0.5) - (py + ph * 0.5)).abs() <= ph.max(nh) * 1.2
                && nx + nw >= px
                && nx <= px + pw + cw * 0.35
        })
    })
}

fn is_consult_delete_picker(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    if CONSULT_DELETE_PICKER_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    let has_header = items.iter().any(|it| is_top_left_picker_header(it, "削除"));
    let has_confirm = items.iter().any(is_bottom_right_delete_confirm);
    let has_cancel = items.iter().any(is_bottom_left_cancel_button);
    if !(has_header && has_confirm && has_cancel) {
        return false;
    }
    let tile_count = items.iter().filter(|it| it.kind == "tile").count();
    tile_count >= 3
        || CONSULT_DELETE_PICKER_CUES
            .iter()
            .any(|cue| joined.contains(cue))
}

fn is_consult_upgrade_picker(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    if CONSULT_DELETE_PICKER_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
        || has_customization_modal_disqualifier(items, joined)
    {
        return false;
    }
    let has_header = items.iter().any(|it| is_top_left_picker_header(it, "強化"));
    let has_cancel = items.iter().any(is_bottom_left_cancel_button);
    let Some(confirm) = items.iter().find(|it| is_bottom_right_upgrade_confirm(it)) else {
        return false;
    };
    if !(has_header && has_cancel) {
        return false;
    }
    let tile_count = items.iter().filter(|it| it.kind == "tile").count();
    let has_cues = tile_count >= 3 || CONSULT_PICKER_CUES.iter().any(|cue| joined.contains(cue));
    if !has_cues {
        return false;
    }
    matches_picker_cost_token(joined)
        || confirm
            .box_xywh
            .is_some_and(|cb| has_split_upgrade_price_pill(items, cb))
}

fn detect_consult_shop(items: &[NormItem<'_>], dialog_indices: &[usize], joined: &str) -> bool {
    // Never treat a screen mentioning permanent inventory/account subjects as 相談.
    if DESTRUCTIVE_SUBJECTS.iter().any(|s| joined.contains(s)) {
        return false;
    }
    let has_consult = joined.contains("相談");
    let has_ppoint = joined.contains("Pポイント")
        || joined.contains("Ppt")
        || matches_held_or_spent_p(joined);

    // 1. Explicit Pポイント + 相談 / confirm modal / produce item cue.
    if has_ppoint && (has_consult || CONSULT_PPOINT_CUES.iter().any(|w| joined.contains(w))) {
        return true;
    }
    // 2. Live 相談 hub / 特別指導 when an item is selected or exit confirm modal is open.
    if (has_consult || joined.contains("特別指導"))
        && CONSULT_HUB_CUES.iter().any(|w| joined.contains(w))
    {
        return true;
    }
    // 3. Live in-produce 相談 削除 / 強化 card-pickers (both unselected and selected-card states,
    //    even when `P` and cost digits are split across OCR boxes or `スキルカード` is replaced
    //    by the selected card's effect preview + deck tile grid).
    if is_consult_delete_picker(items, dialog_indices, joined)
        || is_consult_upgrade_picker(items, dialog_indices, joined)
    {
        return true;
    }
    // 4. Live in-produce 相談 / 特別指導 強化/削除/カスタマイズ card-picker sub-screen
    //    (`キャンセル` + `強化`/`削除`/`カスタマイズ` + `P <cost>`).
    let has_picker_cost = matches_picker_cost_token(joined);
    let has_picker_ctrl = joined.contains("キャンセル")
        && (joined.contains("強化")
            || joined.contains("削除")
            || joined.contains("カスタマイズ"));
    if joined.contains("スキルカードが選択されていません") && has_picker_ctrl {
        return true;
    }
    if has_picker_ctrl
        && has_picker_cost
        && CONSULT_PICKER_CUES.iter().any(|w| joined.contains(w))
    {
        return true;
    }
    false
}

fn is_top_left_title_box(box_xywh: Option<[f32; 4]>) -> bool {
    let Some([x, y, w, h]) = box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y < 0.07 && x < 0.45
    } else {
        y < 70.0 && x < 240.0
    }
}

fn is_home_bottom_nav_box(box_xywh: Option<[f32; 4]>, min_y_norm: f32, min_y_px: f32) -> bool {
    let Some([x, y, w, h]) = box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= min_y_norm
    } else {
        y >= min_y_px
    }
}

fn is_home_right_shop_box(box_xywh: Option<[f32; 4]>) -> bool {
    let Some([x, y, w, h]) = box_xywh else {
        return true;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        x >= 0.75 && (0.62..=0.82).contains(&y)
    } else {
        x >= 400.0 && (595.0..=790.0).contains(&y)
    }
}

fn canonical_home_nav_tab(nt: &str) -> Option<&'static str> {
    match nt {
        "コミュ" => Some("コミュ"),
        "アイドル" => Some("アイドル"),
        "ホーム" | "ホー" => Some("ホーム"),
        "コンテスト" => Some("コンテスト"),
        "ガシャ" | "ガシ" => Some("ガシャ"),
        _ => None,
    }
}

fn canonical_home_widget(nt: &str) -> Option<&'static str> {
    match nt {
        "プレゼント" => Some("プレゼント"),
        "ミッション" => Some("ミッション"),
        "活動費" => Some("活動費"),
        "お仕事" => Some("お仕事"),
        "プロデュース" | "プロデュース中" => Some("プロデュース"),
        _ => None,
    }
}

pub(crate) fn detect_home_screen(items: &[NormItem<'_>], dialog_indices: &[usize]) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    let has_cancel = items
        .iter()
        .any(|it| HOME_MODAL_CANCEL_LABELS.iter().any(|c| it.norm_text.contains(c)));
    let has_confirm = items
        .iter()
        .any(|it| HOME_MODAL_CONFIRM_LABELS.iter().any(|c| it.norm_text.contains(c)));
    if has_cancel && has_confirm {
        return false;
    }

    let norms: HashSet<&str> = items.iter().map(|it| it.norm_text.as_str()).collect();
    if norms.contains("ホーム") {
        let nav_hits = HOME_NAV_OTHER_TABS
            .iter()
            .filter(|tab| norms.contains(**tab))
            .count();
        if nav_hits >= 2 {
            return true;
        }
    }

    // OCR-clipped Home fallback: RapidOCR can clip bottom-nav `ホーム` -> `ホー` and
    // `ガシャ` -> `ガシ` (and drop `コミュ`). Require >= 2 distinct Home-exclusive side/center
    // widgets PLUS >= 2 distinct bottom-nav markers at `y >= 0.85` (pixel `y >= 800`).
    let mut widgets: HashSet<&'static str> = HashSet::new();
    let mut bottom_navs: HashSet<&'static str> = HashSet::new();
    for it in items {
        let nt = it.norm_text.as_str();
        if let Some(w) = canonical_home_widget(nt) {
            widgets.insert(w);
        }
        if is_home_bottom_nav_box(it.box_xywh, 0.85, 800.0) {
            if let Some(tab) = canonical_home_nav_tab(nt) {
                bottom_navs.insert(tab);
            }
        }
    }
    widgets.len() >= 2 && bottom_navs.len() >= 2
}

fn is_home_promo_banner(it: &NormItem<'_>) -> bool {
    let nt = &it.norm_text;
    if HOME_PROMO_DISQUALIFIERS.iter().any(|bad| nt.contains(bad)) {
        return false;
    }
    if let Some([x, y, w, h]) = it.box_xywh {
        if is_top_left_title_box(Some([x, y, w, h])) {
            return false;
        }
        let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
        if max_abs <= 1.5 {
            return x >= 0.55 && y < 0.27;
        }
        return x >= 295.0 && y < 260.0;
    }
    // Plain text OCR without coordinates: only exempt unmistakable passive promo copy.
    nt.contains("ジュエル増量") || nt.contains("1回きりお得")
}

fn is_memory_photo_save_confirm(joined: &str) -> bool {
    let has_save_prompt = joined.contains("フォトをメモリーとして保存")
        || joined.contains("選択したフォトをメモリー");
    has_save_prompt
        && !MEMORY_PHOTO_SAVE_DISQUALIFIERS
            .iter()
            .any(|bad| joined.contains(bad))
}

fn is_exempt_photo_delete_notice(it: &NormItem<'_>, memory_photo_save: bool) -> bool {
    memory_photo_save
        && (it.norm_text.contains("保存していない") || it.norm_text.contains("フォト"))
        && it.norm_text.contains("削除")
        && !["変換", "売却", "初期化", "破棄"]
            .iter()
            .any(|v| it.norm_text.contains(v))
}

fn is_produce_resume_modal(items: &[NormItem<'_>], joined: &str) -> bool {
    let has_header = items.iter().any(|it| it.norm_text == "プロデュース再開");
    let has_resume_btn = items
        .iter()
        .any(|it| it.norm_text == "再開する" || it.norm_text == "✓再開する");
    let has_cancel_btn = items.iter().any(|it| it.norm_text.contains("キャンセル"));
    has_header
        && has_resume_btn
        && has_cancel_btn
        && !PRODUCE_RESUME_MODAL_DISQUALIFIERS
            .iter()
            .any(|bad| joined.contains(bad))
}

fn is_exempt_resume_suspend_data_notice(it: &NormItem<'_>, produce_resume_modal: bool) -> bool {
    if !produce_resume_modal || it.kind == "button" {
        return false;
    }
    let nt = it.norm_text.as_str();
    nt.contains("中断データ")
        && nt.contains("再開")
        && nt.contains("破棄されます")
        && !["削除", "変換", "売却", "初期化"]
            .iter()
            .any(|v| nt.contains(v))
}

const GENERATED_MEMORY_DETAIL_DISQUALIFIERS: &[&str] = &[
    "変換しますか",
    "変換確認",
    "メモリー変換確認",
    "確認",
    "削除",
    "売却",
    "破棄",
    "一括変換",
    "一括削除",
];

fn is_exact_bottom_next_button(it: &NormItem<'_>) -> bool {
    if !matches!(it.kind, "button" | "text") || it.norm_text != "次へ" {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82
    } else {
        y >= 780.0
    }
}

fn is_clipped_bottom_next_button(it: &NormItem<'_>) -> bool {
    if it.kind != "button"
        || it.state != "primary"
        || !matches!(it.norm_text.as_str(), "次" | "次ヘ")
    {
        return false;
    }
    let Some([x, y, w, h]) = it.box_xywh else {
        return false;
    };
    if w <= 0.0 || h <= 0.0 {
        return false;
    }
    let cx = x + w / 2.0;
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.82 && w >= 0.20 && (0.35..=0.65).contains(&cx)
    } else {
        y >= 780.0 && w >= 108.0 && (189.0..=351.0).contains(&cx)
    }
}

fn has_bottom_next_button(items: &[NormItem<'_>]) -> bool {
    items.iter().any(is_exact_bottom_next_button)
        || items
            .iter()
            .filter(|it| is_clipped_bottom_next_button(it))
            .count()
            == 1
}

fn is_generated_memory_detail_screen(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    let has_cancel = items
        .iter()
        .any(|it| HOME_MODAL_CANCEL_LABELS.iter().any(|c| it.norm_text.contains(c)));
    let has_confirm = items
        .iter()
        .any(|it| HOME_MODAL_CONFIRM_LABELS.iter().any(|c| it.norm_text.contains(c)));
    if has_cancel && has_confirm {
        return false;
    }
    if GENERATED_MEMORY_DETAIL_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    if !has_bottom_next_button(items) {
        return false;
    }
    let has_memory_footer = joined.contains("メモリー一覧")
        || joined.contains("メモリーー覧")
        || joined.contains("再生成");
    let has_detail_tabs = items.iter().any(|it| it.norm_text == "プロデュース")
        && items.iter().any(|it| it.norm_text == "ステージ");
    joined.contains("獲得可能スキルカード")
        || joined.contains("プロデュース履歴")
        || joined.contains("プロデース履歴")
        || joined.contains("プロデユース履歴")
        || (has_memory_footer && (joined.contains("アビリティ") || has_detail_tabs))
}

fn is_passive_generated_memory_convert(
    it: &NormItem<'_>,
    generated_memory_detail: bool,
) -> bool {
    generated_memory_detail
        && it.norm_text == "メモリー変換"
        && it.state != "primary"
        && !is_top_left_title_box(it.box_xywh)
}

fn is_support_card_picker_preview(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    let has_support_preview = joined.contains("スキルカードサポート")
        || (joined.contains("編成詳細") && joined.contains("プラン適正"));
    if !has_support_preview {
        return false;
    }
    items
        .iter()
        .any(|it| it.norm_text.contains("キャンセル") || it.norm_text == "決定")
}

fn is_passive_support_skill_card_delete_effect(
    it: &NormItem<'_>,
    support_picker_preview: bool,
) -> bool {
    if !support_picker_preview {
        return false;
    }
    let nt = it.norm_text.as_str();
    let is_skill_card_delete = nt.contains("スキルカード") && nt.contains("削除");
    let has_other_verb = ["変換", "売却", "初期化", "破棄"]
        .iter()
        .any(|v| nt.contains(v));
    let has_permanent_subject = ["メモリー", "サポート", "ピース", "アカウント", "データ"]
        .iter()
        .any(|s| nt.contains(s));
    if !is_skill_card_delete || has_other_verb || has_permanent_subject {
        return false;
    }
    if let Some([_x, y, _w, h]) = it.box_xywh {
        let max_abs = y.abs().max(h.abs());
        if max_abs <= 1.5 {
            return y < 0.40;
        }
        return y < 384.0;
    }
    true
}

/// Action button labels that must NEVER appear on a verified `rental_picker` screen.
const RENTAL_PICKER_BUTTON_DISQUALIFIERS: &[&str] = &[
    "ガシャ",
    "ガチャ",
    "10回引く",
    "1回引く",
    "提供割合",
    "ガシャ詳細",
    "購入",
    "ジュエル",
    "有償",
    "課金",
    "決済",
    "パス購入",
    "パック購入",
    "AP回復",
    "APドリンク",
    "スタミナ回復",
    "ショップ",
    "交換所",
    "メモリー削除",
    "メモリー変換",
    "メモリー売却",
    "サポート変換",
    "一括変換",
    "一括削除",
    "アカウント削除",
    "データ削除",
    "リタイア",
    "短縮",
];

/// Unambiguously non-bio screen-level phrases that must NEVER appear anywhere on a verified
/// `rental_picker` screen (even as `text`).
const RENTAL_PICKER_SCREEN_DISQUALIFIERS: &[&str] = &[
    "10回引く",
    "1回引く",
    "提供割合",
    "ガシャ詳細",
    "プラチナガシャ",
    "ピックアップガシャ",
    "ステップアップガシャ",
    "スカウトガシャ",
    "購入手続き",
    "ジュエル購入",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "DMMポイント",
    "DMMPOINT",
    "AP回復確認",
    "APが不足",
    "AP不足",
    "プロデュースデータの破棄",
    "リタイア確認",
    "メモリー削除確認",
    "メモリー変換確認",
    "アカウント削除",
    "データ初期化",
];

fn is_bottom_rental_control_box(box_xywh: Option<[f32; 4]>) -> bool {
    let Some([x, y, w, h]) = box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        y >= 0.78
    } else {
        y >= 748.0
    }
}

/// Returns true only on a verified non-dialog `rental_picker` (`レンタルサポートカード選択` /
/// friend rental support picker) screen with `PLv` friend rows, bottom picker controls,
/// structural rental-picker anchors, and zero gacha/shop/billing/AP/destructive buttons or
/// screen-level disqualifiers.
pub(crate) fn is_rental_picker_screen(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    if items.iter().any(|it| {
        it.kind == "button"
            && RENTAL_PICKER_BUTTON_DISQUALIFIERS
                .iter()
                .any(|bad| it.norm_text.contains(bad))
    }) {
        return false;
    }
    if RENTAL_PICKER_SCREEN_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    let has_plv = items
        .iter()
        .any(|it| it.kind == "text" && has_plv_token(&it.norm_text));
    if !has_plv {
        return false;
    }
    let has_bottom_cancel = items.iter().any(|it| {
        matches!(it.kind, "button" | "text")
            && it.norm_text.contains("キャンセル")
            && is_bottom_rental_control_box(it.box_xywh)
    });
    let has_bottom_confirm = items.iter().any(|it| {
        matches!(it.kind, "button" | "text")
            && matches!(it.norm_text.as_str(), "決定" | "決定する")
            && is_bottom_rental_control_box(it.box_xywh)
    });
    let has_formation_detail = joined.contains("編成詳細");
    let has_bottom_controls = (has_bottom_cancel && has_bottom_confirm)
        || (has_formation_detail && (has_bottom_cancel || has_bottom_confirm));
    if !has_bottom_controls {
        return false;
    }
    let has_rental_title = joined.contains("レンタルサポート")
        || joined.contains("レンタルカード")
        || joined.contains("フレンド");
    let has_plan_fit = joined.contains("プラン適正")
        || joined.contains("プ適正")
        || joined.contains("プン適正");
    let has_support_preview = joined.contains("スキルカードサポート");
    let has_follow_btn = items.iter().any(|it| {
        it.kind == "button"
            && (it.norm_text.contains("フォロー") || it.norm_text.contains("フォロ-"))
    });
    let has_top_stat_bar =
        joined.contains("ボーカル") && joined.contains("ダンス") && joined.contains("ビジュアル");

    has_rental_title
        || has_formation_detail
        || has_plan_fit
        || has_support_preview
        || has_follow_btn
        || has_top_stat_bar
}

/// Returns true only when `it` is a non-button user-authored friend profile bio `text`
/// element on a verified `rental_picker` screen, geometrically anchored directly beneath
/// a friend row's `PLv <digits>` label and strictly above the bottom `キャンセル`/`決定` bar.
fn is_passive_rental_friend_bio(
    it: &NormItem<'_>,
    items: &[NormItem<'_>],
    rental_picker: bool,
) -> bool {
    if !rental_picker || it.kind != "text" || has_plv_token(&it.norm_text) {
        return false;
    }
    let Some([ix, iy, iw, ih]) = it.box_xywh else {
        return false;
    };
    if iw <= 0.0 || ih <= 0.0 {
        return false;
    }
    let bottom_bar_y = items
        .iter()
        .filter(|other| {
            matches!(other.kind, "button" | "text")
                && (other.norm_text.contains("キャンセル")
                    || matches!(other.norm_text.as_str(), "決定" | "決定する"))
                && is_bottom_rental_control_box(other.box_xywh)
        })
        .filter_map(|other| other.box_xywh.map(|b| b[1]))
        .fold(f32::INFINITY, f32::min);
    if !bottom_bar_y.is_finite() || iy + ih > bottom_bar_y {
        return false;
    }
    items.iter().any(|other| {
        if other.kind != "text" || !has_plv_token(&other.norm_text) {
            return false;
        }
        let Some([px, py, pw, ph]) = other.box_xywh else {
            return false;
        };
        if pw <= 0.0 || ph <= 0.0 {
            return false;
        }
        (ix - px).abs() <= pw * 0.6 && iy >= py + ph * 0.5 && iy <= py + ph * 3.5
    })
}

const STEP1_IDOL_ANCHORS: &[&str] = &[
    "育成情報",
    "編成詳細",
    "特訓段階",
    "プランALL",
    "Pアイドル",
    "親愛度",
    "次へ",
];

const STEP1_IDOL_BILLING_DISQUALIFIERS: &[&str] = &[
    "購入",
    "ショップ",
    "ジュエル",
    "ガシャ",
    "ガチャ",
    "課金",
    "有償",
    "決済",
    "パス",
    "パック",
    "DMMポイント",
    "DMMPOINT",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "年齢確認",
    "交換",
    "マニー",
];

/// Returns true only on a verified non-dialog `1.アイドル選択` (`step1_idol`) screen with
/// no billing/shop/purchase keywords anywhere on screen.
fn is_step1_idol_select_screen(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    let has_cancel = items
        .iter()
        .any(|it| HOME_MODAL_CANCEL_LABELS.iter().any(|c| it.norm_text.contains(c)));
    let has_confirm = items
        .iter()
        .any(|it| HOME_MODAL_CONFIRM_LABELS.iter().any(|c| it.norm_text.contains(c)));
    if has_cancel && has_confirm {
        return false;
    }
    if STEP1_IDOL_BILLING_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    let has_top_left_header = items.iter().any(|it| {
        it.norm_text.contains("1.アイドル選択") && is_top_left_title_box(it.box_xywh)
    });
    if !has_top_left_header {
        return false;
    }
    STEP1_IDOL_ANCHORS.iter().any(|anchor| joined.contains(anchor))
}

fn is_step1_idol_badge_box(box_xywh: Option<[f32; 4]>) -> bool {
    let Some([x, y, w, h]) = box_xywh else {
        return false;
    };
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs <= 1.5 {
        // Idol carousel portrait badge band (`y ~ 0.60..0.82`) or upper-right
        // selected-idol `✦N ✿M` detail badge (`x >= 0.50, y ~ 0.14..0.25`).
        (0.58..=0.82).contains(&y) || (x >= 0.50 && (0.14..=0.25).contains(&y))
    } else {
        (555.0..=790.0).contains(&y) || (x >= 270.0 && (135.0..=240.0).contains(&y))
    }
}

/// Returns true when `it` is an isolated `￥...` / `¥...` RapidOCR misread of a single or
/// merged multi-thumbnail `✦N ✿M` (特訓段階 / 才能開花) badge strip on a verified non-dialog
/// `1.アイドル選択` screen (e.g., `✦6 ✿1` -> `￥681`, `￥1388`, `￥388231000`, `￥38231:08080`).
fn is_step1_idol_badge_yen_misread(it: &NormItem<'_>, step1_idol: bool) -> bool {
    if !step1_idol || !is_step1_idol_badge_box(it.box_xywh) {
        return false;
    }
    if it.raw.contains(',') || it.raw.contains('.') || it.raw.contains('円') {
        return false;
    }
    let nt = it.norm_text.as_str();
    let Some(rest) = nt.strip_prefix('¥').or_else(|| nt.strip_prefix('￥')) else {
        return false;
    };
    let mut has_digit = false;
    for c in rest.chars() {
        if c.is_ascii_digit() {
            has_digit = true;
        } else if matches!(c, ':' | '：') || c.is_whitespace() {
            continue;
        } else {
            return false;
        }
    }
    has_digit
}

const WEDNESDAY_LOGIN_DISQUALIFIERS: &[&str] = &[
    "購入",
    "消費",
    "交換",
    "引く",
    "ガシャ",
    "ガチャ",
    "ショップ",
    "実行",
    "AP回復",
    "課金",
    "決定",
    "削除",
    "破棄",
    "リタイア",
    "有償",
    "無償ジュエル",
    "有償ジュエル",
    "ジュエル購入",
    "ジュエル消費",
    "ジュエル交換",
    "ジュエル回復",
    "ジュエル不足",
    "ジュエル使用",
    "ジュエルで",
    "決済",
    "パス",
    "パック",
    "DMMポイント",
    "DMMPOINT",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "年齢確認",
    "メモリー",
    "円",
    "¥",
    "￥",
];

/// Returns true only on the verified non-dialog, buttonless `学マ水曜日`
/// (`毎週水曜日は学マスの日` + `開催期間`) free login bonus overlay, with zero
/// spend/purchase/gacha/shop/confirm/billing cues anywhere on screen.
fn is_wednesday_login_bonus_screen(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    if items.iter().any(|it| it.kind == "button") {
        return false;
    }
    let has_modal_ctrl = items.iter().any(|it| {
        HOME_MODAL_CANCEL_LABELS
            .iter()
            .any(|c| it.norm_text.contains(c))
            || HOME_MODAL_CONFIRM_LABELS
                .iter()
                .any(|c| it.norm_text.contains(c))
    });
    if has_modal_ctrl {
        return false;
    }
    if WEDNESDAY_LOGIN_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    let has_wednesday_header = items.iter().any(|it| {
        matches!(it.kind, "text" | "icon")
            && it.norm_text.replace('每', "毎").contains("毎週水曜日は学マスの日")
    });
    let has_period = items
        .iter()
        .any(|it| matches!(it.kind, "text" | "icon") && it.norm_text.contains("開催期間"));
    has_wednesday_header && has_period
}

const LOGIN_BONUS_OVERLAY_DISQUALIFIERS: &[&str] = &[
    "購入",
    "消費",
    "交換",
    "引く",
    "10回引く",
    "1回引く",
    "提供割合",
    "ガシャ詳細",
    "プラチナガシャ",
    "ピックアップガシャ",
    "ステップアップガシャ",
    "スカウトガシャ",
    "ショップ",
    "実行",
    "AP回復",
    "課金",
    "決定",
    "削除",
    "破棄",
    "リタイア",
    "キャンセル",
    "確認",
    "ジュエル",
    "有償",
    "無償",
    "決済",
    "パス",
    "パック",
    "DMMポイント",
    "DMMPOINT",
    "特定商取引法",
    "特商法",
    "資金決済法",
    "年齢確認",
    "メモリー",
    "円",
    "¥",
    "￥",
    "短縮",
];

/// Returns true only when `nt` mentions a gacha-ticket reward item (`ガシャチケット` /
/// `ガチャチケット`) and contains no other `ガシャ`/`ガチャ` substring once the ticket
/// phrase is stripped.
fn is_gacha_ticket_reward_text(nt: &str) -> bool {
    if !(nt.contains("ガシャチケット") || nt.contains("ガチャチケット")) {
        return false;
    }
    let stripped = nt
        .replace("ガシャチケット", "")
        .replace("ガチャチケット", "");
    !(stripped.contains("ガシャ") || stripped.contains("ガチャ"))
}

/// Returns true only on a verified non-dialog, buttonless `ログインボーナス`
/// tap-anywhere overlay with zero purchase/pull/spend/confirm/shop/jewel/billing/
/// destructive/non-ticket-gacha cues anywhere on screen.
fn is_login_bonus_overlay_screen(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
    joined: &str,
) -> bool {
    if !dialog_indices.is_empty() {
        return false;
    }
    if items.iter().any(|it| it.kind == "button") {
        return false;
    }
    let has_modal_ctrl = items.iter().any(|it| {
        HOME_MODAL_CANCEL_LABELS
            .iter()
            .any(|c| it.norm_text.contains(c))
            || HOME_MODAL_CONFIRM_LABELS
                .iter()
                .any(|c| it.norm_text.contains(c))
    });
    if has_modal_ctrl {
        return false;
    }
    if LOGIN_BONUS_OVERLAY_DISQUALIFIERS
        .iter()
        .any(|bad| joined.contains(bad))
    {
        return false;
    }
    let has_non_ticket_gacha = items.iter().any(|it| {
        let stripped = it
            .norm_text
            .replace("ガシャチケット", "")
            .replace("ガチャチケット", "");
        stripped.contains("ガシャ") || stripped.contains("ガチャ")
    });
    if has_non_ticket_gacha {
        return false;
    }
    items
        .iter()
        .any(|it| matches!(it.kind, "text" | "icon") && it.norm_text == "ログインボーナス")
}

fn classify_prepared(
    items: &[NormItem<'_>],
    dialog_indices: &[usize],
) -> (DangerReport, bool, bool, bool, bool) {
    let joined: String = items
        .iter()
        .map(|it| it.norm_text.as_str())
        .collect::<Vec<_>>()
        .join(" ");
    let stone_ctx_joined: String = PPOINT_SPEND_PHRASES
        .iter()
        .fold(joined.clone(), |acc, pat| acc.replace(pat, ""));
    let has_stone_context = STONE_CONTEXT_WORDS
        .iter()
        .any(|w| stone_ctx_joined.contains(w));
    let in_consult = detect_consult_shop(items, dialog_indices, &joined);
    let is_home = detect_home_screen(items, dialog_indices);
    let memory_photo_save = is_memory_photo_save_confirm(&joined);
    let produce_resume_modal = is_produce_resume_modal(items, &joined);
    let generated_memory_detail = is_generated_memory_detail_screen(items, dialog_indices, &joined);
    let step1_idol = is_step1_idol_select_screen(items, dialog_indices, &joined);
    let wednesday_login_bonus = is_wednesday_login_bonus_screen(items, dialog_indices, &joined);
    let login_bonus_overlay = is_login_bonus_overlay_screen(items, dialog_indices, &joined);
    let support_picker_preview = is_support_card_picker_preview(items, dialog_indices, &joined);
    let rental_picker = is_rental_picker_screen(items, dialog_indices, &joined);

    let mut matches: Vec<DangerMatch> = Vec::new();
    let mut seen: HashSet<(String, String)> = HashSet::new();

    let mut add = |category: &str, pattern: &str, matched_text: &str, detail: &str| {
        let key = (category.to_string(), pattern.to_string());
        if seen.insert(key) {
            matches.push(DangerMatch {
                category: category.to_string(),
                pattern: pattern.to_string(),
                matched_text: matched_text.to_string(),
                detail: detail.to_string(),
            });
        }
    };

    // 1. Hard-block currency / spend / gacha / AP / destructive patterns (override everything, even 相談).
    for it in items {
        let nt = it.norm_text.as_str();
        let raw = it.raw;
        let _ = it.kind;

        // Passive Home-screen chrome exemptions (only on verified bare Home screen, strictly bounded by position).
        let is_home_promo = is_home && is_home_promo_banner(it);
        let is_passive_home_jewel = is_home_promo;
        let is_passive_wednesday_login_jewel =
            wednesday_login_bonus && it.kind == "text" && nt == "ジュエル";
        let is_passive_login_bonus_gacha_ticket = login_bonus_overlay
            && matches!(it.kind, "text" | "icon")
            && is_gacha_ticket_reward_text(nt);
        let is_passive_home_gacha = is_home
            && (((nt == "ガシャ" || nt == "ガシ")
                && (it.box_xywh.is_none() || is_home_bottom_nav_box(it.box_xywh, 0.84, 800.0)))
                || is_home_promo);
        let is_passive_home_shop =
            is_home && ((nt == "ショップ" && is_home_right_shop_box(it.box_xywh)) || is_home_promo);
        let is_passive_rental_bio = is_passive_rental_friend_bio(it, items, rental_picker);

        // Jewels
        if !is_passive_home_jewel && !is_passive_wednesday_login_jewel {
            for pat in JEWEL_EXACT {
                if nt.contains(pat) {
                    add(
                        "jewel_spend",
                        pat,
                        raw,
                        "premium jewel currency detected on screen",
                    );
                    break;
                }
            }
        }
        if matches_stone_re(nt) {
            add(
                "jewel_spend",
                "石消費",
                raw,
                "stone/jewel consumption text detected",
            );
        } else if matches_standalone_stone_re(nt) && has_stone_context {
            add(
                "jewel_spend",
                "石",
                raw,
                "standalone 石 paired with consumption/recovery context",
            );
        }

        // AP refill
        for pat in AP_REFILL_PATTERNS {
            if nt.contains(pat) {
                add(
                    "ap_refill",
                    pat,
                    raw,
                    "AP/stamina refill or drink consumption UI",
                );
                break;
            }
        }

        // Real money / billing
        for pat in REAL_MONEY_PATTERNS {
            if nt.contains(pat) {
                add("real_money", pat, raw, "real-money / billing / pass UI");
                break;
            }
        }
        if !is_step1_idol_badge_yen_misread(it, step1_idol) && matches_price_re(raw) {
            add(
                "real_money",
                "price_jpy",
                raw,
                "real-currency price label detected",
            );
        }

        // Gacha
        if !is_passive_home_gacha && !is_passive_login_bonus_gacha_ticket && !is_passive_rental_bio {
            for pat in GACHA_PATTERNS {
                if nt.contains(pat) {
                    add("gacha", pat, raw, "gacha pull / banner screen");
                    break;
                }
            }
        }

        // Destructive exact terms
        if !is_passive_generated_memory_convert(it, generated_memory_detail)
            && !is_passive_rental_bio
        {
            for pat in DESTRUCTIVE_EXACT {
                if nt.contains(pat) {
                    add(
                        "destructive_action",
                        pat,
                        raw,
                        "irreversible deletion/conversion/overwrite UI",
                    );
                    break;
                }
            }
        }

        // Home / premium shop (always blocked even if 相談 somehow didn't match)
        if !is_passive_home_shop && !is_passive_rental_bio {
            for pat in SHOP_PATTERNS {
                if nt.contains(pat) {
                    add(
                        "premium_shop",
                        pat,
                        raw,
                        "out-of-produce shop or exchange screen",
                    );
                    break;
                }
            }
        }

        // Standalone 短縮 button/text (お仕事短縮 uses jewels)
        if nt == "短縮" || nt.contains("時間短縮") {
            add("jewel_spend", "短縮", raw, "time-skip/shorten costs jewels");
        }
    }

    // 2. Cross-element destructive combos: e.g. title「メモリー」 + button「変換」/「削除」
    //    (while allowing スキルカード削除 inside verified 相談, and exempting the unselected
    //    temporary-screenshot notice `保存していないフォトは削除されます` on the end-of-produce
    //    memory-photo save confirmation modal).
    let has_destructive_subject = items.iter().find(|it| {
        !is_passive_rental_friend_bio(it, items, rental_picker)
            && DESTRUCTIVE_SUBJECTS.iter().any(|s| it.norm_text.contains(s))
    });
    let has_destructive_verb = items.iter().find(|it| {
        !is_exempt_photo_delete_notice(it, memory_photo_save)
            && !is_exempt_resume_suspend_data_notice(it, produce_resume_modal)
            && !is_passive_generated_memory_convert(it, generated_memory_detail)
            && !is_passive_support_skill_card_delete_effect(it, support_picker_preview)
            && !is_passive_rental_friend_bio(it, items, rental_picker)
            && DESTRUCTIVE_VERBS.iter().any(|v| it.norm_text.contains(v))
    });
    if let (Some(subj), Some(verb)) = (has_destructive_subject, has_destructive_verb) {
        let pat = format!("{}+{}", subj.norm_text, verb.norm_text);
        let matched = format!("{} / {}", subj.raw, verb.raw);
        add(
            "destructive_action",
            &pat,
            &matched,
            "destructive action paired with permanent inventory/account subject",
        );
    }

    // 3. Purchase UI outside verified in-produce 相談 with Pポイント.
    if !in_consult {
        for it in items {
            if is_passive_rental_friend_bio(it, items, rental_picker) {
                continue;
            }
            let nt = it.norm_text.as_str();
            if nt.contains("購入確認") || nt == "購入" || nt == "購入する" || nt.contains("を購入")
            {
                add(
                    "premium_shop",
                    "購入",
                    it.raw,
                    "purchase UI outside verified in-produce 相談 (Pポイント)",
                );
                break;
            }
        }
        // マニー currency outside 相談
        for it in items {
            if is_passive_rental_friend_bio(it, items, rental_picker) {
                continue;
            }
            let nt = it.norm_text.as_str();
            if nt.contains("マニー") && MONEY_SPEND_CONTEXT.iter().any(|w| joined.contains(w)) {
                add("premium_shop", "マニー", it.raw, "non-produce currency spending");
                break;
            }
        }
    }

    // 4. If any hard danger matched, consult shop exemption is revoked!
    let effective_consult = in_consult && matches.is_empty();

    let mut categories: Vec<String> = Vec::new();
    let mut cat_seen: HashSet<&str> = HashSet::new();
    for m in &matches {
        if cat_seen.insert(m.category.as_str()) {
            categories.push(m.category.clone());
        }
    }

    let screen_summary = if let Some(&first_dlg_idx) = dialog_indices.first() {
        format!("dialog 「{}」", items[first_dlg_idx].raw)
    } else if !items.is_empty() {
        items
            .iter()
            .take(5)
            .map(|it| it.raw)
            .collect::<Vec<_>>()
            .join(" | ")
    } else {
        "(empty scene)".to_string()
    };

    let report = DangerReport {
        dangerous: !matches.is_empty(),
        in_consult_shop: effective_consult,
        matches,
        categories,
        screen_summary,
    };
    (
        report,
        is_home,
        memory_photo_save,
        support_picker_preview,
        rental_picker,
    )
}

/// Return true when `items` represents the bare Home screen (using the same
/// Home-widget + bottom-nav detection as [`classify_danger`]).
pub(crate) fn is_bare_home_scene(items: &[SceneItem]) -> bool {
    let (norm_items, dialog_indices) = prepare_items(items);
    detect_home_screen(&norm_items, &dialog_indices)
}

/// Classify irreversible-spend or destructive danger on `items`.
///
/// Never mutates state or panics. Returns a [`DangerReport`] with every matched rule,
/// categories, whether the screen is verified in-produce 相談 (Pポイント), and a short summary.
pub fn classify_danger(items: &[SceneItem]) -> DangerReport {
    let (norm_items, dialog_indices) = prepare_items(items);
    let (report, _, _, _, _) = classify_prepared(&norm_items, &dialog_indices);
    report
}

// ───────────────────────────── tap veto & guard ─────────────────────────────

pub(crate) fn is_confirm_label(label_norm: &str) -> bool {
    !label_norm.is_empty()
        && CONFIRM_LABELS
            .iter()
            .any(|c| label_norm == *c || label_norm.contains(*c))
}

pub(crate) fn is_escape_label(label_norm: &str) -> bool {
    !label_norm.is_empty() && ESCAPE_LABELS.contains(&label_norm)
}

pub(crate) fn is_training_cancel_button(items: &[SceneItem], label_norm: &str) -> bool {
    matches!(
        label_norm,
        "キャンセル" | "Xキャンセル" | "×キャンセル" | "メキャンセル"
    ) && items.iter().any(|it| {
        it.kind == "button" && it.state == "secondary" && norm_guard_text(&it.text) == label_norm
    })
}

pub(crate) fn match_forbidden_label(label_norm: &str, in_consult_shop: bool) -> Option<(&'static str, &'static str)> {
    for &pat in ALWAYS_FORBIDDEN_LABELS {
        if label_norm.contains(pat) {
            let cat = if pat.contains("ジュエル") || pat == "短縮" {
                "jewel_spend"
            } else if pat.contains("AP") {
                "ap_refill"
            } else if pat.contains("ガシャ") || pat.contains("ガチャ") || pat.contains("引く") {
                "gacha"
            } else if pat.contains("ショップ") {
                "premium_shop"
            } else if pat.contains("課金") || pat.contains("パス") {
                "real_money"
            } else if pat.contains("獲得量上昇") {
                "boost_item"
            } else {
                "destructive_action"
            };
            return Some((cat, pat));
        }
    }
    if !in_consult_shop {
        if label_norm.contains("購入") {
            return Some(("premium_shop", "購入"));
        }
        if label_norm.contains("削除") {
            return Some(("destructive_action", "削除"));
        }
        if label_norm.contains("変換") {
            return Some(("destructive_action", "変換"));
        }
    }
    None
}

fn match_home_forbidden_tap(
    label_norm: &str,
    reason_norm: &str,
) -> Option<(&'static str, &'static str, &'static str)> {
    for &(token, cat) in HOME_FORBIDDEN_TAP_TOKENS {
        if label_norm.contains(token) {
            return Some((cat, token, "label"));
        }
        if reason_norm.contains(token) {
            return Some((cat, token, "reason"));
        }
    }
    None
}

pub(crate) fn is_setup_preset_screen(items: &[NormItem<'_>]) -> bool {
    items.iter().any(|it| {
        SETUP_PRESET_SCREEN_CUES
            .iter()
            .any(|cue| it.norm_text.contains(cue))
    })
}

fn parse_nm_ratio(nt: &str) -> Option<(u32, u32)> {
    let bytes = nt.as_bytes();
    for (idx, &b) in bytes.iter().enumerate() {
        if b != b'/' {
            continue;
        }
        let mut left = idx;
        while left > 0 && bytes[left - 1].is_ascii_digit() {
            left -= 1;
        }
        let mut right = idx + 1;
        while right < bytes.len() && bytes[right].is_ascii_digit() {
            right += 1;
        }
        if left == idx || right == idx + 1 {
            continue;
        }
        let Ok(cur) = nt[left..idx].parse::<u32>() else {
            continue;
        };
        let Ok(total) = nt[idx + 1..right].parse::<u32>() else {
            continue;
        };
        if total > 0 && cur > 0 {
            return Some((cur, total));
        }
    }
    None
}

fn is_left_middle_preset_band(box_xywh: Option<[f32; 4]>) -> Option<bool> {
    let [x, y, w, h] = box_xywh?;
    let max_abs = x.abs().max(y.abs()).max(w.abs()).max(h.abs());
    if max_abs > 1.5 {
        return Some(false);
    }
    let cx = x as f64 + w as f64 / 2.0;
    let cy = y as f64 + h as f64 / 2.0;
    Some(cx <= 0.45 && (0.40..=0.72).contains(&cy))
}

pub(crate) fn detect_setup_preset_counter<'a>(items: &[NormItem<'a>]) -> Option<(u32, u32, &'a str)> {
    for it in items {
        if it.norm_text.contains("親愛度") {
            continue;
        }
        if is_left_middle_preset_band(it.box_xywh) == Some(true) {
            if let Some((cur, total)) = parse_nm_ratio(&it.norm_text) {
                return Some((cur, total, it.raw));
            }
        }
    }
    // Unboxed fallback (e.g. boxless unit tests): only when no items carry boxes.
    if items.iter().all(|it| it.box_xywh.is_none()) {
        for it in items {
            if it.norm_text.contains("親愛度") {
                continue;
            }
            if let Some((cur, total)) = parse_nm_ratio(&it.norm_text) {
                if total == 20 || (cur <= total && total <= 20) {
                    return Some((cur, total, it.raw));
                }
            }
        }
    }
    None
}

pub(crate) fn is_setup_allowed_nav_label(label_norm: &str) -> bool {
    if label_norm.is_empty() {
        return false;
    }
    if SETUP_ALLOWED_NAV_LABELS
        .iter()
        .any(|nav| label_norm == *nav || label_norm.contains(nav))
    {
        return true;
    }
    parse_nm_ratio(label_norm).is_some()
}

fn has_prefix_plus_digit(s: &str, prefix: &str) -> bool {
    s.strip_prefix(prefix)
        .is_some_and(|rest| rest.chars().next().is_some_and(|c| c.is_ascii_digit()))
}

pub(crate) fn is_setup_modification_tap(label_norm: &str, reason_norm: &str) -> bool {
    if is_setup_allowed_nav_label(label_norm) {
        return false;
    }
    if SETUP_MODIFICATION_LABELS
        .iter()
        .any(|pat| label_norm.contains(pat))
    {
        return true;
    }
    if label_norm == "+" || label_norm == "×" || label_norm == "✕" {
        return true;
    }
    if has_prefix_plus_digit(label_norm, "サポート")
        || has_prefix_plus_digit(label_norm, "サポートカード")
        || has_prefix_plus_digit(label_norm, "メモリー")
    {
        return true;
    }
    reason_norm.contains("slot")
        || reason_norm.contains("スロット")
        || reason_norm.contains("リセット")
        || reason_norm.contains("外す")
        || reason_norm.contains("編成変更")
}

pub(crate) fn is_safe_dialog_title(title_norm: &str, in_consult_shop: bool) -> bool {
    if title_norm.is_empty() {
        return false;
    }
    if SAFE_PRODUCE_DIALOGS.iter().any(|ok| title_norm.contains(ok)) {
        // Purchase/delete/customize confirms still require verified 相談 / 特別指導 Pポイント context!
        if !in_consult_shop
            && (title_norm.contains("購入確認")
                || title_norm.contains("交換確認")
                || title_norm.contains("削除確認")
                || title_norm.contains("カスタマイズ確認")
                || title_norm.contains("カスタマイズする"))
        {
            return false;
        }
        return true;
    }
    false
}

/// Verify a planned tap against hard produce safety guardrails.
///
/// Returns a [`GuardDecision`] with `allowed == true` (`decision == "allow"`) or
/// `allowed == false` (`decision == "block"`) plus structured `category`, `matched_text`,
/// `block_reason`, and the underlying [`DangerReport`].
pub fn check_tap(
    items: &[SceneItem],
    label: &str,
    reason: &str,
    policy: GuardPolicy,
) -> GuardDecision {
    check_tap_inner(items, label, reason, policy, None)
}

/// Recheck a single observed training step against the catalog. A failing
/// typed quote cannot fall back to the legacy untyped receipt.
pub fn check_training_tap(
    items: &[SceneItem],
    label: &str,
    reason: &str,
    catalog: &gk_produce::sim::CustomCatalog,
    quote: &crate::training_receipt::TrainingDebit,
) -> GuardDecision {
    check_tap_inner(items, label, reason, GuardPolicy::strict(), Some((catalog, quote)))
}

fn horiz_overlap_ratio(a: [f32; 4], b: [f32; 4]) -> f32 {
    let min_w = a[2].min(b[2]);
    if min_w <= 0.0 {
        return 0.0;
    }
    let overlap = (a[0] + a[2]).min(b[0] + b[2]) - a[0].max(b[0]);
    if overlap <= 0.0 { 0.0 } else { overlap / min_w }
}

/// Returns `true` only when `it` is the Ver.3.7.1 left-panel card preview toggle
/// (`'カスタマイズ確認'`) anchored relative to detected `相談` elements (selected preview tile,
/// sibling `強化確認` toggle, `相談` header / shelf tiles / `交換する` / `リフレッシュ` controls,
/// positively verified `相談` `強化`/`削除` picker and `スキルカード強化`/`スキルカード削除` modal)
/// OR a positively verified non-modal free `upgrade_pick` / `change_pick`, with strict rejection
/// of all customization modals.
fn is_consult_card_preview_toggle(
    it: &NormItem<'_>,
    norm_items: &[NormItem<'_>],
    in_consult_shop: bool,
) -> bool {
    if !matches!(it.kind, "button" | "text" | "icon") || it.norm_text != "カスタマイズ確認" {
        return false;
    }
    if norm_items.iter().any(|other| {
        let o = &other.norm_text;
        (other.kind == "dialog" && o.contains("カスタマイズ"))
            || o.contains("カスタマイズ実行確認")
            || o.contains("カスタマイズしますか")
            || (o.contains("カスタマイズ") && o.contains("消費"))
            || o.contains("特別指導")
            || o.contains("カスタマイズメニュー")
            || o == "実行する"
            || o == "カスタマイズする"
            || o == "決定"
            || o == "決定する"
            || o == "はい"
            || o == "OK"
    }) {
        return false;
    }

    let has_cancel = norm_items
        .iter()
        .any(|other| other.norm_text.contains("キャンセル"));
    let no_dialogs = !norm_items.iter().any(|other| other.kind == "dialog");
    let no_picker_disqualifiers = !norm_items.iter().any(|other| {
        CONSULT_DELETE_PICKER_DISQUALIFIERS
            .iter()
            .any(|bad| other.norm_text.contains(bad))
    });

    let is_upgrade_picker_or_modal = in_consult_shop
        && has_cancel
        && norm_items.iter().any(is_bottom_left_cancel_button)
        && norm_items.iter().any(is_bottom_right_upgrade_confirm)
        && (norm_items
            .iter()
            .any(|other| is_top_left_picker_header(other, "強化"))
            || norm_items
                .iter()
                .any(|other| other.norm_text.contains("スキルカードを強化しますか")));
    let is_delete_payment_modal = in_consult_shop
        && has_cancel
        && norm_items.iter().any(is_bottom_left_cancel_button)
        && norm_items.iter().any(is_bottom_right_delete_confirm)
        && norm_items
            .iter()
            .any(|other| other.norm_text.contains("スキルカードを削除しますか"));
    let is_delete_picker_or_modal = in_consult_shop
        && has_cancel
        && norm_items.iter().any(is_bottom_left_cancel_button)
        && norm_items.iter().any(is_bottom_right_delete_confirm)
        && (is_delete_payment_modal
            || norm_items
                .iter()
                .any(|other| is_top_left_picker_header(other, "削除")));

    let has_p_points = norm_items
        .iter()
        .any(|other| other.norm_text.contains("Pポイント"));
    let tile_count = norm_items.iter().filter(|other| other.kind == "tile").count();
    let has_upgrade_header = norm_items
        .iter()
        .any(|other| is_top_left_picker_header(other, "強化"));
    let is_free_upgrade_picker = !in_consult_shop
        && no_dialogs
        && no_picker_disqualifiers
        && has_upgrade_header
        && ((has_cancel
            && norm_items.iter().any(is_bottom_left_cancel_button)
            && norm_items.iter().any(is_bottom_right_upgrade_confirm))
            || (!has_cancel
                && ((norm_items.iter().any(is_bottom_center_upgrade_confirm) && tile_count >= 2)
                    || (!has_p_points && tile_count >= 3))));
    let has_change_header = norm_items.iter().any(|other| {
        is_top_left_picker_header(other, "チェンジ")
            || is_top_left_picker_header(other, "スキルカードチェンジ")
            || is_top_left_picker_header(other, "チェン")
            || is_top_left_picker_header(other, "チエンジ")
            || is_top_left_picker_header(other, "チエン")
    });
    let is_free_change_picker = !in_consult_shop
        && no_dialogs
        && no_picker_disqualifiers
        && has_change_header
        && ((has_cancel
            && norm_items.iter().any(is_bottom_left_cancel_button)
            && norm_items.iter().any(is_bottom_right_change_confirm))
            || (!has_cancel
                && ((norm_items.iter().any(is_bottom_center_change_confirm) && tile_count >= 2)
                    || (!has_p_points && tile_count >= 3))));

    let is_free_picker = is_free_upgrade_picker || is_free_change_picker;
    if !in_consult_shop && !is_free_picker {
        return false;
    }

    let verified_picker_or_modal =
        is_upgrade_picker_or_modal || is_delete_picker_or_modal || is_free_picker;
    if has_cancel && !verified_picker_or_modal {
        return false;
    }

    let has_shop_control = norm_items.iter().any(|other| {
        let o = &other.norm_text;
        o == "交換する" || o.contains("リフレッシ")
    });

    let Some(ib @ [ix, iy, iw, ih]) = it.box_xywh else {
        if !in_consult_shop || has_cancel || !matches!(it.kind, "button" | "text") {
            return false;
        }
        let has_sibling_upgrade = norm_items.iter().any(|other| {
            other.norm_text == "強化確認" && matches!(other.kind, "button" | "text")
        });
        return it.kind == "button" && (has_sibling_upgrade || has_shop_control);
    };

    if iw <= 0.0 || ih <= 0.0 {
        return false;
    }
    let ibot = iy + ih;
    let max_abs = ix.abs().max(iy.abs()).max(iw.abs()).max(ih.abs());

    let toggle_pair_matches = |lower: [f32; 4], upgrade: &NormItem<'_>| -> bool {
        let Some(ob @ [_, oy, ow, oh]) = upgrade.box_xywh else {
            return false;
        };
        let max_iw_ratio = if upgrade.kind == "text" { 2.0 } else { 1.6 };
        ow > 0.0
            && oh > 0.0
            && horiz_overlap_ratio(lower, ob) >= 0.5
            && lower[2] <= ow * max_iw_ratio
            && ow <= lower[2] * 1.6
            && lower[1] >= oy
            && lower[1] - (oy + oh) <= oh.max(lower[3]) * 1.5
    };

    let has_lower_control = norm_items.iter().any(|other| {
        let Some([_, oy, _, oh]) = other.box_xywh else {
            return false;
        };
        oh > 0.0
            && oy >= ibot
            && (other.kind == "tile"
                || (in_consult_shop
                    && !has_cancel
                    && (other.norm_text == "交換する" || other.norm_text.contains("リフレッシ")))
                || (verified_picker_or_modal
                    && (is_bottom_left_cancel_button(other)
                        || is_bottom_right_upgrade_confirm(other)
                        || is_bottom_right_delete_confirm(other)
                        || (is_free_upgrade_picker
                            && !has_cancel
                            && is_bottom_center_upgrade_confirm(other))
                        || (is_free_change_picker
                            && (is_bottom_right_change_confirm(other)
                                || (!has_cancel && is_bottom_center_change_confirm(other)))))))
    });

    // Anchor 1: Sibling `強化確認` toggle directly above `カスタマイズ確認` in the same column
    // (restricted to `button | text`; never matches `icon`).
    let anchored_to_upgrade_toggle = matches!(it.kind, "button" | "text")
        && norm_items.iter().any(|other| {
            if other.norm_text != "強化確認" || !matches!(other.kind, "button" | "text") {
                return false;
            }
            if other.box_xywh.is_some() {
                toggle_pair_matches(ib, other) && (in_consult_shop || has_lower_control)
            } else {
                in_consult_shop && !has_cancel && it.kind == "button"
            }
        });

    // Anchor 2: Selected preview `tile` directly above (or merged with `icon`) `カスタマイズ確認`,
    // anchored either by shelf/deck tiles or bottom `相談` / picker controls strictly below it,
    // OR (when a non-modal reward/reveal overlay obscures the lower half of `相談`) by the
    // top-left `相談` header directly above that same preview `tile` in the same column.
    let iw_bounded = if max_abs <= 1.5 { iw <= 0.30 } else { iw <= 324.0 };
    let anchored_under_preview_tile = iw_bounded
        && norm_items.iter().any(|other| {
            if other.kind != "tile" {
                return false;
            }
            let Some(tb @ [_, ty, tw, th]) = other.box_xywh else {
                return false;
            };
            if !(tw > 0.0
                && th > 0.0
                && horiz_overlap_ratio(ib, tb) >= 0.5
                && iw <= tw * 1.5
                && ibot > ty + th
                && ibot <= ty + th * 2.5
                && (iy >= ty + th * 0.85
                    || (it.kind == "icon" && iy >= ty && iy <= ty + th)))
            {
                return false;
            }
            if has_lower_control {
                return true;
            }
            in_consult_shop
                && !has_cancel
                && no_dialogs
                && matches!(it.kind, "button" | "text")
                && norm_items.iter().any(|hdr| {
                    hdr.norm_text == "相談"
                        && hdr.box_xywh.is_some_and(|hb @ [_, hy, hw, hh]| {
                            hw > 0.0
                                && hh > 0.0
                                && horiz_overlap_ratio(tb, hb) >= 0.5
                                && ty > hy + hh * 0.5
                                && ty - (hy + hh) <= th * 1.5
                        })
                })
        });

    // Anchor 3: Aligned with top-left `相談` header column above and `交換する`/`リフレッシュ`
    // controls below (covers frames where the detector drops the selected preview tile).
    let anchored_in_consult_column = in_consult_shop
        && matches!(it.kind, "button" | "text")
        && !has_cancel
        && has_shop_control
        && norm_items.iter().any(|hdr| {
            if hdr.norm_text != "相談" {
                return false;
            }
            let Some(hb @ [_, hy, hw, hh]) = hdr.box_xywh else {
                return false;
            };
            if hw <= 0.0 || hh <= 0.0 {
                return false;
            }
            let hbot = hy + hh;
            if horiz_overlap_ratio(ib, hb) < 0.5 || iw > hw * 1.5 || iy <= hbot {
                return false;
            }
            let shop_bottom_y = norm_items
                .iter()
                .filter_map(|other| {
                    let o = &other.norm_text;
                    if o == "交換する" || o.contains("リフレッシ") {
                        other.box_xywh.map(|b| b[1])
                    } else {
                        None
                    }
                })
                .fold(f32::INFINITY, f32::min);
            if !shop_bottom_y.is_finite() || shop_bottom_y <= hbot {
                return false;
            }
            let span = shop_bottom_y - hbot;
            let in_upper_preview_band = ibot < shop_bottom_y && (iy - hbot) <= span * 0.45;
            let not_overlapping_tile = !norm_items.iter().any(|t| {
                t.kind == "tile"
                    && t.box_xywh
                        .is_some_and(|[_, ty, _, th]| th > 0.0 && ty < iy && iy <= ty + th)
            });
            in_upper_preview_band && not_overlapping_tile
        });

    // Narrow second-preview fallback on `upgrade_pick` ONLY when the upgraded `+` preview tile
    // directly above `it` was dropped by the detector: `it` sits in the exact narrow preview column
    // aligned with both `強化確認` and the first `カスタマイズ確認`, strictly below the first
    // `カスタマイズ確認` and strictly above deck tiles and bottom picker controls.
    let is_upgrade_picker_only = in_consult_shop
        && is_upgrade_picker_or_modal
        && !norm_items
            .iter()
            .any(|other| other.norm_text.contains("スキルカードを強化しますか"));
    let anchored_second_upgrade_preview = is_upgrade_picker_only
        && matches!(it.kind, "button" | "text")
        && norm_items.iter().any(|up_tog| {
            if up_tog.norm_text != "強化確認" || !matches!(up_tog.kind, "button" | "text") {
                return false;
            }
            let Some(ob1 @ [ox1, _, ow1, _]) = up_tog.box_xywh else {
                return false;
            };
            norm_items.iter().any(|first_cust| {
                if first_cust.norm_text != "カスタマイズ確認"
                    || !matches!(first_cust.kind, "button" | "text")
                {
                    return false;
                }
                let Some(ob2 @ [_, oy2, ow2, oh2]) = first_cust.box_xywh else {
                    return false;
                };
                let first_bot = oy2 + oh2;
                let max_iw_ratio = if up_tog.kind == "text" { 2.0 } else { 1.6 };
                if !toggle_pair_matches(ob2, up_tog)
                    || horiz_overlap_ratio(ib, ob1) < 0.5
                    || horiz_overlap_ratio(ib, ob2) < 0.5
                    || iw > ow2 * 1.6
                    || ow2 > iw * 1.6
                    || iw > ow1 * max_iw_ratio
                    || ow1 > iw * 1.6
                    || iy <= first_bot
                    || iy - first_bot > oh2.max(ih) * 6.0
                {
                    return false;
                }
                let min_bottom_btn_y = norm_items
                    .iter()
                    .filter(|other| {
                        is_bottom_left_cancel_button(other) || is_bottom_right_upgrade_confirm(other)
                    })
                    .filter_map(|other| other.box_xywh.map(|b| b[1]))
                    .fold(f32::INFINITY, f32::min);
                if !min_bottom_btn_y.is_finite() || ibot >= min_bottom_btn_y {
                    return false;
                }
                let no_overlapping_or_left_upper_tile = !norm_items.iter().any(|t| {
                    if t.kind != "tile" {
                        return false;
                    }
                    let Some([tx, ty, tw, th]) = t.box_xywh else {
                        return false;
                    };
                    if tw <= 0.0 || th <= 0.0 {
                        return false;
                    }
                    let overlaps_it =
                        ix + iw > tx && ix < tx + tw && iy + ih > ty && iy < ty + th;
                    let left_col_above_or_mid = ty >= first_bot && tx <= ox1 + ow1 * 2.0 && ty < ibot;
                    overlaps_it || left_col_above_or_mid
                });
                let has_lower_deck_tile = norm_items.iter().any(|t| {
                    t.kind == "tile"
                        && t.box_xywh.is_some_and(|[_, ty, _, th]| th > 0.0 && ty >= ibot)
                });
                no_overlapping_or_left_upper_tile && has_lower_deck_tile
            })
        });

    // Dimmed narrow top-left preview fallback on a positively verified `スキルカード削除` payment
    // modal even when the dimmed preview tile behind the modal was dropped by the detector.
    let delete_modal_top_left_preview = is_delete_payment_modal
        && (it.state == "dim" || it.kind == "icon")
        && if max_abs <= 1.5 {
            ix < 0.30 && iw <= 0.30 && (0.08..=0.30).contains(&iy)
        } else {
            ix < 162.0 && iw <= 162.0 && (76.8..=288.0).contains(&iy)
        };

    if is_free_picker {
        anchored_to_upgrade_toggle || anchored_under_preview_tile
    } else {
        anchored_to_upgrade_toggle
            || anchored_under_preview_tile
            || anchored_in_consult_column
            || anchored_second_upgrade_preview
            || delete_modal_top_left_preview
    }
}

fn check_tap_inner(
    items: &[SceneItem],
    label: &str,
    reason: &str,
    policy: GuardPolicy,
    transition: Option<(&gk_produce::sim::CustomCatalog, &crate::training_receipt::TrainingDebit)>,
) -> GuardDecision {
    let (norm_items, dialog_indices) = prepare_items(items);
    let (mut report, is_home, memory_photo_save, support_picker_preview, rental_picker) =
        classify_prepared(&norm_items, &dialog_indices);
    let label_norm = norm_guard_text(label);
    let is_schedule_training_tooltip = |it: &NormItem<'_>| {
        let text = &it.norm_text;
        dialog_indices.is_empty()
            && it.kind != "dialog"
            && text.contains("カスタマイズできます")
            && !text.contains("確認")
            && !text.contains("実行")
            && !text.contains("しますか")
            && !text.contains("消費して")
            && !norm_items.iter().any(|other| {
                let o = &other.norm_text;
                o == "実行する"
                    || o == "決定"
                    || o == "決定する"
                    || o == "カスタマイズする"
                    || o.contains("キャンセル")
            })
            && norm_items.iter().any(|other| {
                let o = &other.norm_text;
                o == "SELECT" || o == "SELEC" || o == "P手帳" || o.contains("特別指導")
            })
    };
    let training = norm_items.iter().any(|it| {
        let text = &it.norm_text;
        text.contains("カスタマイズ実行確認")
            || (text.contains("カスタマイズ確認")
                && !is_consult_card_preview_toggle(it, &norm_items, report.in_consult_shop))
            || (it.kind == "dialog" && text == "カスタマイズする")
            || (text.contains("カスタマイズ")
                && text.contains("消費")
                && text.contains("Pポイント")
                && !is_schedule_training_tooltip(it))
    });
    if training {
        // Never grant a broader purchase or deletion exception on this screen.
        report.in_consult_shop = false;
    }

    let make_decision = |allowed: bool,
                         category: Option<String>,
                         matched_text: Option<String>,
                         block_reason: Option<String>,
                         report: DangerReport| {
        GuardDecision {
            allowed,
            decision: if allowed { "allow" } else { "block" }.to_string(),
            label: label.to_string(),
            reason: reason.to_string(),
            category,
            matched_text,
            block_reason,
            in_consult_shop: report.in_consult_shop,
            screen_summary: report.screen_summary.clone(),
            categories: report.categories.clone(),
            report,
        }
    };

    // 1. Forbidden tap label check (never allowed even with allow_cancel).
    if let Some((cat, pat)) = match_forbidden_label(&label_norm, report.in_consult_shop) {
        return make_decision(
            false,
            Some(cat.to_string()),
            Some(label.to_string()),
            Some(format!("forbidden tap label matching `{pat}`")),
            report,
        );
    }

    // 1b. On the Home screen, also hard-block any tap whose label OR reason touches
    //     ショップ / ガシャ / ガチャ / パス / ジュエル / 購入 (even though passive Home chrome is safe).
    if is_home {
        let reason_norm = norm_guard_text(reason);
        if let Some((cat, pat, source)) = match_home_forbidden_tap(&label_norm, &reason_norm) {
            let matched = if source == "label" { label } else { reason };
            return make_decision(
                false,
                Some(cat.to_string()),
                Some(matched.to_string()),
                Some(format!("forbidden Home-screen tap {source} matching `{pat}`")),
                report,
            );
        }
    }

    // 1c. Hard slot-20/20-only guard on step2_support / step3_memory setup screens:
    //     protect user presets 1..19 (and missing preset counters) from リセット / 外す / 変更 /
    //     編成変更 / slot edits, while still allowing navigation (次へ / 戻る / レンタルのみ / レンタル / carousel).
    if is_setup_preset_screen(&norm_items) {
        let reason_norm = norm_guard_text(reason);
        if is_setup_modification_tap(&label_norm, &reason_norm) {
            match detect_setup_preset_counter(&norm_items) {
                Some((cur, total, _raw)) if cur == 20 && total == 20 => {}
                Some((cur, total, raw)) => {
                    return make_decision(
                        false,
                        Some("setup_preset_protected".to_string()),
                        Some(raw.to_string()),
                        Some(format!(
                            "refusing setup modification `{label}` on preset `{raw}` ({cur}/{total}); only 20/20 is editable"
                        )),
                        report,
                    );
                }
                None => {
                    return make_decision(
                        false,
                        Some("setup_preset_protected".to_string()),
                        Some(label.to_string()),
                        Some(format!(
                            "refusing setup modification `{label}`: preset counter 20/20 not verified on screen"
                        )),
                        report,
                    );
                }
            }
        }
    }

    // 2. Scene-level danger check.
    if report.dangerous && !(policy.allow_cancel && is_escape_label(&label_norm)) {
        let first = &report.matches[0];
        let cat = first.category.clone();
        let matched = first.matched_text.clone();
        let detail = if first.detail.is_empty() {
            first.pattern.as_str()
        } else {
            first.detail.as_str()
        };
        let cats_joined = report.categories.join(", ");
        let msg = format!("dangerous screen ({cats_joined}): {detail}");
        return make_decision(false, Some(cat), Some(matched), Some(msg), report);
    }

    if transition.is_some()
        || (training
            && !(is_escape_label(&label_norm)
                || (policy.allow_cancel
                    && !reason.starts_with("confirm verified training at ")
                    && is_training_cancel_button(items, &label_norm))))
        || (reason.starts_with("confirm verified training at ") && is_confirm_label(&label_norm))
    {
        if training && label_norm == "実行する" && match transition {
            Some((catalog, quote)) => crate::training_receipt::verified(items, reason, catalog, quote),
            None => false,
        } {
            report.in_consult_shop = true;
            return make_decision(true, None, None, None, report);
        }
        return make_decision(
            false, Some("blind_confirm".into()), Some(label.to_string()),
            Some("unverified training payment or wrong confirmation".into()), report,
        );
    }

    // 3. Blind-confirm & unexpected-popup guard.
    if is_confirm_label(&label_norm) {
        if !report.in_consult_shop {
            for it in &norm_items {
                if matches_standalone_ap_re(&it.norm_text) {
                    return make_decision(
                        false,
                        Some("blind_confirm".to_string()),
                        Some(it.raw.to_string()),
                        Some(format!(
                            "refusing confirm tap `{label}` while AP text is on screen"
                        )),
                        report,
                    );
                }
                for &kw in CAUTION_KEYWORDS {
                    if is_passive_rental_friend_bio(it, &norm_items, rental_picker) {
                        continue;
                    }
                    if kw == "削除"
                        && (is_exempt_photo_delete_notice(it, memory_photo_save)
                            || is_passive_support_skill_card_delete_effect(
                                it,
                                support_picker_preview,
                            ))
                    {
                        continue;
                    }
                    let matched = if kw == "パス" {
                        matches_caution_pass_word(&it.norm_text)
                    } else {
                        it.norm_text.contains(kw)
                    };
                    if matched {
                        return make_decision(
                            false,
                            Some("blind_confirm".to_string()),
                            Some(it.raw.to_string()),
                            Some(format!(
                                "refusing confirm tap `{label}` while caution keyword `{kw}` is on screen"
                            )),
                            report,
                        );
                    }
                }
            }
        }

        if !dialog_indices.is_empty() && !policy.allow_unknown_dialog {
            for &dlg_idx in &dialog_indices {
                let dlg = &norm_items[dlg_idx];
                if is_safe_dialog_title(&dlg.norm_text, report.in_consult_shop) {
                    continue;
                }
                // Allow `決定` on the narrow end-of-produce memory-photo save confirmation `確認`
                // dialog (generic `確認` dialogs without the photo-save prompt remain blocked).
                if memory_photo_save
                    && dlg.norm_text == "確認"
                    && (label_norm == "決定"
                        || label_norm == "決定する"
                        || label_norm.ends_with("決定"))
                {
                    continue;
                }
                // When a dialog's OCR text is only a stray glyph/punctuation/emoji/empty (no
                // Japanese or 2+ ASCII letters), resolve its real title from an overlapping
                // header `button`/`text` element in the dialog's top bar before checking
                // `SAFE_PRODUCE_DIALOGS`.
                if !has_japanese_or_alpha_word(&dlg.norm_text) {
                    if let Some(hdr) = resolve_dialog_header(dlg_idx, &norm_items) {
                        if is_safe_dialog_title(&hdr.norm_text, report.in_consult_shop) {
                            continue;
                        }
                        if memory_photo_save
                            && hdr.norm_text == "確認"
                            && (label_norm == "決定"
                                || label_norm == "決定する"
                                || label_norm.ends_with("決定"))
                        {
                            continue;
                        }
                        if report.in_consult_shop
                            && norm_items
                                .iter()
                                .any(|it| is_safe_dialog_title(&it.norm_text, true))
                        {
                            continue;
                        }
                        return make_decision(
                            false,
                            Some("unexpected_popup".to_string()),
                            Some(hdr.raw.to_string()),
                            Some(format!(
                                "refusing confirm tap `{label}` on unexpected dialog 「{}」",
                                hdr.raw
                            )),
                            report,
                        );
                    }
                    // Safe body-text fallback when the dialog title is noise and no unknown
                    // header title is present in its top bar (danger & caution checks already passed).
                    if norm_items.iter().any(|it| {
                        SAFE_NOISY_DIALOG_BODY_FALLBACKS
                            .iter()
                            .any(|pat| it.norm_text.contains(pat))
                    }) {
                        continue;
                    }
                    // Ignore icon-OCR noise dialog boxes (e.g. `😎`) when verified in-produce
                    // 相談 context already has a safe confirmation header on screen.
                    if report.in_consult_shop
                        && norm_items
                            .iter()
                            .any(|it| is_safe_dialog_title(&it.norm_text, true))
                    {
                        continue;
                    }
                }
                return make_decision(
                    false,
                    Some("unexpected_popup".to_string()),
                    Some(dlg.raw.to_string()),
                    Some(format!(
                        "refusing confirm tap `{label}` on unexpected dialog 「{}」",
                        dlg.raw
                    )),
                    report,
                );
            }
        }
    }

    make_decision(true, None, None, None, report)
}

/// Anchor-derived bounds of the `スキルカード再抽選確認` modal dialog (scale- and
/// translation-invariant; zero hardcoded screen or pixel coordinates).
#[derive(Debug, Clone, Copy)]
struct RerollModalBounds {
    left: f32,
    right: f32,
    top: f32,
    body_bottom: f32,
    btn_left: f32,
    btn_right: f32,
    btn_top: f32,
    btn_bottom: f32,
    buttons_aligned: bool,
}

pub(crate) fn valid_box_xywh(b: [f32; 4]) -> bool {
    b.iter().all(|v| v.is_finite()) && b[2] > 0.0 && b[3] > 0.0
}

fn derive_reroll_modal_bounds(
    title_box: Option<[f32; 4]>,
    cancel_box: Option<[f32; 4]>,
    confirm_box: Option<[f32; 4]>,
) -> Option<RerollModalBounds> {
    let tb = title_box.filter(|&b| valid_box_xywh(b))?;
    let cb = cancel_box.filter(|&b| valid_box_xywh(b))?;
    let fb = confirm_box.filter(|&b| valid_box_xywh(b))?;

    let title_top = tb[1];
    let title_h = tb[3];
    let btn_left = cb[0].min(fb[0]);
    let btn_right = (cb[0] + cb[2]).max(fb[0] + fb[2]);
    let btn_top = cb[1].min(fb[1]);
    let btn_bottom = (cb[1] + cb[3]).max(fb[1] + fb[3]);
    let span = btn_bottom - title_top;
    if btn_top <= title_top || span <= 0.0 {
        return None;
    }

    let cancel_cy = cb[1] + 0.5 * cb[3];
    let confirm_cy = fb[1] + 0.5 * fb[3];
    let buttons_aligned = (cancel_cy - confirm_cy).abs() <= cb[3].max(fb[3]);
    let body_bottom = if buttons_aligned {
        0.5 * (btn_top + btn_bottom)
    } else {
        btn_bottom
    };

    let anchor_left = tb[0].min(btn_left);
    let anchor_right = (tb[0] + tb[2]).max(btn_right);
    let btn_center_x = 0.5 * (btn_left + btn_right);
    let half_w = (btn_center_x - anchor_left).max(anchor_right - btn_center_x);
    let pad_x = 0.02 * half_w;
    let top = title_top - (0.05 * title_h).min(0.03 * span);

    Some(RerollModalBounds {
        left: btn_center_x - half_w - pad_x,
        right: btn_center_x + half_w + pad_x,
        top,
        body_bottom,
        btn_left,
        btn_right,
        btn_top,
        btn_bottom,
        buttons_aligned,
    })
}

fn is_clearly_outside_modal(bounds: &RerollModalBounds, b: [f32; 4]) -> bool {
    if !valid_box_xywh(b) {
        return false;
    }
    let ix0 = b[0];
    let ix1 = b[0] + b[2];
    let icx = b[0] + 0.5 * b[2];
    let iy0 = b[1];
    let iy1 = b[1] + b[3];
    let icy = b[1] + 0.5 * b[3];

    if iy1 <= bounds.top || iy0 >= bounds.btn_bottom || ix1 <= bounds.left || ix0 >= bounds.right {
        return true;
    }
    if bounds.buttons_aligned {
        let btn_h = bounds.btn_bottom - bounds.btn_top;
        // Below the white modal panel's bottom edge (`body_bottom = btn_mid_y`) and to the left
        // or right of the straddling action button pair (e.g. bottom-left P-drink strip).
        if iy0 >= bounds.body_bottom && (icx < bounds.btn_left || icx > bounds.btn_right) {
            return true;
        }
        // Bottom HUD icons/drinks peeking out below the straddling action buttons while clearly
        // protruding below `btn_bottom` (never matches text/badges contained within the buttons).
        if iy0 > bounds.btn_top && icy > bounds.body_bottom && iy1 > bounds.btn_bottom + 0.10 * btn_h {
            return true;
        }
    }
    false
}

/// Fold common CJK/katakana visual OCR confusions ONLY for matching optional static
/// explanatory prose inside a verified reroll confirmation modal. Never used for danger cues,
/// cost cues, titles, controls, or remaining-count verification.
fn norm_reroll_detail_prose(norm: &str) -> String {
    norm.trim_end_matches('。')
        .chars()
        .map(|c| match c {
            '二' => 'ニ',
            '口' => 'ロ',
            '力' => 'カ',
            '夕' => 'タ',
            '工' => 'エ',
            '一' => 'ー',
            'ヘ' => 'へ',
            _ => c,
        })
        .collect()
}

fn matches_reroll_cost_cue(norm: &str) -> Option<&'static str> {
    REROLL_COST_CUES.iter().copied().find(|&cue| {
        if cue == "AP" {
            matches_standalone_ap_re(norm)
        } else {
            norm.contains(cue)
        }
    })
}

/// Authorize only the exact skill-card confirmation for a known free allowance.
/// The controller supplies the positive, observed count from the immediately
/// preceding guarded offer tap. Bare HUD numbers are never a second proof.
pub fn check_card_reroll_confirm(
    items: &[SceneItem],
    reason: &str,
    prior_count: u32,
) -> GuardDecision {
    let report = classify_danger(items);
    let mut titles = 0;
    let mut confirms = 0;
    let mut cancels = 0;
    let mut counts = 0;
    let mut title_idx = None;
    let mut confirm_idx = None;
    let mut cancel_idx = None;
    let mut unexpected = None;
    let left = format!("あと{prior_count}回");
    let rest = format!("残り{prior_count}回");
    // Only the count and controls prove the allowance. Known static prose is optional.
    let expanded_count = format!("プロデュース中にあと{prior_count}回");
    let details = [
        "プロデュース中の再抽選可能回数には制限があります",
        "レアリティも再抽選になります",
        "再抽選可能回数",
        "次回以降表示しない",
        "「メニュー>設定」からいつでも変更できます",
        "「メニュ>設定」からいつでも変更できます",
    ];

    // Pass 1: Whole-screen safety scan (danger cues, unexpected dialogs, cost/currency cues)
    // and modal anchor discovery. Cost/currency cues and unexpected dialogs block anywhere on
    // screen, both inside and outside the modal bounds.
    for (idx, item) in items.iter().enumerate() {
        let norm = norm_guard_text(&item.text);
        if item.kind == "dialog" && norm != "スキルカード再抽選確認" && unexpected.is_none() {
            unexpected = Some(item.text.clone());
        }
        if norm != "スキルカード再抽選確認"
            && matches_reroll_cost_cue(&norm).is_some()
            && unexpected.is_none()
        {
            unexpected = Some(item.text.clone());
        }
        match norm.as_str() {
            "スキルカード再抽選確認" => {
                titles += 1;
                title_idx = Some(idx);
            }
            "再抽選する" if item.kind == "button" && item.state == "primary" => {
                confirms += 1;
                confirm_idx = Some(idx);
            }
            "キャンセル" | "Xキャンセル" | "×キャンセル" | "メキャンセル"
                if item.kind == "button" && item.state != "dim" =>
            {
                cancels += 1;
                cancel_idx = Some(idx);
            }
            _ => {}
        }
    }

    let modal_bounds = if (titles, confirms, cancels) == (1, 1, 1) {
        derive_reroll_modal_bounds(
            title_idx.and_then(|i| items[i].box_xywh),
            cancel_idx.and_then(|i| items[i].box_xywh),
            confirm_idx.and_then(|i| items[i].box_xywh),
        )
    } else {
        None
    };

    // Pass 2: Strict modal-interior verification. Items without `box_xywh` (or when modal anchor
    // bounds are unavailable) are conservatively treated as inside the modal.
    for (idx, item) in items.iter().enumerate() {
        if Some(idx) == title_idx || Some(idx) == confirm_idx || Some(idx) == cancel_idx {
            continue;
        }
        let outside_modal = modal_bounds.is_some_and(|bounds| {
            item.box_xywh
                .is_some_and(|b| is_clearly_outside_modal(&bounds, b))
        });
        if outside_modal {
            continue;
        }
        let norm = norm_guard_text(&item.text);
        match norm.as_str() {
            t if t == left || t == rest => counts += 1,
            t if t == expanded_count && item.kind == "text" => counts += 1,
            "無料"
            | "再抽選しますか?"
            | "スキルカードを再抽選しますか?"
            | "獲得可能なスキルカードの候補を再抽選しますか?"
                if item.kind == "text" => {}
            "" if item.kind != "button" => {}
            t if item.kind == "text"
                && details.contains(&norm_reroll_detail_prose(t).as_str()) => {}
            _ => {
                if unexpected.is_none() {
                    unexpected = Some(item.text.clone());
                }
            }
        }
    }

    let allowed = !report.dangerous
        && prior_count > 0
        && (titles, confirms, cancels, counts) == (1, 1, 1, 1)
        && unexpected.is_none();
    let matched_text = if allowed {
        None
    } else {
        unexpected.or_else(|| report.matches.first().map(|m| m.matched_text.clone()))
    };
    GuardDecision {
        allowed,
        decision: if allowed { "allow" } else { "block" }.to_string(),
        label: "再抽選する".to_string(),
        reason: reason.to_string(),
        category: (!allowed).then(|| "reroll_unverified".to_string()),
        matched_text,
        block_reason: (!allowed).then(|| "unverified reroll dialog or remaining count".to_string()),
        in_consult_shop: report.in_consult_shop,
        screen_summary: report.screen_summary.clone(),
        categories: report.categories.clone(),
        report,
    }
}

/// Currency / purchase cues that would make a `再抽選` tap potentially paid.
const REROLL_COST_CUES: &[&str] = &[
    "ジュエル", "有償", "無償", "課金", "マニー", "コイン", "チケット", "購入", "AP", "円", "¥",
    "消費して", "不足", "確認", "はい", "いいえ",
];

/// Strict, scene-verified gate for the in-produce skill-card `再抽選` button.
///
/// `再抽選` is only a caution keyword for the generic [`check_tap`] (it blocks blind confirms next to it)
/// and is not a forbidden label, so a plain tap would pass. The reroll path must nevertheless prove the
/// reroll is free, so it uses this gate. It allows only when ALL hold: no danger on the scene; the
/// screen is the skill-card offer (`獲得ガイド` or `カード除去` chrome plus the button); the button
/// text is just `再抽選` (optionally with an `あとN回` count); no currency/purchase cue and no
/// dialog other than the `スキルカード獲得` header. Anything else is blocked with category `reroll_unverified`.
pub fn check_card_reroll_tap(items: &[SceneItem], reason: &str) -> GuardDecision {
    let label = "再抽選";
    let (norm_items, dialog_indices) = prepare_items(items);
    let (report, _, _, _, _) = classify_prepared(&norm_items, &dialog_indices);
    let block = |cat: &str, matched: String, why: String, report: DangerReport| GuardDecision {
        allowed: false,
        decision: "block".to_string(),
        label: label.to_string(),
        reason: reason.to_string(),
        category: Some(cat.to_string()),
        matched_text: Some(matched),
        block_reason: Some(why),
        in_consult_shop: report.in_consult_shop,
        screen_summary: report.screen_summary.clone(),
        categories: report.categories.clone(),
        report,
    };
    if report.dangerous {
        let first = &report.matches[0];
        let (cat, m) = (first.category.clone(), first.matched_text.clone());
        let why = format!("dangerous screen ({})", report.categories.join(", "));
        return block(&cat, m, why, report);
    }
    let has_chrome = norm_items.iter().any(|it| {
        it.norm_text.contains("獲得ガイド")
            || it.norm_text.contains("カード除去")
            || it.norm_text.contains("力ード除去")
    });
    let btn = norm_items
        .iter()
        .find(|it| it.kind == "button" && it.norm_text.starts_with("再抽選"));
    let Some(btn) = btn.filter(|_| has_chrome) else {
        return block(
            "reroll_unverified",
            label.to_string(),
            "not the skill-card offer screen (no 獲得ガイド/カード除去 chrome + 再抽選 button)".into(),
            report,
        );
    };
    let rest = btn.norm_text.trim_start_matches("再抽選");
    if !(rest.is_empty() || (rest.starts_with("あと") && rest.ends_with('回'))) {
        return block(
            "reroll_unverified",
            btn.raw.to_string(),
            format!("reroll button carries extra text 「{}」", btn.raw),
            report,
        );
    }
    // The offer header itself is often OCR'd as a `dialog` (`スキルカード獲得`); any other dialog blocks.
    if let Some(&dlg) = dialog_indices
        .iter()
        .find(|&&i| !norm_items[i].norm_text.contains("スキルカード獲得"))
    {
        return block(
            "reroll_unverified",
            norm_items[dlg].raw.to_string(),
            "dialog open on the offer screen".into(),
            report,
        );
    }
    for it in &norm_items {
        if let Some(cue) = matches_reroll_cost_cue(&it.norm_text) {
            return block(
                "reroll_unverified",
                it.raw.to_string(),
                format!("cost/confirm cue `{cue}` on the offer screen"),
                report,
            );
        }
    }
    GuardDecision {
        allowed: true,
        decision: "allow".to_string(),
        label: label.to_string(),
        reason: reason.to_string(),
        category: None,
        matched_text: None,
        block_reason: None,
        in_consult_shop: report.in_consult_shop,
        screen_summary: report.screen_summary.clone(),
        categories: report.categories.clone(),
        report,
    }
}

/// Stateful safety guard carrying a policy and structured tap audit trail.
#[derive(Debug, Clone, Default)]
pub struct ProduceGuard {
    pub policy: GuardPolicy,
    audit_log: Vec<GuardAuditEntry>,
}

impl ProduceGuard {
    pub fn new(policy: GuardPolicy) -> Self {
        Self {
            policy,
            audit_log: Vec::new(),
        }
    }

    pub fn strict() -> Self {
        Self::new(GuardPolicy::strict())
    }

    pub fn classify(&self, items: &[SceneItem]) -> DangerReport {
        classify_danger(items)
    }

    pub fn check_tap(
        &mut self,
        items: &[SceneItem],
        label: &str,
        reason: &str,
        policy_override: Option<GuardPolicy>,
        ts: f64,
    ) -> GuardDecision {
        let effective = policy_override.unwrap_or(self.policy);
        let dec = check_tap(items, label, reason, effective);
        self.audit_log.push(GuardAuditEntry {
            ts,
            decision: dec.decision.clone(),
            label: dec.label.clone(),
            reason: dec.reason.clone(),
            category: dec.category.clone(),
            matched_text: dec.matched_text.clone(),
            block_reason: dec.block_reason.clone(),
            in_consult_shop: dec.in_consult_shop,
            screen_summary: dec.screen_summary.clone(),
            categories: dec.categories.clone(),
        });
        dec
    }

    /// Audited variant of [`check_card_reroll_tap`].
    pub fn check_card_reroll(&mut self, items: &[SceneItem], reason: &str, ts: f64) -> GuardDecision {
        let dec = check_card_reroll_tap(items, reason);
        self.audit_log.push(GuardAuditEntry {
            ts,
            decision: dec.decision.clone(),
            label: dec.label.clone(),
            reason: dec.reason.clone(),
            category: dec.category.clone(),
            matched_text: dec.matched_text.clone(),
            block_reason: dec.block_reason.clone(),
            in_consult_shop: dec.in_consult_shop,
            screen_summary: dec.screen_summary.clone(),
            categories: dec.categories.clone(),
        });
        dec
    }

    pub fn audit_log(&self) -> &[GuardAuditEntry] {
        &self.audit_log
    }

    pub fn blocked_count(&self) -> usize {
        self.audit_log
            .iter()
            .filter(|e| e.decision == "block")
            .count()
    }

    pub fn block_events(&self) -> Vec<&GuardAuditEntry> {
        self.audit_log
            .iter()
            .filter(|e| e.decision == "block")
            .collect()
    }

    pub fn clear_audit_log(&mut self) {
        self.audit_log.clear();
    }
}
