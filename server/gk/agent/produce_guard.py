"""Hard safety guardrails for automated produce runs.

Every tap in automated produce routines (`produce.py`, `gk-actions`) passes through `check_tap`
so irreversible-spend, premium currency, gacha, AP refill, or destructive memory/account screens
hard-abort the run before any input is sent.

Only in-produce **相談** spending with **Pポイント** (with zero jewel / real-money / AP / destructive
signals anywhere on screen) is permitted to tap purchase/confirm buttons.

    report = classify_danger(scene)
    audit = check_tap(scene, label="決定", reason="confirm 相談 P-drink purchase")
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from gk.agent.scene import El, View, fix_ocr, norm

log = logging.getLogger("gk.agent.produce_guard")


# ───────────────────────────── result & exception types ─────────────────────────────

@dataclass(frozen=True)
class DangerMatch:
    """One safety rule match on a scene or tap label."""
    category: str
    pattern: str
    matched_text: str
    detail: str = ""


@dataclass(frozen=True)
class DangerReport:
    """Structured danger classification for a game scene."""
    dangerous: bool
    in_consult_shop: bool
    matches: tuple[DangerMatch, ...]
    categories: tuple[str, ...]
    screen_summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "dangerous": self.dangerous,
            "in_consult_shop": self.in_consult_shop,
            "categories": list(self.categories),
            "screen_summary": self.screen_summary,
            "matches": [
                {
                    "category": m.category,
                    "pattern": m.pattern,
                    "matched_text": m.matched_text,
                    "detail": m.detail,
                }
                for m in self.matches
            ],
        }


class GuardBlocked(RuntimeError):
    """Hard-abort exception raised before tapping dangerous or irreversible UI.

    Attributes:
        reason: Human-readable explanation of why the tap was vetoed.
        matched_text: Exact OCR / UI text that triggered the guardrail.
        category: Danger category (`jewel_spend`, `ap_refill`, `premium_shop`, `gacha`,
            `real_money`, `destructive_action`, `blind_confirm`, `forbidden_button`, ...).
        label: Button label the agent attempted to tap.
        tap_reason: Caller-supplied reason for the attempted tap.
        report: Underlying `DangerReport` when available.
        audit: Structured audit-log record (`ts`, `decision`, `category`, `matched_text`, ...).
    """

    def __init__(
        self,
        reason: str,
        *,
        matched_text: str = "",
        category: str = "danger",
        label: str = "",
        tap_reason: str = "",
        report: DangerReport | None = None,
        audit: dict[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        self.matched_text = matched_text
        self.category = category
        self.label = label
        self.tap_reason = tap_reason
        self.report = report
        self.audit = audit or {}
        msg = f"GUARD BLOCKED [{category}]: {reason}"
        if matched_text:
            msg += f" (matched={matched_text!r})"
        if label:
            msg += f" [tap={label!r}]"
        super().__init__(msg)


# ───────────────────────────── pattern definitions ─────────────────────────────

# Premium currency / jewel consumption patterns.
_JEWEL_EXACT: tuple[str, ...] = (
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
)

# 「石」 consumption cues (targeted so unrelated words like 原石 / 宝石 do not false-positive).
_STONE_RE = re.compile(
    r"(?:石を消費|石消費|石を使用|石使用|石が不足|石不足|石で回復|石で解放|石でコンティニュー|石\d+個)"
)
_STANDALONE_STONE_RE = re.compile(r"(?:^|[^\u4E00-\u9FFF])石(?:$|[^\u4E00-\u9FFF])")

# AP refill / stamina-recovery dialogs.
_AP_REFILL_PATTERNS: tuple[str, ...] = (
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
)

# Real-money / cash / billing / pass patterns.
_REAL_MONEY_PATTERNS: tuple[str, ...] = (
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
)
_PRICE_RE = re.compile(r"(?:¥|￥)\s*[\d,]+|[\d,]+\s*円|JPY\s*[\d,]+", re.IGNORECASE)

# Gacha screens & pull triggers.
_GACHA_PATTERNS: tuple[str, ...] = (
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
)

# Out-of-produce shop / premium purchase patterns (NOT in-produce 相談 Pポイント).
_SHOP_PATTERNS: tuple[str, ...] = (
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
)

# Destructive / irreversible account or inventory screens.
_DESTRUCTIVE_EXACT: tuple[str, ...] = (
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
)

# Scoped destructive pairs across separate OCR elements on the same screen.
_DESTRUCTIVE_SUBJECTS: tuple[str, ...] = ("メモリー", "サポート", "ピース", "アカウント", "データ")
_DESTRUCTIVE_VERBS: tuple[str, ...] = ("削除", "変換", "売却", "初期化", "破棄")

# Generic confirm verbs that must NEVER be clicked blindly when danger cues or unknown dialogs appear.
_CONFIRM_LABELS: tuple[str, ...] = (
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
)

# Forbidden button labels regardless of scene context (outside verified 相談 for 購入/削除).
_ALWAYS_FORBIDDEN_LABELS: tuple[str, ...] = (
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
    "サポート変換",
    "変換する",
    "一括変換",
    "一括削除",
    "短縮",
    "おまかせ編成",
    "おまかせ",
    "獲得量上昇アイテム",
)

# Home screen chrome detection & passive-element exemptions.
_HOME_NAV_OTHER_TABS: tuple[str, ...] = ("コミュ", "アイドル", "コンテスト", "ガシャ")
_HOME_MODAL_CANCEL_LABELS: tuple[str, ...] = ("キャンセル", "いいえ")
_HOME_MODAL_CONFIRM_LABELS: tuple[str, ...] = (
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
)
# Spend/billing/gacha-screen cues that NEVER qualify as a passive Home promo banner.
_HOME_PROMO_DISQUALIFIERS: tuple[str, ...] = (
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
)
# Tap labels or reasons touching any of these on the Home screen are hard-blocked.
_HOME_FORBIDDEN_TAP_TOKENS: tuple[tuple[str, str], ...] = (
    ("ショップ", "premium_shop"),
    ("ガシャ", "gacha"),
    ("ガチャ", "gacha"),
    ("パス", "real_money"),
    ("ジュエル", "jewel_spend"),
    ("購入", "premium_shop"),
)

# Softer warning keywords that block blind confirms when NOT in verified 相談 Pポイント mode.
_CAUTION_KEYWORDS: tuple[str, ...] = (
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
)
# Standalone `AP` token (avoids matching English words like `TAP` or `MAP`).
_STANDALONE_AP_RE = re.compile(r"(?<![A-Za-z])AP(?![A-Za-z])")

# Safe in-produce dialogs where normal confirm taps are expected (still blocked if any danger match exists).
_SAFE_PRODUCE_DIALOGS: tuple[str, ...] = (
    "スキルカード獲得",
    "スキルカード強化",
    "スキルカードチェンジ",
    "スキルカード削除",
    "Pドリンク獲得",
    "Pドリンク交換",
    "Pアイテム獲得",
    "相談",
    "相談開始確認",
    "相談終了確認",
    "特別指導開始確認",
    "特別指導終了確認",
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
    "休む確認",
    "レンタル可能",
    "ボイス再生確認",
    "コミュ早送り設定",
    "演出スキップ設定",
    "サポートイベント設定",
    "獲得ガイド表示設定",
)

# Non-destructive escape buttons (only allowed on dangerous screens when caller passes `allow_cancel=True`).
_ESCAPE_LABELS: tuple[str, ...] = ("キャンセル", "いいえ", "戻る", "閉じる")


# ───────────────────────────── scene text extraction ─────────────────────────────

@dataclass(frozen=True)
class _Item:
    text: str
    norm_text: str
    kind: str
    box: tuple[float, float, float, float] | None = None


def _norm_text(text: str) -> str:
    return norm(fix_ocr(text or ""))


def _parse_box(raw_box: Any) -> tuple[float, float, float, float] | None:
    if isinstance(raw_box, (tuple, list)) and len(raw_box) >= 4:
        try:
            return (float(raw_box[0]), float(raw_box[1]), float(raw_box[2]), float(raw_box[3]))
        except (TypeError, ValueError):
            return None
    return None


def _extract_scene(scene: Any) -> tuple[list[_Item], list[_Item]]:
    """Return `(all_items, dialog_items)` extracted from a `View`, scene `dict`, `list[str]`, or `str`."""
    items: list[_Item] = []
    dialogs: list[_Item] = []

    if scene is None:
        return items, dialogs

    if isinstance(scene, View):
        for el in scene.elements:
            raw = el.text or ""
            nt = _norm_text(raw)
            if not nt:
                continue
            it = _Item(raw, nt, el.kind, _parse_box(el.box))
            items.append(it)
            if el.kind == "dialog":
                dialogs.append(it)
        return items, dialogs

    if isinstance(scene, Mapping):
        for e in scene.get("elements") or ():
            if isinstance(e, El):
                raw, kind, box = e.text or "", e.kind, _parse_box(e.box)
            elif isinstance(e, Mapping):
                raw, kind = str(e.get("text") or ""), str(e.get("kind") or "text")
                box = _parse_box(e.get("box"))
            else:
                raw, kind, box = str(e), "text", None
            nt = _norm_text(raw)
            if not nt:
                continue
            it = _Item(raw, nt, kind, box)
            items.append(it)
            if kind == "dialog":
                dialogs.append(it)
        # Also allow lightweight dict scenes with `title` / `dialog` / `texts`.
        if isinstance(scene.get("dialog"), str) and scene["dialog"].strip():
            raw = scene["dialog"]
            it = _Item(raw, _norm_text(raw), "dialog")
            items.append(it)
            dialogs.append(it)
        if isinstance(scene.get("title"), str) and scene["title"].strip():
            raw = scene["title"]
            items.append(_Item(raw, _norm_text(raw), "title"))
        for extra in scene.get("texts") or ():
            raw = str(extra or "")
            nt = _norm_text(raw)
            if nt:
                items.append(_Item(raw, nt, "text"))
        return items, dialogs

    if isinstance(scene, str):
        for line in scene.splitlines():
            nt = _norm_text(line)
            if nt:
                items.append(_Item(line.strip(), nt, "text"))
        return items, dialogs

    if isinstance(scene, Sequence):
        for entry in scene:
            if isinstance(entry, El):
                raw, kind, box = entry.text or "", entry.kind, _parse_box(entry.box)
            elif isinstance(entry, Mapping):
                raw, kind = str(entry.get("text") or ""), str(entry.get("kind") or "text")
                box = _parse_box(entry.get("box"))
            else:
                raw, kind, box = str(entry or ""), "text", None
            nt = _norm_text(raw)
            if not nt:
                continue
            it = _Item(raw, nt, kind, box)
            items.append(it)
            if kind == "dialog":
                dialogs.append(it)
        return items, dialogs

    raw = str(scene)
    nt = _norm_text(raw)
    if nt:
        items.append(_Item(raw, nt, "text"))
    return items, dialogs


# ───────────────────────────── scene classifier ─────────────────────────────

def _detect_consult_shop(items: Sequence[_Item]) -> bool:
    """Return True iff the scene carries explicit in-produce 相談 / Pポイント signals.

    Caller must still enforce that ZERO forbidden/premium currency patterns matched!
    """
    joined = " ".join(it.norm_text for it in items)
    # Never treat a screen mentioning permanent inventory/account subjects as 相談.
    if any(s in joined for s in _DESTRUCTIVE_SUBJECTS):
        return False
    has_consult = "相談" in joined
    has_ppoint = ("Pポイント" in joined) or ("Ppt" in joined) or bool(re.search(r"所持P\d+|消費P\d+", joined))
    # 1. Explicit Pポイント + 相談 / confirm modal / produce item cue.
    if has_ppoint and (has_consult or any(
        w in joined for w in (
            "スキルカード", "Pドリンク", "プロデュース", "所持Pポイント", "消費Pポイント",
            "交換確認", "購入確認", "強化確認", "削除確認",
        )
    )):
        return True
    # 2. Live 相談 hub / 特別指導 when an item is selected or exit confirm modal is open.
    if (has_consult or "特別指導" in joined) and any(
        w in joined for w in (
            "交換する", "リフレッシュ", "スキルカードの強化や削除", "相談終了確認", "相談を終了", "相談終了",
            "カスタマイズ", "特別指導終了確認", "特別指導を終了",
        )
    ):
        return True
    # 3. Live in-produce 相談 強化/削除 card-picker sub-screen (`キャンセル` + `強化`/`削除` + `P <cost>`).
    has_picker_cost = bool(re.search(r"(?:^|[^A-Za-z0-9])P\s*\d{2,4}(?!\d)", joined))
    has_picker_ctrl = "キャンセル" in joined and ("強化" in joined or "削除" in joined)
    if "スキルカードが選択されていません" in joined and has_picker_ctrl:
        return True
    if has_picker_ctrl and has_picker_cost and any(
        w in joined for w in ("スキルカード", "レッスン中", "パラメータ+", "強化確認", "強化できません", "カスタマイズ確認")
    ):
        return True
    return False


def _is_top_left_title_box(box: tuple[float, float, float, float] | None) -> bool:
    """Return True if `box` sits in the top-left sub-screen title pill (`x < 0.45, y < 0.07`)."""
    if box is None:
        return False
    x, y, w, h = box
    if max(abs(x), abs(y), abs(w), abs(h)) <= 1.5:
        return y < 0.07 and x < 0.45
    return y < 70.0 and x < 240.0


def _detect_home_screen(items: Sequence[_Item], dialogs: Sequence[_Item]) -> bool:
    """Return True iff `items` represent the bare Home screen with no modal overlay.

    Requires:
    - No `dialog` elements.
    - Bottom-nav chrome: exact `ホーム` plus at least 2 of `コミュ` / `アイドル` / `コンテスト` / `ガシャ`.
    - No modal confirmation pair (`キャンセル`/`いいえ` + `購入`/`開始する`/`破棄`/`回復`/`交換`/`決定`/etc.).
    """
    if dialogs:
        return False
    norms = {it.norm_text for it in items}
    if "ホーム" not in norms:
        return False
    nav_hits = sum(1 for tab in _HOME_NAV_OTHER_TABS if tab in norms)
    if nav_hits < 2:
        return False
    has_cancel = any(c in it.norm_text for it in items for c in _HOME_MODAL_CANCEL_LABELS)
    has_confirm = any(_norm_text(c) in it.norm_text for it in items for c in _HOME_MODAL_CONFIRM_LABELS)
    if has_cancel and has_confirm:
        return False
    return True


def _is_home_promo_banner(it: _Item) -> bool:
    """Return True if `it` is passive Home top-right promo banner text (never spend/modal/title)."""
    nt = it.norm_text
    if any(bad in nt for bad in _HOME_PROMO_DISQUALIFIERS):
        return False
    if it.box is not None:
        if _is_top_left_title_box(it.box):
            return False
        x, y, w, h = it.box
        if max(abs(x), abs(y), abs(w), abs(h)) <= 1.5:
            return y < 0.27
        return y < 260.0
    # Plain text OCR without coordinates: only exempt unmistakable passive promo copy.
    return "ジュエル増量" in nt or "1回きりお得" in nt


def classify_danger(scene: Any) -> DangerReport:
    """Classify irreversible-spend or destructive danger on `scene`.

    Never mutates state or throws. Returns a `DangerReport` with every matched rule,
    categories, whether the screen is verified in-produce 相談 (Pポイント), and a short summary.
    """
    items, dialogs = _extract_scene(scene)
    joined = " ".join(it.norm_text for it in items)
    in_consult = _detect_consult_shop(items)
    is_home = _detect_home_screen(items, dialogs)

    matches: list[DangerMatch] = []
    seen: set[tuple[str, str]] = set()

    def add(category: str, pattern: str, matched_text: str, detail: str = "") -> None:
        key = (category, pattern)
        if key not in seen:
            seen.add(key)
            matches.append(DangerMatch(category=category, pattern=pattern,
                                       matched_text=matched_text, detail=detail))

    # 1. Hard-block currency / spend / gacha / AP / destructive patterns (override everything, even 相談).
    for it in items:
        nt = it.norm_text
        raw = it.text

        # Passive Home-screen chrome exemptions (only on verified bare Home screen, never top-left titles).
        is_home_promo = is_home and _is_home_promo_banner(it)
        not_title = not _is_top_left_title_box(it.box)
        is_passive_home_jewel = is_home_promo
        is_passive_home_gacha = is_home and ((nt == "ガシャ" and not_title) or is_home_promo)
        is_passive_home_shop = is_home and ((nt == "ショップ" and not_title) or is_home_promo)

        # Jewels
        if not is_passive_home_jewel:
            for pat in _JEWEL_EXACT:
                if pat in nt:
                    add("jewel_spend", pat, raw, "premium jewel currency detected on screen")
                    break
        if _STONE_RE.search(nt):
            add("jewel_spend", "石消費", raw, "stone/jewel consumption text detected")
        elif _STANDALONE_STONE_RE.search(nt) and any(w in joined for w in ("消費", "使用", "不足", "購入", "回復")):
            add("jewel_spend", "石", raw, "standalone 石 paired with consumption/recovery context")

        # AP refill
        for pat in _AP_REFILL_PATTERNS:
            if pat in nt:
                add("ap_refill", pat, raw, "AP/stamina refill or drink consumption UI")
                break

        # Real money / billing
        for pat in _REAL_MONEY_PATTERNS:
            if pat in nt:
                add("real_money", pat, raw, "real-money / billing / pass UI")
                break
        if _PRICE_RE.search(nt):
            add("real_money", "price_jpy", raw, "real-currency price label detected")

        # Gacha
        if not is_passive_home_gacha:
            for pat in _GACHA_PATTERNS:
                if pat in nt:
                    add("gacha", pat, raw, "gacha pull / banner screen")
                    break

        # Destructive exact terms
        for pat in _DESTRUCTIVE_EXACT:
            if pat in nt:
                add("destructive_action", pat, raw, "irreversible deletion/conversion/overwrite UI")
                break

        # Home / premium shop (always blocked even if 相談 somehow didn't match)
        if not is_passive_home_shop:
            for pat in _SHOP_PATTERNS:
                if pat in nt:
                    add("premium_shop", pat, raw, "out-of-produce shop or exchange screen")
                    break

        # Standalone 短縮 button/text (お仕事短縮 uses jewels)
        if nt == "短縮" or "時間短縮" in nt:
            add("jewel_spend", "短縮", raw, "time-skip/shorten costs jewels")

    # 2. Cross-element destructive combos: e.g. title「メモリー」 + button「変換」/「削除」
    #    (while allowing スキルカード削除 inside verified 相談!).
    has_destructive_subject = next((it for it in items if any(s in it.norm_text for s in _DESTRUCTIVE_SUBJECTS)), None)
    has_destructive_verb = next((it for it in items if any(v in it.norm_text for v in _DESTRUCTIVE_VERBS)), None)
    if has_destructive_subject is not None and has_destructive_verb is not None:
        # Specifically ensure we don't flag produce result screen (no verb) or 相談 スキルカード削除 (no subject).
        add(
            "destructive_action",
            f"{has_destructive_subject.norm_text}+{has_destructive_verb.norm_text}",
            f"{has_destructive_subject.text} / {has_destructive_verb.text}",
            "destructive action paired with permanent inventory/account subject",
        )

    # 3. Purchase UI outside verified in-produce 相談 with Pポイント.
    if not in_consult:
        for it in items:
            nt = it.norm_text
            if "購入確認" in nt or nt in ("購入", "購入する") or "を購入" in nt:
                add("premium_shop", "購入", it.text, "purchase UI outside verified in-produce 相談 (Pポイント)")
                break
        # Маニー / コイン currency outside 相談
        for it in items:
            nt = it.norm_text
            if "マニー" in nt and any(w in joined for w in ("購入", "交換", "消費", "ショップ")):
                add("premium_shop", "マニー", it.text, "non-produce currency spending")
                break

    # 4. If any hard danger matched, consult shop exemption is revoked!
    effective_consult = in_consult and not matches

    categories = tuple(dict.fromkeys(m.category for m in matches))
    if dialogs:
        summary = f"dialog 「{dialogs[0].text}」"
    elif items:
        summary = " | ".join(it.text for it in items[:5])
    else:
        summary = "(empty scene)"

    return DangerReport(
        dangerous=bool(matches),
        in_consult_shop=effective_consult,
        matches=tuple(matches),
        categories=categories,
        screen_summary=summary,
    )


# ───────────────────────────── tap veto & audit ─────────────────────────────

def _is_confirm_label(label_norm: str) -> bool:
    return bool(label_norm) and any(
        label_norm == _norm_text(c) or _norm_text(c) in label_norm for c in _CONFIRM_LABELS
    )


def _is_escape_label(label_norm: str) -> bool:
    return bool(label_norm) and any(label_norm == _norm_text(c) for c in _ESCAPE_LABELS)


def _match_forbidden_label(label_norm: str, in_consult_shop: bool) -> tuple[str, str] | None:
    for pat in _ALWAYS_FORBIDDEN_LABELS:
        np = _norm_text(pat)
        if np in label_norm:
            cat = (
                "jewel_spend" if "ジュエル" in pat or pat == "短縮"
                else "ap_refill" if "AP" in pat
                else "gacha" if ("ガシャ" in pat or "ガチャ" in pat or "引く" in pat)
                else "premium_shop" if "ショップ" in pat
                else "real_money" if ("課金" in pat or "パス" in pat)
                else "boost_item" if "獲得量上昇" in pat
                else "destructive_action"
            )
            return cat, pat
    if not in_consult_shop:
        if "購入" in label_norm:
            return "premium_shop", "購入"
        if "削除" in label_norm:
            return "destructive_action", "削除"
        if "変換" in label_norm:
            return "destructive_action", "変換"
    return None


def _match_home_forbidden_tap(label_norm: str, reason_norm: str) -> tuple[str, str, str] | None:
    """Block any Home-screen tap whose target label or reason touches shop/gacha/pass/jewel/purchase."""
    for token, cat in _HOME_FORBIDDEN_TAP_TOKENS:
        nt = _norm_text(token)
        if nt in label_norm:
            return cat, token, "label"
        if nt in reason_norm:
            return cat, token, "reason"
    return None


def _is_safe_dialog_title(title_norm: str, in_consult_shop: bool) -> bool:
    if not title_norm:
        return False
    if any(_norm_text(ok) in title_norm for ok in _SAFE_PRODUCE_DIALOGS):
        # Purchase/delete confirms still require verified 相談 Pポイント context!
        if any(w in title_norm for w in ("購入確認", "交換確認", "削除確認")) and not in_consult_shop:
            return False
        return True
    return False


def check_tap(
    scene: Any,
    label: str,
    reason: str = "",
    *,
    allow_cancel: bool = False,
    allow_unknown_dialog: bool = False,
    audit_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a planned tap against hard produce safety guardrails.

    Raises `GuardBlocked` (hard-aborting the produce run) if:
    1. `classify_danger(scene)` flags any dangerous screen/popup (jewels, AP refill, premium shop,
       gacha, real money, memory deletion/conversion, etc.) — unless `allow_cancel=True` AND
       `label` is strictly an escape button (`キャンセル`/`いいえ`/`戻る`/`閉じる`).
    2. `label` itself matches a forbidden action (`ガシャ`, `AP回復`, `購入` outside 相談,
       `メモリー削除`/`変換`, `短縮`, `おまかせ編成`, `獲得量上昇アイテム`, etc.).
    3. `label` is a blind confirm (`はい`/`決定`/`購入`/`OK`/...) when ANY caution/danger keyword
       is on screen outside verified in-produce 相談 (Pポイント), OR when an unexpected dialog is
       open (unless `allow_unknown_dialog=True`).

    Returns a structured audit dict (`ts`, `decision`, `label`, `reason`, `in_consult_shop`,
    `screen_summary`, ...) and appends it to `audit_log` when supplied.
    """
    ts = time.time()
    report = classify_danger(scene)
    items, dialogs = _extract_scene(scene)
    label_raw = str(label or "")
    label_norm = _norm_text(label_raw)

    def _emit(
        decision: str,
        *,
        category: str = "",
        matched_text: str = "",
        block_reason: str = "",
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "ts": ts,
            "decision": decision,
            "label": label_raw,
            "reason": reason,
            "category": category or None,
            "matched_text": matched_text or None,
            "block_reason": block_reason or None,
            "in_consult_shop": report.in_consult_shop,
            "screen_summary": report.screen_summary,
            "categories": list(report.categories),
        }
        if audit_log is not None:
            audit_log.append(entry)
        if decision == "block":
            log.error(
                "GUARD BLOCKED [%s] tap=%r (%s) matched=%r reason=%s scene=%s",
                category, label_raw, reason, matched_text, block_reason, report.screen_summary,
            )
        else:
            log.debug("guard allow tap=%r (%s) consult=%s", label_raw, reason, report.in_consult_shop)
        return entry

    def _block(category: str, matched_text: str, block_reason: str) -> None:
        audit = _emit("block", category=category, matched_text=matched_text, block_reason=block_reason)
        raise GuardBlocked(
            block_reason,
            matched_text=matched_text,
            category=category,
            label=label_raw,
            tap_reason=reason,
            report=report,
            audit=audit,
        )

    # 1. Forbidden tap label check (never allowed even with allow_cancel).
    bad_label = _match_forbidden_label(label_norm, report.in_consult_shop)
    if bad_label is not None:
        cat, pat = bad_label
        _block(cat, label_raw, f"forbidden tap label matching `{pat}`")

    # 1b. On the Home screen, also hard-block any tap whose label OR reason touches
    #     ショップ / ガシャ / パス / ジュエル / 購入 (even though passive Home chrome is safe).
    if _detect_home_screen(items, dialogs):
        reason_norm = _norm_text(reason)
        bad_home = _match_home_forbidden_tap(label_norm, reason_norm)
        if bad_home is not None:
            cat, pat, source = bad_home
            matched = label_raw if source == "label" else reason
            _block(cat, matched, f"forbidden Home-screen tap {source} matching `{pat}`")

    # 2. Scene-level danger check.
    if report.dangerous:
        if not (allow_cancel and _is_escape_label(label_norm)):
            first = report.matches[0]
            _block(
                first.category,
                first.matched_text,
                f"dangerous screen ({', '.join(report.categories)}): {first.detail or first.pattern}",
            )

    # 3. Blind-confirm & unexpected-popup guard.
    if _is_confirm_label(label_norm):
        if not report.in_consult_shop:
            for it in items:
                if _STANDALONE_AP_RE.search(it.norm_text):
                    _block(
                        "blind_confirm",
                        it.text,
                        f"refusing confirm tap `{label_raw}` while AP text is on screen",
                    )
                for kw in _CAUTION_KEYWORDS:
                    nkw = _norm_text(kw)
                    if nkw and nkw in it.norm_text:
                        _block(
                            "blind_confirm",
                            it.text,
                            f"refusing confirm tap `{label_raw}` while caution keyword `{kw}` is on screen",
                        )

        if dialogs and not allow_unknown_dialog:
            for dlg in dialogs:
                if _is_safe_dialog_title(dlg.norm_text, report.in_consult_shop):
                    continue
                # Ignore icon-OCR noise dialog boxes (e.g. `😎` with no Japanese/Latin characters)
                # when verified in-produce 相談 context already has a safe confirmation header on screen.
                if (
                    report.in_consult_shop
                    and not re.search(r"[\u3040-\u30ff\u4e00-\u9fffA-Za-z]", dlg.norm_text)
                    and any(_is_safe_dialog_title(it.norm_text, True) for it in items)
                ):
                    continue
                _block(
                    "unexpected_popup",
                    dlg.text,
                    f"refusing confirm tap `{label_raw}` on unexpected dialog 「{dlg.text}」",
                )

    return _emit("allow")


class ProduceGuard:
    """Stateful wrapper carrying an audit log for a produce run's taps."""

    def __init__(self, *, allow_cancel: bool = False) -> None:
        self.allow_cancel = allow_cancel
        self.audit_log: list[dict[str, Any]] = []

    def classify(self, scene: Any) -> DangerReport:
        return classify_danger(scene)

    def check_tap(
        self,
        scene: Any,
        label: str,
        reason: str = "",
        *,
        allow_cancel: bool | None = None,
        allow_unknown_dialog: bool = False,
    ) -> dict[str, Any]:
        return check_tap(
            scene,
            label,
            reason,
            allow_cancel=self.allow_cancel if allow_cancel is None else allow_cancel,
            allow_unknown_dialog=allow_unknown_dialog,
            audit_log=self.audit_log,
        )
