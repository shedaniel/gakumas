"""Single-use authorization for a verified Legend final. Ordinary retry taps remain forbidden."""
from __future__ import annotations

import asyncio
from collections import Counter
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time

from gk.agent import pile_scan, road
from gk.agent.produce_guard import GuardBlocked
from gk.agent.scene import View, norm
from gk.config import runs_dir
from gk.exam import _rust, produce_master, resolve, sim

FREE = "本日あと1回無料"
_FREE_PAYMENT = {"currency": "free", "amount": 0, "display": FREE}
# POLICY[RETRY-01] Non-zero opportunity cost (in Eval points) for consuming a scarce
# non-free retry ticket (`再挑戦チケット` / `あと[1-9]回`) vs an expiring daily free retry
# (`本日あと1回無料`, cost 0.0).
TICKET_OPPORTUNITY_COST = 600.0
FAILED_EXIT_FREE_RETRY_REASON_PREFIX = "verified free final retry on 再挑戦確認"
BLOCK = ("ガシャ", "ガチャ", "購入", "不足", "チャージ", "補充", "ショップ", "交換", "ジュエル",
         "マニー", "コイン", "有償", "無償", "課金", "AP", "回復する", "同じ編成", "中間試験", "レッスン終了",
         "アイドルへの道", "一覧に戻る", "あきらめる", "リタイア", "￥", "¥", "あと0回")
_JPY_PRICE_RE = re.compile(r"(?:[0-9][0-9,]*\s*円|^円$|円(?:/|税込|税抜|相当))")
TICKET_LINE = re.compile(r"再挑戦チケット(?:を)?(?:[x×]1|1枚)(?:消費(?:して再挑戦しますか[?]?)?)?[?。]?")
TICKET_BALANCE = re.compile(r"(?:所持(?:数|枚数)?[:：]?|所持チケット[:：]?)([0-9]+)枚?")
RETRY_REMAINING = re.compile(r"^あと[1-9]回$")
_REMAINING_RATIO = re.compile(r"^([1-9])/[1-9]$")
_ZERO_REMAINING_RATIO = re.compile(r"^0/[0-9]+$")
_MULTI_TICKET = re.compile(r"(?:[x×](?:[2-9]|[1-9][0-9]+)|(?:[2-9]|[1-9][0-9]+)枚)")
_CANCEL_LABELS = frozenset(("キャンセル", "×キャンセル", "Xキャンセル", "メキャンセル"))
_CONFIRM_LABELS = frozenset(("再挑戦", "決定", "はい", "OK"))
_MODAL_PROMPTS = (
    "再挑戦しますか",
    "最終試験を再挑戦しますか",
    "最終試験に再挑戦しますか",
)


def _texts(view):
    return [norm(e.text) for e in view.elements if e.text]


def _has_blocked_text(labels: list[str]) -> bool:
    """True when any blocked word or JPY currency price appears in `labels`, ignoring
    stamina-advice `'体力不足'` within an element so it does not false-trigger the `'不足'`
    guard, and requiring currency context for `'円'` so proper nouns like `'高円寺レイ'`
    do not false-trigger the real-money guard."""
    joined = "".join(t.replace("体力不足", "") for t in labels)
    return any(word in joined for word in BLOCK) or any(_JPY_PRICE_RE.search(t) for t in labels)


def modal_payment_matches(prev_pay: dict | None, payment: dict | None) -> bool:
    """True when a verified non-free confirmation modal payment matches the reserved request."""
    if not prev_pay or not payment:
        return False
    prev_cur = prev_pay.get("currency")
    cur = payment.get("currency")
    cur_ok = (
        cur == prev_cur
        or (prev_cur == "retry_allowance" and cur == "item-produce_continue-1")
    )
    return (
        cur_ok
        and prev_pay.get("amount") == 1
        and payment.get("amount") == 1
        and (prev_pay.get("balance") is None or payment.get("balance") == prev_pay.get("balance"))
    )


def _ticket_confirm_dialog(view: View):
    """Verify a non-free `再挑戦確認` confirmation modal (ticket or remaining-retry count)
    with zero jewel/blocked words inside the modal. Returns `(confirm_button, payment_dict)` or `None`."""
    all_labels = _texts(view)
    headers = [e for e in view.elements if norm(e.text) == "再挑戦確認"]
    if len(headers) != 1:
        return None
    header = headers[0]
    if any("再挑戦が可能ですが本当に終了しますか" in t for t in all_labels):
        return None
    if any("終了" in norm(e.text) for e in view.all("button")):
        return None
    cancels = [e for e in view.all("button") if norm(e.text) in _CANCEL_LABELS and e.state == "secondary"]
    confirms = [e for e in view.all("button") if norm(e.text) in _CONFIRM_LABELS and e.state in ("primary", "secondary")]
    if len(cancels) != 1 or len(confirms) != 1:
        return None
    cancel, confirm = cancels[0], confirms[0]
    if (not header.centre[1] < confirm.centre[1]
            or not cancel.centre[0] < confirm.centre[0]
            or abs(cancel.centre[1] - confirm.centre[1]) > max(confirm.box[3], cancel.box[3], 0.06)):
        return None
    modal_els = [e for e in view.elements if e.text and e.centre[1] >= header.box[1] - 0.01]
    modal_labels = [norm(e.text) for e in modal_els]
    if _has_blocked_text(modal_labels):
        return None
    if any(_ZERO_REMAINING_RATIO.fullmatch(t) for t in modal_labels):
        return None
    if any("無料" in t for t in modal_labels):
        return None
    if any(_MULTI_TICKET.search(t) for t in modal_labels):
        return None

    # 1. Compact single-ticket confirmation modal (e.g. `再挑戦チケットを1枚消費して再挑戦しますか?`).
    ticket = [t for t in modal_labels if "チケット" in t or "消費" in t]
    proof = [t for t in ticket if TICKET_LINE.fullmatch(t)]
    if len(proof) == 1 and all(t == proof[0] or TICKET_BALANCE.fullmatch(t) for t in ticket):
        balances = [int(m[1]) for t in modal_labels if (m := TICKET_BALANCE.fullmatch(t))]
        if any(t.startswith("所持") and not TICKET_BALANCE.fullmatch(t) for t in modal_labels):
            return None
        if len(balances) > 1 or balances == [0]:
            return None
        return confirm, {
            "currency": "item-produce_continue-1",
            "amount": 1,
            "display": proof[0],
            "balance": balances[0] if balances else None,
        }

    # 2. Full in-game `再挑戦確認` ticket confirmation modal (without `本日あと1回無料`).
    joined_modal = "".join(modal_labels)
    has_prompt = any(p in joined_modal for p in _MODAL_PROMPTS)
    if "再挑戦チケット" in modal_labels and has_prompt:
        if "残り再挑戦回数" in modal_labels and not any(_REMAINING_RATIO.fullmatch(t) for t in modal_labels):
            return None
        balances = [int(m[1]) for t in modal_labels if (m := TICKET_BALANCE.fullmatch(t))]
        if len(balances) > 1 or balances == [0]:
            return None
        inv_hits = [e for e in modal_els if norm(e.text) == "所持"]
        row_balance = None
        if len(inv_hits) == 1:
            inv = inv_hits[0]
            nums = sorted(
                [
                    e for e in modal_els
                    if e.centre[0] > inv.centre[0]
                    and abs(e.centre[1] - inv.centre[1]) <= max(inv.box[3] * 1.5, 0.04)
                    and norm(e.text).isdigit()
                ],
                key=lambda e: e.centre[0],
            )
            if len(nums) > 2:
                return None
            if nums:
                before = int(norm(nums[0].text))
                if before == 0:
                    return None
                if len(nums) == 2:
                    after = int(norm(nums[1].text))
                    if before - after != 1:
                        return None
                row_balance = before
        return confirm, {
            "currency": "item-produce_continue-1",
            "amount": 1,
            "display": "再挑戦チケット",
            "balance": row_balance if row_balance is not None else (balances[0] if balances else None),
        }

    # 3. Non-ticket remaining-count confirmation modal (`あと[1-9]回` or `[1-9]/[1-9]`, zero blocked words).
    if not ticket and has_prompt:
        rem = [t for t in modal_labels if RETRY_REMAINING.fullmatch(t) or _REMAINING_RATIO.fullmatch(t)]
        if len(rem) == 1:
            return confirm, {"currency": "retry_allowance", "amount": 1, "display": rem[0]}
    return None


def _payment(view):
    from gk.agent.review_resume import free_dialog
    if free_dialog(view):
        return dict(_FREE_PAYMENT)
    labels = _texts(view)
    if "再挑戦確認" in labels and not any("再挑戦が可能ですが本当に終了しますか" in t for t in labels):
        verified = _ticket_confirm_dialog(view)
        return verified[1] if verified else None
    if _has_blocked_text(labels):
        return None
    ticket = [t for t in labels if "チケット" in t or "消費" in t or "無料" in t]
    if ticket == [FREE]:
        return dict(_FREE_PAYMENT)
    if ticket:
        proof = [t for t in ticket if TICKET_LINE.fullmatch(t)]
        if len(proof) != 1 or any(t != proof[0] and not TICKET_BALANCE.fullmatch(t) for t in ticket):
            return None
        balances = [int(m[1]) for t in labels if (m := TICKET_BALANCE.fullmatch(t))]
        if any(t.startswith("所持") and not TICKET_BALANCE.fullmatch(t) for t in labels):
            return None
        if len(balances) > 1 or balances == [0]:
            return None
        return {"currency": "item-produce_continue-1", "amount": 1, "display": proof[0],
                "balance": balances[0] if balances else None}
    if view.dialog or any("確認" in t or "終了" in t for t in labels):
        return None
    badge = _attached_remaining_badge(view)
    if badge is not None:
        return {"currency": "retry_allowance", "amount": 1, "display": norm(badge.text)}
    return None


def _attached_remaining_badge(view: View):
    """Return the unique `あと[1-9]回` element only when it is attached directly above
    the unique enabled `再挑戦` button on an unmodalized ranking screen."""
    remaining = [e for e in view.elements if e.text and RETRY_REMAINING.fullmatch(norm(e.text))]
    if len(remaining) != 1:
        return None
    btn = _control(view, False)
    if btn is None:
        return None
    badge = remaining[0]
    bx, by, bw, bh = btn.box
    rx, ry, rw, rh = badge.box
    x_tol = max(bw * 0.25, 0.05)
    horiz_ok = (rx <= bx + bw + x_tol) and (rx + rw >= bx - x_tol)
    dy = btn.centre[1] - badge.centre[1]
    vert_ok = 0.0 < dy <= max(bh * 2.5, 0.12)
    return badge if (horiz_ok and vert_ok) else None


def _is_merged_retry_jitter(view: View) -> bool:
    """True when an unmodalized ranking frame has no cleanly separated retry button+payment,
    zero blocked/modal words, and an element merging `再挑戦` with neighboring text
    (e.g. `6th あと3回 再挑戦` from contour fusion over the dark 6th-place card)."""
    labels = _texts(view)
    if (view.dialog or _has_blocked_text(labels)
            or any("確認" in t or "終了" in t for t in labels)):
        return False
    if _control(view, False) is not None and _payment(view) is not None:
        return False
    return any("再挑戦" in t and t != "再挑戦" for t in labels)


async def _reread_unmodal_retry(r, guard, view: View, *, max_attempts: int = 4, timeout: float = 4.0) -> View:
    """Re-read fresh scenes when transient perception contour-fusion merges `再挑戦`
    with neighboring ranking text. Strictly fail-closed: stops immediately on any
    dangerous/blocked frame and never relaxes button or payment verification."""
    if (_control(view, False) is not None and _payment(view) is not None
            or r is None or not hasattr(r, "scene")
            or guard.classify(view).dangerous or not _is_merged_retry_jitter(view)):
        return view
    cur = view
    for _ in range(max_attempts):
        try:
            nxt = await r.scene(
                lambda v, prev_ts=cur.ts: v.ts > prev_ts,
                what="reread ranking retry button and payment",
                timeout=timeout,
            )
        except (TimeoutError, asyncio.TimeoutError):
            break
        if nxt is None or nxt.ts <= cur.ts:
            break
        cur = nxt
        if guard.classify(cur).dangerous:
            return cur
        if _control(cur, False) is not None and _payment(cur) is not None:
            return cur
        if not _is_merged_retry_jitter(cur):
            break
    return cur


def _control(view, modal):
    from gk.agent.review_resume import free_dialog
    if modal:
        if verified := free_dialog(view):
            return verified[0]
        if verified := _ticket_confirm_dialog(view):
            return verified[0]
        return None
    labels = _texts(view)
    if view.dialog or any("確認" in t or "終了" in t for t in labels):
        return None
    buttons = [e for e in view.all("button") if norm(e.text) == "再挑戦"]
    return buttons[0] if len(buttons) == 1 and buttons[0].state in ("primary", "secondary") else None


def is_failed_exit_modal(view: View) -> bool:
    """Return True when `view` is the failed-exit `再挑戦確認` modal
    (`再挑戦が可能ですが本当に終了しますか?` over a non-passing exam)."""
    if view.dialog:
        return False
    labels = _texts(view)
    return (
        "再挑戦確認" in labels
        and any("再挑戦が可能ですが本当に終了しますか" in t for t in labels)
        and "合格" not in labels
    )


def failed_exit_free_modal(view: View):
    """Verify the failed-exit `再挑戦確認` modal when a FREE daily retry (`本日あと1回無料`)
    is unambiguously shown with zero blocked/jewel/ticket words. Returns the unique footer
    `再挑戦` button element, or None."""
    if not is_failed_exit_modal(view):
        return None
    labels = _texts(view)
    if _has_blocked_text(labels):
        return None
    payment = _payment(view)
    if payment != _FREE_PAYMENT:
        return None
    buttons = [
        e for e in view.all("button")
        if norm(e.text) == "再挑戦"
        and e.state in ("primary", "secondary")
        and e.centre[1] >= 0.75
        and e.centre[0] >= 0.50
    ]
    return buttons[0] if len(buttons) == 1 else None


def retries_used(root, state) -> int:
    """Count final retries already used for this produce (in-memory counter + durable claim)."""
    count = int(getattr(state, "final_retries_used", 0) or 0) if state is not None else 0
    origin = getattr(state, "campaign_origin", None) if state is not None else None
    if root is not None and origin and _claim_path(root, origin).exists():
        count = max(count, 1)
    return count


def _bound_failed_observation(observation: dict, trace_score: int | None = None) -> dict:
    """Bound a clipped `不合格` observation (`rank >= 4` and `score is None`) using the
    minimum visible rival score and, when available from the verified final battle trace,
    the trace's recorded final score so `current_score_bound` never inflates to 3rd place."""
    obs = dict(observation)
    rank = obs.get("rank")
    if rank is None or rank < 4 or obs.get("score") is not None:
        return obs
    rivals = obs.get("rivals") or []
    if not (3 <= len(rivals) <= 5) or any(not isinstance(r, int) or r < 0 for r in rivals):
        return obs
    lowest_rival = min(rivals)
    used_trace = False
    if isinstance(trace_score, int) and not isinstance(trace_score, bool) and trace_score >= 0:
        if trace_score <= lowest_rival:
            obs["rank"] = max(rank, min(6, 1 + len(rivals)))
            obs["score_max"] = min(lowest_rival, trace_score)
            used_trace = True
        else:
            inferred_rank = 1 + sum(1 for r in rivals if r >= trace_score)
            if inferred_rank >= 4:
                obs["rank"] = max(rank, min(6, inferred_rank))
                obs["score_max"] = trace_score
                used_trace = True
    if not used_trace:
        obs["rank"] = max(rank, min(6, 1 + len(rivals)))
        prev_max = obs.get("score_max")
        obs["score_max"] = min(prev_max, lowest_rival) if isinstance(prev_max, int) else lowest_rival
    return obs


def _sixth_below_rivals(view, names, log, rivals):
    """A clipped score has a tighter ceiling only below five distinct, ordered score rows."""
    if len(names) != 1 or len(rivals) != 5 or view.dialog:
        return False
    scores = sorted(((e.centre[1], e.box[3], int(m[1].replace(",", "")))
                     for e in view.elements if (m := road.PT.search(norm(e.text)))), key=lambda x:x[0])
    if len(scores) != 5 or [score for _, _, score in scores] != rivals:
        return False
    if any(y2-y1 <= 0 or y2-y1 <= (h1+h2)/2 - 0.01 for (y1,h1,_),(y2,h2,_) in zip(scores,scores[1:])):
        return False
    last_y, height, _ = scores[-1]
    if any(e.centre[1]-last_y <= (height+e.box[3])/2 for e in (log, names[0])):
        return False
    places = set()
    for e in view.elements:
        for matched in re.finditer(r"(?<![0-9a-z])([1-6])(?:st|nd|rd|th|位)(?![a-z])", norm(e.text).lower()):
            rank = int(matched[1])
            if rank == 6:
                if abs(e.centre[1]-log.centre[1]) > max(e.box[3],log.box[3]):
                    return False
            else:
                y, h, _ = scores[rank-1]
                if abs(e.centre[1]-y) > (h+e.box[3])/2:
                    return False
            places.add(rank)
    return {1, 5}.issubset(places)


_LOG_ROW = re.compile(r"(?:^|\s|pt)ログ(?=$|\s)", re.IGNORECASE)
_LOG_BEFORE_SCORE = re.compile(r"ログ[0-9]")
_ORDINAL_RE = re.compile(r"(?<![0-9a-z])(1st|2nd|3rd|4th|5th)(?![a-z])", re.IGNORECASE)
_ORDINAL_SUFFIX = {1: "st", 2: "nd", 3: "rd", 4: "th", 5: "th"}
_ORDINAL_SUFFIX_RE = {
    1: re.compile(r"(?<![0-9a-z])st(?![a-z])", re.IGNORECASE),
    2: re.compile(r"(?<![0-9a-z])z?nd(?![a-z])", re.IGNORECASE),
    3: re.compile(r"(?<![0-9a-z])rd(?![a-z])", re.IGNORECASE),
    4: re.compile(r"(?<![0-9a-z])th(?![a-z])", re.IGNORECASE),
    5: re.compile(r"(?<![0-9a-z])th(?![a-z])", re.IGNORECASE),
}
_WREATH_RE = re.compile(r"^([1-6])?位$")


def _row_has_ordinal_suffix(row_els, rank: int) -> bool:
    pat = _ORDINAL_SUFFIX_RE.get(rank)
    return bool(pat and any(pat.search(norm(e.text)) for e in row_els))


def _log_elements(view: View):
    out = []
    for e in view.elements:
        raw = (e.text or "").strip()
        nt = norm(raw)
        if (
            _LOG_ROW.search(nt)
            or _LOG_ROW.search(raw)
            or (road.PT.search(nt) and (nt.endswith("ログ") or _LOG_BEFORE_SCORE.search(nt)))
        ):
            out.append(e)
    return out


def _row_ordinal_ranks(view: View, log_el) -> set[int]:
    ranks: set[int] = set()
    for e in view.elements:
        if abs(e.centre[1] - log_el.centre[1]) <= max(e.box[3], log_el.box[3]) / 2:
            for m in _ORDINAL_RE.finditer(norm(e.text)):
                ranks.add(int(m.group(1)[0]))
    return ranks


def _top_laurel_badges(view: View) -> list[re.Match[str]]:
    pt_tops = [e.box[1] for e in view.elements if road.PT.search(norm(e.text))]
    if not pt_tops:
        return []
    first_row_top = min(pt_tops)
    return [m for e in view.elements if e.centre[1] < first_row_top
            and (m := _WREATH_RE.fullmatch(norm(e.text)))]


def _passing_laurel_badge(view: View, rank: int) -> bool:
    if rank not in (1, 2, 3):
        return False
    badges = _top_laurel_badges(view)
    if len(badges) != 1:
        return False
    digit = badges[0].group(1)
    return digit is None or int(digit) == rank


def _passing_ranking_rows_verified(view: View, log_el, rank: int, score: int | None, rivals: list[int]) -> bool:
    """When OCR drops '合格' (and the top-left laurel wreath or the player row's ordinal
    digit), accept a passing 1st–3rd ranking only if all 5 visible rows are vertically
    distinct, monotonically non-increasing in Pt, any detected laurel wreath agrees with
    `rank`, and every row carries its exact ordinal — or, strictly between two exact-ordinal
    rows, either its dropped-digit suffix (such as 'nd'/'Znd' between '1st' and '3rd', with
    strict neighboring score ordering when the player row itself uses a suffix) or at most
    one non-player row with a fully dropped ordinal and strictly descending neighboring Pt."""
    if rank not in (1, 2, 3) or score is None or len(rivals) < 4:
        return False
    if _top_laurel_badges(view) and not _passing_laurel_badge(view, rank):
        return False
    rows = sorted(((e.centre[1], e.box[3], int(m.group(1).replace(",", "")))
                   for e in view.elements if (m := road.PT.search(norm(e.text)))), key=lambda x: x[0])
    if len(rows) != 1 + len(rivals) or len(rows) < 5:
        return False
    if any(y2 - y1 <= (h1 + h2) / 2 for (y1, h1, _), (y2, h2, _) in zip(rows, rows[1:])):
        return False
    if any(p1 < p2 for (_, _, p1), (_, _, p2) in zip(rows, rows[1:])):
        return False
    own_y, own_h, own_pt = rows[rank - 1]
    if own_pt != score or abs(own_y - log_el.centre[1]) > max((own_h + log_el.box[3]) / 2, 0.04):
        return False
    status: list[str] = []
    for k, (row_y, row_h, _) in enumerate(rows, 1):
        row_els = [e for e in view.elements
                   if abs(e.centre[1] - row_y) <= max((row_h + e.box[3]) / 2, 0.04)]
        explicit = {int(m.group(1)[0]) for e in row_els for m in _ORDINAL_RE.finditer(norm(e.text))}
        if explicit:
            if explicit != {k}:
                return False
            status.append("exact")
        elif _row_has_ordinal_suffix(row_els, k):
            status.append("suffix")
        else:
            status.append("missing")
    if status.count("missing") > 1:
        return False
    for idx, kind in enumerate(status):
        if kind == "suffix":
            if idx == 0 or idx == len(status) - 1 or status[idx - 1] != "exact" or status[idx + 1] != "exact":
                return False
            if idx == rank - 1 and not (rows[idx - 1][2] > rows[idx][2] > rows[idx + 1][2]):
                return False
        elif kind == "missing":
            if (idx == 0 or idx == len(status) - 1 or idx == rank - 1
                    or status[idx - 1] != "exact" or status[idx + 1] != "exact"
                    or not (rows[idx - 1][2] > rows[idx][2] > rows[idx + 1][2])):
                return False
    return True


def _primary_next_fallback(view: View):
    """Accept a unique bottom primary '次へ' button below the ranking log row when OCR drops/mangles it (e.g. '次', '7')."""
    if view.dialog:
        return None
    from gk.agent import produce_guard
    if produce_guard.classify_danger(view).dangerous:
        return None
    logs = _log_elements(view)
    if len(logs) != 1:
        return None
    hits = [b for b in view.all("button")
            if norm(b.text) == "次" and b.state == "primary" and b.centre[1] > logs[0].centre[1]]
    if len(hits) == 1:
        return hits[0]
    btn = road.ranking_next_button(view, min_y=max(0.80, logs[0].centre[1]))
    if btn is not None and btn.state == "primary":
        return btn
    return None


def _ranking(view: View, context):
    # Never substitute the mirror score or an off-screen rank. The Rust
    # evaluator can bound a clipped failure from the visible opponents.
    labels = _texts(view)
    logs = _log_elements(view)
    if len(logs) != 1 or not any(context["character"] in t for t in labels):
        return None
    names = [e for e in view.elements if context["character"] in norm(e.text)]
    if not any(abs(e.centre[1] - logs[0].centre[1]) <= max(e.box[3], logs[0].box[3]) for e in names):
        return None
    failed = "不合格" in labels
    score, rivals = road.result_scores(view)
    rank = road.our_rank(view)
    if proof := context.get("passing_trace"):
        marker = {1: "1st", 2: "2nd", 3: "3rd"}.get(rank)
        row_ranks = _row_ordinal_ranks(view, logs[0])
        row_els = [e for e in view.elements
                   if abs(e.centre[1] - logs[0].centre[1]) <= max(e.box[3], logs[0].box[3]) / 2]
        if (failed or proof["result"] != "合格" or rank != proof["rank"] or score != proof["score"]
                or rivals != proof["rivals"] or not marker
                or (row_ranks and row_ranks != {rank})
                or (not row_ranks and not _row_has_ordinal_suffix(row_els, rank))):
            return None
    elif failed != (context["outcome"] == "不合格"):
        return None
    elif failed:
        if "合格" in labels:
            return None
    else:
        row_ranks = _row_ordinal_ranks(view, logs[0])
        if "合格" in labels:
            if row_ranks and row_ranks != {rank}:
                return None
        else:
            # Passing W18 final ranking displays a top-left laurel wreath (`1位`–`3位`,
            # whose stylized digit OCR may drop to `'位'` or drop entirely) instead of `"合格"`.
            # Require unambiguous wreath (when detected) or full 5-row monotonic ordinal
            # corroboration, plus player-row ordinal agreement with score rank (or a dropped-digit
            # suffix like `nd`/`Znd` corroborated by all 5 rows between exact neighbors).
            if not rank or (row_ranks and row_ranks != {rank}):
                return None
            if row_ranks and _top_laurel_badges(view):
                if not _passing_laurel_badge(view, rank):
                    return None
            elif not _passing_ranking_rows_verified(view, logs[0], rank, score, rivals):
                return None
    if not 3 <= len(rivals) <= 5 or not any("1st" in t.lower() or "1位" in t for t in labels):
        return None
    if score is None and failed:
        rank = 6 if _sixth_below_rivals(view, names, logs[0], rivals) else 4
    if not rank or (rank > 3) != failed:
        return None
    obs = {"score": score, "rank": rank, "rivals": rivals, "semantics": "last",
           "pre_final_stats": context["stats"], **context.get("earlier", {})}
    if score is None and failed and context.get("trace_score") is not None:
        obs = _bound_failed_observation(obs, trace_score=context.get("trace_score"))
    return obs


def remember_midterm(state, view):
    spec = state.last_battle_spec or {}
    if not state.campaign_origin or state.week != state.midterm_week:
        return
    if spec and (spec.get("kind") != "midterm" or spec.get("week") != state.midterm_week):
        return
    info = produce_master.idol_plan(state.idol)
    if not info or state.idol not in (info.id, info.full_name):
        return
    observation = _ranking(view, {"character": norm(info.character_name), "outcome": "合格", "stats": []})
    if not observation and not view.dialog and "不合格" not in _texts(view):
        # A passing ranking may display only the placement and the character name.
        score, others = road.result_scores(view)
        rank = road.our_rank(view)
        log = view.find("ログ")
        if (score and rank and rank <= 3 and len(others) >= 3 and log
                and any(norm(info.character_name) in norm(e.text)
                        and abs(e.centre[1]-log.centre[1]) < max(e.box[3], log.box[3]) for e in view.elements)
                and any("1st" in norm(e.text).lower() for e in view.elements)):
            observation = {"rank": rank, "score": score}
    if observation and observation["score"] is not None and observation["rank"] <= 3:
        state.midterm_result = {"midterm_score": observation["score"], "midterm_rank": observation["rank"]}


def summarize(decision, rank, payment=None):
    scenarios = decision.get("scenarios") or []
    def rates(key):
        values = [s.get(key) for s in scenarios]
        if not values or any(v is None for v in values):
            return None
        return [min(values), max(values)]
    odds = rates("ss_plus_probability") if decision.get("midterm_included") else None
    sss_odds = rates("sss_probability") if decision.get("midterm_included") else None
    risk = rates("worse_probability")
    decision["ss_plus_range"] = odds
    decision["sss_range"] = sss_odds
    decision["worse_range"] = risk
    # POLICY[RETRY-03] User directive: no SS+/SSS retention floor vetoes.
    # Approve any verified non-jewel retry (free daily or 1 ticket, capped at 1 retry
    # per produce via _claim_path) whenever expectedly better (lower_gain > 0 in
    # _positive(decision)), regardless of current_evaluation or ss_plus/sss_probability.
    def show(pair):
        if not pair:
            return "unavailable"
        return f"{pair[0]:.0%}" if pair[0] == pair[1] else f"{pair[0]:.0%}–{pair[1]:.0%}"
    sss_part = f" · SSS {show(sss_odds)}" if sss_odds else ""
    return f"{decision['reason']} · SS+ {show(odds)}{sss_part} · worse {show(risk)}"


def capture(state, stage, result, started):
    """Retain the original complete exam setup only for this active controller and exact card."""
    state.retry_context = None
    state._retry_roster = None
    spec = state.last_battle_spec or {}
    if (not state.campaign_origin or state.dry_run or state.scenario != "初" or state.difficulty != "legend"
            or state.week not in (state.total_weeks - 1, state.total_weeks) or state.post_produce
            or spec.get("kind") != "final" or spec.get("week") != state.total_weeks
            or spec.get("turns") != 12 or state.total_weeks != 18 or not isinstance(stage, dict)
            or stage.get("stage_key") != "produce-final" or stage.get("is_lesson")
            or stage.get("from_turn") != 1 or not stage.get("deck") or not stage.get("rules")
            or not isinstance(stage.get("drinks"), list) or len(stage.get("turns", [])) != 12
            or not all(0 < (stage.get("mults") or {}).get(k, 0) for k in ("vo", "da", "vi"))
            or any(t not in ("vo", "da", "vi") for t in stage["turns"])
            or not stage.get("stamina") or not started <= float(stage.get("saved") or 0) <= time.time()
            or result.get("is_lesson") is not False or result.get("outcome") not in ("合格", "不合格")):
        return
    info = produce_master.idol_plan(state.idol)
    if not info or state.idol not in (info.id, info.full_name) or stage.get("idol") not in (info.id, info.full_name):
        return
    if (info.plan != state.plan or state.stats == {"vo": 100, "da": 100, "vi": 100}
            or any(not 0 < state.stats.get(k, 0) <= 3000 for k in ("vo", "da", "vi"))):
        return
    cfg = dict(copy.deepcopy(stage), exam_kind="final", week=state.total_weeks, plan=state.plan,
               max_stamina=max(stage["stamina"], state.max_stamina))
    from gk.agent.produce import _attach_loadout_battle_policy
    _attach_loadout_battle_policy(cfg, state)
    missing = []
    for name in cfg["drinks"]:
        drink = sim.load_drinks().get(resolve.rules_canonical("drink", name) or name)
        if not drink or not drink.parsed or road._unsupported_pile_drink(drink):
            missing.append(name)
    restriction = None
    if missing:
        restriction = "unsupported drink or pile choice: " + ", ".join(missing)
    elif cfg["rules"].get("custom_instances") and not getattr(_rust.load(), "CUSTOM_INSTANCES", False):
        restriction = "extension lacks per-copy training"
    elif cfg["rules"].get("partial"):
        restriction = "incomplete final rules"
    elif cfg.get("deck_read") and not pile_scan.verified_opening_read(cfg["deck_read"], cfg.get("deck")):
        restriction = "incomplete opening deck scan"
    # The compiled opening rules already include the Challenge passives.
    cfg.pop("challenge_items", None)
    cfg.pop("challenge_triggers", None)
    earlier = dict(state.midterm_result or {})
    if state.challenge_items() and state.challenge_triggers:
        earlier["rival_mult"] = state.rival_mult()
    if not restriction and cfg.get("deck_read"):
        state._retry_roster = (state.campaign_origin, state.idol, cfg)
    trace_score = None
    if result.get("outcome") == "不合格":
        raw_score = result.get("score")
        if raw_score is None:
            raw_score = result.get("mirror")
        if (isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool)
                and math.isfinite(raw_score) and raw_score >= 0):
            trace_score = round(raw_score)
    state.retry_context = {"config": cfg, "restriction": restriction, "outcome": result["outcome"], "character": norm(info.character_name),
                           "stats": [state.stats[k] for k in ("vo", "da", "vi")], "origin": state.campaign_origin,
                           "finished": time.time(), "idol": state.idol, "earlier": earlier,
                           **({"trace_score": trace_score} if trace_score is not None else {})}


def payment_opportunity_cost(payment: dict | None) -> float:
    """Return the opportunity cost (in Eval points) for `payment`: 0.0 for the
    expiring daily free retry (`本日あと1回無料`), `TICKET_OPPORTUNITY_COST` for a
    verified single-ticket or remaining-allowance retry."""
    if not isinstance(payment, dict):
        return 0.0
    if payment.get("currency") == "free" and payment.get("amount") == 0:
        return 0.0
    if payment.get("amount") == 1:
        return TICKET_OPPORTUNITY_COST
    return 0.0


def _with_opportunity_cost(observation: dict, payment: dict | None) -> dict:
    obs = dict(observation)
    cost = payment_opportunity_cost(payment)
    if cost > 0.0:
        obs["opportunity_cost"] = cost
    else:
        obs.pop("opportunity_cost", None)
    return obs


# POLICY[RETRY-01] Price replacement using a fixed 24-deal sample.
def _evaluate(context, observation):
    bounded = _bound_failed_observation(observation, trace_score=context.get("trace_score"))
    model = _rust.resolve_policy_model(None, all_plans=True)
    return _rust.load().produce_final_retry(
        _rust.library(), json.dumps(context["config"], ensure_ascii=False),
        json.dumps(bounded, ensure_ascii=False), deals=24, workers=4,
        model=model, master=produce_master._rust_master())


def _claim_path(root, origin):
    return Path(root) / "produce" / "retries" / (hashlib.sha256(origin.encode()).hexdigest() + ".json")


def _positive(decision):
    return (decision.get("retry") is True and decision.get("semantics") == "last"
            and all(isinstance(decision.get(k), (float, int)) and math.isfinite(decision[k]) and decision[k] > 0
                    for k in ("delta", "lower_gain")))


async def plan_failed_exit_free_retry(root, state, guard, view, report) -> bool:
    """When on the failed-exit `再挑戦確認` modal with a verified FREE daily retry
    (`本日あと1回無料`, `amount == 0`, zero blocked/jewel tokens) and zero retries used
    (`POLICY[RETRY-03]`), re-evaluate on the repaired clipped-score bound and plan
    tapping `再挑戦` iff `lower_gain > 0`. Strictly fail-closed."""
    if (state is None or state.dry_run or state.scenario != "初" or state.difficulty != "legend"
            or state.week != state.total_weeks or (state.last_battle_spec or {}).get("kind") != "final"):
        return False
    if retries_used(root, state) >= 1:
        return False
    if guard.classify(view).dangerous:
        return False
    btn = failed_exit_free_modal(view)
    if btn is None:
        return False
    payment = _payment(view)
    if payment != _FREE_PAYMENT:
        return False
    ctx = state.retry_context
    obs = None
    if ctx and not ctx.get("restriction"):
        obs = ctx.get("observation")
        if not obs:
            for row in reversed(list(state.prior_history) + list(state.history)):
                prior_obs = (row.get("final_retry") or {}).get("observed")
                if isinstance(prior_obs, dict) and prior_obs.get("rivals") and prior_obs.get("pre_final_stats"):
                    obs = dict(prior_obs)
                    break
    elif root is not None:
        from gk.agent import review_resume
        ctx, obs = review_resume.recover_failed_exit_context(root, state)
    if not ctx or ctx.get("restriction") or not obs or (obs.get("rank") or 0) < 4:
        return False
    bounded_obs = _bound_failed_observation(obs, trace_score=ctx.get("trace_score"))
    eval_obs = _with_opportunity_cost(bounded_obs, payment)
    try:
        decision = await asyncio.to_thread(_evaluate, ctx, eval_obs)
    except (ValueError, RuntimeError, AttributeError, TypeError, OSError):
        return False
    summary = summarize(decision, bounded_obs["rank"], payment=payment)
    if not _positive(decision):
        return False
    report["retry_review"] = {
        "payment": payment,
        "forecast": decision,
        "observed": bounded_obs,
        "summary": summary,
    }
    report["recommendation"] = {
        "action": "retry_final",
        "modal": "再挑戦確認",
        "reason": summary,
        "payment": payment,
    }
    report["planned_tap"] = {
        "label": btn.text,
        "point": list(btn.centre),
        "reason": f"{FAILED_EXIT_FREE_RETRY_REASON_PREFIX} ({summary})",
        "final_retry": True,
    }
    report.pop("target_unreadable", None)
    state.post_produce = False
    state.retry_context = dict(
        ctx,
        observation=bounded_obs,
        decision=decision,
        payment=payment,
        summary=summary,
        phase="request",
        failed_exit_modal=True,
        verified=view.ts,
    )
    return True


def _farm_payment_blocked(state, payment):
    return (getattr(state, "run_mode", "normal") == "farm"
            and payment != _FREE_PAYMENT)


async def review(r, root, state, guard, view, report):
    """Return the fresh frame for a checked retry. Unrelated steps use the ordinary planner."""
    ctx = state.retry_context
    if not ctx or state.dry_run:
        return view
    modal = ctx.get("pending_ticket", False)
    failed_exit = bool(ctx.get("failed_exit_modal") and not modal)
    labels = _texts(view)
    if failed_exit:
        if report["screen"] != "setup_modal" or "再挑戦確認" not in labels:
            state.retry_context = None
            return view
    elif report["screen"] != "exam_ranking" and not modal:
        if report["screen"] != "unknown":
            state.retry_context = None
        return view
    if modal and "再挑戦確認" not in labels:
        state.retry_context = None
        return view
    if not modal and not failed_exit and not any("再挑戦" in t for t in labels):
        state.retry_context = None
        return view
    state.retry_context = None
    if not modal and retries_used(root, state) >= 1:
        return view

    def hold(why):
        report["planned_tap"] = None
        report["recommendation"] = {"action": "stop_final_retry", "reason": why}
        return view

    if ctx.get("restriction"):
        return hold(ctx["restriction"])
    if not modal and not failed_exit:
        view = await _reread_unmodal_retry(r, guard, view)
    payment = _payment(view)
    button = failed_exit_free_modal(view) if failed_exit else _control(view, modal)
    if (ctx["origin"] != state.campaign_origin or state.idol != ctx["idol"]
            or not 0 <= time.time() - ctx["finished"] <= 90 or guard.classify(view).dangerous):
        return hold("stale or unsafe final result")
    if failed_exit and payment != _FREE_PAYMENT:
        return hold("unverified free retry on failed-exit modal")
    if not payment or not button:
        return hold("unverified retry button or payment")
    if failed_exit:
        if ctx.get("decision") is not None and ctx.get("observation") is not None:
            decision = ctx["decision"]
        else:
            observation = ctx.get("observation")
            if not observation:
                return hold("unverified final ranking")
            observation = _bound_failed_observation(observation, trace_score=ctx.get("trace_score"))
            eval_obs = _with_opportunity_cost(observation, payment)
            try:
                decision = await asyncio.to_thread(_evaluate, ctx, eval_obs)
            except (ValueError, RuntimeError, AttributeError, TypeError, OSError) as exc:
                return hold(f"final retry forecast unavailable ({exc})")
            ctx.update(observation=observation, decision=decision, payment=payment,
                       summary=summarize(decision, observation["rank"], payment=payment))
    elif modal:
        from gk.agent.review_resume import free_dialog
        proof = free_dialog(view)
        if proof:
            if payment != ctx["payment"] or ctx.get("free_receipt", proof[1:]) != proof[1:]:
                return hold("free retry balance changed")
            ctx["free_receipt"] = proof[1:]
        else:
            if not modal_payment_matches(ctx.get("payment"), payment) or not 0 < view.ts - ctx["sent"] <= 30:
                return hold("ticket confirmation changed")
        decision = ctx["decision"]
        ctx["payment"] = payment
    else:
        observation = _ranking(view, ctx)
        if not observation:
            return hold("unverified final ranking")
        eval_obs = _with_opportunity_cost(observation, payment)
        try:
            decision = await asyncio.to_thread(_evaluate, ctx, eval_obs)
        except (ValueError, RuntimeError, AttributeError, TypeError, OSError) as exc:
            return hold(f"final retry forecast unavailable ({exc})")
        ctx.update(observation=observation, decision=decision, payment=payment, summary=summarize(decision, observation["rank"], payment=payment))
    report["retry_review"] = {"payment": payment, "forecast": decision, "observed": ctx["observation"],
                              "summary": ctx["summary"]}
    # Force a new result read after the model finishes. No old coordinates are retained.
    since = time.time()
    fresh = await r.scene(lambda v: v.ts >= since, what="reverify final result and retry terms")
    if not modal and not failed_exit:
        fresh = await _reread_unmodal_retry(r, guard, fresh)
    target = failed_exit_free_modal(fresh) if failed_exit else _control(fresh, modal)
    if modal and ctx.get("free_receipt"):
        from gk.agent.review_resume import free_dialog
        proof=free_dialog(fresh)
        if not proof or proof[1:]!=ctx["free_receipt"]:
            return hold("free retry receipt changed")
    if (not target or guard.classify(fresh).dangerous or _payment(fresh) != payment
            or not view.ts < fresh.ts or not since <= fresh.ts <= time.time()
            or (not modal and not failed_exit and _ranking(fresh, ctx) != ctx["observation"])):
        return hold("final ranking or payment changed")
    blocked = _farm_payment_blocked(state, payment)
    if blocked:
        if modal or failed_exit:
            return hold("farm mode requires verified free retry")
        ctx["summary"] = "keep final result (farm mode allows only free retry)"
        report["retry_review"]["summary"] = ctx["summary"]
    if not _positive(decision) or blocked:
        if failed_exit:
            return hold("final retry not positive on failed-exit modal")
        # A negative decision permits only the freshly located ordinary next button.
        ordinary = [b for b in fresh.all("button") if norm(b.text) == "次へ"]
        if not ordinary and not modal and hasattr(r, "frame") and getattr(getattr(r, "service", None), "reader", None):
            from gk.agent import produce

            # The full ranking OCR can miss the separate orange button. Verify
            # that exact label on a new frame, never borrow an old location.
            button = await produce._ranking_next(r, fresh)
            if button is not None:
                ordinary.append(button)
                # Replace any overlapping clipped/garbled primary Next button (`次`, `刁`, `7`)
                # so the view never holds two competing buttons at the same tap point.
                bx, by = button.centre
                replaced = False
                for idx, existing in enumerate(fresh.elements):
                    if (
                        existing.kind == "button"
                        and existing.state == "primary"
                        and existing.x0 <= bx <= existing.x1
                        and existing.y0 <= by <= existing.y1
                        and norm(existing.text) in ("次", "次ヘ", "刁", "7")
                    ):
                        fresh.elements[idx] = button
                        replaced = True
                        break
                if not replaced:
                    fresh.elements.append(button)
        if not ordinary and not modal and (fallback := _primary_next_fallback(fresh)) is not None:
            ordinary.append(fallback)
        if len(ordinary) != 1 or ordinary[0].state in ("dim", "disabled"):
            return hold("no verified next control to keep the final result")
        report["recommendation"] = {"action": "keep_final", "reason": ctx["summary"]}
        report["planned_tap"] = {"label": ordinary[0].text, "point": list(ordinary[0].centre),
                                 "reason": ctx["summary"]}
        return fresh
    if not payment:
        return hold("unverified retry button or payment")
    report["recommendation"] = {"action": "confirm_final_ticket" if modal else "retry_final",
                                "reason": ctx["summary"], "payment": payment}
    tap_reason = (f"{FAILED_EXIT_FREE_RETRY_REASON_PREFIX} ({ctx['summary']})"
                  if failed_exit else ctx["summary"])
    report["planned_tap"] = {"label": target.text, "point": list(target.centre),
                             "reason": tap_reason, "final_retry": True}
    state.retry_context = dict(ctx, phase="confirm" if modal else "request", verified=fresh.ts)
    return fresh


def authorize(root, state, guard, view, el, point):
    """Narrow alternative to generic retry rejection. Consume the allowance before sending input."""
    ctx = state.retry_context
    modal = bool(ctx and ctx.get("phase") == "confirm")
    failed_exit = bool(ctx and ctx.get("failed_exit_modal") and not modal)
    target = failed_exit_free_modal(view) if failed_exit else _control(view, modal)
    danger = guard.classify(view)
    if (not ctx or not target or target is not el or tuple(point) != target.centre or state.dry_run
            or ctx.get("phase") not in ("request", "confirm") or ctx.get("restriction")
            or ctx.get("keep_only") or not ctx.get("payment")
            or _farm_payment_blocked(state, ctx["payment"])
            or (not modal and int(getattr(state, "final_retries_used", 0) or 0) >= 1)
            or (failed_exit and ctx["payment"] != _FREE_PAYMENT)
            or state.campaign_origin != ctx["origin"] or state.idol != ctx["idol"]
            or state.post_produce or danger.dangerous or ctx["verified"] != view.ts
            or not 0 <= time.time() - view.ts <= 5 or not _positive(ctx["decision"])
            or _payment(view) != ctx["payment"]
            or (not modal and not failed_exit and _ranking(view, ctx) != ctx["observation"])):
        raise GuardBlocked("unverified final retry", category="final_retry", label=el.text, report=danger)
    path = _claim_path(root, ctx["origin"])
    audit = {"decision": "allow", "label": el.text, "reason": "verified final retry",
             "phase": ctx["phase"], "payment": ctx["payment"], "ts": time.time(),
             "origin": state.campaign_origin, "run_id": state.run_id, "idol": state.idol,
             "screen_summary": danger.screen_summary}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        destination = path.with_suffix(".confirmation.json") if modal else path
        from gk.agent.review_resume import free_dialog
        free=free_dialog(view) if modal else None
        if modal and (not ctx.get("pending_ticket") or (ctx["payment"]["amount"] != 1 and not (
                      free and free[1:]==ctx.get("free_receipt") and ctx["payment"]["amount"]==0))
                      or json.loads(path.read_text()) != ctx["reservation"]):
            raise ValueError("confirmation without matching reservation")
        with destination.open("x", encoding="utf-8") as f:
            json.dump(audit, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except (OSError, ValueError) as exc:
        raise GuardBlocked("retry already reserved or unavailable", category="final_retry",
                           label=el.text, report=danger) from exc
    state.retry_context = None
    if not modal:
        state.final_retries_used = int(getattr(state, "final_retries_used", 0) or 0) + 1
    if not modal and ctx["payment"]["amount"] in (0,1):
        state.retry_context = dict(ctx, pending_ticket=True, sent=view.ts, reservation=audit)
    state.retry_entry = {"drinks": list(ctx["config"]["drinks"]), "stamina": ctx["config"]["stamina"]}
    guard.audit_log.append(audit)
    return audit


def _verified_final_schedule(opening, current, plays):
    """A resumed schedule hides earlier turns. Require actual matching observations for every gap."""
    original, now = opening["turns"], current["turns"]
    first = current["from_turn"]
    if (not isinstance(original, list) or not isinstance(now, list)
            or len(original) != 12 or not len(original) <= len(now) <= len(original) + 4
            or type(first) is not int or not 1 <= first <= len(now)
            or any(t not in ("vo", "da", "vi") for t in original)):
        return False
    missing = set()
    for turn, observed in enumerate(now, 1):
        before = original[min(turn - 1, len(original) - 1)]
        if observed == "?" and turn < first:
            missing.add(turn)
        elif observed != before:
            return False
    last = 0
    extra = 0
    prev_left: int | None = None
    verified_mult_kinds: set[str] = set()
    missing_mult_kinds: set[str] = set()
    for play in plays:
        turn = play["turn"]
        turns_left = play.get("turns_left")
        if (type(turn) is not int or not 1 <= turn <= len(original) + 4 or turn < last
                or play.get("turn_agent", turn) != turn or type(turns_left) is not int):
            return False
        if last and prev_left is not None and (
            (turn > last and turns_left >= prev_left)
            or (turn == last and turn >= len(original) and turns_left > prev_left)
        ):
            extra += turns_left - (prev_left - (turn - last))
            if extra > 4:
                return False
        last = turn
        prev_left = turns_left
        kind = original[min(turn - 1, len(original) - 1)]
        want_mult = round(100 * opening["mults"][kind])
        other_mults = {round(100 * v) for k, v in opening["mults"].items() if k != kind}
        mult = play.get("mult")
        if mult is None:
            mult_ok = True
            missing_mult_kinds.add(kind)
        else:
            mult_ok = (mult == want_mult
                       or (want_mult < 1000 and mult == want_mult + 1000 and mult not in other_mults))
            if mult_ok:
                verified_mult_kinds.add(kind)
        if (not play.get("play") or play.get("type") != kind
                or turns_left != len(original) + 1 + extra - turn
                or not mult_ok):
            return False
        missing.discard(turn)
    return not missing and missing_mult_kinds.issubset(verified_mult_kinds) and len(now) <= len(original) + extra


def _opening_stamina_matches_parent(row_stamina, opening_stamina) -> bool:
    """Allow at most a ±1 battle-start stamina delta (e.g. stage-start fixed stamina cost
    P-items applied before Turn-1 HUD capture)."""
    return (
        type(row_stamina) is int
        and type(opening_stamina) is int
        and row_stamina > 0
        and opening_stamina > 0
        and abs(row_stamina - opening_stamina) <= 1
    )


def _opening_deck_matches_parent(row_deck, opening_deck, report) -> bool:
    """Verify the Turn-1 opening deck against the parent checkpoint's deck.

    Exact length always matches. When Produce's tracked deck drifted from the scanned
    in-battle deck, tolerate the length difference only for a verified Turn-1 `piles`
    scan whose recorded `tracked_count` (when present) matches `len(row_deck)` and
    whose canonical base-card multiset substantially overlaps `row_deck`.
    """
    if (not isinstance(row_deck, list) or not isinstance(opening_deck, list)
            or not row_deck or not opening_deck):
        return False
    if len(row_deck) == len(opening_deck):
        return True
    if not isinstance(report, dict) or report.get("source") != "piles" or report.get("turn_at_scan") != 1:
        return False
    perm = report.get("permanent_inventory")
    if isinstance(perm, dict) and "tracked_count" in perm:
        if type(perm["tracked_count"]) is not int or perm["tracked_count"] != len(row_deck):
            return False

    def _base(name: str) -> str:
        canon = resolve.rules_canonical("card", name) or name
        return canon.removesuffix("+")

    tracked = Counter(_base(str(c)) for c in row_deck)
    scanned = Counter(_base(str(c)) for c in opening_deck)
    overlap = sum((tracked & scanned).values())
    return overlap * 10 >= 7 * max(len(row_deck), len(opening_deck))


def linked_opening(data, state, trace, current, scope):
    """Recover a genuine opening only from the resumed final's own trace and linked checkpoint."""
    from gk.exam import traces

    if (not state.campaign_origin or not scope or len(scope) != 2 or scope[0] != state.campaign_origin
            or not state.campaign_sources or tuple(state.campaign_sources) != scope[1]
            or state.campaign_parent != state.campaign_sources[-1]
            or not trace or not current or current.get("idol") != state.idol
            or current.get("stage_key") != "produce-final" or Path(trace).name != trace):
        return None
    directory = Path(data)
    path = directory/"road"/"traces"/trace
    try:
        opening = json.loads(traces.snapshot_path(path).read_text())
        saved = opening["saved"]
        report = opening["deck_read"]
        if (opening["stage_key"] != "produce-final" or opening["idol"] != state.idol
                or opening["from_turn"]!=1 or not pile_scan.verified_opening_read(report, opening["deck"])
                or opening["mults"]!=current["mults"]
                or opening.get("challenge")!=current.get("challenge")):
            return None
        custom_inst = opening.get("custom_instances", {})
        records = {resolve.rules_canonical("card", rec["name"]) or rec["name"]: (rec["record"], rec["slot"])
                   for rec in custom_inst.values()}
        expected_records = {resolve.rules_canonical("card", k) or k: (r["variant"], r["slot"])
                            for k, r in state.custom_receipts.items()}
        if len(records) != len(custom_inst) or records != expected_records:
            return None
        rows, marks = traces.read_file(path)
        if (not rows or rows[0]["turn"] != 1 or not saved <= rows[0]["t"]
                or not _verified_final_schedule(opening, current, rows)):
            return None
        for index in reversed(range(len(scope[1]))):
            source = scope[1][index]
            if Path(source).name!=source or source not in state.campaign_sources:
                return None
            row=json.loads((runs_dir(directory)/(source+".json")).read_text())
            if (row["campaign_origin"]!=state.campaign_origin or row["idol"]!=state.idol
                    or row["run_id"]!=source or row["dry_run"] or row["status"] not in ("failed","stopped")
                    or tuple(row["campaign_sources"]) != scope[1][:index]
                    or row["campaign_parent"] != (scope[1][index-1] if index else None)
                    or row["last_battle_spec"]["kind"]!="final" or row["history"][-1]["screen"]!="lesson_or_exam"):
                return None
            if row["started_at"] <= saved <= row["updated_at"]:
                row0_in_parent = rows[0]["t"] <= row["updated_at"]
                row0_in_resumed_t1 = (
                    not row0_in_parent
                    and any(
                        m.get("kind") == "resume" and m.get("turn") == 1
                        and saved <= m["t"] <= rows[0]["t"]
                        for m in marks
                    )
                    and state.started_at <= rows[0]["t"]
                )
                if row0_in_parent or row0_in_resumed_t1:
                    if (not _opening_stamina_matches_parent(row["stamina"], opening["stamina"])
                            or row["drinks"] != opening["drinks"]
                            or not _opening_deck_matches_parent(row["deck"], opening["deck"], report)):
                        return None
                    return opening, row["started_at"]
                return None
            if row["started_at"]<=saved:
                return None
    except (KeyError,ValueError,TypeError,OSError,IndexError):
        return None
    return None
