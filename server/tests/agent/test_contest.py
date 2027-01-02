from __future__ import annotations

import asyncio

import pytest

from gk.agent import contest
from gk.agent.actions import Failed
from gk.agent.scene import El, View


def _season_ranking_view(*, with_rehearsal: bool = False, ts: float = 1.0) -> View:
    """Exact OCR elements from the parked 2026-12-23 Contest シーズンランキング overlay."""
    els = [
        El("button", (0.0722, 0.4458, 0.3778, 0.1427), "144246", state="dim"),
        El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
        El("text", (0.7981, 0.0208, 0.0778, 0.024), "5/5"),
        El("text", (0.6148, 0.0865, 0.313, 0.0271), "2027/01/0804:598"),
        El("text", (0.7185, 0.1156, 0.2222, 0.0521), "未参加"),
        El("text", (0.7222, 0.2125, 0.1278, 0.0292), "410Pt"),
        El("text", (0.4278, 0.3833, 0.1389, 0.025), "GRADE"),
        El("text", (0.2019, 0.4396, 0.587, 0.0417), "シーズンランキング"),
        El("text", (0.7796, 0.4427, 0.1148, 0.0271), "+110"),
        El("text", (0.2167, 0.4771, 0.563, 0.026), "2026/12/06 11:00 ~ 2026/12/22 05:00"),
        El("text", (0.4093, 0.5198, 0.2648, 0.0719), "849"),
        El("text", (0.0981, 0.649, 0.2111, 0.0406), "13575"),
        El("text", (0.4019, 0.7042, 0.0796, 0.0229), "600"),
        El("text", (0.6167, 0.7031, 0.0778, 0.024), "950"),
        El("text", (0.0963, 0.8021, 0.2148, 0.0396), "90870"),
    ]
    if with_rehearsal:
        els.append(El("button", (0.52, 0.40, 0.18, 0.04), "リハーサル"))
    return View(els, ts)


def _contest_ready_view(ts: float = 10.0) -> View:
    return View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("text", (0.7981, 0.0208, 0.0778, 0.024), "5/5"),
            El("text", (0.20, 0.23, 0.12, 0.025), "GRADE"),
            El("text", (0.56, 0.21, 0.16, 0.025), "維持ライン"),
            El("button", (0.52, 0.40, 0.18, 0.04), "リハーサル"),
            El("button", (0.72, 0.40, 0.20, 0.04), "ユニット編成"),
            El("button", (0.0722, 0.4458, 0.3778, 0.1427), "144246"),
            El("button", (0.0722, 0.60, 0.3778, 0.1427), "135750"),
            El("button", (0.0722, 0.76, 0.3778, 0.1427), "90870"),
        ],
        ts,
    )


class FakeRun:
    def __init__(self, scenes: list[View], *, home_view: View | None = None):
        self.scenes = list(scenes)
        self.home_view = home_view
        self.home_calls = 0
        self.taps: list[tuple[str, tuple[float, float], str]] = []
        self.closed_dialogs: list[str] = []
        self.tapped_at = 0.0

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        while self.scenes:
            v = self.scenes.pop(0)
            if want(v):
                return v
        raise Failed(f"waited {timeout:.0f} s for {what}, ran out of scenes")

    async def home(self) -> View:
        self.home_calls += 1
        assert self.home_view is not None
        return self.home_view

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        self.taps.append((el.text, point or el.centre, why))
        self.tapped_at += 1.0

    async def close_dialog(self, v: View) -> bool:
        d = v.dialog
        if not d:
            return False
        buttons = [b for b in v.dialog_buttons() if b.state != "dim"]
        close = next((b for b in buttons if b.text in ("閉じる", "OK")), None)
        if not close:
            raise Failed(f"dialog 「{d.text}」 has no 閉じる, OK or キャンセル")
        self.closed_dialogs.append(f"{d.text}:{close.text}")
        await self.tap(close, f"close 「{d.text}」")
        return True


def test_season_ranking_overlay_blocks_on_contest_even_if_rehearsal_bleeds_through():
    v = _season_ranking_view(with_rehearsal=True)
    banner = contest.season_ranking_banner(v)
    assert banner is not None
    assert banner.text == "シーズンランキング"
    assert contest.has_contest_overlay(v)
    assert not contest.on_contest(v)

    ready = _contest_ready_view()
    assert not contest.has_contest_overlay(ready)
    assert contest.on_contest(ready)


def test_open_contest_starts_on_season_ranking_and_dismisses_followup_popups():
    season_v = _season_ranking_view(ts=1.0)
    reward_dialog = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("dialog", (0.08, 0.28, 0.84, 0.42), "報酬獲得"),
            El("text", (0.20, 0.45, 0.60, 0.04), "シーズンランキング報酬を獲得しました"),
            El("button", (0.35, 0.62, 0.30, 0.06), "閉じる"),
        ],
        ts=2.0,
    )
    grade_popup = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("text", (0.30, 0.35, 0.40, 0.05), "新シーズン"),
            El("button", (0.35, 0.82, 0.30, 0.06), "次へ"),
        ],
        ts=3.0,
    )
    ready_v = _contest_ready_view(ts=4.0)

    r = FakeRun([season_v, reward_dialog, grade_popup, ready_v])
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 0
    assert [t[0] for t in r.taps] == ["シーズンランキング", "閉じる", "次へ"]
    expected_banner = contest.season_ranking_banner(season_v)
    assert expected_banner is not None
    assert r.taps[0][1] == expected_banner.centre
    assert r.closed_dialogs == ["報酬獲得:閉じる"]


def test_open_contest_from_home_dismisses_season_ranking_after_entry():
    home_v = View(
        [
            El("text", (0.10, 0.70, 0.20, 0.04), "プロデュース"),
            El("text", (0.10, 0.50, 0.20, 0.04), "ミッション"),
            El("button", (0.50, 0.90, 0.15, 0.06), "コンテスト"),
        ],
        ts=1.0,
    )
    tab_v = View(
        [
            El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト"),
        ],
        ts=2.0,
    )
    loading_v = View([El("text", (0.30, 0.50, 0.40, 0.04), "LOADING")], ts=3.0)
    season_v = _season_ranking_view(ts=4.0)
    ready_v = _contest_ready_view(ts=5.0)

    r = FakeRun([home_v, tab_v, loading_v, season_v, ready_v], home_view=home_v)
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 1
    assert [t[0] for t in r.taps] == ["コンテスト", "コンテスト", "シーズンランキング"]


def test_safety_guards_do_not_misclassify_battle_or_spend_prompts():
    battle_result = View(
        [
            El("text", (0.40, 0.01, 0.20, 0.08), "WIN"),
            El("button", (0.35, 0.85, 0.30, 0.06), "次へ"),
        ],
        ts=1.0,
    )
    assert contest.in_battle(battle_result)
    assert not contest.has_contest_overlay(battle_result)
    assert contest._contest_ready(battle_result)

    spend_prompt = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("text", (0.20, 0.45, 0.60, 0.04), "ジュエルを消費して挑戦回数を回復しますか"),
            El("button", (0.55, 0.62, 0.30, 0.06), "OK"),
        ],
        ts=2.0,
    )
    assert contest._overlay_dismiss_button(spend_prompt) is None
    assert not contest.has_contest_overlay(spend_prompt)


def test_dialog_with_next_button_advances_when_safe_and_blocks_on_cancel():
    safe_dialog = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("dialog", (0.08, 0.28, 0.84, 0.42), "シーズン切り替え"),
            El("button", (0.35, 0.62, 0.30, 0.06), "次へ"),
        ],
        ts=1.0,
    )
    ready_v = _contest_ready_view(ts=2.0)
    r = FakeRun([safe_dialog, ready_v])
    out = asyncio.run(contest.open_contest(r))
    assert out is ready_v
    assert [t[0] for t in r.taps] == ["次へ"]

    risky_dialog = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("dialog", (0.08, 0.28, 0.84, 0.42), "確認"),
            El("text", (0.20, 0.45, 0.60, 0.04), "ジュエルを消費します"),
            El("button", (0.55, 0.62, 0.30, 0.06), "次へ"),
        ],
        ts=1.0,
    )
    r2 = FakeRun([risky_dialog])
    with pytest.raises(Failed):
        asyncio.run(contest.open_contest(r2))


def _grade_rollover_view(banner_text: str = "グレードSTAY", *, ts: float = 2.0) -> View:
    """Exact OCR elements from the parked 2026-12-23 Contest グレードSTAY overlay (seq 60677/60681)."""
    return View(
        [
            El("button", (0.7722, 0.4427, 0.1574, 0.0271), "+110", state="secondary"),
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("text", (0.7981, 0.0208, 0.0778, 0.024), "5/5"),
            El("text", (0.613, 0.0885, 0.313, 0.024), "2027/01/08 04:59"),
            El("text", (0.7204, 0.1156, 0.2204, 0.0521), "未参加"),
            El("text", (0.1556, 0.2156, 0.6722, 0.074), banner_text),
            El("text", (0.1056, 0.3438, 0.1333, 0.0219), "ステーソ1"),
            El("text", (0.1111, 0.4969, 0.1444, 0.0354), "1442"),
            El("text", (0.4056, 0.576, 0.1833, 0.0292), "GRADE"),
            El("text", (0.0981, 0.6479, 0.2463, 0.0396), "135753"),
            El("text", (0.0981, 0.6969, 0.1815, 0.025), "プロデューサ"),
            El("text", (0.0963, 0.8021, 0.2148, 0.0396), "90870"),
        ],
        ts,
    )


@pytest.mark.parametrize(
    "banner_text",
    ["グレードSTAY", "グレードUP", "グレードDOWN", "新シーズン", "シーズン開始"],
)
def test_grade_and_new_season_rollover_banners_dismiss_via_detected_anchor(banner_text: str):
    overlay_v = _grade_rollover_view(banner_text, ts=1.0)
    ready_v = _contest_ready_view(ts=2.0)

    banner = contest.season_ranking_banner(overlay_v)
    assert banner is not None
    assert banner.text == banner_text
    assert contest.has_contest_overlay(overlay_v)
    assert contest._on_contest_overlay(overlay_v)
    assert not contest.on_contest(overlay_v)

    r = FakeRun([overlay_v, ready_v])
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 0
    assert len(r.taps) == 1
    assert r.taps[0][0] == banner_text
    assert r.taps[0][1] == banner.centre


def test_open_contest_dismisses_season_ranking_followed_by_grade_stay():
    season_v = _season_ranking_view(ts=1.0)
    grade_v = _grade_rollover_view("グレードSTAY", ts=2.0)
    ready_v = _contest_ready_view(ts=3.0)

    r = FakeRun([season_v, grade_v, ready_v])
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 0
    assert [t[0] for t in r.taps] == ["シーズンランキング", "グレードSTAY"]


def test_season_ranking_banner_respects_forbidden_spend_cues():
    risky = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("text", (0.1556, 0.2156, 0.6722, 0.074), "グレードSTAY"),
            El("text", (0.20, 0.45, 0.60, 0.04), "ジュエルを消費します"),
        ],
        ts=1.0,
    )
    assert contest.season_ranking_banner(risky) is None
    assert not contest.has_contest_overlay(risky)


def _contest_ranking_view(*, with_back: bool = False, with_home: bool = False, ts: float = 1.0) -> View:
    """Exact OCR elements from the parked Contest ランキング screen (`contest_stop_3.jpg` / seq 60707)."""
    els = [
        El("dialog", (0.1333, 0.1, 0.8296, 0.176), "マイスコア"),
        El("button", (0.0, 0.0229, 0.3944, 0.0437), "ランキング", state="dim"),
        El("button", (0.8389, 0.0094, 0.1444, 0.0823), "GRADE", state="secondary"),
        El("button", (0.037, 0.1, 0.7463, 0.0375), "マイスコア", state="primary"),
        El("button", (0.1333, 0.1458, 0.8296, 0.1302), "イトマト コンテスト未参加", state="secondary"),
        El("button", (0.037, 0.301, 0.7463, 0.0375), "🌟 TOP100", state="primary"),
        El("text", (0.0481, 0.1688, 0.0667, 0.024), "圈外"),
        El("text", (0.5, 0.3563, 0.113, 0.026), "コリＰ"),
        El("text", (0.4981, 0.3823, 0.2259, 0.0333), "レート 670pt"),
        El("icon", (0.8704, 0.9292, 0.0704, 0.0396), "menu", badge=True),
    ]
    if with_home:
        els.append(El("icon", (0.087, 0.9292, 0.0611, 0.0396), "home"))
    if with_back:
        els.append(El("icon", (0.3907, 0.9292, 0.05, 0.0396), "back"))
    return View(els, ts)


def test_bare_ranking_button_on_contest_screen_is_not_season_overlay():
    ready = _contest_ready_view()
    ready.elements.append(El("button", (0.76, 0.14, 0.18, 0.045), "ランキング", state="secondary"))

    assert contest.season_ranking_banner(ready) is None
    assert not contest.has_contest_overlay(ready)
    assert not contest._on_contest_overlay(ready)
    assert not contest._on_contest_ranking(ready)
    assert contest.on_contest(ready)
    assert contest._contest_ready(ready)


def test_open_contest_recovers_from_ranking_screen_via_back_icon():
    ranking_v = _contest_ranking_view(with_back=True, with_home=True, ts=1.0)
    ready_v = _contest_ready_view(ts=2.0)

    assert contest.season_ranking_banner(ranking_v) is None
    assert contest._on_contest_ranking(ranking_v)

    r = FakeRun([ranking_v, ready_v])
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 0
    assert len(r.taps) == 1
    assert r.taps[0][0] == "back"
    back_el = ranking_v.find("back", ("icon",))
    assert back_el is not None
    assert r.taps[0][1] == back_el.centre


def test_open_contest_recovers_from_live_ranking_screen_via_menu_derived_home_anchor():
    """Live `seq 60707` emits `menu` icon without `back`/`home`; derive nav-pill home from `menu`."""
    ranking_v = _contest_ranking_view(with_back=False, with_home=False, ts=1.0)
    home_v = View(
        [
            El("text", (0.10, 0.70, 0.20, 0.04), "プロデュース"),
            El("text", (0.10, 0.50, 0.20, 0.04), "ミッション"),
            El("button", (0.50, 0.90, 0.15, 0.06), "コンテスト"),
        ],
        ts=2.0,
    )
    tab_v = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=3.0)
    ready_v = _contest_ready_view(ts=4.0)

    assert contest.season_ranking_banner(ranking_v) is None
    assert contest._on_contest_ranking(ranking_v)

    r = FakeRun([ranking_v, home_v, tab_v, ready_v], home_view=home_v)
    out = asyncio.run(contest.open_contest(r))

    assert out is ready_v
    assert r.home_calls == 1
    assert [t[0] for t in r.taps] == ["home", "コンテスト", "コンテスト"]
    hx, hy = r.taps[0][1]
    assert 0.09 <= hx <= 0.14
    assert abs(hy - 0.949) < 0.005


def _contest_exhausted_view(
    *,
    with_banner: bool = True,
    with_zero_attempts: bool = True,
    with_rehearsal: bool = True,
    ts: float = 20.0,
) -> View:
    """Contest lobby after Battle 5: 0/5 attempts, 本日の挑戦権を消費しました, no opponent cards."""
    els = [
        El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
        El("text", (0.20, 0.23, 0.12, 0.025), "GRADE"),
        El("text", (0.56, 0.21, 0.16, 0.025), "維持ライン"),
        El("button", (0.72, 0.40, 0.20, 0.04), "ユニット編成"),
    ]
    if with_zero_attempts:
        els.append(El("text", (0.7981, 0.0208, 0.0778, 0.024), "0/5"))
    if with_rehearsal:
        els.append(El("button", (0.52, 0.40, 0.18, 0.04), "リハーサル"))
    if with_banner:
        els.append(El("text", (0.18, 0.62, 0.64, 0.04), "本日の挑戦権を消費しました"))
    return View(els, ts)


def test_exhausted_contest_lobby_detection():
    full = _contest_exhausted_view()
    assert contest.on_contest_exhausted(full)
    assert contest.on_contest_lobby(full)
    assert contest._contest_ready(full)
    assert not contest.on_contest(full)
    assert not contest.has_contest_overlay(full)

    banner_only = _contest_exhausted_view(with_zero_attempts=False, with_rehearsal=False)
    assert contest.on_contest_exhausted(banner_only)

    zero_only = _contest_exhausted_view(with_banner=False, with_zero_attempts=True, with_rehearsal=True)
    assert contest.on_contest_exhausted(zero_only)

    ready = _contest_ready_view()
    assert not contest.on_contest_exhausted(ready)
    assert contest.on_contest_lobby(ready)

    match_screen = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("button", (0.35, 0.85, 0.30, 0.06), "挑戦開始"),
        ],
        ts=1.0,
    )
    assert not contest.on_contest_exhausted(match_screen)


def test_battle_ends_cleanly_on_exhausted_contest_lobby_after_battle_5():
    """After Battle 5, returning directly to the 0/5 exhausted Contest lobby ends battle() cleanly."""
    win_view = View(
        [
            El("text", (0.40, 0.01, 0.20, 0.08), "WIN"),
            El("button", (0.35, 0.85, 0.30, 0.06), "次へ"),
        ],
        ts=1.0,
    )
    exhausted = _contest_exhausted_view(ts=2.0)

    r = FakeRun([win_view, exhausted])
    outcome = asyncio.run(contest.battle(r))

    assert outcome == "WIN"
    assert [t[0] for t in r.taps] == ["次へ"]


def test_contest_exits_to_home_cleanly_on_exhausted_lobby():
    """Finishing a resumed Battle 5 onto 0/5 exhausted lobby exits contest() and returns Home."""
    home_v = View(
        [
            El("text", (0.10, 0.70, 0.20, 0.04), "プロデュース"),
            El("text", (0.10, 0.50, 0.20, 0.04), "ミッション"),
        ],
        ts=10.0,
    )
    win_view = View(
        [
            El("text", (0.40, 0.01, 0.20, 0.08), "WIN"),
            El("button", (0.35, 0.85, 0.30, 0.06), "次へ"),
        ],
        ts=1.0,
    )
    exhausted = _contest_exhausted_view(ts=2.0)

    class ContestRun(FakeRun):
        def __init__(self, scenes: list[View]):
            super().__init__(scenes, home_view=home_v)
            self.args = {"opponent": "3", "fights": "all"}
            self.steps: list[str] = []

        async def step(self, msg: str) -> None:
            self.steps.append(msg)

    r = ContestRun([win_view, win_view, exhausted, exhausted])
    summary = asyncio.run(contest.contest(r))

    assert summary == "WIN (a battle already under way)"
    assert r.home_calls == 1
    assert [t[0] for t in r.taps] == ["次へ"]

    r_zero = ContestRun([exhausted])
    summary_zero = asyncio.run(contest.contest(r_zero))
    assert summary_zero == "no contest attempts left"
    assert r_zero.home_calls == 1
    assert r_zero.taps == []
    assert r_zero.steps == ["0 of 5 attempts left"]


def test_open_contest_recovers_from_session_auth_error_1003_and_reenters():
    """Session-expiry `通信工` / `認証エラーです` / `エラーコード:1003` / `× タイトルへ` both at entry
    (even with `コンテスト` in the top-left title) and mid-entry triggers `r.home()` recovery and
    re-enters Contest cleanly."""
    auth_error_v = View(
        [
            El("text", (0.0833, 0.0292, 0.2037, 0.0312), "コンテスト"),
            El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信工"),
            El("button", (0.037, 0.7073, 0.7667, 0.049), "通信工", state="dim"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "× タイトルへ", state="secondary"),
            El("text", (0.0778, 0.7844, 0.2389, 0.024), "認証エラーです"),
            El("text", (0.0759, 0.8104, 0.3148, 0.0271), "エラーコード:1003"),
        ],
        ts=1.0,
    )
    home_v = View(
        [
            El("text", (0.10, 0.70, 0.20, 0.04), "プロデュース"),
            El("text", (0.10, 0.50, 0.20, 0.04), "ミッション"),
            El("button", (0.50, 0.90, 0.15, 0.06), "コンテスト"),
        ],
        ts=5.0,
    )
    tab_v = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=6.0)
    ready_v = _contest_ready_view(ts=7.0)

    # Case 1: parked on session auth error with `コンテスト` title -> must NOT treat as contest overlay.
    assert not contest._on_contest_overlay(auth_error_v)
    r1 = FakeRun([auth_error_v, tab_v, ready_v], home_view=home_v)
    out1 = asyncio.run(contest.open_contest(r1))
    assert out1 is ready_v
    assert r1.home_calls == 1
    assert [t[0] for t in r1.taps] == ["コンテスト", "コンテスト"]

    # Case 2: session auth error pops up after tapping `コンテスト` button inside `_wait_contest_screen`.
    r2 = FakeRun([home_v, tab_v, auth_error_v, tab_v, ready_v], home_view=home_v)
    out2 = asyncio.run(contest.open_contest(r2))
    assert out2 is ready_v
    assert r2.home_calls == 2
    assert [t[0] for t in r2.taps] == ["コンテスト", "コンテスト", "コンテスト", "コンテスト"]


def _dec27_title_view(ts: float = 1798330781.777629) -> View:
    """Exact OCR elements from `/tmp/dec27_contest_scene.json` (Title Screen without `TAP TO START`)."""
    return View(
        [
            El("icon", (0.8389, 0.8948, 0.1074, 0.0823), "メ二ュ"),
            El("text", (0.0389, 0.0219, 0.1389, 0.0208), "Ver.3.7.1"),
            El("text", (0.8167, 0.0281, 0.1241, 0.0219), "BANDAI"),
            El("text", (0.037, 0.0479, 0.4222, 0.024), "プロデューサーID:タップで表示"),
            El("text", (0.6741, 0.0521, 0.0907, 0.0208), "CRIWARE"),
            El("text", (0.8185, 0.0427, 0.1241, 0.0208), "NAMCO"),
            El("text", (0.0407, 0.0792, 0.1778, 0.0323), "データ連携"),
            El("text", (0.0574, 0.4562, 0.8148, 0.1167), "学国学化ルマスタ"),
            El("text", (0.3574, 0.5552, 0.2907, 0.0167), "THE IDOLM@STER"),
            El("text", (0.0444, 0.9417, 0.7259, 0.0167), 'THE IDOLM@STER"& ©Bandai Namco Entertainment Inc.'),
            El("text", (0.0426, 0.9646, 0.3574, 0.0177), "Developed by QualiArts Inc."),
            El("icon", (0.863, 0.9062, 0.0704, 0.0396), "menu"),
        ],
        ts=ts,
    )


def _home_with_contest_tab(ts: float = 20.0) -> View:
    return View(
        [
            El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
            El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
            El("button", (0.50, 0.90, 0.15, 0.06), "コンテスト", "secondary"),
        ],
        ts=ts,
    )


class _RealHomeRun:
    """Test harness wiring real `actions.Run.home` + `actions.Run.close_dialog` + `day_reset.recover`."""

    def __init__(self, scenes: list[View]):
        from gk.agent import actions

        self.scenes = list(scenes)
        self.taps: list[tuple[str, tuple[float, float], str]] = []
        self.steps: list[tuple[str, str]] = []
        self.tapped_at = 0.0
        self._home_impl = actions.Run.home
        self._close_dialog_impl = actions.Run.close_dialog

    async def home(self) -> View:
        return await self._home_impl(self)

    async def close_dialog(self, v: View) -> bool:
        return await self._close_dialog_impl(self, v)

    async def scene(self, want=lambda v: True, what: str = "the screen", timeout: float = 12.0) -> View:
        while self.scenes:
            v = self.scenes.pop(0)
            if want(v):
                return v
        raise Failed(f"waited {timeout:.0f} s for {what}, ran out of scenes")

    async def tap(self, el: El, why: str, point: tuple[float, float] | None = None) -> None:
        self.taps.append((el.text, point or el.centre, why))
        self.tapped_at += 1.0

    async def step(self, msg: str, kind: str = "info") -> None:
        self.steps.append((msg, kind))

    async def round_close(self) -> bool:
        return False


def test_open_contest_recovers_from_data_update_title_redirect_and_reenters(monkeypatch):
    """Wave 58C: tapping `コンテスト` -> `データ更新` `× タイトルヘ` -> Title Screen -> optional
    `データダウンロード` -> Home -> re-entering `コンテスト` succeeds cleanly without timing out."""
    from gk.agent import actions, day_reset

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(day_reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    home_1 = _home_with_contest_tab(ts=1.0)
    tab_1 = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=2.0)
    data_update_modal = View(
        [
            El("dialog", (0.04, 0.70, 0.92, 0.22), "データ更新"),
            El("text", (0.08, 0.78, 0.80, 0.04), "データが更新されました。タイトルへ戻ります。"),
            El("button", (0.32, 0.875, 0.36, 0.06), "× タイトルヘ", "secondary"),
        ],
        ts=3.0,
    )
    data_update_verify = View(list(data_update_modal.elements), ts=4.0)
    title_1 = _dec27_title_view(ts=8.0)
    title_2 = _dec27_title_view(ts=9.0)
    home_2 = _home_with_contest_tab(ts=15.0)
    tab_2 = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=16.0)
    ready_v = _contest_ready_view(ts=17.0)

    r = _RealHomeRun(
        [
            home_1,  # open_contest initial scene
            home_1,  # attempt 0 r.home()
            tab_1,  # after tapping コンテスト tab
            data_update_modal,  # _wait_contest_screen catches _ReturnToTitleInterrupt
            data_update_modal,  # attempt 1 r.home() -> day_reset.recover()
            data_update_verify,  # day_reset.recover() fresh verify of × タイトルヘ
            title_1,  # Title Screen
            title_2,  # fresh verify of Title Screen
            home_2,  # settled Home
            tab_2,  # re-enter コンテスト tab
            ready_v,  # Contest lobby ready
        ]
    )
    out = asyncio.run(contest.open_contest(r))
    assert out is ready_v
    assert [t[0] for t in r.taps] == [
        "コンテスト",
        "コンテスト",
        "× タイトルヘ",
        "THE IDOLM@STER",
        "コンテスト",
        "コンテスト",
    ]


def test_open_contest_recovers_when_started_parked_on_dec27_title_screen(monkeypatch):
    """Wave 58C: starting `contest` while already parked on `/tmp/dec27_contest_scene.json`
    recovers via `Run.home()` -> `day_reset.recover()` -> Home -> Contest lobby."""
    from gk.agent import actions, day_reset

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(day_reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    title_0 = _dec27_title_view(ts=1.0)
    title_1 = _dec27_title_view(ts=2.0)
    title_2 = _dec27_title_view(ts=3.0)
    home_v = _home_with_contest_tab(ts=10.0)
    tab_v = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=11.0)
    ready_v = _contest_ready_view(ts=12.0)

    r = _RealHomeRun([title_0, title_1, title_2, home_v, tab_v, ready_v])
    out = asyncio.run(contest.open_contest(r))
    assert out is ready_v
    assert [t[0] for t in r.taps] == ["THE IDOLM@STER", "コンテスト", "コンテスト"]


def test_contest_recovery_fails_closed_on_dangerous_and_maintenance_dialogs(monkeypatch):
    """Wave 58C: dangerous spend/jewel and maintenance dialogs during Contest entry or recovery
    fail closed with zero taps on the dangerous/maintenance modal."""
    from gk.agent import actions, day_reset

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(day_reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(day_reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    home_v = _home_with_contest_tab(ts=1.0)
    tab_v = View([El("button", (0.25, 0.68, 0.50, 0.08), "コンテスト")], ts=2.0)

    # 1. Maintenance modal with `× タイトルヘ` inside `_wait_contest_screen` must fail closed (zero taps on it).
    maint_modal = View(
        [
            El("dialog", (0.04, 0.70, 0.92, 0.22), "メンテナンス"),
            El("text", (0.08, 0.78, 0.80, 0.04), "メンテナンス中です。タイトルへ戻ります。"),
            El("button", (0.32, 0.875, 0.36, 0.06), "× タイトルヘ", "secondary"),
        ],
        ts=3.0,
    )
    r_maint = _RealHomeRun([home_v, home_v, tab_v, maint_modal])
    with pytest.raises(Failed, match="dangerous contest overlay"):
        asyncio.run(contest.open_contest(r_maint))
    assert [t[0] for t in r_maint.taps] == ["コンテスト", "コンテスト"]

    # 2. Jewel-spend modal appearing during `day_reset.recover()` after Title Screen fails closed (zero taps on spend).
    spend_modal = View(
        [
            El("dialog", (0.05, 0.20, 0.90, 0.60), "ガシャ購入確認"),
            El("text", (0.15, 0.35, 0.70, 0.05), "有償ジュエルを消費して10回引く"),
            El("button", (0.55, 0.72, 0.30, 0.06), "購入する", "primary"),
        ],
        ts=10.0,
    )
    r_spend = _RealHomeRun(
        [
            _dec27_title_view(ts=1.0),
            _dec27_title_view(ts=2.0),
            _dec27_title_view(ts=3.0),
            spend_modal,
            View(list(spend_modal.elements), ts=11.0),
            View(list(spend_modal.elements), ts=12.0),
        ]
    )
    with pytest.raises(Failed, match="unsafe transition"):
        asyncio.run(contest.open_contest(r_spend))
    assert [t[0] for t in r_spend.taps] == ["THE IDOLM@STER"]


def test_contest_post_battle_home_return_settles_through_numeric_6_fade_in(monkeypatch):
    """Wave 78M: end-to-end `contest()` post-battle `r.home()` taps `home` on the exhausted
    Contest lobby, waits out transient `「6」` fade-in frames, lands on Idle Home (`プロデュース`),
    and still fails closed on a dangerous/jewel modal during the return transition."""
    from gk.agent import actions

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    exhausted_with_home = View(
        [
            El("text", (0.12, 0.56, 0.76, 0.04), "本日の挑戦権をすべて消費しました"),
            El("icon", (0.0815, 0.925, 0.0778, 0.0458), "home"),
        ],
        ts=1.0,
    )
    fade_6 = View(
        [El("button", (0.0315, 0.0177, 0.1611, 0.0896), "6", "secondary")],
        ts=2.0,
    )
    home_v = _home_with_contest_tab(ts=3.0)

    class _ContestRealHomeRun(_RealHomeRun):
        def __init__(self, scenes: list[View]):
            super().__init__(scenes)
            self.args = {"opponent": "3", "fights": "all"}

    r = _ContestRealHomeRun([exhausted_with_home, exhausted_with_home, fade_6, home_v])
    summary = asyncio.run(contest.contest(r))
    assert summary == "no contest attempts left"
    assert [t[0] for t in r.taps] == ["home"]

    # Negative: dangerous jewel dialog after tapping `home` fails closed with zero taps on the modal.
    jewel_modal = View(
        [
            El("dialog", (0.05, 0.25, 0.90, 0.50), "ジュエル購入確認"),
            El("text", (0.15, 0.40, 0.70, 0.04), "ジュエルを消費して挑戦回数を回復しますか"),
            El("button", (0.12, 0.68, 0.35, 0.06), "キャンセル", "secondary"),
            El("button", (0.52, 0.68, 0.35, 0.06), "回復する", "primary"),
        ],
        ts=2.0,
    )
    r_bad = _ContestRealHomeRun([exhausted_with_home, exhausted_with_home, jewel_modal])
    with pytest.raises(Failed, match="dangerous dialog"):
        asyncio.run(contest.contest(r_bad))
    assert [t[0] for t in r_bad.taps] == ["home"]
