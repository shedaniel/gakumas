"""Unit tests for guarded `follow-friends` procedure and `Run.key` / `Run.type_text`."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from gk.agent import actions as act
from gk.agent import friends
from gk.agent.scene import El, View
from gk.config import Config


def _view(*els: El, ts: float = 100.0) -> View:
    return View(list(els), ts=ts)


def _home_view() -> View:
    return _view(
        El("button", (0.70, 0.80, 0.25, 0.08), "プロデュース", "primary"),
        El("button", (0.05, 0.30, 0.15, 0.05), "ミッション", "secondary"),
        El("button", (0.05, 0.38, 0.15, 0.05), "プレゼント", "secondary"),
        El("icon", (0.90, 0.03, 0.07, 0.04), "menu"),
    )


def _menu_view() -> View:
    return _view(
        El("text", (0.40, 0.04, 0.20, 0.03), "メニュー"),
        El("button", (0.10, 0.25, 0.35, 0.06), "フレンド", "secondary"),
        El("button", (0.55, 0.25, 0.35, 0.06), "プロフィール", "secondary"),
    )


def _friend_list_view() -> View:
    return _view(
        El("text", (0.05, 0.02, 0.25, 0.04), "フレンド"),
        El("button", (0.10, 0.12, 0.22, 0.05), "フォロー", "secondary"),
        El("button", (0.62, 0.12, 0.28, 0.05), "ID検索", "secondary"),
    )


def _id_search_view(placeholder: str = "プロデューサーIDを入力", *, existing_id: str | None = None,
                    has_clear: bool = False, search_state: str = "primary") -> View:
    els = [
        El("text", (0.05, 0.02, 0.25, 0.04), "フレンド"),
        El("button", (0.62, 0.12, 0.28, 0.05), "ID検索", "primary"),
        El("button", (0.10, 0.25, 0.55, 0.06), existing_id or placeholder, "secondary"),
        El("button", (0.70, 0.25, 0.20, 0.06), "検索", search_state),
    ]
    if has_clear:
        els.append(El("button", (0.56, 0.25, 0.10, 0.06), "クリア", "secondary"))
    return _view(*els)


class ScriptedRun:
    """Minimal deterministic Run double that replays queued scenes and records inputs."""

    def __init__(
        self,
        args: dict[str, str],
        scenes: list[View],
        *,
        home_view: View | None = None,
        initial_view: View | None = None,
    ) -> None:
        self.args = args
        self._home_view = home_view if home_view is not None else _home_view()
        self._scenes = [initial_view if initial_view is not None else self._home_view, *scenes]
        self.home_calls = 0
        self.events: list[tuple[str, str]] = []
        self.steps: list[str] = []

    async def home(self) -> View:
        self.home_calls += 1
        return self._home_view

    async def scene(self, want=lambda v: True, what: str = "screen", timeout: float = 12.0) -> View:
        del timeout
        while self._scenes:
            v = self._scenes.pop(0)
            if want(v):
                return v
        raise act.Failed(f"scripted scenes exhausted waiting for {what}")

    async def tap(self, el: El, why: str, point=None, *, hold=None) -> None:
        del point, hold
        self.events.append(("tap", el.text))
        self.steps.append(f"tap:{el.text}:{why}")

    async def key(self, key: str, why: str) -> None:
        self.events.append(("key", key))
        self.steps.append(f"key:{key}:{why}")

    async def type_text(self, text: str, why: str) -> None:
        self.events.append(("text", text))
        self.steps.append(f"text:{text}:{why}")

    async def step(self, text: str, kind: str = "info") -> None:
        del kind
        self.steps.append(text)


# ---------------------------------------------------------------------------
# Input validation & Run.key / Run.type_text / registration
# ---------------------------------------------------------------------------

def test_parse_friend_ids_valid_and_dedup():
    assert friends.parse_friend_ids("ab12cd34") == ["AB12CD34"]
    assert friends.parse_friend_ids("ab12cd34, ZX98YQ76  ab12cd34\n0000AAAA") == [
        "AB12CD34",
        "ZX98YQ76",
        "0000AAAA",
    ]


@pytest.mark.parametrize("raw", ["", "   ", "SHORT12", "TOOLONG12", "ABCD123!", "あいうえおかきく", "AB12CD34, BAD!"])
def test_parse_friend_ids_rejects_malformed(raw: str):
    with pytest.raises(act.Failed):
        friends.parse_friend_ids(raw)


def test_malformed_ids_reject_before_any_tap():
    run = ScriptedRun({"ids": "NOTVALID!"}, [])
    with pytest.raises(act.Failed, match="invalid Producer ID"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.home_calls == 0
    assert run.events == []


def test_follow_friends_registered_in_procedures():
    proc = next((p for p in act.PROCEDURES if p.id == "follow-friends"), None)
    assert proc is not None
    assert [p.name for p in proc.params] == ["ids"]


def test_run_key_and_type_text_send_envelopes(tmp_path: Path):
    class DummyWS:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send(self, text: str) -> None:
            self.sent.append(json.loads(text))

    async def _go():
        cfg = Config(root=tmp_path, data=tmp_path / "data")
        svc = act.Actions(cfg)
        ws = DummyWS()
        svc.ws = ws  # type: ignore[assignment]
        svc.game = {"state": "running", "pid": 1}
        proc = next(p for p in act.PROCEDURES if p.id == "follow-friends")
        r = act.Run(svc, proc, {"ids": "AB12CD34"})

        t0 = r.tapped_at
        await r.key("BackSpace", "clear")
        t1 = r.tapped_at
        await r.type_text("AB12CD34", "enter ID")
        t2 = r.tapped_at

        assert t1 >= t0 and t2 >= t1
        inputs_sent = [m["payload"] for m in ws.sent if m.get("topic") == "input"]
        assert inputs_sent == [
            {"kind": "key", "key": "BackSpace", "source": "action"},
            {"kind": "text", "text": "AB12CD34", "source": "action"},
        ]

    asyncio.run(_go())


# ---------------------------------------------------------------------------
# End-to-end scripted flows
# ---------------------------------------------------------------------------

def test_follow_friends_direct_follow_without_confirm_modal():
    fid = "AB12CD34"
    scenes = [
        _menu_view(),
        _friend_list_view(),
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary"),
        ),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim"),
        ),
    ]
    run = ScriptedRun({"ids": fid.lower()}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{fid}'], already=[], not_found=[]"
    assert run.home_calls == 2
    assert run.events == [
        ("tap", "menu"),
        ("tap", "フレンド"),
        ("tap", "ID検索"),
        ("tap", "プロデューサーIDを入力"),
        ("text", fid),
        ("tap", "検索"),
        ("tap", "フォロー"),
    ]


def test_follow_friends_with_confirm_modal_and_complete_dialog():
    fid = "ZX98YQ76"
    scenes = [
        _menu_view(),
        _id_search_view(),  # already on ID検索 tab
        _id_search_view(existing_id=fid),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "プロデューサーA"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォローする", "primary"),
        ),
        _view(
            El("dialog", (0.08, 0.30, 0.84, 0.35), "フォロー確認"),
            El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
            El("button", (0.55, 0.56, 0.30, 0.06), "フォローする", "primary"),
        ),
        _view(
            El("dialog", (0.08, 0.32, 0.84, 0.28), "フォロー完了"),
            El("button", (0.35, 0.52, 0.30, 0.06), "閉じる", "primary"),
        ),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{fid}'], already=[], not_found=[]"
    assert ("tap", "フォローする") in run.events
    assert ("tap", "閉じる") in run.events


def test_follow_friends_already_followed_and_not_found_with_clear():
    id1, id2 = "1111AAAA", "2222BBBB"
    scenes = [
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id=id1),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "既フレンドP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "相互フォロー", "secondary"),
        ),
        # Next ID: previous ID still in box with クリア button
        _id_search_view(existing_id=id1, has_clear=True),
        _id_search_view(has_clear=True),
        _id_search_view(existing_id=id2, has_clear=True),
        _view(
            El("dialog", (0.08, 0.32, 0.84, 0.28), "エラー"),
            El("text", (0.15, 0.42, 0.70, 0.04), "該当するプロデューサーが見つかりません"),
            El("button", (0.35, 0.52, 0.30, 0.06), "閉じる", "primary"),
        ),
    ]
    run = ScriptedRun({"ids": f"{id1}, {id2}"}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=[], already=['{id1}'], not_found=['{id2}']"
    assert ("tap", "クリア") in run.events
    assert ("tap", "閉じる") in run.events
    assert ("tap", "フォロー") not in run.events


def test_follow_friends_backspace_clear_when_no_clear_button():
    id1, id2 = "AAAA1111", "BBBB2222"
    scenes = [
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id=id1),
        _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
        # Second ID: previous ID present without クリア button -> BackSpace x 10
        _id_search_view(existing_id=id1, has_clear=False),
        _id_search_view(existing_id=id2, has_clear=False),
        _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
    ]
    run = ScriptedRun({"ids": f"{id1} {id2}"}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=[], already=['{id1}', '{id2}'], not_found=[]"
    assert run.events.count(("key", "BackSpace")) == 10


# ---------------------------------------------------------------------------
# Fail-closed safety & diagnostic checks
# ---------------------------------------------------------------------------

def test_ocr_mismatch_fails_closed_before_search():
    fid = "AB12CD34"
    scenes = [
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id="AB12CD35"),  # wrong digit
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    with pytest.raises(act.Failed, match="OCR corroboration"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert ("tap", "検索") not in run.events


def test_missing_menu_icon_fails_closed():
    home_no_menu = _view(
        El("button", (0.70, 0.80, 0.25, 0.08), "プロデュース", "primary"),
        El("button", (0.05, 0.30, 0.15, 0.05), "ミッション", "secondary"),
    )
    run = ScriptedRun({"ids": "AB12CD34"}, [], home_view=home_no_menu)
    with pytest.raises(act.Failed, match="menu icon not found"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == []


def test_dim_search_button_fails_closed():
    fid = "AB12CD34"
    scenes = [
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id=fid, search_state="dim"),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    with pytest.raises(act.Failed, match="non-dim 検索"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert ("tap", "検索") not in run.events


def test_danger_screen_aborts_immediately():
    danger_scene = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "ジュエル購入確認"),
        El("text", (0.15, 0.42, 0.70, 0.04), "ジュエルを1000消費して購入しますか？"),
        El("button", (0.55, 0.56, 0.30, 0.06), "購入", "primary"),
    )
    run = ScriptedRun({"ids": "AB12CD34"}, [danger_scene])
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


def test_missing_id_input_anchor_fails_closed():
    no_input_view = _view(
        El("text", (0.05, 0.02, 0.25, 0.04), "フレンド"),
        El("button", (0.62, 0.12, 0.28, 0.05), "ID検索", "primary"),
        El("button", (0.70, 0.25, 0.20, 0.06), "検索", "primary"),
    )
    assert friends._find_id_input_target(no_input_view) == (None, False)
    assert not friends._on_id_search_screen(no_input_view)

    run = ScriptedRun({"ids": "AB12CD34"}, [_menu_view(), _friend_list_view(), no_input_view])
    with pytest.raises(act.Failed):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert ("tap", "検索") not in run.events


def test_unfollow_modal_never_confirmed():
    unfollow_modal = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "フォロー解除確認"),
        El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
        El("button", (0.55, 0.56, 0.30, 0.06), "OK", "primary"),
    )
    assert not friends._is_follow_confirm_modal(unfollow_modal)


def test_follow_limit_error_fails_closed():
    fid = "AB12CD34"
    scenes = [
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(
            El("dialog", (0.08, 0.32, 0.84, 0.28), "エラー"),
            El("text", (0.15, 0.42, 0.70, 0.04), "フォロー上限に達しています"),
            El("button", (0.35, 0.52, 0.30, 0.06), "閉じる", "primary"),
        ),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    with pytest.raises(act.Failed, match="limit_error"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]


def test_classify_search_result_ignores_top_follow_tab():
    follow_tab = El("button", (0.10, 0.12, 0.22, 0.05), "フォロー", "secondary")
    base = _id_search_view(existing_id="AB12CD34")

    # While loading: visible top "フォロー" tab must stay pending, never followable.
    loading_view = _view(*base.elements, follow_tab)
    assert friends._classify_search_result(loading_view) == ("pending", None)

    # With a real result card: top tab must not cause "ambiguous"; result button is chosen.
    result_btn = El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary")
    result_view = _view(
        *base.elements,
        follow_tab,
        El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
        result_btn,
    )
    assert friends._classify_search_result(result_view) == ("followable", result_btn)

    # Even if a tab-row element says "フォロー中", it must not trigger already_followed.
    already_tab = El("button", (0.10, 0.12, 0.22, 0.05), "フォロー中", "secondary")
    assert friends._classify_search_result(_view(*base.elements, already_tab)) == ("pending", None)


# ---------------------------------------------------------------------------
# Notices (`お知らせ`) modal dismissal & fail-closed guards
# ---------------------------------------------------------------------------

def _notices_gacha_view(*, close_state: str = "secondary", include_close: bool = True) -> View:
    """Reproduces the live daily `お知らせ` modal carrying `ガシャ` news banners."""
    els = [
        El("dialog", (0.037, 0.0563, 0.9259, 0.85), "お知らせ"),
        El("button", (0.037, 0.0625, 0.7667, 0.049), "お知らせ", "primary"),
        El("text", (0.113, 0.1729, 0.7463, 0.0292), "【初星フェス】「ガラクタロード」vol.8ことねガ"),
        El("text", (0.163, 0.1427, 0.0926, 0.0219), "ガシャ"),
        El("button", (0.0741, 0.4542, 0.2741, 0.025), "ガシャ", "primary"),
        El("button", (0.0759, 0.3906, 0.85, 0.0552), "2026/12/26 11:00", "secondary"),
    ]
    if include_close:
        els.append(El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", close_state))
    return _view(*els)


def test_notices_modal_with_gacha_banner_dismissed_then_opens_friends():
    fid = "AB12CD34"
    scenes = [
        _notices_gacha_view(),  # pops up after first menu tap
        _home_view(),           # closing お知らせ returns to Home
        _menu_view(),           # second menu tap opens Menu
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary"),
        ),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim"),
        ),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{fid}'], already=[], not_found=[]"
    assert run.events[:4] == [
        ("tap", "menu"),
        ("tap", "閉じる"),
        ("tap", "menu"),
        ("tap", "フレンド"),
    ]
    assert ("tap", "ガシャ") not in run.events
    assert ("tap", "お知らせ") not in run.events


def test_notices_modal_returned_from_home_dismissed_then_opens_friends():
    fid = "AB12CD34"
    scenes = [
        _home_view(),  # after closing お知らせ returned by r.home()
        _menu_view(),
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
    ]
    run = ScriptedRun({"ids": fid}, scenes, home_view=_notices_gacha_view())
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=[], already=['{fid}'], not_found=[]"
    assert run.events[:3] == [
        ("tap", "閉じる"),
        ("tap", "menu"),
        ("tap", "フレンド"),
    ]


@pytest.mark.parametrize("dialog_title", ["ガシャ確認", "お知らせ詳細", "ピックアップガシャ"])
def test_non_notices_dialog_with_gacha_still_aborts_immediately(dialog_title: str):
    gacha_dialog = _view(
        El("dialog", (0.08, 0.25, 0.84, 0.45), dialog_title),
        El("text", (0.15, 0.40, 0.70, 0.04), "ピックアップガシャを引きますか？"),
        El("button", (0.15, 0.58, 0.30, 0.06), "閉じる", "secondary"),
        El("button", (0.55, 0.58, 0.30, 0.06), "ガシャ", "primary"),
    )
    assert friends._find_notices_close_button(gacha_dialog) is None

    run = ScriptedRun({"ids": "AB12CD34"}, [gacha_dialog])
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[gacha\]"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


@pytest.mark.parametrize("close_state,include_close", [("primary", True), ("dim", True), ("secondary", False)])
def test_notices_without_non_primary_close_button_aborts_fail_closed(close_state: str, include_close: bool):
    bad_notices = _notices_gacha_view(close_state=close_state, include_close=include_close)
    assert friends._find_notices_close_button(bad_notices) is None

    run = ScriptedRun({"ids": "AB12CD34"}, [bad_notices])
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[gacha\]"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


def test_notices_dismiss_respects_retry_cap_and_aborts_if_stuck():
    scenes = [
        _notices_gacha_view(),
        _notices_gacha_view(),
        _notices_gacha_view(),
    ]
    run = ScriptedRun({"ids": "AB12CD34"}, scenes)
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[gacha\]"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu"), ("tap", "閉じる"), ("tap", "閉じる")]


def test_danger_screen_after_closing_notices_aborts_immediately():
    danger_after = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "ジュエル購入確認"),
        El("text", (0.15, 0.42, 0.70, 0.04), "ジュエルを購入しますか？"),
        El("button", (0.55, 0.56, 0.30, 0.06), "購入", "primary"),
    )
    run = ScriptedRun({"ids": "AB12CD34"}, [_notices_gacha_view(), danger_after])
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu"), ("tap", "閉じる")]


# ---------------------------------------------------------------------------
# Home `≡` menu overlay `[premium_shop]` false-positive guard
# ---------------------------------------------------------------------------

def _home_menu_with_shop_view(*extra: El) -> View:
    """Reproduces the live Home `≡` menu overlay with `$0$ サークル` and `ショップ` tiles."""
    return _view(
        El("button", (0.7278, 0.25, 0.2296, 0.1292), "$0$ サークル", "secondary"),
        El("icon", (0.0519, 0.4115, 0.2093, 0.0792), "アチーブメント"),
        El("icon", (0.7907, 0.4073, 0.1019, 0.0844), "P図鑑"),
        El("icon", (0.513, 0.5365, 0.2056, 0.0802), "フォトアルバム"),
        El("icon", (0.1074, 0.6625, 0.0963, 0.0844), "名簿"),
        El("icon", (0.5593, 0.6667, 0.1093, 0.0802), "ヘルプ"),
        El("icon", (0.8, 0.6656, 0.0852, 0.0813), "設定"),
        El("text", (0.0648, 0.3323, 0.187, 0.0312), "プロフィール"),
        El("text", (0.3204, 0.3333, 0.1315, 0.0302), "フレンド"),
        El("text", (0.5722, 0.3323, 0.0852, 0.0312), "名刺"),
        El("text", (0.3333, 0.4615, 0.1056, 0.0302), "持ち物"),
        El("text", (0.5481, 0.4615, 0.1333, 0.0302), "ショップ"),
        *extra,
    )


def test_home_menu_overlay_with_shop_tile_allows_friend_tap():
    fid = "AB12CD34"
    menu = _home_menu_with_shop_view()
    assert friends._is_home_menu_overlay(menu) is True
    friend_el = friends._find_friend_menu_item(menu)
    assert friend_el is not None
    assert friend_el.box == (0.3204, 0.3333, 0.1315, 0.0302)
    friends._guard_scene(menu, allow_home_menu_shop=True)

    # Default strict _guard_scene still blocks outside the Home menu step.
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[premium_shop\]"):
        friends._guard_scene(menu)

    scenes = [
        menu,
        menu,  # transitioning frame right after tapping フレンド
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=[], already=['{fid}'], not_found=[]"
    assert run.events[:2] == [("tap", "menu"), ("tap", "フレンド")]
    assert ("tap", "ショップ") not in run.events
    assert ("tap", "$0$ サークル") not in run.events


def test_home_menu_overlay_with_dialog_still_aborts():
    menu_with_dialog = _home_menu_with_shop_view(
        El("dialog", (0.10, 0.30, 0.80, 0.35), "ショップ確認"),
    )
    assert friends._is_home_menu_overlay(menu_with_dialog) is False

    run = ScriptedRun({"ids": "AB12CD34"}, [menu_with_dialog])
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


@pytest.mark.parametrize(
    "danger_el",
    [
        El("text", (0.20, 0.80, 0.60, 0.04), "ジュエルを消費しますか？"),
        El("button", (0.20, 0.80, 0.30, 0.05), "ガシャ", "primary"),
        El("button", (0.20, 0.80, 0.30, 0.05), "AP回復", "primary"),
        El("button", (0.20, 0.80, 0.30, 0.05), "購入", "primary"),
        El("button", (0.20, 0.80, 0.30, 0.05), "キャンセル", "secondary"),
    ],
)
def test_home_menu_overlay_with_extra_danger_or_confirm_cue_aborts(danger_el: El):
    bad_menu = _home_menu_with_shop_view(danger_el)
    assert friends._is_home_menu_overlay(bad_menu) is False

    run = ScriptedRun({"ids": "AB12CD34"}, [bad_menu])
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


def test_sparse_menu_with_fewer_than_three_canonical_labels_aborts():
    sparse = _view(
        El("text", (0.3204, 0.3333, 0.1315, 0.0302), "フレンド"),
        El("text", (0.0648, 0.3323, 0.187, 0.0312), "プロフィール"),
        El("text", (0.8, 0.6656, 0.0852, 0.0813), "設定"),
        El("text", (0.5481, 0.4615, 0.1333, 0.0302), "ショップ"),
    )
    assert friends._is_home_menu_overlay(sparse) is False

    run = ScriptedRun({"ids": "AB12CD34"}, [sparse])
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[premium_shop\]"):
        asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert run.events == [("tap", "menu")]


def test_real_shop_screen_and_post_menu_shop_screen_abort():
    real_shop = _view(
        El("text", (0.35, 0.05, 0.30, 0.04), "ショップ"),
        El("text", (0.10, 0.30, 0.40, 0.04), "マニーショップ"),
        El("button", (0.60, 0.30, 0.30, 0.06), "交換", "primary"),
    )
    assert friends._is_home_menu_overlay(real_shop) is False

    # Even if a shop screen appears right after opening menu -> aborts immediately.
    run1 = ScriptedRun({"ids": "AB12CD34"}, [real_shop])
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[premium_shop\]"):
        asyncio.run(friends.follow_friends(run1))  # type: ignore[arg-type]
    assert run1.events == [("tap", "menu")]

    # And after leaving the Home menu (on ID検索), even a full menu-like shop cue aborts.
    run2 = ScriptedRun({"ids": "AB12CD34"}, [_menu_view(), _id_search_view(), _home_menu_with_shop_view()])
    with pytest.raises(act.Failed, match=r"safety guard aborted follow-friends \[premium_shop\]"):
        asyncio.run(friends.follow_friends(run2))  # type: ignore[arg-type]
    assert ("tap", "検索") not in run2.events


# ---------------------------------------------------------------------------
# Live dark-grey `🔍 ID検索` pill (`QID検索`, `state="dim"`) & bottom-pill header rules
# ---------------------------------------------------------------------------

def _live_friend_list_view(id_pill_text: str = "QID検索", id_pill_state: str = "dim") -> View:
    """Reproduces `/tmp/follow_friends_scene3.json`: live Friends list with dark-grey pills."""
    return _view(
        El("text", (0.0111, 0.0208, 0.2444, 0.0427), "9フレンド"),
        El("button", (0.0407, 0.15, 0.1759, 0.0312), "友達招待", "secondary"),
        El("button", (0.5333, 0.1688, 0.2074, 0.0292), "フォロー数", "primary"),
        El("text", (0.7981, 0.1698, 0.1185, 0.026), "36/50"),
        El("text", (0.7574, 0.2698, 0.1815, 0.0281), "フォロー解除"),
        El("text", (0.7593, 0.6885, 0.1778, 0.025), "フォロー解除"),
        El("button", (0.037, 0.7667, 0.2, 0.0333), "レンタル", "dim"),
        El("button", (0.4463, 0.7646, 0.1759, 0.0354), id_pill_text, id_pill_state),
        El("button", (0.637, 0.7667, 0.2, 0.0333), "PLv", "dim"),
        El("button", (0.0389, 0.8208, 0.287, 0.0583), "フォロ", "secondary"),
        El("button", (0.3259, 0.8208, 0.3352, 0.0583), "フォロワー", "secondary"),
        El("button", (0.6611, 0.8208, 0.3019, 0.0583), "おすすめ", "secondary"),
    )


@pytest.mark.parametrize("label", ["ID検索", "QID検索", "OID検索", "0ID検索", "○ID検索", "◎ID検索", "●ID検索", "🔍ID検索"])
def test_find_id_search_tab_matches_live_dim_pill_and_icon_prefixes(label: str):
    v = _live_friend_list_view(id_pill_text=label, id_pill_state="dim")
    tab = friends._find_id_search_tab(v)
    assert tab is not None
    assert tab.kind == "button"
    assert tab.text == label
    assert tab.state == "dim"
    assert tab.box == (0.4463, 0.7646, 0.1759, 0.0354)
    assert friends._is_friends_screen(v) is True


@pytest.mark.parametrize("bad_label", ["QQID検索", "PID検索", "ID検索結果", "フォロー解除", "レンタル"])
def test_find_id_search_tab_rejects_unrelated_labels_and_duplicates(bad_label: str):
    v = _live_friend_list_view(id_pill_text=bad_label, id_pill_state="dim")
    assert friends._find_id_search_tab(v) is None
    assert friends._is_friends_screen(v) is False

    # Ambiguous duplicate buttons must fail closed.
    dup = _view(
        El("button", (0.4463, 0.7646, 0.1759, 0.0354), "QID検索", "dim"),
        El("button", (0.62, 0.12, 0.28, 0.05), "ID検索", "secondary"),
    )
    assert friends._find_id_search_tab(dup) is None


def test_follow_friends_taps_live_dim_qid_search_pill():
    fid = "AB12CD34"
    scenes = [
        _menu_view(),
        _live_friend_list_view(),
        _id_search_view(),
        _id_search_view(existing_id=fid),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary"),
        ),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim"),
        ),
    ]
    run = ScriptedRun({"ids": fid}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{fid}'], already=[], not_found=[]"
    assert run.events[:4] == [
        ("tap", "menu"),
        ("tap", "フレンド"),
        ("tap", "QID検索"),
        ("tap", "プロデューサーIDを入力"),
    ]
    assert ("tap", "フォロー解除") not in run.events
    assert ("tap", "レンタル") not in run.events


def test_classify_search_result_bottom_pill_and_lower_search_btn_do_not_block_result_card():
    # Live bottom pill `QID検索` + lower-half `検索` button (e.g. inside an ID検索 modal)
    # must NOT filter out a result card rendered in the middle of the screen.
    id_pill = El("button", (0.4463, 0.7646, 0.1759, 0.0354), "QID検索", "dim")
    lower_search = El("button", (0.65, 0.65, 0.22, 0.06), "検索", "primary")
    result_btn = El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary")
    modal_result = _view(
        El("dialog", (0.06, 0.25, 0.88, 0.50), "ID検索"),
        El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
        result_btn,
        lower_search,
        id_pill,
    )
    assert friends._classify_search_result(modal_result) == ("followable", result_btn)

    # A result card just above the bottom pill row (y=0.68) must also not be filtered out.
    low_result_btn = El("button", (0.65, 0.68, 0.25, 0.06), "フォロー", "primary")
    assert friends._classify_search_result(_view(low_result_btn, id_pill)) == ("followable", low_result_btn)

    # An element on the exact same narrow horizontal band as `QID検索` IS still excluded.
    same_row_pill = El("button", (0.037, 0.7667, 0.2, 0.0333), "フォロー", "dim")
    assert friends._classify_search_result(_view(same_row_pill, id_pill)) == ("pending", None)


# ---------------------------------------------------------------------------
# Live `ID検索` modal (`P-IDを入力してください。`, `"0"` input box, `決定` submit)
# ---------------------------------------------------------------------------

def _live_id_search_modal_view(
    *,
    input_text: str = "0",
    submit_text: str = "決定",
    submit_state: str = "primary",
    include_input: bool = True,
    include_prompt: bool = True,
    dialog_title: str = "ID検索",
    extra: tuple[El, ...] = (),
) -> View:
    """Reproduces `/tmp/follow_friends_scene4.json`: real live `ID検索` modal."""
    els: list[El] = [
        El("dialog", (0.037, 0.65, 0.9259, 0.2562), dialog_title),
        El("button", (0.0, 0.0365, 0.3963, 0.0417), "フレンド", "secondary"),
        El("button", (0.537, 0.1812, 0.1926, 0.0229), "フォロー8", "dim"),
        El("button", (0.037, 0.65, 0.7667, 0.049), dialog_title, "secondary"),
        El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
        El("button", (0.5222, 0.8771, 0.35, 0.0583), submit_text, submit_state),
        El("text", (0.8074, 0.1823, 0.087, 0.0177), "16/50"),
        El("text", (0.0704, 0.276, 0.1204, 0.0292), "ひひの"),
    ]
    if include_input:
        els.append(El("button", (0.1556, 0.7833, 0.6889, 0.0458), input_text, "secondary"))
    if include_prompt:
        els.append(El("text", (0.2889, 0.7219, 0.4037, 0.0312), "P-IDを入力してください。"))
    els.extend(extra)
    return _view(*els)


def test_live_id_search_modal_detection_and_anchors():
    v = _live_id_search_modal_view()
    assert friends._is_id_search_modal(v) is True
    assert friends._on_id_search_screen(v) is True
    assert friends._is_friends_screen(v) is True
    assert friends._find_id_search_tab(v) is None  # never match the dialog header

    submit = friends._find_search_button(v)
    assert submit is not None
    assert submit.text == "決定"
    assert submit.box == (0.5222, 0.8771, 0.35, 0.0583)

    inp = friends._find_input_field(v)
    assert inp is not None
    assert inp.text == "0"
    assert inp.box == (0.1556, 0.7833, 0.6889, 0.0458)

    # Pencil-icon OCR noise `"0"` must NOT be treated as an existing 8-char ID.
    assert friends._find_id_input_target(v) == (inp, False)

    # An existing 8-char ID (with or without trailing pencil icon OCR) sets has_existing=True.
    filled = _live_id_search_modal_view(input_text="AB12CD34 0")
    filled_inp, has_existing = friends._find_id_input_target(filled)
    assert filled_inp is not None and filled_inp.box == (0.1556, 0.7833, 0.6889, 0.0458)
    assert has_existing is True
    assert friends._ocr_has_friend_id(filled, "AB12CD34") is True
    assert friends._ocr_has_friend_id(filled, "AB12CD35") is False


def test_live_id_search_modal_fail_closed_rejections():
    # Wrong dialog title
    wrong_dialog = _live_id_search_modal_view(dialog_title="確認")
    assert friends._is_id_search_modal(wrong_dialog) is False
    assert friends._on_id_search_screen(wrong_dialog) is False

    # Missing prompt text
    no_prompt = _live_id_search_modal_view(include_prompt=False)
    assert friends._is_id_search_modal(no_prompt) is False
    assert friends._on_id_search_screen(no_prompt) is False

    # Missing input box must NOT fall back to header, prompt text, or ×キャンセル
    no_input = _live_id_search_modal_view(include_input=False)
    assert friends._is_id_search_modal(no_input) is True
    assert friends._find_input_field(no_input) is None
    assert friends._on_id_search_screen(no_input) is False

    # Narrow secondary button (w < 0.40) rejected
    narrow_input = _live_id_search_modal_view(
        include_input=False,
        extra=(El("button", (0.30, 0.7833, 0.30, 0.0458), "0", "secondary"),),
    )
    assert friends._find_input_field(narrow_input) is None
    assert friends._on_id_search_screen(narrow_input) is False

    # Ambiguous duplicate wide secondary buttons between prompt and action row rejected
    dup_input = _live_id_search_modal_view(
        extra=(El("button", (0.1556, 0.8300, 0.6889, 0.0350), "extra", "secondary"),),
    )
    assert friends._find_input_field(dup_input) is None
    assert friends._on_id_search_screen(dup_input) is False

    # Dim 決定 still recognized as modal screen, but allow_dim=False rejects submission
    dim_submit = _live_id_search_modal_view(submit_state="dim")
    assert friends._on_id_search_screen(dim_submit) is True
    assert friends._find_search_button(dim_submit, allow_dim=True) is not None
    assert friends._find_search_button(dim_submit, allow_dim=False) is None


def test_follow_friends_live_modal_flow_and_multi_id_reopen():
    id1, id2 = "AB12CD34", "ZX98YQ76"
    scenes = [
        _menu_view(),
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id1} 0"),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP1"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー", "primary"),
        ),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP1"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim"),
        ),
        # Second ID returns to フレンド screen -> must reopen modal via QID検索
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=id2),
        _view(
            El("text", (0.10, 0.45, 0.40, 0.04), "テストP2"),
            El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim"),
        ),
    ]
    run = ScriptedRun({"ids": f"{id1}, {id2}"}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{id1}'], already=['{id2}'], not_found=[]"
    assert ("key", "BackSpace") not in run.events
    assert run.events == [
        ("tap", "menu"),
        ("tap", "フレンド"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id1),
        ("tap", "決定"),
        ("tap", "フォロー"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id2),
        ("tap", "決定"),
    ]


def test_follow_friends_fast_entry_already_on_modal_and_friends_screen():
    fid = "AB12CD34"
    # Case 1: already on live ID検索 modal -> skip r.home() -> menu -> フレンド -> QID検索
    run_modal = ScriptedRun(
        {"ids": fid},
        [
            _live_id_search_modal_view(input_text=fid),
            _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
        ],
        initial_view=_live_id_search_modal_view(),
    )
    summary1 = asyncio.run(friends.follow_friends(run_modal))  # type: ignore[arg-type]
    assert summary1 == f"followed=[], already=['{fid}'], not_found=[]"
    assert run_modal.home_calls == 1  # final r.home() only
    assert run_modal.events == [
        ("tap", "0"),
        ("text", fid),
        ("tap", "決定"),
    ]

    # Case 2: already on フレンド list -> skip r.home() -> menu -> フレンド, tap QID検索 directly
    run_friends = ScriptedRun(
        {"ids": fid},
        [
            _live_id_search_modal_view(),
            _live_id_search_modal_view(input_text=fid),
            _view(El("button", (0.65, 0.45, 0.25, 0.06), "フォロー中", "dim")),
        ],
        initial_view=_live_friend_list_view(),
    )
    summary2 = asyncio.run(friends.follow_friends(run_friends))  # type: ignore[arg-type]
    assert summary2 == f"followed=[], already=['{fid}'], not_found=[]"
    assert run_friends.home_calls == 1
    assert run_friends.events == [
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", fid),
        ("tap", "決定"),
    ]

    # Case 3: fast entry on a Friends screen with a danger cue aborts immediately
    bad_friends = _view(
        *_live_friend_list_view().elements,
        El("text", (0.20, 0.50, 0.60, 0.04), "ジュエルを消費しますか？"),
    )
    run_danger = ScriptedRun({"ids": fid}, [], initial_view=bad_friends)
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run_danger))  # type: ignore[arg-type]
    assert run_danger.home_calls == 0
    assert run_danger.events == []


# ---------------------------------------------------------------------------
# Dash OCR normalization (`フォロ-`), `プロフィール` screen, `フォロー解除`, `back` loop
# ---------------------------------------------------------------------------

def _live_profile_view(
    *,
    pid: str = "KKNT8B3R",
    follow_label: str = "フォロ-",
    follow_state: str = "primary",
    include_header: bool = True,
    include_back: bool = True,
    extra: tuple[El, ...] = (),
) -> View:
    """Reproduces `/tmp/follow_friends_scene5.json`: live Producer `プロフィール` screen."""
    els: list[El] = [
        El("button", (0.7852, 0.0396, 0.1722, 0.0312), "名刺プロック", "secondary"),
        El("button", (0.4333, 0.4083, 0.2556, 0.0458), "名刺をもらう", "primary"),
        El("button", (0.7074, 0.4083, 0.2556, 0.0458), follow_label, follow_state),
        El("button", (0.0389, 0.8208, 0.4611, 0.0583), "基本情報", "secondary"),
        El("button", (0.5, 0.8208, 0.463, 0.0583), "活動履歷", "secondary"),
        El("text", (0.4685, 0.274, 0.2204, 0.0208), f"PID {pid}"),
        El("text", (0.0796, 0.4844, 0.1074, 0.0344), "かゆ"),
        El("icon", (0.0815, 0.925, 0.0778, 0.0458), "home"),
        El("icon", (0.8704, 0.9292, 0.0704, 0.0396), "menu"),
    ]
    if include_header:
        els.insert(0, El("button", (0.0, 0.0219, 0.3944, 0.0437), "8プロフィール", "secondary"))
    if include_back:
        els.append(El("icon", (0.3741, 0.925, 0.0815, 0.0458), "back"))
    els.extend(extra)
    return _view(*els)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("フォロ-", "フォロー"),
        ("フォロ−", "フォロー"),
        ("フォロ－", "フォロー"),
        ("フォロ―", "フォロー"),
        ("フォロ—", "フォロー"),
        ("フォロ一", "フォロー"),
        ("フォロ-する", "フォローする"),
        ("フォロ-中", "フォロー中"),
        ("フォロ-解除", "フォロー解除"),
        ("相互フォロ-", "相互フォロー"),
    ],
)
def test_norm_follow_label_normalizes_dash_lookalikes(raw: str, expected: str):
    assert friends._norm_follow_label(raw) == expected


def test_profile_screen_detection_and_dash_ocr_classification():
    v = _live_profile_view(pid="KKNT8B3R", follow_label="フォロ-")
    assert friends._is_profile_screen(v) is True
    assert friends._ocr_has_friend_id(v, "KKNT8B3R") is True
    assert friends._ocr_has_friend_id(v, "OTHER123") is False

    outcome, target = friends._classify_search_result(v)
    assert outcome == "followable"
    assert target is not None
    assert target.text == "フォロ-"
    assert target.box == (0.7074, 0.4083, 0.2556, 0.0458)

    # Header-less fallback via 基本情報 + 活動履 / PID still detects Profile screen.
    no_hdr = _live_profile_view(include_header=False)
    assert friends._is_profile_screen(no_hdr) is True

    # Home menu overlay and Friends list are NEVER misclassified as Profile screens.
    assert friends._is_profile_screen(_home_menu_with_shop_view()) is False
    assert friends._is_profile_screen(_menu_view()) is False
    assert friends._is_profile_screen(_live_friend_list_view()) is False
    assert friends._is_profile_screen(_live_id_search_modal_view()) is False


@pytest.mark.parametrize("label", ["フォロー解除", "フォロ-解除", "フォロー中", "フォロ-中", "相互フォロ-"])
def test_profile_unfollow_and_followed_labels_are_already_followed_and_follow_done(label: str):
    v = _live_profile_view(follow_label=label, follow_state="secondary")
    outcome, target = friends._classify_search_result(v)
    assert outcome == "already_followed"
    assert target is not None and target.text == label
    assert friends._is_follow_done(v) is True

    # Meanwhile, フォロー解除 rows on the Friends list screen must stay pending (not already_followed).
    assert friends._classify_search_result(_live_friend_list_view()) == ("pending", None)
    assert friends._is_follow_done(_live_friend_list_view()) is False


def test_dash_lookalike_in_confirm_and_unfollow_modals():
    confirm_modal = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "フォロ-確認"),
        El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
        El("button", (0.55, 0.56, 0.30, 0.06), "フォロ-する", "primary"),
    )
    assert friends._is_follow_confirm_modal(confirm_modal) is True
    btn = friends._find_follow_confirm_button(confirm_modal)
    assert btn is not None and btn.text == "フォロ-する"

    unfollow_modal = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "フォロ-解除確認"),
        El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
        El("button", (0.55, 0.56, 0.30, 0.06), "OK", "primary"),
    )
    assert friends._is_follow_confirm_modal(unfollow_modal) is False


def test_follow_friends_profile_back_qid_search_multi_id_loop():
    id1, id2 = "KKNT8B3R", "ZX98YQ76"
    scenes = [
        _menu_view(),
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id1} 0"),
        _live_profile_view(pid=id1, follow_label="フォロ-"),
        # After tapping フォロ-, Profile button flips to フォロー解除 -> follow confirmed, NEVER tapped!
        _live_profile_view(pid=id1, follow_label="フォロー解除", follow_state="secondary"),
        # Multi-ID loop taps back -> フレンド -> QID検索 -> ID検索 modal
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id2} 0"),
        # Second user already followed (shown as フォロ-解除 on Profile) -> NEVER tapped!
        _live_profile_view(pid=id2, follow_label="フォロ-解除", follow_state="secondary"),
    ]
    run = ScriptedRun({"ids": f"{id1}, {id2}"}, scenes)
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{id1}'], already=['{id2}'], not_found=[]"
    assert run.events == [
        ("tap", "menu"),
        ("tap", "フレンド"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id1),
        ("tap", "決定"),
        ("tap", "フォロ-"),
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id2),
        ("tap", "決定"),
    ]
    assert ("tap", "フォロー解除") not in run.events
    assert ("tap", "フォロ-解除") not in run.events
    assert ("tap", "名刺プロック") not in run.events


def test_follow_friends_fast_entry_on_matching_and_other_profile():
    id1, id2 = "KKNT8B3R", "ZX98YQ76"

    # Case 1: already on target's Profile screen -> follow ids[0] directly, then back -> QID検索 for ids[1]
    run_match = ScriptedRun(
        {"ids": f"{id1}, {id2}"},
        [
            _live_profile_view(pid=id1, follow_label="フォロー解除", follow_state="secondary"),
            _live_friend_list_view(),
            _live_id_search_modal_view(),
            _live_id_search_modal_view(input_text=id2),
            _live_profile_view(pid=id2, follow_label="フォロ-中", follow_state="secondary"),
        ],
        initial_view=_live_profile_view(pid=id1, follow_label="フォロ-"),
    )
    summary1 = asyncio.run(friends.follow_friends(run_match))  # type: ignore[arg-type]
    assert summary1 == f"followed=['{id1}'], already=['{id2}'], not_found=[]"
    assert run_match.home_calls == 1  # final r.home() only
    assert run_match.events == [
        ("tap", "フォロ-"),
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id2),
        ("tap", "決定"),
    ]
    assert ("tap", "フォロー解除") not in run_match.events
    assert ("tap", "名刺プロック") not in run_match.events

    # Case 2: already on a DIFFERENT user's Profile screen -> tap back first, then QID検索 for id1
    run_other = ScriptedRun(
        {"ids": id1},
        [
            _live_friend_list_view(),
            _live_id_search_modal_view(),
            _live_id_search_modal_view(input_text=id1),
            _live_profile_view(pid=id1, follow_label="フォロ-"),
            _live_profile_view(pid=id1, follow_label="フォロー解除", follow_state="secondary"),
        ],
        initial_view=_live_profile_view(pid="OTHER123", follow_label="フォロ-"),
    )
    summary2 = asyncio.run(friends.follow_friends(run_other))  # type: ignore[arg-type]
    assert summary2 == f"followed=['{id1}'], already=[], not_found=[]"
    assert run_other.home_calls == 1
    assert run_other.events == [
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id1),
        ("tap", "決定"),
        ("tap", "フォロ-"),
    ]

    # Case 3: Profile screen missing back icon fails closed
    run_no_back = ScriptedRun(
        {"ids": id1},
        [],
        initial_view=_live_profile_view(pid="OTHER123", include_back=False),
    )
    with pytest.raises(act.Failed, match="back icon missing on プロフィール"):
        asyncio.run(friends.follow_friends(run_no_back))  # type: ignore[arg-type]
    assert run_no_back.events == []

    # Case 4: fast entry on a Profile screen with a danger cue aborts immediately
    bad_profile = _live_profile_view(
        pid=id1,
        extra=(El("text", (0.20, 0.50, 0.60, 0.04), "ジュエルを消費しますか？"),),
    )
    run_danger = ScriptedRun({"ids": id1}, [], initial_view=bad_profile)
    with pytest.raises(act.Failed, match="safety guard aborted follow-friends"):
        asyncio.run(friends.follow_friends(run_danger))  # type: ignore[arg-type]
    assert run_danger.home_calls == 0
    assert run_danger.events == []


# ---------------------------------------------------------------------------
# Wave 72B: Leading icon noise (`只 フォロ-`) + parked Profile replay
# ---------------------------------------------------------------------------

def _paused2_profile_view(
    *,
    header_text: str = "8プロフィール",
    follow_text: str = "只 フォロ-",
    follow_state: str = "primary",
) -> View:
    """Reproduces `/tmp/follow_friends_paused2_scene.json` (Profile without visible PID)."""
    return _view(
        El("button", (0.0, 0.0219, 0.3944, 0.0437), header_text, "secondary"),
        El("button", (0.7796, 0.0365, 0.1833, 0.0385), "名刺プロック", "secondary"),
        El("button", (0.4333, 0.4083, 0.2556, 0.0458), "只名刺をもらう", "primary"),
        El("button", (0.7074, 0.4083, 0.2556, 0.0458), follow_text, follow_state),
        El("button", (0.0389, 0.8208, 0.4611, 0.0583), "基本情報", "secondary"),
        El("button", (0.5, 0.8208, 0.463, 0.0583), "活動履歷", "secondary"),
        El("text", (0.0815, 0.4854, 0.1481, 0.0323), "テストP"),
        El("text", (0.0815, 0.5281, 0.137, 0.0292), "PLV 82"),
        El("text", (0.0833, 0.5615, 0.1796, 0.025), "合計ファン数"),
        El("text", (0.0778, 0.5833, 0.1944, 0.0302), "2095万人"),
        El("icon", (0.3741, 0.925, 0.0815, 0.0458), "back"),
        El("icon", (0.0815, 0.925, 0.0778, 0.0458), "home"),
        El("icon", (0.8704, 0.9292, 0.0704, 0.0396), "menu"),
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("只 フォロ-", "フォロー"),
        ("只 フォロー", "フォロー"),
        ("只 フォロ一", "フォロー"),
        ("8 フォロ-", "フォロー"),
        ("88 フォロ-", "フォロー"),
        ("只只 フォロ-", "フォロー"),
        ("只 フォローする", "フォローする"),
        ("✓ フォロ-する", "フォローする"),
        ("只 フォロー中", "フォロー中"),
        ("只 フォロ-中", "フォロー中"),
        ("只 フォロー解除", "フォロー解除"),
        ("只 フォロ-解除", "フォロー解除"),
        ("只 相互フォロ-", "相互フォロー"),
        ("相互フォロ一", "相互フォロー"),
    ],
)
def test_canonical_follow_button_label_accepts_icon_noise_and_dashes(raw: str, expected: str):
    assert friends._canonical_follow_button_label(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "名刺プロック",
        "名刺ブロック",
        "ブロック",
        "通報",
        "只 通報",
        "通報 フォロー",
        "削除 フォロー",
        "未フォロー",
        "非フォロー",
        "被フォロー",
        "名刺フォロー",
        "をフォロー",
        "フォロー数",
        "フォロワー",
        "フォロ",
        "只名刺をもらう",
        "8プロフィール",
        "ユーザーをフォロー",
    ],
)
def test_canonical_follow_button_label_rejects_forbidden_and_unrelated(bad: str):
    assert friends._canonical_follow_button_label(bad) == ""


def test_wave72b_paused2_scene_replay_and_fail_closed_negatives():
    # Replay saved live scene JSON when present on disk, plus embedded fixture.
    saved = Path("/tmp/follow_friends_paused2_scene.json")
    views = [_paused2_profile_view()]
    if saved.exists():
        raw_scene = json.loads(saved.read_text(encoding="utf-8"))
        views.append(View.parse(raw_scene["payload"]))

    for v in views:
        assert friends._is_profile_screen(v) is True
        friends._guard_scene(v)
        outcome, target = friends._classify_search_result(v)
        assert outcome == "followable"
        assert target is not None
        assert target.text == "只 フォロ-"
        assert target.state == "primary"
        assert target.box == (0.7074, 0.4083, 0.2556, 0.0458)

    # Profile header with dash lookalikes (`プロフィ-ル` / `プロフィ一ル`) still recognized.
    assert friends._is_profile_screen(_paused2_profile_view(header_text="8プロフィ-ル")) is True
    assert friends._is_profile_screen(_paused2_profile_view(header_text="8プロフィ一ル")) is True

    # Fail-closed negatives: フォロー解除 / フォロー中 / 相互フォロー are NEVER followable.
    for already_lbl in ("只 フォロー解除", "只 フォロ-解除", "只 フォロー中", "只 フォロ-中", "只 相互フォロ-"):
        v_already = _paused2_profile_view(follow_text=already_lbl, follow_state="secondary")
        outcome, target = friends._classify_search_result(v_already)
        assert outcome == "already_followed"
        assert target is not None and target.text == already_lbl
        assert friends._is_follow_done(v_already) is True

    # Forbidden buttons (ブロック / 通報) or unrelated screens stay pending, never followable.
    for bad_lbl in ("ブロック", "名刺プロック", "通報", "只名刺をもらう"):
        v_bad = _paused2_profile_view(follow_text=bad_lbl, follow_state="primary")
        assert friends._classify_search_result(v_bad) == ("pending", None)
        assert friends._is_follow_done(v_bad) is False

    unrelated = _view(
        El("button", (0.0, 0.02, 0.35, 0.04), "ホーム", "secondary"),
        El("button", (0.70, 0.40, 0.25, 0.05), "通報", "primary"),
        El("button", (0.40, 0.40, 0.25, 0.05), "ブロック", "secondary"),
    )
    assert friends._is_profile_screen(unrelated) is False
    assert friends._classify_search_result(unrelated) == ("pending", None)

    # Forbidden modals (`通報` / `ブロック` / `フォロー解除`) are never confirmed.
    for bad_title in ("フォロー解除確認", "ブロック確認", "通報確認"):
        bad_modal = _view(
            El("dialog", (0.08, 0.30, 0.84, 0.35), bad_title),
            El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
            El("button", (0.55, 0.56, 0.30, 0.06), "OK", "primary"),
        )
        assert friends._is_follow_confirm_modal(bad_modal) is False


def test_wave72b_follow_friends_starts_from_parked_profile_and_follows_three_ids():
    id1, id2, id3 = "AP7ZZNLC", "LSU36XWQ", "N6UVFTEA"
    parked_profile = _paused2_profile_view()
    scenes = [
        # Parked on Profile without PID -> back to フレンド -> QID検索 -> search id1
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id1} 0"),
        _paused2_profile_view(follow_text="只 フォロ-"),
        _paused2_profile_view(follow_text="只 フォロー解除", follow_state="secondary"),
        # Back -> フレンド -> QID検索 -> search id2 (already followed as `只 フォロ-中`)
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id2} 0"),
        _paused2_profile_view(follow_text="只 フォロ-中", follow_state="secondary"),
        # Back -> フレンド -> QID検索 -> search id3 -> follow `只 フォロ一`
        _live_friend_list_view(),
        _live_id_search_modal_view(),
        _live_id_search_modal_view(input_text=f"{id3} 0"),
        _paused2_profile_view(follow_text="只 フォロ一"),
        _paused2_profile_view(follow_text="只 フォロ-解除", follow_state="secondary"),
    ]
    run = ScriptedRun(
        {"ids": f"{id1},{id2},{id3}"},
        scenes,
        initial_view=parked_profile,
    )
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]

    assert summary == f"followed=['{id1}', '{id3}'], already=['{id2}'], not_found=[]"
    assert run.home_calls == 1
    assert run.events == [
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id1),
        ("tap", "決定"),
        ("tap", "只 フォロ-"),
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id2),
        ("tap", "決定"),
        ("tap", "back"),
        ("tap", "QID検索"),
        ("tap", "0"),
        ("text", id3),
        ("tap", "決定"),
        ("tap", "只 フォロ一"),
    ]
    assert ("tap", "只 フォロー解除") not in run.events
    assert ("tap", "只 フォロ-中") not in run.events
    assert ("tap", "只 フォロ-解除") not in run.events
    assert ("tap", "名刺プロック") not in run.events
    assert ("tap", "只名刺をもらう") not in run.events


# ---------------------------------------------------------------------------
# Wave 72C: Truncated `"フォロ"` on verified `state="primary"` Profile button
# ---------------------------------------------------------------------------

def _paused3_profile_view(
    *,
    pid: str = "N6UVFTEA",
    follow_text: str = "フォロ",
    follow_kind: str = "button",
    follow_state: str = "primary",
    extra: tuple[El, ...] = (),
) -> View:
    """Reproduces `/tmp/follow_friends_paused3_scene.json` (truncated `"フォロ"` primary button)."""
    return _view(
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "プロフィール", "secondary"),
        El("button", (0.7852, 0.0396, 0.1722, 0.0312), "名刺プロック", "secondary"),
        El("button", (0.4333, 0.4083, 0.2556, 0.0458), "只名刺をもらう", "primary"),
        El(follow_kind, (0.7074, 0.4083, 0.2556, 0.0458), follow_text, follow_state),
        El("button", (0.0389, 0.8208, 0.4611, 0.0583), "基本情報", "secondary"),
        El("button", (0.5, 0.8208, 0.463, 0.0583), "活動履歴", "secondary"),
        El("text", (0.2944, 0.3375, 0.2204, 0.0208), f"PID {pid}"),
        El("text", (0.0833, 0.5302, 0.1315, 0.026), "PLv 85"),
        El("icon", (0.3741, 0.925, 0.0815, 0.0458), "back"),
        El("icon", (0.0815, 0.925, 0.0778, 0.0458), "home"),
        El("icon", (0.8704, 0.9292, 0.0704, 0.0396), "menu"),
        *extra,
    )


def test_wave72c_paused3_scene_replay_and_direct_follow():
    saved = Path("/tmp/follow_friends_paused3_scene.json")
    views = [_paused3_profile_view()]
    if saved.exists():
        raw_scene = json.loads(saved.read_text(encoding="utf-8"))
        views.append(View.parse(raw_scene["payload"]))

    for v in views:
        assert friends._is_profile_screen(v) is True
        assert friends._ocr_has_friend_id(v, "N6UVFTEA") is True
        friends._guard_scene(v)
        outcome, target = friends._classify_search_result(v)
        assert outcome == "followable"
        assert target is not None
        assert target.kind == "button"
        assert target.state == "primary"
        assert target.text == "フォロ"
        assert target.box == (0.7074, 0.4083, 0.2556, 0.0458)

    # Icon-prefixed truncated `"只 フォロ"` on a primary Profile button is also accepted.
    v_icon = _paused3_profile_view(follow_text="只 フォロ", follow_state="primary")
    outcome, target = friends._classify_search_result(v_icon)
    assert outcome == "followable"
    assert target is not None and target.text == "只 フォロ"

    # End-to-end replay starting directly on the parked paused3 Profile screen.
    run = ScriptedRun(
        {"ids": "N6UVFTEA"},
        [_paused3_profile_view(follow_text="フォロー解除", follow_state="secondary")],
        initial_view=views[-1],
    )
    summary = asyncio.run(friends.follow_friends(run))  # type: ignore[arg-type]
    assert summary == "followed=['N6UVFTEA'], already=[], not_found=[]"
    assert run.home_calls == 1
    assert run.events == [("tap", "フォロ")]
    assert ("tap", "名刺プロック") not in run.events
    assert ("tap", "只名刺をもらう") not in run.events


@pytest.mark.parametrize(
    "follow_kind,follow_state,follow_text",
    [
        ("button", "secondary", "フォロ"),
        ("button", "dim", "フォロ"),
        ("button", "", "フォロ"),
        ("button", "secondary", "只 フォロ"),
        ("button", "dim", "只 フォロ"),
        ("text", "primary", "フォロ"),
        ("text", "", "フォロ"),
        ("button", "primary", "未フォロ"),
        ("button", "primary", "非フォロ"),
        ("button", "primary", "をフォロ"),
        ("button", "primary", "名刺フォロ"),
        ("button", "primary", "相互フォロ"),
        ("button", "primary", "フォロワー"),
        ("button", "primary", "ブロック フォロ"),
        ("button", "primary", "通報 フォロ"),
    ],
)
def test_wave72c_truncated_follow_fail_closed_negatives(
    follow_kind: str,
    follow_state: str,
    follow_text: str,
):
    v = _paused3_profile_view(
        follow_kind=follow_kind,
        follow_state=follow_state,
        follow_text=follow_text,
    )
    assert friends._classify_search_result(v) == ("pending", None)
    assert friends._is_follow_done(v) is False


def test_wave72c_truncated_follow_rejected_off_profile_and_in_modals():
    # Non-profile screen (even with a primary "フォロ" button) must stay pending.
    non_profile = _view(
        El("text", (0.10, 0.45, 0.40, 0.04), "テストP"),
        El("button", (0.65, 0.45, 0.25, 0.06), "フォロ", "primary"),
    )
    assert friends._is_profile_screen(non_profile) is False
    assert friends._classify_search_result(non_profile) == ("pending", None)

    # Friends list bottom secondary `"フォロ"` tab must stay pending.
    assert friends._classify_search_result(_live_friend_list_view()) == ("pending", None)

    # Profile screen with an open dialog must NOT accept truncated `"フォロ"`.
    with_dialog = _paused3_profile_view(
        extra=(El("dialog", (0.08, 0.30, 0.84, 0.35), "確認"),),
    )
    assert friends._is_profile_screen(with_dialog) is False
    assert friends._classify_search_result(with_dialog) == ("pending", None)

    # Confirm modal button reading only `"フォロ"` must NOT be accepted.
    confirm_modal = _view(
        El("dialog", (0.08, 0.30, 0.84, 0.35), "フォロー確認"),
        El("button", (0.15, 0.56, 0.30, 0.06), "キャンセル", "secondary"),
        El("button", (0.55, 0.56, 0.30, 0.06), "フォロ", "primary"),
    )
    assert friends._find_follow_confirm_button(confirm_modal) is None

    # Default _canonical_follow_button_label("フォロ") stays rejected.
    assert friends._canonical_follow_button_label("フォロ") == ""
    assert friends._canonical_follow_button_label("只 フォロ") == ""
