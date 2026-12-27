"""The コンテスト procedure: fight contest opponents, skipping the battles.

Flow (docs/architecture.md, Contest): home → the コンテスト tab → its コンテスト button → the contest screen
(three opponents, each a card with its 総合力合計 and the rate Pt a win gives; attempts as N/5 at the top)
→ tap an opponent → the match screen (both units, 挑戦開始 "1消費") → the battle screen, where
全対戦スキップ must be ticked (orange) before スキップ, or each stage plays as its own battle → WIN/LOSE
bars, TAP → the stage results (次へ) → the rewards (rate Pt, medals, fans; 終了) → the contest screen
again, with three new opponents. Tapping anywhere speeds the animations up.

Opponents are ranked by their 総合力合計, strongest first: `opponent=3` (the default) is the weakest of
the three, wherever its card is on screen.
"""
from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent import day_reset
from gk.agent.scene import El, View, like, norm

if TYPE_CHECKING:
    from gk.agent.actions import Run

POWER = re.compile(r"(?<!\d)(\d{5,7})(?!\d)")  # 総合力合計; OCR sometimes runs the name into it
ATTEMPTS = re.compile(r"(\d)\s*[/1lI|｜]\s*5$")  # "3/5"; OCR often reads the slash as 1 (".315")
GAIN = re.compile(r"^\+\s*(\d+)\s*[Pp]t$")
SPEED_UP = El("icon", (0.42, 0.04, 0.16, 0.03), "TAP")  # the top edge, clear of every button: speeds animations up
SEASON_OVERLAY_BANNERS = (
    "シーズンランキング",
    "シーズン結果",
    "新シーズン",
    "シーズン開始",
    "グレードSTAY",
    "グレードUP",
    "グレードDOWN",
    "グレード昇格",
    "グレード降格",
    "グレード維持",
    "GRADESTAY",
    "GRADEUP",
    "GRADEDOWN",
)
TAP_TO_CONTINUE_PROMPTS = ("タップで次へ", "TAPで次へ", "タップして次へ", "TAPTONEXT", "画面をタップ")
EXHAUSTED_CONTEST_BANNERS = ("挑戦権を消費", "本日の挑戦権")
SEASON_CONTEXT_CUES = ("シーズン", "グレード", "GRADE", "ランキング", "報酬")
FORBIDDEN_OVERLAY_CUES = (
    "購入",
    "消費",
    "課金",
    "ガシャ",
    "交換する",
    "リタイア",
    "削除",
    "売却",
    "リセット",
    "初期化",
    "あきらめる",
    "諦める",
)


def exact(v: View, word: str, kinds=("button", "text")) -> El | None:
    return next((e for e in v.elements if e.kind in kinds and norm(e.text) == norm(word)), None)


def _has_forbidden_overlay_cue(v: View) -> bool:
    joined = " ".join(norm(e.text) for e in v.elements if e.text)
    return any(cue in joined for cue in FORBIDDEN_OVERLAY_CUES)


def season_ranking_banner(v: View) -> El | None:
    """The tap-anywhere banner on Contest season-end / grade-transition overlays
    (e.g. シーズンランキング, グレードSTAY/UP/DOWN, 新シーズン/シーズン開始)."""
    if _has_forbidden_overlay_cue(v):
        return None
    for e in v.elements:
        if e.kind not in ("text", "button") or not e.text:
            continue
        tu = norm(e.text).upper()
        if any(b in tu for b in SEASON_OVERLAY_BANNERS):
            return e
    return None


def _tap_to_continue_prompt(v: View) -> El | None:
    if _has_forbidden_overlay_cue(v):
        return None
    for e in v.elements:
        if e.kind not in ("text", "button") or not e.text:
            continue
        tu = norm(e.text).upper()
        if any(p in tu for p in TAP_TO_CONTINUE_PROMPTS):
            return e
    return None


def _is_battle_screen_cue(v: View) -> bool:
    return bool(
        skip_label(v)
        or any(norm(e.text).upper() in ("WIN", "LOSE") for e in v.elements)
        or v.find("ファン数")
        or any("対戦開始" in norm(e.text) for e in v.elements)
    )


def _overlay_dismiss_button(v: View) -> El | None:
    """A safe dismiss button (`閉じる`, `OK`, or season-popup `次へ`) on a non-dialog contest overlay."""
    if _has_forbidden_overlay_cue(v):
        return None
    buttons = [b for b in v.all("button") if b.state != "dim"]
    if close := next((b for b in buttons if like(b.text, "閉じる")), None):
        return close
    has_cancel = any(like(b.text, "キャンセル") or like(b.text, "いいえ") for b in buttons)
    if has_cancel:
        return None
    if ok := next((b for b in buttons if norm(b.text).upper() == "OK"), None):
        return ok
    if not _is_battle_screen_cue(v):
        joined = " ".join(norm(e.text).upper() for e in v.elements if e.text)
        if any(cue in joined for cue in SEASON_CONTEXT_CUES):
            if nxt := next((b for b in buttons if norm(b.text) == "次へ"), None):
                return nxt
    return None


def has_contest_overlay(v: View) -> bool:
    return bool(
        v.dialog
        or season_ranking_banner(v)
        or _tap_to_continue_prompt(v)
        or _overlay_dismiss_button(v)
    )


def _is_title_redirect(v: View) -> bool:
    """Whether `v` is a guarded return-to-title interruption, Title Screen, or data-download prompt."""
    return (
        day_reset.is_return_to_title_dialog(v)
        or (not v.dialog and day_reset.is_title(v))
        or day_reset.is_data_download_prompt(v)
    )


def _on_contest_overlay(v: View) -> bool:
    """Whether `v` is a season-ranking / transition overlay already on the Contest screen."""
    if _is_title_redirect(v):
        return False
    if season_ranking_banner(v):
        return True
    return "コンテスト" in norm(v.title) and has_contest_overlay(v)


def _on_contest_ranking(v: View) -> bool:
    """Whether `v` is the Contest ランキング sub-screen (`マイスコア` / `TOP100`)."""
    if _has_forbidden_overlay_cue(v) or on_contest(v):
        return False
    title = norm(v.title)
    if "ランキング" not in title or "シーズンランキング" in title:
        return False
    return any(
        "マイスコア" in norm(e.text) or "TOP100" in norm(e.text).upper()
        for e in v.elements
        if e.text
    )


def _nav_home_from_menu(menu: El) -> El:
    """Derive the bottom-left nav pill's home icon from the detected bottom-right menu icon anchor."""
    mx, my, mw, mh = menu.box
    hx = max(0.0, 1.0 - mx - mw) + mw * 0.3
    return El("icon", (hx, my, mw, mh), "home")


def _ranking_nav_target(v: View) -> tuple[El, str, bool] | None:
    """Nav icon to leave the Contest ランキング screen: `(target, reason, returns_to_contest)`."""
    if back := v.find("back", ("icon",)):
        return back, "leave ランキング back to contest", True
    if home_icon := v.find("home", ("icon",)):
        return home_icon, "leave ランキング to home", False
    if menu := v.find("menu", ("icon",)):
        return _nav_home_from_menu(menu), "leave ランキング to home (nav pill from menu anchor)", False
    return None


def _contest_ready(v: View) -> bool:
    if has_contest_overlay(v):
        return False
    return on_contest_lobby(v) or in_battle(v) or bool(v.find("リハーサル"))


def power(e: El) -> int:
    return int(POWER.search(norm(e.text)).group(1))


def opponents(v: View) -> list[El]:
    """The opponent cards on the contest screen, by their 総合力合計 (below the player's own, at y≈0.40)."""
    return [e for e in v.elements if POWER.search(norm(e.text)) and e.centre[1] > 0.44 and e.centre[0] < 0.5]


def on_contest(v: View) -> bool:
    return not has_contest_overlay(v) and len(opponents(v)) == 3 and bool(v.find("リハーサル"))


def _has_exhausted_banner(v: View) -> bool:
    return any(
        any(cue in norm(e.text) for cue in EXHAUSTED_CONTEST_BANNERS)
        for e in v.elements
        if e.text
    )


def on_contest_exhausted(v: View) -> bool:
    """Whether `v` is the Contest lobby with 0/5 attempts left (no opponent cards)."""
    if has_contest_overlay(v) or in_battle(v) or exact(v, "挑戦開始", ("button",)) or opponents(v):
        return False
    if _has_exhausted_banner(v):
        return True
    on_lobby = bool(v.find("リハーサル")) or "コンテスト" in norm(v.title)
    return on_lobby and attempts(v) == 0


def on_contest_lobby(v: View) -> bool:
    """Whether `v` is the Contest lobby, either with 3 opponents or exhausted (0/5)."""
    return on_contest(v) or on_contest_exhausted(v)


def attempts(v: View) -> int | None:
    m = next((m for e in v.elements if e.centre[1] < 0.06 and e.centre[0] > 0.6
              and (m := ATTEMPTS.search(norm(e.text)))), None)
    return int(m.group(1)) if m else None


async def _dismiss_contest_overlay(r: Run, v: View) -> bool:
    from gk.agent import produce_guard
    from gk.agent.actions import Failed

    if produce_guard.classify_danger(v).dangerous or any(
        "メンテナンス" in norm(e.text) for e in v.elements if e.text
    ):
        raise Failed(f"refusing to dismiss dangerous contest overlay ({v.name})")
    if v.dialog:
        try:
            if await r.close_dialog(v):
                return True
        except Failed:
            buttons = [b for b in v.dialog_buttons() if b.state != "dim"]
            has_cancel = any(like(b.text, "キャンセル") or like(b.text, "いいえ") for b in buttons)
            nxt = next((b for b in buttons if norm(b.text) == "次へ"), None)
            if nxt and not has_cancel and not _has_forbidden_overlay_cue(v):
                await r.tap(nxt, f"advance dialog 「{v.dialog.text}」")
                return True
            raise
    if btn := _overlay_dismiss_button(v):
        await r.tap(btn, f"dismiss contest overlay ({btn.text})")
        return True
    if banner := season_ranking_banner(v):
        await r.tap(banner, f"dismiss {banner.text} overlay")
        return True
    if prompt := _tap_to_continue_prompt(v):
        await r.tap(prompt, f"dismiss contest overlay ({prompt.text})")
        return True
    return False


class _ReturnToTitleInterrupt(Exception):
    """Raised when a guarded return-to-title interruption (day reset / session auth error) appears."""


async def _wait_contest_screen(r: Run, first: View | None = None, timeout: float = 30.0) -> View:
    from gk.agent.actions import Failed

    deadline = time.time() + timeout
    dismissals = 0
    max_dismissals = 8
    v = first
    while True:
        if v is None:
            left = deadline - time.time()
            if left <= 0:
                raise Failed(f"waited {timeout:.0f} s for the contest screen")
            v = await r.scene(
                lambda s: _contest_ready(s) or has_contest_overlay(s) or _is_title_redirect(s),
                "the contest screen",
                timeout=left,
            )
        if _is_title_redirect(v):
            raise _ReturnToTitleInterrupt(v.name)
        if _contest_ready(v):
            return v
        if has_contest_overlay(v):
            if dismissals >= max_dismissals:
                raise Failed(f"contest overlay did not clear after {dismissals} taps ({v.name})")
            if await _dismiss_contest_overlay(r, v):
                dismissals += 1
                v = None
                continue
        v = None


async def open_contest(r: Run) -> View:
    from gk.agent.actions import Failed

    v = await r.scene()
    if _contest_ready(v):
        return v
    if _on_contest_ranking(v):
        nav = _ranking_nav_target(v)
        if nav is None:
            raise Failed("on ランキング screen with no back/home/menu nav anchor")
        target, why, returns_to_contest = nav
        await r.tap(target, why)
        if returns_to_contest:
            try:
                return await _wait_contest_screen(r, timeout=30.0)
            except _ReturnToTitleInterrupt:
                pass
        else:
            await r.scene(lambda s: not _on_contest_ranking(s), "leave the ランキング screen", timeout=12.0)
    elif _on_contest_overlay(v):
        try:
            return await _wait_contest_screen(r, first=v, timeout=30.0)
        except _ReturnToTitleInterrupt:
            pass
    for attempt in range(2):
        try:
            v = await r.home()
            tab = next((e for e in v.elements if norm(e.text) == norm("コンテスト") and e.centre[1] > 0.85), None)
            if not tab:
                raise Failed("no コンテスト tab on home")
            await r.tap(tab, "open the コンテスト tab")
            v = await r.scene(
                lambda v: _is_title_redirect(v) or any(
                    norm(e.text) == norm("コンテスト") and 0.6 < e.centre[1] < 0.8
                    for e in v.elements
                ),
                "the コンテスト tab",
            )
            if _is_title_redirect(v):
                raise _ReturnToTitleInterrupt(v.name)
            button = next(e for e in v.elements if norm(e.text) == norm("コンテスト") and 0.6 < e.centre[1] < 0.8)
            await r.tap(button, "open the contest")
            # A battle cut off (by the daily reset, say) resumes here instead of the contest screen;
            # at season rollover, a シーズンランキング reward overlay and transition popups appear first.
            return await _wait_contest_screen(r, timeout=30.0)
        except _ReturnToTitleInterrupt as err:
            if attempt == 1:
                raise Failed(f"contest interrupted by return-to-title modal ({err})") from err
    raise Failed("could not open contest")


async def fight(r: Run, rank: int) -> str:
    """One contest battle against the opponent ranked `rank` by power (1 strongest); its result line."""
    v = await r.scene(on_contest, "the contest screen", timeout=30)
    ranked = sorted(opponents(v), key=lambda e: -power(e))
    target = ranked[min(rank, len(ranked)) - 1]
    strength = power(target)
    await r.tap(target, f"pick the opponent ranked {rank} of {len(ranked)} ({strength:,})")
    v = await r.scene(lambda v: bool(exact(v, "挑戦開始", ("button",))), "the match screen")
    gain = next((m.group(1) for e in v.elements if (m := GAIN.match(norm(e.text).replace("勝利", "")))), None)
    await r.tap(exact(v, "挑戦開始", ("button",)), "start the challenge (1 attempt)")
    outcome = await battle(r)
    return f"{outcome or '?'} against {strength:,}" + (f" (+{gain} Pt on a win)" if gain else "")


def skip_label(v: View) -> El | None:
    """The 全対戦スキップ checkbox's label; OCR over the animated stage often reads only its start."""
    return next((e for e in v.elements if norm(e.text).startswith(norm("全対戦"))), None)


def orange_button(frame: np.ndarray) -> tuple[float, float, float, float] | None:
    """The wide vivid-orange button at the bottom of a result screen (次へ, 終了), as a normalised box."""
    h, w = frame.shape[:2]
    y0 = int(h * 0.8)
    hsv = cv2.cvtColor(frame[y0:], cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 0] >= 4) & (hsv[:, :, 0] <= 18) & (hsv[:, :, 1] > 170) & (hsv[:, :, 2] > 220))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    wide = [stats[i] for i in range(1, n) if stats[i][2] > 0.3 * w and stats[i][3] > 0.035 * h]
    if not wide:
        return None
    x, y, bw, bh, _ = max(wide, key=lambda st: st[4])
    return x / w, (y + y0) / h, bw / w, bh / h


async def box_ticked(r: Run, label: El) -> bool | None:
    """Whether the checkbox left of `label` is ticked: an orange box (about 2/3 orange) or a white one
    (none). None when it is neither, e.g. a stage effect passing over it."""
    f = await r.frame()
    fh, fw = f.shape[:2]
    x, y, w, h = label.box
    cy, size = (y + h / 2) * fh, max(14, h * fh)
    box = f[int(cy - size / 2):int(cy + size / 2), int((x - 0.055) * fw):int((x - 0.008) * fw)]
    if box.size == 0:
        return None
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    orange = float(((hsv[:, :, 0] >= 8) & (hsv[:, :, 0] <= 22) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 180)).mean())
    return True if orange > 0.3 else False if orange < 0.05 else None


def skip_button(v: View) -> El:
    """スキップ, right of the 全対戦スキップ checkbox. OCR over the animated stage sometimes misses its
    text: then the button on that row right of the checkbox, else the spot it always sits on."""
    if b := exact(v, "スキップ", ("button",)):
        return b
    label = skip_label(v)
    lx, ly, lw, lh = label.box
    cy = ly + lh / 2
    row = [e for e in v.elements if e.kind == "button" and e.centre[0] > lx + lw and abs(e.centre[1] - cy) < 0.03]
    if row:
        return min(row, key=lambda e: e.centre[0])
    return El("button", (0.67, cy - 0.02, 0.28, 0.04), "スキップ")


def in_battle(v: View) -> bool:
    return bool(skip_label(v) or exact(v, "次へ", ("button",)) or exact(v, "終了", ("button",))
                or any(norm(e.text) in ("WIN", "LOSE") for e in v.elements))


async def battle(r: Run) -> str | None:
    """From the match screen's 挑戦開始 (or any later screen of a battle) back to the contest screen;
    WIN or LOSE. Each pass acts on what is showing, so a slow screen or a missed read only costs a pass:
    the battle screen 全対戦スキップ confirmed ticked and スキップ (never 対戦開始, which plays a stage live),
    the result screens 次へ and 終了, anything else a tap that speeds the animation up."""
    from gk.agent.actions import Failed

    outcome, skipped, closed, end = None, 0.0, False, time.time() + 150
    while time.time() < end:
        v = await r.scene(timeout=20)
        if on_contest(v) and (skipped or outcome or closed):
            return outcome
        if on_contest_exhausted(v):
            return outcome
        if closed and not in_battle(v) and not exact(v, "挑戦開始", ("button",)):
            return outcome  # after 終了 (a resumed battle returns to home, not the contest screen)
        if exact(v, "挑戦開始", ("button",)):  # still the match screen: the battle screen is loading
            r.tapped_at = v.ts
            continue
        if label := skip_label(v):
            # The battle screen. Never 対戦開始: that plays a stage live. While コンテスト準備中… shows, taps
            # are ignored. 全対戦スキップ must be ticked (it stays ticked from the last contest) so スキップ
            # skips every stage; it is tapped only when clearly unticked, and confirmed before スキップ.
            if v.find("準備中"):
                r.tapped_at = v.ts
                continue
            tick = await box_ticked(r, label)
            if tick is None:  # can't tell (an effect over it): look again
                r.tapped_at = v.ts
                continue
            if not tick:
                x, y, w, h = label.box
                await r.tap(label, "tick 全対戦スキップ", (x - 0.03, y + h / 2))
                skipped = 0.0
                continue
            if skipped and time.time() - skipped < 4:  # sent; give the screen a moment to move
                r.tapped_at = v.ts
                continue
            await r.tap(skip_button(v), "skip all the battles (全対戦スキップ ticked)")
            skipped = time.time()
            continue
        # The overall result is the big banner at the top centre; the small WIN/LOSE beside each stage
        # (at the left or right edge) is only that stage's.
        if w := next((e.text for e in v.elements if norm(e.text).upper() in ("WIN", "LOSE")
                      and e.box[1] < 0.03 and e.box[3] > 0.06 and 0.3 < e.centre[0] < 0.7), None):
            outcome = norm(w).upper()
        if b := exact(v, "終了", ("button",)):
            await r.tap(b, "close the rewards")
            closed = True
            continue
        if b := exact(v, "次へ", ("button",)):
            await r.tap(b, "next")
            continue
        if v.dialog:  # a notice (grade up, rewards): close it if it has 閉じる or OK
            try:
                if await r.close_dialog(v):
                    continue
            except Failed:
                pass
        if any("対戦開始" in norm(e.text) for e in v.elements):  # the battle screen, read badly: look again
            r.tapped_at = v.ts
            continue
        # OCR misses 次へ (and sometimes 終了) over the animated idol: find the button by its orange.
        if box := orange_button(await r.frame()):
            await r.tap(El("button", box, "次へ/終了"), "the orange button (次へ or 終了)")
            closed = closed or bool(v.find("ファン数"))  # the rewards screen's button is 終了
            continue
        await r.tap(SPEED_UP, "speed the animation up")
    raise Failed("the battle did not end in 150 s")


async def contest(r: Run) -> str:
    """Fight until `fights` battles are done or the contest offers no more opponents (no attempts left).
    A battle left half way (a cancelled run, the daily reset) is finished first and counts as one."""
    rank = int(r.args["opponent"])
    limit = 5 if r.args["fights"] == "all" else int(r.args["fights"])
    results: list[str] = []
    logged = False
    while len(results) < limit:
        v = await open_contest(r)  # from home, the contest screen, or wherever a battle left off
        if in_battle(v):
            results.append(f"{await battle(r) or '?'} (a battle already under way)")
        elif on_contest(v):
            if not logged:
                left = attempts(v)  # for the log only: with none left, no opponents are offered
                await r.step(f"{left if left is not None else '?'} of 5 attempts left")
                logged = True
            results.append(await fight(r, rank))
        elif on_contest_exhausted(v):
            if not logged:
                await r.step("0 of 5 attempts left")
                logged = True
            break
        else:  # the contest screen without three opponents: read a few more times before believing it
            for _ in range(4):
                r.tapped_at = v.ts
                v = await r.scene(timeout=20)
                if on_contest(v) or on_contest_exhausted(v):
                    break
            if not on_contest(v):
                break  # no opponents offered: no attempts left
            continue
        await r.step(f"battle {len(results)}: {results[-1]}")
    await r.home()
    return "; ".join(results) or "no contest attempts left"


# POLICY[CONTEST-01] Default to the weakest opponent by displayed power.
def procedures(make, param):
    return [make("contest", "Fight コンテスト", contest,
                 (param("opponent", "Opponent by power (1 strongest, 3 weakest)", "3", ("1", "2", "3")),
                  param("fights", "Battles", "all", ("1", "2", "3", "4", "5", "all"))))]
