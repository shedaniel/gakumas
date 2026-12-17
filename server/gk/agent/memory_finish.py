"""Guarded end-of-produce memory photo selection, reroll (再生成), and finish flow.

Handles the post-final-exam Memory pipeline without hardcoded pixel coordinates:
- `mode=reroll`: picks a sorted `自動撮影` thumbnail, confirms `メモリーフォト保存確認`,
  recovers via `r.home()` + re-entering `プロデュース中` if a daily reset (`日付変更`)
  triggers, generates Memory A, captures `/tmp/memory_a.jpg` + OCR dump (including
  scrolled `アビリティ` and optional `ステージ` tab), opens `再生成`, runs a strict
  spend/danger guard on the confirmation modal (allowing ONLY `無料`, `マニー`, or
  `メモリー再抽選/再生成チケット` with zero `ジュエル`/real-money/AP/destructive cues;
  cancelling & aborting immediately otherwise), captures Memory B (`/tmp/memory_b.jpg`
  + OCR dump), and pauses cleanly on the `再生成前`/`再生成後` selection screen (or
  post-reroll detail screen) for quantitative evaluation.
- `mode=choose`: selects `before` (`再生成前`), `after` (`再生成後`), or `current`
  with full spend/danger verification, advances through `獲得アイテム`/`プロデュース完了`
  to Home (`r.home()`), and verifies plain `プロデュース` (no `プロデュース中`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2

from gk.agent import contest, day_reset, produce_guard, road
from gk.agent.scene import El, View, fix_ocr, like, norm

if TYPE_CHECKING:
    from gk.agent.actions import Run

log = logging.getLogger("gk.agent.memory_finish")

ARTIFACT_DIR = Path("/tmp")

_PHOTO_BADGE_TOKENS: tuple[str, ...] = ("自動撮影", "自動摄影", "自動撮景", "自動摄量")
_HARD_FORBIDDEN_REROLL_TOKENS: tuple[str, ...] = (
    "ジュエル",
    "無償ジュエル",
    "有償ジュエル",
    "スタージュエル",
    "課金",
    "有償",
    "DMM",
    "決済",
    "AP回復",
    "APドリンク",
    "回復薬",
    "スタミナ回復",
    "ガシャ",
    "ガチャ",
    "ショップ",
    "購入",
    "交換所",
    "メモリー変換",
    "メモリー削除",
    "メモリー売却",
    "サポート変換",
    "一括変換",
    "一括削除",
    "破棄",
    "削除",
    "変換",
    "売却",
    "初期化",
)
_HARD_FORBIDDEN_CATEGORIES: frozenset[str] = frozenset({
    "jewel_spend",
    "ap_refill",
    "real_money",
    "gacha",
    "destructive_action",
    "boost_item",
})
_PRICE_RE = re.compile(r"(?:[¥￥$]\s*[1-9]\d{0,5}|[1-9]\d{0,5}\s*円|\b(?:JPY|USD)\s*[1-9]\d*)", re.IGNORECASE)
_STANDALONE_STONE_RE = re.compile(r"(?:^|[^\u4E00-\u9FFF])石(?:$|[^\u4E00-\u9FFF%％/／])")
_STANDALONE_AP_RE = re.compile(r"(?<![A-Za-z])AP(?![A-Za-z])")
_TAP_NEXT_TOKENS: tuple[str, ...] = ("TAPで次", "タップで次", "タップして次", "TAPTONEXT")


def _clean(text: str) -> str:
    return norm(fix_ocr(text or ""))


def _all_texts(v: View) -> list[str]:
    return [_clean(e.text) for e in v.elements if _clean(e.text)]


def _joined(v: View) -> str:
    return " ".join(_all_texts(v))


def _compact(v: View) -> str:
    return re.sub(r"\s+", "", _joined(v))


def _is_loading_or_waiting(v: View) -> bool:
    from gk.agent.actions import _is_waiting_screen

    if _is_waiting_screen(v):
        return True
    comp = _compact(v).upper()
    if any(tok in comp for tok in ("LOADING", "CONNECTING", "メモリー生成中", "生成中")):
        if not any(b.state == "primary" for b in v.all("button")):
            return True
    return False


def _is_daily_reset_or_title(v: View) -> bool:
    if day_reset.interruption(v) or day_reset.is_title(v):
        return True
    comp = _compact(v).upper()
    if v.find("タイトルへ", ("button", "text")):
        return True
    return any(
        tok in comp
        for tok in (
            "日付変更",
            "日付が変わりました",
            "データ更新",
            "デタ更新",
            "通信エラー",
            "ログインボーナス",
            "LOGINBONUS",
            "TAPTOSTART",
            "タップしてスタート",
            "タップでスタート",
        )
    )


def is_photo_select_screen(v: View) -> bool:
    if v.dialog:
        return False
    comp = _compact(v)
    if "メモリーにするフォト" in comp or "このフォトをアルバムに保存" in comp:
        return True
    return len(find_photo_cells(v)) >= 2 and ("端末保存" in comp or "アルバム保存" in comp)


def find_photo_cells(v: View) -> list[tuple[El, tuple[float, float]]]:
    """Locate sorted `(badge_el, tap_point)` pairs for `自動撮影` photo thumbnails without fixed coords."""
    raw: list[El] = []
    for e in v.elements:
        if e.kind not in ("button", "text"):
            continue
        ct = _clean(e.text)
        if not ct:
            continue
        if any(tok in ct for tok in _PHOTO_BADGE_TOKENS) or (
            ("自動撮" in ct or "自動摄" in ct) and 0.25 <= e.centre[1] <= 0.80
        ):
            raw.append(e)

    # Deduplicate overlapping button+text detections on the same corner pill.
    deduped: list[El] = []
    for e in sorted(raw, key=lambda el: (el.kind != "text", el.box[1], el.box[0])):
        if any(
            abs(e.centre[0] - kept.centre[0]) < 0.08 and abs(e.centre[1] - kept.centre[1]) < 0.04
            for kept in deduped
        ):
            continue
        deduped.append(e)

    if not deduped:
        return []

    # Group into visual rows using y-proximity so slight OCR y jitter stays in row order.
    by_y = sorted(deduped, key=lambda el: (el.box[1], el.box[0]))
    rows: list[list[El]] = []
    for e in by_y:
        if not rows or abs(e.box[1] - rows[-1][0].box[1]) > 0.045:
            rows.append([e])
        else:
            rows[-1].append(e)
    for row in rows:
        row.sort(key=lambda el: el.box[0])
    ordered = [e for row in rows for e in row]

    # Derive grid column/row pitches from detected badge anchors.
    dxs = [
        b.box[0] - a.box[0]
        for row in rows
        for a, b in zip(row, row[1:])
        if b.box[0] - a.box[0] > 0.12
    ]
    dys = [
        r2[0].box[1] - r1[0].box[1]
        for r1, r2 in zip(rows, rows[1:])
        if r2[0].box[1] - r1[0].box[1] > 0.04
    ]
    dx = sorted(dxs)[len(dxs) // 2] if dxs else None
    dy = sorted(dys)[len(dys) // 2] if dys else None

    out: list[tuple[El, tuple[float, float]]] = []
    for badge in ordered:
        bx, by, bw, bh = badge.box
        if dx is not None and dy is not None:
            tx = bx + bw - 0.45 * dx
            ty = by + 0.45 * dy
        else:
            tx = bx - 0.30 * bw
            ty = by + 1.60 * bh
        tx = round(max(0.03, min(0.97, tx)), 4)
        ty = round(max(0.03, min(0.97, ty)), 4)
        out.append((badge, (tx, ty)))
    return out


def is_photo_save_confirm(v: View) -> bool:
    comp = _compact(v)
    return (
        ("フォトをメモリーとして保存" in comp or "選択したフォトをメモリー" in comp)
        and _find_button(v, ("決定", "決定する")) is not None
    )


def is_memory_generate_screen(v: View) -> bool:
    if v.dialog:
        return False
    comp = _compact(v)
    gen = _find_generate_control(v)
    return gen is not None and ("メモリー生成" in comp or "MEMORY" in comp.upper() or "メモリー" in comp)


def is_generated_memory_detail(v: View) -> bool:
    if v.dialog or has_reroll_comparison(v):
        return False
    comp = _compact(v)
    if "獲得可能スキルカード" in comp:
        return True
    return "アビリティ" in comp and any(
        tok in comp for tok in ("再生成", "メモリー一覧", "メモリーー覧", "プロデュース履歴")
    )


def _reroll_carousel_anchor(v: View) -> El | None:
    for e in v.elements:
        ct = _clean(e.text)
        if re.search(r"再生成\d+回目", ct):
            return e
    return None


def _carousel_selected_side(frame: Any, anchor: El) -> str | None:
    """Detect whether the left (`before`) or right (`after`) carousel dot under `再生成N回目` is orange."""
    if frame is None or not hasattr(frame, "shape"):
        return None
    h, w = frame.shape[:2]
    ax, ay, aw, ah = anchor.box
    x0 = max(0, int((ax - 0.1 * aw) * w))
    x1 = min(w, int((ax + 1.1 * aw) * w))
    y0 = max(0, int((ay + ah) * h))
    y1 = min(h, int((ay + 2.8 * ah) * h))
    if x1 <= x0 + 4 or y1 <= y0 + 2:
        return None
    patch = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    orange = (hsv[:, :, 0] >= 4) & (hsv[:, :, 0] <= 24) & (hsv[:, :, 1] > 140) & (hsv[:, :, 2] > 190)
    ys, xs = orange.nonzero()
    if len(xs) < 4:
        return None
    dot_cx = (x0 + float(xs.mean())) / w
    anchor_cx = ax + 0.5 * aw
    return "after" if dot_cx >= anchor_cx else "before"


def _carousel_arrow_target(v: View, anchor: El, side: str) -> El:
    """Locate `<` (`before`) or `>` (`after`) carousel button relative to `再生成N回目` anchor."""
    want = ("<", "＜", "◀", "←") if side == "before" else (">", "＞", "▶", "→")
    ay_c = anchor.centre[1]
    for e in v.elements:
        if e.kind in ("button", "text") and _clean(e.text) in want and abs(e.centre[1] - ay_c) < 0.08:
            return e
    ax, ay, aw, ah = anchor.box
    offset = -0.65 * aw if side == "before" else 1.65 * aw
    cx = max(0.05, min(0.95, ax + offset))
    cy = max(0.05, min(0.95, ay + ah * 1.0))
    bw = max(0.08, 0.45 * aw)
    bh = max(0.05, 2.2 * ah)
    return El("button", (cx - bw / 2, cy - bh / 2, bw, bh), "<" if side == "before" else ">")


def has_reroll_comparison(v: View) -> bool:
    if v.dialog:
        return False
    comp = _compact(v)
    if any(tok in comp for tok in ("再生成確認", "再生成しますか", "再生成する", "メモリー再生成チケット")):
        return False
    if "獲得するメモリーを選択" in comp or _reroll_carousel_anchor(v) is not None:
        return True
    has_before = any(_clean(e.text) == "再生成前" or "再生成前" in _clean(e.text) for e in v.elements if len(_clean(e.text)) <= 12)
    has_after = any(_clean(e.text) == "再生成後" or "再生成後" in _clean(e.text) for e in v.elements if len(_clean(e.text)) <= 12)
    return has_before and has_after


def is_post_memory_completion(v: View) -> bool:
    from gk.agent.actions import _is_completion_screen

    if v.dialog or is_generated_memory_detail(v) or has_reroll_comparison(v):
        return False
    if _is_completion_screen(v):
        return True
    comp = _compact(v)
    return any(tok in comp for tok in ("獲得アイテム", "ファン数", "親愛度", "プロデューサーLv", "ミッション達成"))


def _find_button(v: View, labels: tuple[str, ...], *, kinds: tuple[str, ...] = ("button", "text")) -> El | None:
    clean_targets = tuple(_clean(lbl) for lbl in labels)
    cands: list[tuple[int, int, El]] = []
    for e in v.elements:
        if e.kind not in kinds or e.state == "dim":
            continue
        ct = _clean(e.text).lstrip("→>＞ ")
        if not ct:
            continue
        for idx, target in enumerate(clean_targets):
            if ct == target:
                cands.append((idx, 0 if e.kind == "button" else 1, e))
                break
    if not cands:
        return None
    cands.sort(key=lambda item: (item[0], item[1], -item[2].centre[1]))
    return cands[0][2]


def _find_generate_control(v: View) -> El | None:
    for kind in ("button", "text"):
        for e in v.elements:
            if e.kind == kind and e.state != "dim" and _clean(e.text) in ("生成", "生成する"):
                return e
    return None


def _find_tap_advance(v: View) -> El | None:
    if v.dialog:
        return None
    for e in v.elements:
        if e.kind not in ("button", "text") or e.state == "dim":
            continue
        ct = _clean(e.text).upper()
        if ct == "TAP" or any(tok in ct for tok in _TAP_NEXT_TOKENS):
            return e
    return None


def _find_reroll_button(v: View) -> El | None:
    cands = [
        e for e in v.elements
        if e.kind in ("button", "icon", "text")
        and _clean(e.text) in ("再生成", "メモリー再生成")
    ]
    if not cands:
        cands = [
            e for e in v.elements
            if e.kind in ("button", "icon", "text")
            and "再生成" in _clean(e.text)
            and not any(bad in _clean(e.text) for bad in ("再生成前", "再生成後", "確認", "ますか", "あと", "回数"))
        ]
    if not cands:
        return None
    cands.sort(key=lambda e: (0 if e.kind == "button" else 1 if e.kind == "icon" else 2, -e.centre[1]))
    return cands[0]


def _reroll_remaining_count(v: View) -> int | None:
    for e in v.elements:
        ct = _clean(e.text)
        m = re.search(r"あと\s*(\d+)\s*回", ct)
        if m:
            return int(m.group(1))
    return None


def _is_reroll_confirm_modal(v: View) -> bool:
    comp = _compact(v)
    if has_reroll_comparison(v):
        return False
    has_reroll = "再生成確認" in comp or "再生成しますか" in comp or ("再生成" in comp and bool(v.dialog))
    has_prompt = bool(v.dialog) or "確認" in comp or "ますか" in comp or "消費" in comp or "無料" in comp
    has_cancel = _find_cancel_button(v) is not None
    has_confirm = _find_reroll_confirm_button(v) is not None
    return has_reroll and has_prompt and has_cancel and has_confirm


def _find_cancel_button(v: View) -> El | None:
    for e in v.elements:
        if e.kind != "button" or e.state == "dim":
            continue
        ct = _clean(e.text).lstrip("×✕Xx ")
        if ct in ("キャンセル", "いいえ", "閉じる", "戻る"):
            return e
    return None


def _find_reroll_confirm_button(v: View) -> El | None:
    cancel_btn = _find_cancel_button(v)
    for target in ("再生成する", "再生成", "決定する", "決定", "はい", "OK"):
        for e in v.elements:
            if e.kind != "button" or e.state == "dim":
                continue
            ct = _clean(e.text)
            if ct == target:
                if v.dialog and e.box[1] < v.dialog.box[1]:
                    continue
                if cancel_btn is not None:
                    if e.centre[0] <= cancel_btn.centre[0]:
                        continue
                    if abs(e.centre[1] - cancel_btn.centre[1]) > 0.08:
                        continue
                elif target == "再生成" and "再生成確認" in _compact(v) and e.centre[0] < 0.45:
                    continue
                return e
    return None


def assess_reroll_confirm_safety(v: View) -> tuple[bool, str, str]:
    """Verify the `再生成` confirmation modal cost is safe (無料 / マニー / 再生成チケット only).

    Returns `(allowed, cost_summary, reason)`.
    Never allows ジュエル / real-money / AP / gacha / shop-purchase / destructive memory signals.
    """
    texts = _all_texts(v)
    joined = " ".join(texts)
    comp = re.sub(r"\s+", "", joined)
    report = produce_guard.classify_danger(v)

    # 1. Explicit hard-forbidden substrings & regex checks (defense in depth alongside Rust guard).
    for e in v.elements:
        raw = e.text or ""
        ct = _clean(raw)
        if not ct:
            continue
        for tok in _HARD_FORBIDDEN_REROLL_TOKENS:
            if tok in ct:
                return False, "", f"forbidden token {tok!r} in {raw!r}"
        if _PRICE_RE.search(raw):
            return False, "", f"real-currency price {raw!r}"
        if _STANDALONE_STONE_RE.search(ct):
            return False, "", f"stone/jewel token in {raw!r}"
        if _STANDALONE_AP_RE.search(ct):
            return False, "", f"AP token in {raw!r}"

    # 2. Check Rust guard DangerReport: ONLY allow `premium_shop` with pattern `マニー`
    #    when zero shop/purchase/exchange/forbidden words are present.
    for m in report.matches:
        if m.category in _HARD_FORBIDDEN_CATEGORIES:
            return False, "", f"guard danger [{m.category}]: {m.pattern} ({m.matched_text!r})"
        if not (m.category == "premium_shop" and m.pattern == "マニー"):
            return False, "", f"guard danger [{m.category}]: {m.pattern} ({m.matched_text!r})"

    if not ("再生成" in comp and ("ますか" in comp or "確認" in comp or v.dialog is not None)):
        return False, "", f"not a verified 再生成 confirmation modal ({report.screen_summary})"

    if _find_cancel_button(v) is None or _find_reroll_confirm_button(v) is None:
        return False, "", "missing explicit cancel/confirm controls on 再生成 modal"

    if "不足" in comp or "足り" in comp:
        return False, "", f"insufficient balance/resource prompt on 再生成 modal: {joined[:160]!r}"

    # 3. Require explicit safe cost evidence: 無料, マニー, コイン, チケット, 再生成 material, or free count.
    if "無料" in comp or "消費なし" in comp:
        return True, "無料", "explicitly free (無料)"
    if m := re.search(r"([1-9][\d,]*\s*マニー|マニー\s*[0-9,]+)", joined):
        return True, m.group(1).strip(), f"verified money cost ({m.group(1).strip()})"
    if "マニー" in comp:
        return True, "マニー", "verified money cost (マニー)"
    if m := re.search(r"([1-9][\d,]*\s*コイン|コイン\s*[0-9,]+)", joined):
        return True, m.group(1).strip(), f"verified coin cost ({m.group(1).strip()})"
    if "コイン" in comp:
        return True, "コイン", "verified coin cost (コイン)"
    if m := re.search(r"([^\s]*(?:再抽選|再生成)?チケット[^\s]*)", joined):
        return True, m.group(1), f"verified ticket cost ({m.group(1)})"
    if "チケット" in comp:
        return True, "チケット", "verified ticket cost (チケット)"
    if m := re.search(r"([^\s]*(?:フラワー|メダル|かけら|フラグメント|結晶|アイテム|素材)[^\s]*)", joined):
        return True, m.group(1), f"verified in-game material cost ({m.group(1)})"
    # Standard reroll material dialog (e.g. `メモリー再生成` material with count/balance `N→M`, no jewel/¥/AP):
    if m := re.search(r"(?:メモリー再生成|再生成)[^\n]*?(\d+\s*[→\-ー>]+\s*\d+)", joined):
        return True, m.group(1), f"verified reroll material transition ({m.group(1)})"
    if "所持" in comp and re.search(r"\d+\s*[→\-ー>]+\s*\d+", comp):
        m = re.search(r"(\d+\s*[→\-ー>]+\s*\d+)", comp)
        return True, f"material ({m.group(1)})", f"verified in-game material balance transition ({m.group(1)})"

    # Free per-run count without any spend/amount prompt (e.g. `あと1回可能`, `残り1回`, `1→0`).
    has_free_count = bool(re.search(r"(?:あと|残り)\s*\d+\s*回|再生成回数|1\s*[→\-ー>]+\s*0", comp))
    has_ambiguous_spend = any(tok in comp for tok in ("消費", "必要", "所持"))
    if has_free_count and not has_ambiguous_spend and not report.dangerous:
        m = re.search(r"(?:あと|残り)\s*\d+\s*回(?:可能)?|1\s*[→\-ー>]+\s*0", comp)
        cost_txt = m.group(0) if m else "無料回数"
        return True, cost_txt, f"verified free per-run reroll count ({cost_txt})"

    return False, "", f"unrecognized or unverified cost on 再生成 modal: {joined[:160]!r}"


async def _next_button(r: Run, v: View) -> El | None:
    btn = _find_button(v, ("次へ", "終了", "完了", "次"))
    if btn is not None and "履歴" not in _clean(btn.text) and btn.centre[1] >= 0.72:
        return btn
    if hasattr(r, "frame") and not v.dialog:
        box = contest.orange_button(await r.frame())
        if box is not None:
            return El("button", box, "次へ", "primary")
    return None


async def _dump_scene_and_frame(
    r: Run,
    v: View,
    stem: str,
    *,
    extra: dict[str, Any] | None = None,
) -> Path:
    img_path = ARTIFACT_DIR / f"{stem}.jpg"
    json_path = ARTIFACT_DIR / f"{stem}.json"
    frame = await r.frame() if hasattr(r, "frame") else None
    if frame is not None:
        cv2.imwrite(str(img_path), frame)
    payload: dict[str, Any] = {
        "stem": stem,
        "ts": v.ts,
        "elements": [
            {
                "kind": e.kind,
                "text": e.text,
                "clean": _clean(e.text),
                "box": list(e.box),
                "state": e.state,
            }
            for e in v.elements
        ],
        "texts": _all_texts(v),
    }
    if frame is not None and getattr(getattr(r, "service", None), "reader", None) is not None:
        h, w = frame.shape[:2]
        # Re-OCR upper header, card detail, and ability list using anchor bounds if available.
        tab_el = _find_button(v, ("プロデュース", "ステージ"))
        ab_el = next((e for e in v.elements if "アビリティ" in _clean(e.text)), None)
        bot_btns = [e for e in v.elements if e.centre[1] >= 0.80 and e.kind in ("button", "icon")]
        bot_y = min((e.box[1] for e in bot_btns), default=0.84)
        regions: dict[str, tuple[int, int, int, int, int]] = {}
        if tab_el is not None:
            hy = max(0, int((tab_el.box[1] - 0.12) * h))
            regions["header"] = (0, hy, w, max(24, int(0.11 * h)), 2)
            cy0 = int((tab_el.box[1] + tab_el.box[3]) * h)
            cy1 = int((ab_el.box[1] if ab_el is not None else bot_y) * h)
            if cy1 > cy0 + 20:
                regions["card"] = (0, cy0, w, cy1 - cy0, 2)
        if ab_el is not None:
            ay0 = int(ab_el.box[1] * h)
            ay1 = int(bot_y * h)
            if ay1 > ay0 + 20:
                regions["abilities"] = (0, ay0, w, ay1 - ay0, 2)
        if regions:
            try:
                ocr_out = await road.ocr_regions(r, frame, regions)
                payload["regions_ocr"] = {
                    k: [item["text"] for item in items if item.get("text")]
                    for k, items in ocr_out.items()
                }
            except Exception as exc:  # pragma: no cover - defensive fallback
                payload["regions_ocr_error"] = str(exc)
    if extra:
        payload.update(extra)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return json_path


async def _capture_memory_bundle(r: Run, v: View, prefix: str) -> View:
    """Save primary screenshot + OCR dump, scrolled ability list, and optional ステージ tab."""
    await _dump_scene_and_frame(r, v, prefix)
    ab_el = next((e for e in v.elements if "アビリティ" in _clean(e.text)), None)
    if ab_el is not None and hasattr(r, "frame") and hasattr(r, "wheel"):
        frame = await r.frame()
        h, w = frame.shape[:2]
        bot_btns = [e for e in v.elements if e.centre[1] >= 0.80 and e.kind in ("button", "icon")]
        bot_y = min((e.box[1] for e in bot_btns), default=0.84)
        px = w * 0.5
        py = max(h * 0.30, min(h * (bot_y - 0.04), h * (ab_el.centre[1] + 0.06)))
        await r.wheel(px, py, 6)
        await asyncio.sleep(0.5)
        v_scroll = await r.scene(what=f"scrolled {prefix} abilities")
        if produce_guard.classify_danger(v_scroll).dangerous:
            raise produce_guard.GuardBlocked(
                "danger appeared while reading scrolled memory abilities",
                report=produce_guard.classify_danger(v_scroll),
            )
        await _dump_scene_and_frame(r, v_scroll, f"{prefix}_scroll")
        await r.wheel(px, py, -8)
        await asyncio.sleep(0.5)
        v = await r.scene(what=f"restored {prefix} view")

    stage_tab = _find_button(v, ("ステージ",))
    prod_tab = _find_button(v, ("プロデュース",))
    if stage_tab is not None and prod_tab is not None and not v.dialog and not has_reroll_comparison(v):
        produce_guard.check_tap(v, stage_tab.text, f"inspect {prefix} ステージ tab")
        await r.tap(stage_tab, f"inspect {prefix} ステージ tab")
        v_stage = await r.scene(
            lambda nv: nv.ts > v.ts and not _is_loading_or_waiting(nv),
            what=f"{prefix} ステージ tab",
        )
        if not produce_guard.classify_danger(v_stage).dangerous:
            await _dump_scene_and_frame(r, v_stage, f"{prefix}_stage")
        prod_back = _find_button(v_stage, ("プロデュース",))
        if prod_back is not None and not produce_guard.classify_danger(v_stage).dangerous:
            produce_guard.check_tap(v_stage, prod_back.text, f"return to {prefix} プロデュース tab")
            await r.tap(prod_back, f"return to {prefix} プロデュース tab")
            v = await r.scene(
                lambda nv: nv.ts > v_stage.ts and not _is_loading_or_waiting(nv),
                what=f"{prefix} プロデュース tab",
            )
    return v


async def _guarded_tap(r: Run, v: View, el: El, reason: str, *, point: tuple[float, float] | None = None,
                       hold: float | None = None, allow_cancel: bool = False) -> None:
    report = produce_guard.classify_danger(v)
    if report.dangerous and not allow_cancel:
        raise produce_guard.GuardBlocked(
            f"aborted before tapping {el.text!r}: {report.screen_summary}",
            category=report.categories[0] if report.categories else "danger",
            label=el.text,
            tap_reason=reason,
            report=report,
        )
    produce_guard.check_tap(v, el.text, reason, allow_cancel=allow_cancel)
    await r.tap(el, reason, point=point, hold=hold)


async def _safe_home(r: Run) -> View:
    """Call `r.home()` while tolerating transient post-login-bonus fade-in frames on Home."""
    from gk.agent.actions import Failed

    last_err: Exception | None = None
    for attempt in range(4):
        try:
            return await r.home()
        except Failed as exc:
            last_err = exc
            await asyncio.sleep(1.0)
            v = await r.scene(what="check Home after fade-in")
            if v.is_home:
                return v
    assert last_err is not None
    raise last_err


async def _resume_from_home(r: Run, home_v: View) -> View:
    from gk.agent.produce import _find_home_produce_controls, _find_resume_button

    report = produce_guard.classify_danger(home_v)
    if report.dangerous:
        raise produce_guard.GuardBlocked(
            f"danger on Home: {report.screen_summary}",
            category=report.categories[0] if report.categories else "danger",
            report=report,
        )
    active_btn, plain_btn = _find_home_produce_controls(home_v)
    if active_btn is None:
        if plain_btn is not None:
            raise RuntimeError("on Home, but no active プロデュース中 campaign to resume")
        raise RuntimeError(f"could not locate プロデュース中 on Home ({home_v.name})")
    await _guarded_tap(r, home_v, active_btn, "re-enter active produce campaign")
    for _ in range(16):
        v = await r.scene(what="resume produce campaign")
        if _is_loading_or_waiting(v):
            r.tapped_at = v.ts
            await asyncio.sleep(0.8)
            continue
        if produce_guard.classify_danger(v).dangerous:
            raise produce_guard.GuardBlocked(
                f"danger resuming produce: {v.name}",
                report=produce_guard.classify_danger(v),
            )
        if resume_btn := _find_resume_button(v):
            await _guarded_tap(r, v, resume_btn, "confirm resuming produce campaign")
            continue
        if (
            is_photo_select_screen(v)
            or is_photo_save_confirm(v)
            or is_memory_generate_screen(v)
            or is_generated_memory_detail(v)
            or has_reroll_comparison(v)
            or _find_tap_advance(v) is not None
        ):
            return v
        r.tapped_at = v.ts
        await asyncio.sleep(0.8)
    raise RuntimeError("timed out re-entering memory screen from Home")


async def _recover_after_daily_reset(r: Run) -> View:
    await r.step("daily reset / title screen detected; returning cleanly via home()")
    home_v = await _safe_home(r)
    return await _resume_from_home(r, home_v)


async def _run_reroll(r: Run, photo_index: int) -> str:
    from gk.agent.actions import Failed
    from gk.agent.produce import (
        MEMORY_GENERATE_RETRY_HOLD_S,
        MEMORY_GENERATE_TAP_HOLD_S,
        _memory_generate_tap_points,
    )

    photo_picked = False
    reroll_opened = False
    reroll_confirmed = False
    cost_observed = ""
    gen_attempts = 0
    wait_streak = 0
    modal_wait_streak = 0

    for _ in range(90):
        v = await r.scene(what="post-produce memory flow")
        if _is_loading_or_waiting(v):
            wait_streak += 1
            if wait_streak > 45:
                raise Failed(f"timed out waiting on loading/transition ({v.name})")
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue
        wait_streak = 0

        if _is_daily_reset_or_title(v):
            v = await _recover_after_daily_reset(r)
            continue

        if v.is_home:
            v = await _resume_from_home(r, v)
            continue

        # Check reroll confirmation modal BEFORE generic danger abort because valid マニー cost
        # triggers `premium_shop:マニー` in Rust classify_danger while still safe for 再生成.
        if _is_reroll_confirm_modal(v):
            await _dump_scene_and_frame(r, v, "reroll_confirm")
            allowed, cost_txt, reason = assess_reroll_confirm_safety(v)
            if not allowed:
                await r.step(f"BLOCKED 再生成 confirm: {reason}", "error")
                if cancel_btn := _find_cancel_button(v):
                    try:
                        produce_guard.check_tap(v, cancel_btn.text, "cancel unsafe 再生成 modal", allow_cancel=True)
                        await r.tap(cancel_btn, "cancel unsafe 再生成 modal")
                    except produce_guard.GuardBlocked:
                        pass
                raise Failed(f"再生成 blocked by spend/safety guard: {reason}")
            cost_observed = cost_txt
            confirm_btn = _find_reroll_confirm_button(v)
            assert confirm_btn is not None
            await r.step(f"verified 再生成 modal safe: cost={cost_observed!r} ({reason})")
            reroll_confirmed = True
            await r.tap(confirm_btn, f"confirm guarded 再生成 ({cost_observed})")
            continue

        report = produce_guard.classify_danger(v)
        if report.dangerous:
            raise produce_guard.GuardBlocked(
                f"produce-memory aborted on dangerous screen ({', '.join(report.categories)}): {report.screen_summary}",
                category=report.categories[0] if report.categories else "danger",
                report=report,
            )

        if has_reroll_comparison(v):
            await _dump_scene_and_frame(r, v, "memory_compare", extra={"cost": cost_observed})
            v = await _capture_memory_bundle(r, v, "memory_b")
            return f"paused on 再生成前/再生成後 choice screen (cost={cost_observed or 'free'})"

        if is_photo_save_confirm(v):
            btn = _find_button(v, ("決定", "決定する"))
            assert btn is not None
            await _guarded_tap(r, v, btn, "confirm end-of-produce memory photo save")
            continue

        if is_photo_select_screen(v):
            if not photo_picked:
                cells = find_photo_cells(v)
                if cells:
                    idx = max(0, min(photo_index - 1, len(cells) - 1))
                    badge, pt = cells[idx]
                    await r.step(f"selected 自動撮影 photo cell {idx + 1}/{len(cells)} at {pt}")
                    await _guarded_tap(r, v, badge, f"select 自動撮影 photo #{idx + 1}", point=pt)
                    photo_picked = True
                    await asyncio.sleep(0.5)
                    continue
                photo_picked = True
            next_btn = await _next_button(r, v)
            if next_btn is None:
                wait_streak += 1
                if wait_streak >= 4:
                    raise Failed(f"could not locate 次へ on photo selection ({v.name})")
                r.tapped_at = v.ts
                await asyncio.sleep(0.6)
                continue
            await _guarded_tap(r, v, next_btn, "advance selected memory photo")
            continue

        if is_memory_generate_screen(v):
            gen_el = _find_generate_control(v)
            assert gen_el is not None
            primary_pt, retry_pt = _memory_generate_tap_points(gen_el)
            pt = retry_pt if gen_attempts > 0 and retry_pt != primary_pt else primary_pt
            hold = MEMORY_GENERATE_RETRY_HOLD_S if gen_attempts > 0 else MEMORY_GENERATE_TAP_HOLD_S
            gen_attempts += 1
            await _guarded_tap(r, v, gen_el, "generate produce memory", point=pt, hold=hold)
            await asyncio.sleep(0.8)
            continue

        if is_generated_memory_detail(v):
            rem = _reroll_remaining_count(v)
            reroll_btn = _find_reroll_button(v)
            if reroll_confirmed or reroll_btn is None or reroll_btn.state == "dim" or rem == 0:
                if not reroll_confirmed:
                    await _capture_memory_bundle(r, v, "memory_a")
                    raise Failed("cannot reroll memory: 再生成 button unavailable or 0 remaining")
                await _capture_memory_bundle(r, v, "memory_b")
                return f"captured Memory B after 再生成 (no comparison screen; cost={cost_observed or 'free'})"

            if not reroll_opened:
                v = await _capture_memory_bundle(r, v, "memory_a")
                reroll_btn = _find_reroll_button(v)
                if reroll_btn is None or reroll_btn.state == "dim":
                    raise Failed("再生成 button disappeared after inspecting Memory A")
                rem = _reroll_remaining_count(v)
                if rem == 0:
                    raise Failed("memory reroll count is 0")
                reroll_opened = True
                await r.step(f"Memory A captured; tapping 再生成 (remaining={rem})")
                await r.tap(reroll_btn, "open memory 再生成 confirmation")
                continue

            modal_wait_streak += 1
            if modal_wait_streak >= 8:
                raise Failed("timed out waiting for 再生成 confirmation modal after tapping 再生成")
            await r.step(f"waiting for 再生成 confirmation modal ({modal_wait_streak}/8)")
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue

        if tap_el := _find_tap_advance(v):
            await _guarded_tap(r, v, tap_el, "advance memory reveal")
            continue

        r.tapped_at = v.ts
        await asyncio.sleep(0.7)

    raise Failed("produce-memory reroll exceeded step budget")


def _find_choice_option(v: View, target_label: str) -> El | None:
    target_clean = _clean(target_label)
    cands = [
        e for e in v.elements
        if e.kind in ("button", "text") and e.state != "dim" and target_clean in _clean(e.text)
    ]
    if not cands:
        return None
    cands.sort(key=lambda e: (e.kind != "button", len(_clean(e.text))))
    return cands[0]


async def _run_choose(r: Run, pick: str) -> str:
    from gk.agent.actions import Failed

    chosen_tab_tapped = False
    confirmed_choice = False
    left_memory_detail = False

    for _ in range(70):
        v = await r.scene(what="memory choice / completion flow")
        if _is_loading_or_waiting(v):
            r.tapped_at = v.ts
            await asyncio.sleep(0.7)
            continue

        if _is_daily_reset_or_title(v):
            home_v = await _safe_home(r)
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is None and plain_btn is not None:
                return f"returned cleanly to Home ({plain_btn.text!r})"
            v = await _resume_from_home(r, home_v)
            continue

        if v.is_home and left_memory_detail:
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(v)
            if active_btn is not None:
                raise Failed(f"returned to Home, but プロデュース中 still active ({active_btn.text!r})")
            if plain_btn is None:
                raise Failed(f"on Home without プロデュース button ({v.name})")
            return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"

        report = produce_guard.classify_danger(v)
        if report.dangerous:
            raise produce_guard.GuardBlocked(
                f"produce-memory choose aborted on danger ({', '.join(report.categories)}): {report.screen_summary}",
                category=report.categories[0] if report.categories else "danger",
                report=report,
            )

        if has_reroll_comparison(v):
            if pick == "current":
                raise Failed("on memory selection comparison screen; pass pick=before or pick=after")

            # Case A: Live carousel screen (`獲得するメモリーを選択してください` / `再生成1回目` + `<` `>` + `決定`).
            if (anchor := _reroll_carousel_anchor(v)) is not None or "獲得するメモリーを選択" in _compact(v):
                confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
                if confirm_btn is None and hasattr(r, "frame") and not v.dialog:
                    if box := contest.orange_button(await r.frame()):
                        confirm_btn = El("button", box, "決定", "primary")
                if anchor is not None and hasattr(r, "frame"):
                    side = _carousel_selected_side(await r.frame(), anchor)
                    if side is not None and side != pick:
                        arrow = _carousel_arrow_target(v, anchor, pick)
                        await _guarded_tap(r, v, arrow, f"switch memory carousel from {side} to {pick}")
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.5)
                        continue
                    if side is None and not chosen_tab_tapped and pick == "before":
                        arrow = _carousel_arrow_target(v, anchor, "before")
                        await _guarded_tap(r, v, arrow, "switch memory carousel to before")
                        chosen_tab_tapped = True
                        await asyncio.sleep(0.5)
                        continue
                if confirm_btn is None:
                    raise Failed("could not find 決定 button on memory comparison screen")
                await r.step(f"verified {pick} memory selected on carousel; tapping 「{confirm_btn.text}」")
                await _guarded_tap(r, v, confirm_btn, f"confirm {pick} memory choice")
                confirmed_choice = True
                continue

            # Case B: Tabbed `再生成前` / `再生成後` comparison screen.
            target_text = "再生成前" if pick == "before" else "再生成後"
            target_el = _find_choice_option(v, target_text)
            if target_el is None:
                raise Failed(f"could not locate {target_text!r} on comparison screen")

            confirm_btn = _find_button(v, ("このメモリーにする", "選択する", "決定する", "決定", "次へ"))
            if v.dialog and confirm_btn is not None:
                await _guarded_tap(r, v, confirm_btn, f"confirm {target_text} choice")
                confirmed_choice = True
                continue
            if not chosen_tab_tapped or target_el.state != "selected":
                await _guarded_tap(r, v, target_el, f"select {target_text}")
                chosen_tab_tapped = True
                await asyncio.sleep(0.5)
                continue
            if confirm_btn is not None:
                await _guarded_tap(r, v, confirm_btn, f"confirm {target_text}")
                confirmed_choice = True
                continue
            raise Failed(f"could not find confirm/次へ button for {target_text} on comparison screen")

        if v.dialog and confirmed_choice:
            await _dump_scene_and_frame(r, v, "choose_confirm")
            # Confirm ONLY a clean choice confirmation dialog with zero jewel/money/destructive cues.
            comp = _compact(v)
            if any(tok in comp for tok in _HARD_FORBIDDEN_REROLL_TOKENS) or _PRICE_RE.search(_joined(v)):
                if cbtn := _find_cancel_button(v):
                    await _guarded_tap(r, v, cbtn, "cancel unsafe choose modal", allow_cancel=True)
                raise Failed(f"aborted choose modal due to forbidden/spend cue: {_joined(v)[:140]!r}")
            dlg_confirm = _find_button(v, ("決定", "決定する", "選択する", "OK", "はい"))
            if dlg_confirm is not None and any(tok in comp for tok in ("獲得", "選択", "メモリー")):
                await r.step(f"verified memory selection modal: {_joined(v)[:120]}")
                await r.tap(dlg_confirm, f"confirm {pick} memory selection modal")
                continue
            raise Failed(f"unexpected modal during choose: {v.dialog.text!r}")

        if is_generated_memory_detail(v):
            if pick == "before" and not confirmed_choice:
                raise Failed("requested pick=before, but no 再生成前/再生成後 comparison screen is visible")
            next_btn = await _next_button(r, v)
            if next_btn is None:
                raise Failed(f"could not find 次へ on generated memory detail ({v.name})")
            await _guarded_tap(r, v, next_btn, f"confirm {pick} memory and continue")
            left_memory_detail = True
            continue

        if tap_el := _find_tap_advance(v):
            await _guarded_tap(r, v, tap_el, "advance post-memory screen")
            continue

        if is_post_memory_completion(v):
            left_memory_detail = True
            home_v = await _safe_home(r)
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is not None:
                raise Failed(f"returned to Home, but プロデュース中 still active ({active_btn.text!r})")
            if plain_btn is None:
                raise Failed(f"on Home without プロデュース button ({home_v.name})")
            return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"

        if left_memory_detail:
            home_v = await _safe_home(r)
            from gk.agent.produce import _find_home_produce_controls
            active_btn, plain_btn = _find_home_produce_controls(home_v)
            if active_btn is None and plain_btn is not None:
                return f"finished produce-memory ({pick}); Home verified ({plain_btn.text!r})"

        r.tapped_at = v.ts
        await asyncio.sleep(0.7)

    raise Failed("produce-memory choose exceeded step budget")


async def produce_memory(r: Run) -> str:
    """Guarded memory photo selection, optional 再生成 reroll, and completion to Home."""
    mode = str(r.args.get("mode", "reroll"))
    pick = str(r.args.get("pick", "current"))
    try:
        photo_index = max(1, int(str(r.args.get("photo_index", "6"))))
    except ValueError:
        photo_index = 6

    if mode == "reroll":
        return await _run_reroll(r, photo_index=photo_index)
    if mode == "choose":
        return await _run_choose(r, pick=pick)
    raise ValueError(f"unsupported produce-memory mode {mode!r}")
