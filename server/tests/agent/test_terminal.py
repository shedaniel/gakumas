from types import SimpleNamespace as NS
from unittest.mock import patch
import json

from gk.agent import terminal
from gk.agent.produce import ProduceState


def _stub_rust(**overrides):
    """Delegate all non-overridden attributes (e.g. `rust_strip_icon_glyphs`,
    `rust_fold_jp_ocr`) to the real `gk_py` extension module."""
    real = terminal._rust.load()

    class _RustStub:
        def __getattr__(self, name):
            if name in overrides:
                return overrides[name]
            return getattr(real, name)

    return _RustStub()


def _live_plan_memories(plan: str, count: int = 4) -> list[dict]:
    """Select `count` valid memories for `plan` from `$GK_DATA/inventory/memories.json`
    so live Rust `produce_terminal` tests stay immune to inventory index shifts."""
    from gk.agent import slot20
    from gk.exam import master

    prefix = {"センス": "p_card-01-", "ロジック": "p_card-02-", "アノマリー": "p_card-03-"}[plan]
    other_prefixes = tuple(
        p for k, p in (("センス", "p_card-01-"), ("ロジック", "p_card-02-"), ("アノマリー", "p_card-03-")) if k != plan
    )
    inv_path = master.master_dir().parent / "inventory" / "memories.json"
    data = json.loads(inv_path.read_text())
    picked: list[dict] = []
    for i, m in enumerate(data.get("memories", [])):
        if m.get("plan") != plan:
            continue
        cards = m.get("cards") or []
        if not cards:
            continue
        if any((c.get("id") or "").startswith(other_prefixes) for c in cards):
            continue
        prod = next((c for c in cards if c.get("produce")), cards[0])
        cid = prod.get("id") or ""
        cname = prod.get("name") or ""
        if not cid.startswith(prefix) or not cname or prod.get("custom") is not None:
            continue
        iid, name, inferred_plan = slot20.infer_memory_idol_and_plan(m, master_dir=master.master_dir())
        if inferred_plan != plan:
            continue
        rec = dict(m, idx=m.get("idx", i), idol_card_id=iid, idol_name=name)
        picked.append(slot20.memory_snapshot(rec, {}))
        if len(picked) == count:
            return picked
    raise AssertionError(f"need {count} {plan} memories in {inv_path}, found {len(picked)}")


def test_shop_prices_all_cards_and_hold():
    st = ProduceState("case", deck=["眠気"], p_points=100)
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    cards = [NS(name=n, price=50, el=NS(state="", kind="tile", text=n, centre=(.2,.3)))
             for n in ["存在感", "ハイタッチ"]]
    def run(state, choices, deals):
        assert choices == [{"kind":"save"}, {"kind":"card","price":50,"name":"存在感"},
                           {"kind":"card","price":50,"name":"ハイタッチ"}]
        return dict(best_index=2, ranked=[dict(index=i,mean_grade=v) for i,v in enumerate([50,30,60])])
    with patch.object(terminal, "evaluate", run):
        ranked, _, _ = terminal.shop(st, cs, cards, [], 4, list)
    assert ranked[0]["target"] == "ハイタッチ" and ranked[0]["delta_vs_base"] == 10


def test_no_exam_healing_in_live_state():
    st = ProduceState("case", week=8, stamina=7, p_points=101, deck=["眠気"],
                      growth_reading={"growth_pct":{"vo":20,"da":21,"vi":22}})
    def run(master, rules, request, setup, model):
        req = json.loads(request)
        assert req["stamina"] == 7 and req["p_points"] == 101 and req["week"] == 8
        assert req["config"]["deals"] == len(req["seeds"]) == 32
        assert req["config"]["exam_rollouts"] == 128
        return {}
    with patch.object(terminal,"setup_for",return_value={}), patch.object(terminal._rust, "resolve_policy_model", return_value=object()), patch.object(terminal._rust,"load",
            return_value=_stub_rust(produce_terminal=run)):
        assert terminal.evaluate(st,[{"kind":"save"}],32)["horizon"] == 18


def test_verified_migration_persists_and_rejects_other_campaigns():
    state = ProduceState("resume", campaign_parent="parent", campaign_origin="start")
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=object())):
        try:
            terminal.migrate(state, "other")
        except ValueError:
            pass
        else:
            raise AssertionError("wrong origin accepted")
        assert state.terminal_version == 0
        terminal.migrate(state, "start")
        assert ProduceState.from_dict(state.to_dict()).terminal_version == 1


def test_reward_full_belt():
    state = ProduceState("case", drinks=["A", "B", "C"])
    def run(state, choices, deals):
        assert len(choices) == 4 and choices[2]["index"] == 1
        return dict(ranked=[dict(index=2,mean_grade=100,delta_vs_base=30,
                                 win_rate_vs_base=.9,paired_se_vs_base=1)])
    with patch.object(terminal,"evaluate", run):
        rows, _ = terminal.rewards(state, ["D"], 32, "drink", True)
        assert rows[0].resulting_drinks == ("A","D","C") and rows[0].replaced == "B"


def test_slow_decision_rebinds_fresh_target_and_never_recalculates_changed_balance():
    import asyncio
    import time
    from gk.agent import produce
    calls = []
    def calculate(master, rules, request, setup, model):
        calls.append(request)
        return {"ranked":[]}
    def make_reader(x, label="削除 100"):
        reads = {"n": 0}
        async def read(want, what):
            reads["n"] += 1
            view = NS(ts=time.time()+1+reads["n"]*0.01, x=x, label=label, drift=reads["n"])
            assert want(view)
            return view
        return read
    async def step(text):
        pass
    async def scout(run, view, state, deals, guard):
        if getattr(run, "change", False) and view.ts > 1:
            state.p_points -= getattr(view, "drift", 1)
        await asyncio.to_thread(terminal.evaluate, state, [{"kind":"save"}], deals)
        return {"screen":"consult", "planned_tap":{"label":view.label, "point":[view.x,.5]}}
    state = ProduceState("test", terminal_version=1, p_points=150,
                         growth_reading={"growth_pct":{"vo":20,"da":21,"vi":22}})
    guard = NS(classify=lambda v: NS(dangerous=False))
    old = NS(ts=1, x=.2, label="削除 ©100", drift=0)
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=calculate)), patch.object(
            produce, "_scout_live_scene", scout):
        # Minor box shift (<=0.03) and P-coin glyph jitter (`©100` vs `100`) rebind the fresh target.
        run = NS(scene=make_reader(.22, "削除 100"), step=step, change=False)
        fresh, report = asyncio.run(terminal.scout(run, old, state, 32, guard))
        assert fresh.ts > 1 and report["planned_tap"]["point"][0] == .22 and len(calls) == 1
        asyncio.run(terminal.scout(run, fresh, state, 32, guard))
        assert len(calls) == 1
        # A large shift (>0.03) rejects the fresh target as a moved/changed offer.
        _, held = asyncio.run(terminal.scout(NS(scene=make_reader(.7, "削除 100"), step=step, change=False), old, state, 32, guard))
        assert held["planned_tap"] is None
        assert held["recommendation"]["action"] == "wait_offer_changed"
        # Persistent balance drift fails closed after bounded replanning without mutating state.
        _, held = asyncio.run(terminal.scout(NS(scene=make_reader(.22, "削除 100"), step=step, change=True), old, state, 32, guard))
        assert held["planned_tap"] is None
        assert held["recommendation"]["action"] == "wait_offer_changed"
        assert state.p_points == 150 and len(calls) == 2 + terminal._INPUT_CHANGE_REPLAN_LIMIT + 1


def test_weekly_forecast_worker_survives_activity_confirmation():
    import asyncio
    import os
    import pytest
    from pathlib import Path
    from gk.agent import produce

    data = Path(os.environ.get("GK_DATA", "../data"))
    source = next(data.glob("produce/runs/20261213-140710-*.json"), None)
    if not source:
        pytest.skip("private W11 allowance menu absent")
    state = ProduceState.from_dict(json.loads(source.read_text()))
    from gk.agent import activity_schedule
    event = state.history[-1]
    activity_schedule.sent(state, event["recommendation"], event["ts"])
    with (data/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])

    async def check():
        state._weekly_task = asyncio.current_task()
        async def scout(run, view, trial, deals, guard):
            assert not hasattr(trial, "_weekly_task")
            state.weekly_forecasts = [{"week": 11}]
            return produce.scout_scene(view, trial, guard=guard)
        with patch.object(produce, "_scout_live_scene", scout):
            _, report = await terminal.scout(NS(), view, state, 32, produce.ProduceGuard())
        assert report["planned_tap"]["label"] == "活動支給"
        assert state._weekly_task is asyncio.current_task()
        assert state.weekly_forecasts == [{"week": 11}]
    asyncio.run(check())


def test_full_shop_drink_prices_three_slots_and_preserves_intent():
    from gk.agent import produce as p

    held = ["アイスコーヒー", "初星ホエイプロテイン", "初星ホエイプロテイン"]
    st = ProduceState("case", drinks=held, p_points=100, terminal_version=1)
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    name = "ブーストエキス"
    drink = NS(name=name, price=50, el=NS(state="", kind="tile", text=name, centre=(.2,.3)))

    # 相談 enforces the live 3/3 P-drink limit (`Pドリンク所持上限`) and never buys shop drinks when full.
    def run_shop(state, choices, deals):
        assert choices == [dict(kind="save")]
        return dict(best_index=0, ranked=[dict(index=0, mean_grade=50)])

    with patch.object(terminal, "evaluate", run_shop):
        ranked, _, options = terminal.shop(st, cs, [], [drink], 4, list)
    assert ranked == [] and len(options) == 1

    # Reward drink pickers with 3 held drinks still price all 3 replacement slots and preserve intent.
    def run_reward(state, choices, deals):
        assert choices == [dict(kind="save")] + [dict(kind="drink", name=name, index=i) for i in range(3)]
        return dict(best_index=2, ranked=[
            dict(index=i, mean_grade=v, delta_vs_base=v - 50, win_rate_vs_base=0.5, paired_se_vs_base=1.0)
            for i, v in ((2, 60), (3, 60), (0, 50), (1, 30))
        ])

    with patch.object(terminal, "evaluate", run_reward):
        reward_rows, _ = terminal.rewards(st, [name], 4, "drink", True)
    best_row = reward_rows[0]
    assert best_row.replace_slot == 1 and list(best_row.resulting_drinks) == [held[0], name, held[2]]
    p._remember_replacement(st, dict(
        pick=best_row.candidate,
        replace_slot=best_row.replace_slot,
        replaced=best_row.replaced,
        resulting_drinks=list(best_row.resulting_drinks),
    ))
    st = ProduceState.from_dict(st.to_dict())
    rows = [p.OverflowDrinkRow(i, "held" if i else "received", n, (.7, .1*i), i > 0, n)
            for i, n in enumerate([name, *held])]
    dp = p.DrinkPickScreen(is_overflow=True, overflow_rows=rows, confirm_el=NS(state="primary", text="残す", centre=(.5,.8)))
    with patch.object(terminal, "rewards", side_effect=AssertionError("repriced paid replacement")):
        for i in [3, 0]:
            rec = p._overflow_plan(dp, st, 4, {})["recommendation"]
            assert rec["row_index"] == i
            rows[i].selected = not rows[i].selected
        rec = p._overflow_plan(dp, st, 4, {})["recommendation"]
        assert rec["action"] == "confirm_overflow"
        assert rec["resulting_drinks"] == [name, held[0], held[1]]
    assert st.drinks == held


def test_stale_overflow_is_repriced_against_all_held():
    from gk.agent import produce as p

    st = ProduceState("case", drinks=["A", "B", "C"], terminal_version=1,
                      pending_drink_replace=dict(pick="X", replace_slot=1, replaced="B", resulting_drinks=["A","X","C"]))
    rows = [p.OverflowDrinkRow(i, "held" if i else "received", n, (.7, .1*i), i == 0, n)
            for i, n in enumerate("DABC")]
    dp = p.DrinkPickScreen(is_overflow=True, overflow_rows=rows)
    with patch.object(terminal, "rewards", return_value=([NS(resulting_drinks=list("ABC"))], {})) as rank:
        rec = p._overflow_plan(dp, st, 4, {"parsed": {}})["recommendation"]
        trial, *args = rank.call_args.args
        assert trial.drinks == list("ABC") and args == [["D"], 4, "drink", True]
        assert rec["deselect"] and rec["row_index"] == 0


def test_terminal_effort_env_and_cache_key_separation(monkeypatch):
    import pytest

    st = ProduceState("case", week=8, stamina=20, p_points=100, deck=["眠気"],
                      growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}})
    choices = [{"kind": "save"}]

    monkeypatch.delenv("GK_TERMINAL_EFFORT", raising=False)
    with patch.object(terminal, "setup_for", return_value={}):
        assert terminal.terminal_effort() == "lossless"
        _, req_default, key_default = terminal.comparison_inputs(st, choices, 16)
        assert "effort" not in req_default

        monkeypatch.setenv("GK_TERMINAL_EFFORT", "lossless")
        _, req_lossless, key_lossless = terminal.comparison_inputs(st, choices, 16)
        assert "effort" not in req_lossless
        assert key_lossless == key_default

        seen_keys = {key_default}
        for tier in ("high", "balanced", "semifast", "fast", "turbofast"):
            monkeypatch.setenv("GK_TERMINAL_EFFORT", tier.upper())
            assert terminal.terminal_effort() == tier
            _, req_tier, key_tier = terminal.comparison_inputs(st, choices, 16)
            assert req_tier["effort"] == tier
            assert key_tier not in seen_keys
            seen_keys.add(key_tier)
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
        assert terminal.terminal_effort() == "semifast"
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "turbofast")
        assert terminal.terminal_effort() == "turbofast"

        for bad in ("turbo_fast", "invalid_tier"):
            monkeypatch.setenv("GK_TERMINAL_EFFORT", bad)
            with pytest.raises(ValueError, match="unsupported GK_TERMINAL_EFFORT"):
                terminal.comparison_inputs(st, choices, 16)


def test_setup_for_validates_prebattle_and_observed_challenge_items(tmp_path):
    import pytest

    challenge = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    origin_id = "origin-w1"

    def write_origin(*, empty_slots=0):
        origin_payload = {
            "run_id": origin_id,
            "idol": "葛城リーリヤ【Agitato】",
            "dry_run": False,
            "terminal_setup": {"challenge": challenge},
            "history": [{
                "recommendation": {"action": "start_produce", "challenge_empty_slots": empty_slots},
                "planned_tap": {"label": "プロデュース開始"},
            }],
        }
        (runs_dir / f"{origin_id}.json").write_text(json.dumps(origin_payload, ensure_ascii=False))

    write_origin(empty_slots=0)
    st = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                      items=["天性の才能"])
    st.run_data_dir = tmp_path
    assert terminal.setup_for(st)["challenge"] == challenge

    # Observed wrong Challenge items in state.items or setup_challenge_equipped must still reject.
    st_bad_items = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                                items=["天性の才能", "メイクアップミラー"])
    st_bad_items.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st_bad_items)

    st_bad_equipped = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                                   items=["天性の才能"], setup_challenge_equipped=["メイクアップミラー"])
    st_bad_equipped.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st_bad_equipped)

    # Matching equipped items pass before inventory scan.
    st_equipped = ProduceState("resume", idol="葛城リーリヤ【Agitato】", campaign_origin=origin_id,
                               items=["天性の才能"], setup_challenge_equipped=list(challenge))
    st_equipped.run_data_dir = tmp_path
    assert terminal.setup_for(st_equipped)["challenge"] == challenge

    # Empty pre-battle Challenge lists require verified challenge_empty_slots == 0 at start_produce.
    write_origin(empty_slots=1)
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st)


def test_comparison_inputs_allows_absent_growth_reading_before_map():
    st = ProduceState("case", week=1, stamina=45, max_stamina=45, p_points=110, deck=["眠気"],
                      growth_reading=None)
    with patch.object(terminal, "setup_for", return_value={}):
        _, req_none, _ = terminal.comparison_inputs(st, [{"kind": "save"}], 8)
    assert "growth_pct" not in req_none

    st.growth_reading = {"growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}}
    with patch.object(terminal, "setup_for", return_value={}):
        _, req_obs, _ = terminal.comparison_inputs(st, [{"kind": "save"}], 8)
    assert req_obs["growth_pct"] == [20.1, 28.9, 20.1]


def test_weekly_terminal_stamina_reread_and_hud_guard():
    import asyncio
    import os
    import time
    from pathlib import Path
    import cv2
    import numpy as np
    from gk.agent import produce
    from gk.agent.scene import El, View

    data = Path(os.environ.get("GK_DATA", "../data"))
    ev_dir = data / "produce/evidence/20261214-173638-初-legend-葛城リーリヤ_Agitato_"
    if ev_dir.is_dir():
        recs = [json.loads(line) for line in (ev_dir / "events.jsonl").read_text().splitlines()]
        snap = next(r for r in recs if r["seq"] == 383)["snapshot"]
        s104 = next(r for r in recs if r["seq"] == 385)["scene"]
        s105 = next(r for r in recs if r["seq"] == 389)["scene"]
        scene_104 = produce._as_view(s104)
        scene_105_fresh = produce._as_view({**s105, "ts": time.time() + 10.0})
        img_104 = cv2.imread(str(ev_dir / "scene-104.png"))
        assert img_104 is not None

        def make_state():
            return ProduceState(
                run_id="replay-seq385",
                idol=snap["idol"],
                plan=snap["plan"],
                specialty="ダンス",
                family=snap["family"],
                week=snap["week"],
                stamina=snap["stamina"],
                max_stamina=snap["max_stamina"],
                p_points=snap["p_points"],
                stats=dict(snap["stats"]),
                drinks=list(snap["drinks"]),
                items=list(snap["items"]),
                deck=list(snap["deck"]),
                growth_reading=snap["growth_reading"],
                terminal_version=1,
                campaign_origin=snap["campaign_origin"],
                terminal_setup=snap["terminal_setup"],
            )
    else:
        def _w3_view(stamina_text: str, ts: float) -> View:
            return View([
                El("button", (0.0444, 0.0187, 0.2222, 0.0917), "中間まで 7週", "secondary"),
                El("text", (0.4093, 0.0365, 0.1926, 0.0323), stamina_text),
                El("button", (0.3889, 0.0729, 0.2241, 0.0333), "110", "dim"),
                El("text", (0.7833, 0.0250, 0.1241, 0.0240), "審查基準"),
                El("text", (0.7481, 0.0646, 0.0630, 0.0219), "300"),
                El("icon", (0.8259, 0.4844, 0.1296, 0.0917), "P手帳"),
                El("text", (0.2611, 0.5302, 0.1389, 0.0333), "230"),
                El("icon", (0.4556, 0.4740, 0.1278, 0.0896), "305"),
                El("icon", (0.6352, 0.4562, 0.1370, 0.1062), "407"),
                El("text", (0.2611, 0.5875, 0.0963, 0.0187), "20.1%"),
                El("icon", (0.4259, 0.5302, 0.1333, 0.0771), "28.9%"),
                El("text", (0.6278, 0.5865, 0.1315, 0.0219), "20.1%"),
                El("text", (0.3463, 0.6667, 0.3130, 0.0208), "行動を選択してください"),
                El("text", (0.3148, 0.8302, 0.1481, 0.0281), "おでかけ"),
                El("text", (0.5389, 0.8292, 0.1463, 0.0292), "活動支給"),
            ], ts)

        scene_104 = _w3_view("35145", time.time())
        scene_105_fresh = _w3_view("35/45", time.time() + 10.0)
        img_104 = np.zeros((960, 540, 3), dtype=np.uint8)

        def make_state():
            return ProduceState(
                run_id="replay-seq385",
                idol="葛城リーリヤ【Agitato】",
                plan="センス",
                specialty="ダンス",
                family="parameter_buff",
                week=2,
                stamina=40,
                max_stamina=45,
                p_points=110,
                stats={"vo": 130, "da": 303, "vi": 341},
                drinks=["初星ホエイプロテイン"],
                deck=["眠気"],
                growth_reading={"source": "week_schedule", "idol_id": "i_card-kllj-3-022",
                                "growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}},
                terminal_version=1,
            )

    calls = []

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        calls.append(req)
        return {
            "best_index": 0,
            "ranked": [
                {"index": i, "mean_grade": 420.0 - i * 10.0, "delta_vs_base": -float(i),
                 "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.1}
                for i in range(len(req["choices"]))
            ],
        }

    # 1. Slash-misread '35145' is decoded cleanly by `_split_hud_stamina_pp` without using stale stamina=40.
    st_slash = make_state()
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust.load(), "produce_terminal", side_effect=fake_terminal, create=True) if hasattr(
            terminal._rust.load(), "produce_terminal") else patch.object(terminal, "evaluate", side_effect=AssertionError("unexpected evaluate")):
        slash_rep = produce.scout_scene(scene_104, st_slash, deals=32, guard=produce.ProduceGuard())
    assert slash_rep["screen"] == "week_schedule"
    assert slash_rep["parsed"]["stamina"] == 35 and slash_rep["parsed"]["max_stamina"] == 45
    assert calls and calls[-1]["stamina"] == 35 and calls[-1]["max_stamina"] == 45
    calls.clear()

    # 2. When stamina OCR is truly unreadable ('3545', no slash or slash-glyph), offline scout_scene
    # must hold rather than running terminal with stale stamina=40.
    scene_unreadable = View(
        [El(e.kind, e.box, "3545" if e.text == "35145" else e.text, e.state, e.badge, e.tile_class)
         for e in scene_104.elements],
        scene_104.ts,
    )
    st_off = make_state()
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust.load(), "produce_terminal", side_effect=fake_terminal, create=True) if hasattr(
            terminal._rust.load(), "produce_terminal") else patch.object(terminal, "evaluate", side_effect=AssertionError("offline must hold")):
        off_rep = produce.scout_scene(scene_unreadable, st_off, deals=32, guard=produce.ProduceGuard())
    assert off_rep["screen"] == "week_schedule"
    assert off_rep["recommendation"]["kind"] == "wait_activity"
    assert off_rep["recommendation"]["reason"] == "incomplete week_schedule HUD"
    assert off_rep["planned_tap"] is None
    assert calls == []

    # 3. Live terminal.scout recovers '35/45' via 2x padded crop, evaluates once with stamina=35, and confirms fresh post-sim scene.
    real_rust = terminal._rust.load()
    fake_rust = type("FakeRust", (), {
        "__getattr__": lambda self, name: getattr(real_rust, name),
        "produce_terminal": staticmethod(fake_terminal),
    })()

    crops = []
    steps = []

    def stub_reader(padded):
        crops.append(padded.shape)
        return {
            "size": [padded.shape[1], padded.shape[0]],
            "elements": [{"kind": "text", "box": [0.1, 0.2, 0.8, 0.6], "text": "35/45"}],
        }

    async def read_fresh(want, _what):
        scene_105_fresh.ts = max(scene_105_fresh.ts, time.time() + 1.0)
        assert want(scene_105_fresh)
        return scene_105_fresh

    async def record_step(text):
        steps.append(text)

    stub_run = NS(
        service=NS(reader=stub_reader),
        frame=lambda: asyncio.sleep(0, result=img_104),
        scene=read_fresh,
        step=record_step,
    )
    st_live = make_state()
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=fake_rust):
        out_view, live_rep = asyncio.run(terminal.scout(stub_run, scene_unreadable, st_live, 32, produce.ProduceGuard()))
    assert len(crops) == 1
    assert out_view is scene_105_fresh
    assert len(calls) == 1
    assert calls[0]["week"] == 3 and calls[0]["stamina"] == 35 and calls[0]["max_stamina"] == 45
    assert st_live.week == 3 and st_live.stamina == 35
    assert live_rep["planned_tap"] is not None
    assert any("checking fresh offers" in s for s in steps)


def test_activity_schedule_guards_incomplete_week_schedule_hud():
    from gk.agent import activity_schedule, produce

    st = ProduceState(
        run_id="w11-guard",
        week=11,
        stamina=30,
        max_stamina=45,
        p_points=120,
        stats={"vo": 300, "da": 400, "vi": 500},
        midterm_result={"midterm_rank": 1, "midterm_score": 50000},
        terminal_version=1,
    )
    opt_outing = produce.WeekOption(
        kind="outing", stat=None, sp=False, label="おでかけ",
        box=(0.3, 0.8, 0.15, 0.03), point=(0.375, 0.815),
        el=produce.El("text", (0.3, 0.8, 0.15, 0.03), "おでかけ"),
    )
    opt_allow = produce.WeekOption(
        kind="allowance", stat=None, sp=False, label="活動支給",
        box=(0.5, 0.8, 0.15, 0.03), point=(0.575, 0.815),
        el=produce.El("text", (0.5, 0.8, 0.15, 0.03), "活動支給"),
    )
    opt_rest = produce.WeekOption(
        kind="rest", stat=None, sp=False, label="休む",
        box=(0.7, 0.8, 0.15, 0.03), point=(0.775, 0.815),
        el=produce.El("text", (0.7, 0.8, 0.15, 0.03), "休む"),
    )
    ws = produce.WeekStatus(
        week=11, total_weeks=18, midterm_week=10, weeks_remaining=7, weeks_to_exam=7,
        phase="final", stamina=None, max_stamina=None, p_points=120,
        stats={"vo": 300, "da": 400, "vi": 500}, options=[opt_outing, opt_allow, opt_rest],
    )
    view = produce.View([opt_outing.el, opt_allow.el, opt_rest.el], ts=100.0)
    result = {"screen": "week_schedule", "parsed": {}, "recommendation": None, "planned_tap": None}
    with patch.object(terminal, "activity", side_effect=AssertionError("must hold before terminal.activity")):
        activity_schedule.plan(st, ws, view, result, deals=32)
    assert result["planned_tap"] is None
    assert result["recommendation"]["kind"] == "wait_activity"
    assert result["recommendation"]["reason"] == "incomplete week_schedule HUD"


def test_week_schedule_confirm_holds_closing_animation_frame():
    import os
    from pathlib import Path
    from gk.agent import produce
    from gk.agent.scene import El, View

    data = Path(os.environ.get("GK_DATA", "../data"))
    ev_dir = data / "produce/evidence/20261214-180236-初-legend-葛城リーリヤ_Agitato_"
    if ev_dir.is_dir():
        recs = [json.loads(line) for line in (ev_dir / "events.jsonl").read_text().splitlines()]
        scene_006 = produce._as_view(next(r for r in recs if r["seq"] == 26)["scene"])
        scene_030 = produce._as_view(next(r for r in recs if r["seq"] == 30)["scene"])
    else:
        scene_006 = View([
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "中間まで 7週", "secondary"),
            El("text", (0.4093, 0.0375, 0.1926, 0.0323), "35/45"),
            El("button", (0.3889, 0.0729, 0.2241, 0.0333), "110", "dim"),
            El("icon", (0.8222, 0.4844, 0.1296, 0.0896), "P手帳"),
            El("text", (0.2611, 0.5302, 0.1389, 0.0333), "230"),
            El("icon", (0.4574, 0.4740, 0.1259, 0.0896), "305"),
            El("icon", (0.6315, 0.4583, 0.1370, 0.1021), "407"),
            El("text", (0.2593, 0.5875, 0.0981, 0.0187), "20.1%"),
            El("icon", (0.4259, 0.5219, 0.1333, 0.0844), "28.9%"),
            El("text", (0.6278, 0.5865, 0.1315, 0.0208), "20.1%"),
            El("button", (0.2, 0.6271, 0.6037, 0.0563), "主にPポイントを消費して体カを回復します。", "secondary"),
            El("text", (0.3185, 0.8208, 0.1370, 0.0219), "おでかけ"),
            El("button", (0.5130, 0.7281, 0.2074, 0.1375), "活動支絲", "secondary"),
        ], 1797271445.20)
        scene_030 = View([
            El("button", (0.0444, 0.0292, 0.2222, 0.0917), "7週 中間まで", "secondary"),
            El("button", (0.1056, 0.6604, 0.7907, 0.0448), "素敵なお仕事", "primary"),
            El("text", (0.1167, 0.7146, 0.7389, 0.0240), "スキルカードチェンジ時、ビジュアルが400以上"),
            El("button", (0.8537, 0.9073, 0.1111, 0.0625), "↓", "dim"),
        ], 1797271477.83)

    st = ProduceState(
        run_id="replay-seq26",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        specialty="ダンス",
        family="parameter_buff",
        week=3,
        stamina=35,
        max_stamina=45,
        p_points=110,
        stats={"vo": 230, "da": 305, "vi": 407},
        items=["天性の才能"],
        growth_reading={"source": "week_schedule", "idol_id": "i_card-kllj-3-022",
                        "growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}},
        terminal_version=1,
        week_confirm_pending={"week": 3, "ts": 100.0},
    )
    with patch.object(terminal, "evaluate", side_effect=AssertionError("must hold closing schedule frame")):
        held = produce.scout_scene(scene_006, st, deals=32, guard=produce.ProduceGuard())
    assert held["screen"] == "week_schedule"
    assert held["recommendation"]["kind"] == "wait_activity"
    assert held["recommendation"]["reason"] == "waiting for confirmed schedule action to open"
    assert held["planned_tap"] is None
    assert st.week_confirm_pending == {"week": 3, "ts": 100.0}

    pop = produce.scout_scene(scene_030, st, deals=32, guard=produce.ProduceGuard())
    assert pop["screen"] == "popup_reward"
    assert pop["recommendation"]["action"] == "dismiss_popup"
    assert pop["planned_tap"] is not None
    assert st.week_confirm_pending is None

    # Advancing directly to Week 4 clears a Week 3 pending confirmation.
    st.week_confirm_pending = {"week": 3, "ts": 100.0}
    st.growth_reading = None
    w4_view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "中間まで 6週", "secondary"),
        El("text", (0.4093, 0.0375, 0.1926, 0.0323), "40/45"),
        El("button", (0.3889, 0.0729, 0.2241, 0.0333), "110", "dim"),
        El("text", (0.3185, 0.8208, 0.1370, 0.0219), "おでかけ"),
        El("text", (0.5389, 0.8292, 0.1463, 0.0292), "活動支給"),
    ], 1797271500.0)
    with patch.object(terminal, "activity", side_effect=RuntimeError("w4 reached terminal")):
        w4 = produce.scout_scene(w4_view, st, deals=32, guard=produce.ProduceGuard())
    assert w4["screen"] == "week_schedule"
    assert w4["recommendation"]["reason"] == "w4 reached terminal"
    assert st.week_confirm_pending is None


def test_terminal_training_adlib_accepts_lesson_add_and_focus_add(monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    setup = json.loads((root / "tools/exam/agitato_dance_early.json").read_text())
    # Rebind memories from live inventory so this test stays immune to inventory index shifts.
    setup["memories"] = _live_plan_memories("センス")
    st = ProduceState(
        "adlib-case",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        specialty="ダンス",
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=370,
        stats={"vo": 353, "da": 690, "vi": 784},
        deck=["アドリブ+"],
        growth_reading={"growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}},
        terminal_version=1,
    )
    actions = [
        ("アドリブ+", "パラメータ+ Lv1", dict(kind="training", picks=[1, 0, 0], price=40)),
        ("アドリブ+", "好調+ Lv1", dict(kind="training", picks=[0, 1, 0], price=40)),
        ("アドリブ+", "集中追加", dict(kind="training", picks=[0, 0, 1], price=70)),
    ]
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "fast")
    with patch.object(terminal, "setup_for", return_value=setup):
        rows, report = terminal.deck_actions(st, actions, 2, True)
    assert len(rows) == 4
    assert {r.candidate for r in rows} == {None, "パラメータ+ Lv1", "好調+ Lv1", "集中追加"}
    assert all(r.mean_score > 0 for r in rows)
    assert len(report["choices"]) == 4


def test_subset_projection_cache_reuses_hub_report_and_respects_guards():
    import pytest
    from gk.agent.actions import Failed

    st = ProduceState(
        "subset-case",
        week=9,
        stamina=45,
        max_stamina=45,
        p_points=300,
        deck=["楽観的+", "存在感+"],
        growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        terminal_version=1,
    )
    hub_actions = [
        ("楽観的+", "opt_a1", dict(kind="training", picks=[1, 0, 0], price=40)),
        ("楽観的+", "opt_a2", dict(kind="training", picks=[0, 1, 0], price=70)),
        ("存在感+", "opt_b1", dict(kind="training", picks=[1, 0], price=40)),
        ("存在感+", "opt_b2", dict(kind="training", picks=[0, 1], price=70)),
    ]
    menu_a_actions = hub_actions[:2]
    menu_b_actions = hub_actions[2:]
    calls = []

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        calls.append(req)
        ranked = []
        for idx, ch in enumerate(req["choices"]):
            if ch["kind"] == "save":
                row = dict(index=idx, mean_grade=18000.0, delta_vs_base=0.0,
                           win_rate_vs_base=0.5, paired_se_vs_base=0.0, seeds_evaluated=32, eliminated=False)
            elif ch.get("index") == 0 and ch.get("picks") == [1, 0, 0]:
                row = dict(index=idx, mean_grade=18600.0, delta_vs_base=600.0,
                           win_rate_vs_base=0.9, paired_se_vs_base=20.0, seeds_evaluated=32, eliminated=False)
            elif ch.get("index") == 0 and ch.get("picks") == [0, 1, 0]:
                # Safely dominated by opt_a1 beyond 2*SE.
                row = dict(index=idx, mean_grade=18200.0, delta_vs_base=200.0,
                           win_rate_vs_base=0.6, paired_se_vs_base=40.0, seeds_evaluated=8, eliminated=True)
            elif ch.get("index") == 1 and ch.get("picks") == [1, 0]:
                # Eliminated in Hub against opt_a1, but positive vs save -> must NOT project for Card B alone!
                elim = len(req["choices"]) > 3
                row = dict(index=idx, mean_grade=18150.0, delta_vs_base=150.0,
                           win_rate_vs_base=0.7, paired_se_vs_base=30.0,
                           seeds_evaluated=8 if elim else 32, eliminated=elim)
            else:
                row = dict(index=idx, mean_grade=17900.0, delta_vs_base=-100.0,
                           win_rate_vs_base=0.3, paired_se_vs_base=25.0, seeds_evaluated=8, eliminated=True)
            ranked.append(row)
        ranked.sort(key=lambda r: (r["eliminated"], -r["seeds_evaluated"], -r["mean_grade"], r["index"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    cache = {"unrelated-non-json-key": True}
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        # 1. Hub caches full multi-card report.
        sess = {"cache": cache, "keys": [], "fresh": False, "miss": False}
        tok = terminal._session.set(sess)
        try:
            hub_rows, _ = terminal.deck_actions(st, hub_actions, 32, True)
            assert len(calls) == 1 and sess["miss"] is True
            assert hub_rows[0].candidate == "opt_a1"
        finally:
            terminal._session.reset(tok)

        # 2. Menu for Card A hits subset projection without calling Rust or setting miss!
        sess = {"cache": cache, "keys": [], "fresh": False, "miss": False}
        tok = terminal._session.set(sess)
        try:
            a_rows, a_rep = terminal.deck_actions(st, menu_a_actions, 32, True)
            assert len(calls) == 1 and sess["miss"] is False
            assert len(sess["keys"]) == 1
            assert a_rows[0].candidate == "opt_a1" and a_rows[0].delta_vs_base == 600.0
            assert len(a_rep["choices"]) == 3 and a_rep["best_index"] == 1
        finally:
            terminal._session.reset(tok)

        # 3. fresh=True NEVER uses subset fallback for an uncached subset.
        sess_fresh = {"cache": cache, "keys": [], "fresh": True, "miss": False}
        tok = terminal._session.set(sess_fresh)
        try:
            with pytest.raises(Failed, match="campaign inputs changed during calculation"):
                terminal.deck_actions(st, [hub_actions[0]], 32, True)
            assert len(calls) == 1
        finally:
            terminal._session.reset(tok)

        # 4. Card B had an eliminated contender beating save -> rejected by guard -> fresh Rust call!
        sess_b = {"cache": cache, "keys": [], "fresh": False, "miss": False}
        tok = terminal._session.set(sess_b)
        try:
            b_rows, _ = terminal.deck_actions(st, menu_b_actions, 32, True)
            assert len(calls) == 2 and sess_b["miss"] is True
            assert b_rows[0].candidate == "opt_b1"
        finally:
            terminal._session.reset(tok)

        # 5. Changing p_points, tokubetsu_customize_count, custom_cards, or deals changes base_key -> miss.
        for mutate in (
            lambda s: setattr(s, "p_points", 260),
            lambda s: setattr(s, "tokubetsu_customize_count", 1),
            lambda s: s.custom_cards.update({"楽観的+": {"pick_counts": [1, 0, 0]}}),
        ):
            st_changed = terminal._trial_state(st)
            mutate(st_changed)
            before_n = len(calls)
            sess_mut = {"cache": cache, "keys": [], "fresh": False, "miss": False}
            tok = terminal._session.set(sess_mut)
            try:
                terminal.deck_actions(st_changed, menu_a_actions, 32, True)
            finally:
                terminal._session.reset(tok)
            assert len(calls) == before_n + 1 and sess_mut["miss"] is True

        before_n = len(calls)
        sess_deals = {"cache": cache, "keys": [], "fresh": False, "miss": False}
        tok = terminal._session.set(sess_deals)
        try:
            terminal.deck_actions(st, menu_a_actions, 16, True)
        finally:
            terminal._session.reset(tok)
        assert len(calls) == before_n + 1 and sess_deals["miss"] is True


def test_scout_fast_static_screen_check_and_fallbacks():
    import asyncio
    import time
    import numpy as np
    from gk.agent import produce
    from gk.agent.actions import Failed

    def calculate(master, rules, request, setup, model):
        return {"ranked": [{"index": 0, "mean_grade": 18000.0, "delta_vs_base": 0.0,
                            "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.0}]}

    async def step(text):
        pass

    state = ProduceState("fast-recheck", terminal_version=1, p_points=150,
                         growth_reading={"growth_pct": {"vo": 20, "da": 21, "vi": 22}})
    guard = NS(classify=lambda v: NS(dangerous=getattr(v, "danger", False)))
    img_a = np.full((960, 540, 3), 80, dtype=np.uint8)
    img_b = np.full((960, 540, 3), 180, dtype=np.uint8)

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=calculate)),
    ):
        # 1. Static screen (thumb_diff < 1.2) + safe guard reuses view with zero run.scene or second parse!
        frames = [img_a, img_a.copy()]
        scout_calls = []
        scene_calls = []

        async def scout_fn(run, view, st, deals, gd):
            scout_calls.append(view.ts)
            await asyncio.to_thread(terminal.evaluate, st, [{"kind": "save"}], deals)
            return {"screen": "consult", "planned_tap": {"label": "カスタマイズ", "point": [0.5, 0.85]}}

        async def unexpected_scene(want, what):
            scene_calls.append(what)
            return NS(ts=time.time() + 1.0)

        run_static = NS(
            service=NS(grabber=NS(grab=lambda: frames.pop(0))),
            scene=unexpected_scene,
            step=step,
        )
        from gk.agent.scene import El

        anchor_els = [
            El("text", (0.50, 0.08, 0.10, 0.03), "150"),
            El("button", (0.35, 0.80, 0.30, 0.10), "カスタマイズ", "primary"),
        ]
        old_view = NS(ts=1.0, danger=False, dialog=None, elements=anchor_els)
        with patch.object(produce, "_scout_live_scene", scout_fn):
            out_view, rep = asyncio.run(terminal.scout(run_static, old_view, state, 32, guard))
        assert out_view is old_view
        assert rep["planned_tap"]["label"] == "カスタマイズ"
        assert len(scout_calls) == 1 and scene_calls == []

        # 2. Changed screen (global scrim / UI diff >= 1.2) falls back to full fresh run.scene + second parse.
        frames_changed = [img_a, img_b]
        scout_calls.clear()
        scene_calls.clear()

        async def read_fresh(want, what):
            scene_calls.append(what)
            v = NS(ts=time.time() + 1.0, danger=False, dialog=None, elements=anchor_els)
            assert want(v)
            return v

        run_changed = NS(
            service=NS(grabber=NS(grab=lambda: frames_changed.pop(0))),
            scene=read_fresh,
            step=step,
        )
        with patch.object(produce, "_scout_live_scene", scout_fn):
            out_view, _ = asyncio.run(terminal.scout(run_changed, old_view, state, 32, guard))
        assert out_view is not old_view and out_view.ts > 1.0
        assert len(scout_calls) == 2 and len(scene_calls) == 1

        # 3. Grabber error falls back safely to full fresh run.scene.
        scout_calls.clear()
        scene_calls.clear()
        def broken_grab():
            raise RuntimeError("grab failed")
        run_err = NS(service=NS(grabber=NS(grab=broken_grab)), scene=read_fresh, step=step)
        with patch.object(produce, "_scout_live_scene", scout_fn):
            out_view, _ = asyncio.run(terminal.scout(run_err, old_view, state, 32, guard))
        assert out_view is not old_view and len(scout_calls) == 2 and len(scene_calls) == 1

        # 4. Dangerous guard on static screen never takes the fast path (re-reads and raises Failed).
        frames_danger = [img_a, img_a.copy()]
        danger_view = NS(ts=1.0, danger=True, dialog=None, elements=anchor_els)

        async def read_danger(want, what):
            v = NS(ts=time.time() + 1.0, danger=True)
            assert want(v)
            return v

        run_danger = NS(
            service=NS(grabber=NS(grab=lambda: frames_danger.pop(0))),
            scene=read_danger,
            step=step,
        )
        with patch.object(produce, "_scout_live_scene", scout_fn):
            try:
                asyncio.run(terminal.scout(run_danger, danger_view, state, 32, guard))
            except Failed as exc:
                assert "unsafe" in str(exc)
            else:
                raise AssertionError("dangerous static screen accepted")


def test_project_cached_report_alias_and_scout_hub_to_menu_skips_recheck():
    import asyncio
    import time
    from gk.agent import produce

    base_choices = [
        {"kind": "save"},
        {"kind": "training", "index": 0, "picks": [1, 0], "price": 40},
        {"kind": "training", "index": 1, "picks": [0, 1], "price": 70},
    ]
    report = {
        "best_index": 1,
        "choices": list(base_choices),
        "ranked": [
            {"index": 1, "mean_grade": 18500.0, "delta_vs_base": 500.0, "win_rate_vs_base": 0.9, "paired_se_vs_base": 15.0, "seeds_evaluated": 32, "eliminated": False},
            {"index": 0, "mean_grade": 18000.0, "delta_vs_base": 0.0, "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.0, "seeds_evaluated": 32, "eliminated": False},
            {"index": 2, "mean_grade": 17900.0, "delta_vs_base": -100.0, "win_rate_vs_base": 0.2, "paired_se_vs_base": 15.0, "seeds_evaluated": 32, "eliminated": False},
        ],
    }
    # _project_shop_report remains compatible as an alias for save-baselined reports.
    proj_shop = terminal._project_shop_report(base_choices, report, base_choices[:2])
    assert proj_shop is not None and proj_shop["best_index"] == 1 and len(proj_shop["ranked"]) == 2
    # Different baseline is rejected.
    assert terminal._project_cached_report(base_choices, report, base_choices[1:]) is None
    assert terminal._project_shop_report(base_choices[1:], report, base_choices[1:]) is None

    # End-to-end terminal.scout: Hub populates cache (1 miss -> recheck), Menu hits subset (0 miss -> no recheck!).
    st = ProduceState("hub-menu-scout", terminal_version=1, p_points=200, deck=["楽観的+", "存在感+"],
                      growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}})
    rust_calls = []
    scene_calls = []
    mode = {"screen": "hub"}

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        rust_calls.append(req)
        return report

    async def fake_scout(run, view, trial, deals, guard):
        actions = [
            ("楽観的+", "a1", {"kind": "training", "picks": [1, 0], "price": 40}),
            ("存在感+", "b1", {"kind": "training", "picks": [0, 1], "price": 70}),
        ]
        subset = actions if mode["screen"] == "hub" else actions[:1]
        await asyncio.to_thread(terminal.deck_actions, trial, subset, deals, True)
        return {"screen": "consult", "planned_tap": {"label": mode["screen"], "point": [0.5, 0.8]}}

    async def read_fresh(want, what):
        scene_calls.append((mode["screen"], what))
        v = NS(ts=time.time() + 1.0)
        assert want(v)
        return v

    async def step(text):
        pass

    run = NS(scene=read_fresh, step=step)
    guard = NS(classify=lambda v: NS(dangerous=False))
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
        patch.object(produce, "_scout_live_scene", fake_scout),
    ):
        v1, _ = asyncio.run(terminal.scout(run, NS(ts=1.0), st, 32, guard))
        assert len(rust_calls) == 1 and len(scene_calls) == 1
        mode["screen"] = "menu"
        v2 = NS(ts=v1.ts + 1.0)
        out_v2, rep_v2 = asyncio.run(terminal.scout(run, v2, st, 32, guard))
        assert out_v2 is v2 and rep_v2["planned_tap"]["label"] == "menu"
        assert len(rust_calls) == 1 and len(scene_calls) == 1


def test_scout_returns_wait_offer_changed_without_mutating_state_on_transition_or_notap(tmp_path):
    import asyncio
    import time
    import pytest
    from gk.agent import produce
    from gk.agent.actions import Failed

    def calculate(master, rules, request, setup, model):
        return {"ranked": [{"index": 0, "mean_grade": 18000.0, "delta_vs_base": 0.0,
                            "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.0}]}

    async def step(text, kind="info"):
        pass

    def make_state():
        return ProduceState(
            "wait-offer-changed",
            terminal_version=1,
            week=3,
            p_points=150,
            deck=["眠気"],
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 22}},
        )

    guard = NS(classify=lambda v: NS(dangerous=getattr(v, "danger", False)))
    old = NS(ts=1.0, kind="old", danger=False)

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=calculate)),
    ):
        # 1. Screen transition during slow simulation (`card_pick` -> `popup_reward`) returns
        #    `wait_offer_changed` (`planned_tap=None`) without raising `Failed` or copying `trial` mutations.
        async def scout_transition(run, view, trial, deals, gd):
            if view.kind == "old":
                await asyncio.to_thread(terminal.evaluate, trial, [{"kind": "save"}], deals)
                trial.week = 99
                trial.deck.append("stale_card")
                return {"screen": "card_pick", "planned_tap": {"label": "パンプアップ", "point": [0.3, 0.7]}}
            trial.week = 77
            trial.deck.append("should_not_persist")
            return {
                "screen": "popup_reward",
                "screen_info": {"kind": "popup_reward", "cues": ["勢い任せ+"]},
                "parsed": {"acquired_card": "勢い任せ+"},
                "recommendation": {"action": "dismiss_popup"},
                "planned_tap": {"label": "勢い任せ+", "point": [0.5, 0.6]},
            }

        async def read_fresh_popup(want, what):
            v = NS(ts=time.time() + 1.0, kind="popup", danger=False)
            assert want(v)
            return v

        st_trans = make_state()
        with patch.object(produce, "_scout_live_scene", scout_transition):
            out_v, rep = asyncio.run(terminal.scout(NS(scene=read_fresh_popup, step=step), old, st_trans, 32, guard))
        assert out_v.kind == "popup"
        assert rep["screen"] == "popup_reward"
        assert rep["parsed"] == {"acquired_card": "勢い任せ+"}
        assert rep["recommendation"] == {
            "action": "wait_offer_changed",
            "reason": "campaign offer changed during calculation",
        }
        assert rep["planned_tap"] is None
        assert st_trans.week == 3 and st_trans.deck == ["眠気"]

        # 2. Same screen transitioning to a no-tap wait (`planned_tap=None`) returns `wait_offer_changed`
        #    without mutating `state` or crashing.
        async def scout_notap(run, view, trial, deals, gd):
            if view.kind == "old":
                await asyncio.to_thread(terminal.evaluate, trial, [{"kind": "save"}], deals)
                trial.p_points = 1
                return {"screen": "card_pick", "planned_tap": {"label": "パンプアップ", "point": [0.3, 0.7]}}
            trial.p_points = 2
            return {
                "screen": "card_pick",
                "screen_info": {"cues": []},
                "parsed": {},
                "recommendation": {"action": "wait_reward_transition"},
                "planned_tap": None,
            }

        async def read_fresh_notap(want, what):
            v = NS(ts=time.time() + 1.0, kind="notap", danger=False)
            assert want(v)
            return v

        st_notap = make_state()
        with patch.object(produce, "_scout_live_scene", scout_notap):
            out_v2, rep2 = asyncio.run(terminal.scout(NS(scene=read_fresh_notap, step=step), old, st_notap, 32, guard))
        assert out_v2.kind == "notap"
        assert rep2["screen"] == "card_pick"
        assert rep2["screen_info"]["kind"] == "card_pick"
        assert rep2["screen_info"]["summary"] == ""
        assert rep2["recommendation"]["action"] == "wait_offer_changed"
        assert rep2["planned_tap"] is None
        assert st_notap.p_points == 150

        # 3. `checked is None`, `checked["screen"] == "danger"`, or dangerous `fresh` STILL raises `Failed`.
        async def scout_danger_screen(run, view, trial, deals, gd):
            if view.kind == "old":
                await asyncio.to_thread(terminal.evaluate, trial, [{"kind": "save"}], deals)
                return {"screen": "card_pick", "planned_tap": {"label": "パンプアップ", "point": [0.3, 0.7]}}
            return {"screen": "danger", "recommendation": {"action": "abort"}, "planned_tap": None}

        async def read_fresh_danger_screen(want, what):
            v = NS(ts=time.time() + 1.0, kind="danger_screen", danger=False)
            assert want(v)
            return v

        with patch.object(produce, "_scout_live_scene", scout_danger_screen):
            with pytest.raises(Failed, match="campaign offer changed during calculation"):
                asyncio.run(terminal.scout(NS(scene=read_fresh_danger_screen, step=step), old, make_state(), 32, guard))

        async def read_fresh_dangerous_view(want, what):
            v = NS(ts=time.time() + 1.0, kind="popup", danger=True)
            assert want(v)
            return v

        with patch.object(produce, "_scout_live_scene", scout_transition):
            with pytest.raises(Failed, match="unsafe or stale post-simulation screen"):
                asyncio.run(terminal.scout(NS(scene=read_fresh_dangerous_view, step=step), old, make_state(), 32, guard))

    # 4. In `produce_play`, persistent `wait_offer_changed` hits `NO_PLANNED_TAP_MAX_STREAK` (4) and stops safely.
    from gk.agent.scene import El, View

    stub_views = [
        View([El("text", (0.1, 0.1, 0.2, 0.03), f"step{i}")], ts=float(i + 1))
        for i in range(6)
    ]

    class PersistWaitRun:
        def __init__(self):
            self.idx = 0
            self.args = {"dry_run": "0", "max_steps": "6", "deals": "4"}
            self.taps = []
            self.steps = []
            self.service = NS(cfg=NS(data=tmp_path))

        async def scene(self, want=lambda v: True, what="screen", timeout=12.0):
            v = stub_views[min(self.idx, len(stub_views) - 1)]
            if self.idx < len(stub_views) - 1:
                self.idx += 1
            return v

        async def step(self, text, kind="info"):
            self.steps.append((kind, text))

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)

    async def persistent_wait_scout(run, view, state, deals, gd):
        return view, {
            "screen": "card_pick",
            "screen_info": {"kind": "card_pick", "cues": [], "summary": "card pick"},
            "parsed": {},
            "recommendation": {
                "action": "wait_offer_changed",
                "reason": "campaign offer changed during calculation",
            },
            "planned_tap": None,
        }

    async def noop_sleep(_s):
        pass

    r_persist = PersistWaitRun()
    with (
        patch.object(terminal, "scout", persistent_wait_scout),
        patch.object(produce.asyncio, "sleep", noop_sleep),
        patch.object(produce, "_run_battle_handoff", side_effect=AssertionError("unexpected battle")),
    ):
        # Force terminal_version=1 at start so terminal.scout branch runs on every step.
        orig_state_cls = produce.ProduceState
        def make_terminal_state(*a, **kw):
            st_obj = orig_state_cls(*a, **kw)
            st_obj.terminal_version = 1
            return st_obj
        with patch.object(produce, "ProduceState", make_terminal_state):
            summary = asyncio.run(produce.produce_play(r_persist))
    assert summary == "stopped safely: screen=card_pick had no planned tap 4 times"
    assert not r_persist.taps
    saved = json.loads(next((tmp_path / "produce" / "runs").glob("*.json")).read_text())
    assert saved["status"] == "stopped"
    assert len(saved["history"]) == 4

    # 5. In `produce_play`, `screen="result"` + `wait_offer_changed` must NOT prematurely mark `status="done"`;
    #    it waits for the clean next frame and finishes normally on `完了`.
    result_dir = tmp_path / "result_wait"
    result_views = [
        View(
            [
                El("text", (0.2, 0.10, 0.5, 0.04), "プロデュース完了"),
                El("text", (0.2, 0.30, 0.4, 0.04), "最終評価 S"),
                El("text", (0.2, 0.40, 0.4, 0.04), "総合評価 16000"),
                El("button", (0.35, 0.86, 0.3, 0.05), "完了", "primary"),
            ],
            ts=float(10 + i),
        )
        for i in range(2)
    ]

    class ResultWaitRun(PersistWaitRun):
        def __init__(self):
            super().__init__()
            self.service = NS(cfg=NS(data=result_dir))
            self.args = {"dry_run": "0", "max_steps": "4", "deals": "4"}

        async def scene(self, want=lambda v: True, what="screen", timeout=12.0):
            v = result_views[min(self.idx, len(result_views) - 1)]
            if self.idx < len(result_views) - 1:
                self.idx += 1
            return v

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)

    scout_calls = {"n": 0}

    async def result_wait_then_finish(run, view, state, deals, gd):
        scout_calls["n"] += 1
        if scout_calls["n"] == 1:
            return view, {
                "screen": "result",
                "screen_info": {"kind": "result", "cues": [], "summary": "produce result"},
                "parsed": {"rank": "S", "score": 16000},
                "recommendation": {
                    "action": "wait_offer_changed",
                    "reason": "campaign offer changed during calculation",
                },
                "planned_tap": None,
            }
        return view, produce.scout_scene(view, state, deals=deals, guard=gd)

    r_res = ResultWaitRun()
    with (
        patch.object(terminal, "scout", result_wait_then_finish),
        patch.object(produce.asyncio, "sleep", noop_sleep),
        patch.object(produce, "_run_battle_handoff", side_effect=AssertionError("unexpected battle")),
    ):
        orig_state_cls = produce.ProduceState
        def make_res_state(*a, **kw):
            st_obj = orig_state_cls(*a, **kw)
            st_obj.terminal_version = 1
            return st_obj
        with patch.object(produce, "ProduceState", make_res_state):
            res_summary = asyncio.run(produce.produce_play(r_res))
    assert "produce complete: rank S, score 16,000" in res_summary
    assert r_res.taps == ["完了"]
    saved_res = json.loads(next((result_dir / "produce" / "runs").glob("*.json")).read_text())
    assert saved_res["status"] == "done"
    assert saved_res["history"][0]["recommendation"]["action"] == "wait_offer_changed"
    assert saved_res["history"][1]["planned_tap"]["label"] == "完了"


def test_terminal_setup_null_rental_support_and_missing_optional_fields(tmp_path):
    """Live regression (`20261218-084023`): `loadout_hakusen.json` has `"rental_support": null`
    and omits `challenge`/`producer_level`. Both `terminal.setup_for` and Rust `gk_py.produce_terminal`
    must accept it cleanly without serde errors."""
    raw_setup = {
        "idol": "葛城リーリヤ【白線】",
        "supports": [
            {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "plan": "フリー", "level": 40, "limit_break": 0},
            {"id": "s_card-3-0025", "name": "新たな挑戦の成功ですわ！", "plan": "フリー", "level": 40, "limit_break": 0},
            {"id": "s_card-3-0026", "name": "もうっ！　冷たいよ！", "plan": "ロジック", "level": 40, "limit_break": 0},
            {"id": "s_card-3-0038", "name": "会長、準備は万端です", "plan": "ロジック", "level": 40, "limit_break": 0},
            {"id": "s_card-3-0092", "name": "進化したお弁当、気になる", "plan": "ロジック", "level": 40, "limit_break": 0},
            None,
        ],
        "rental_support": None,
        # Rebind memories from live inventory so this test stays immune to inventory index shifts.
        "memories": _live_plan_memories("ロジック"),
    }
    norm = terminal._normalize_setup(raw_setup)
    assert len(norm["supports"]) == 5
    assert "rental_support" not in norm
    assert "challenge" not in norm

    origin_id = "20261218-null-rental-origin"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    (runs_dir / f"{origin_id}.json").write_text(json.dumps({
        "run_id": origin_id,
        "idol": "葛城リーリヤ【白線】",
        "dry_run": False,
        "terminal_setup": raw_setup,
        "history": [{
            "recommendation": {"action": "start_produce", "challenge_empty_slots": 0},
            "planned_tap": {"label": "プロデュース開始", "point": [0.5, 0.85]},
        }],
    }, ensure_ascii=False))

    st = ProduceState(
        run_id="20261218-null-rental-live",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=80,
        stats={"vo": 145, "da": 152, "vi": 219},
        deck=[
            "笑顔の基本", "笑顔の基本", "盛り上げの基本", "セリフの基本", "ファンサの基本",
            "目線の基本", "眠気", "もう怖くないから", "手拍子+", "ゆるふわおしゃべり",
            "みんな大好き+", "オトメゴコロ+",
        ],
        items=["夢へのライフログ"],
        campaign_origin=origin_id,
        terminal_version=1,
    )
    st.run_data_dir = tmp_path

    # `setup_for` normalizes the saved origin and verifies its current memory identities.
    loaded_setup = terminal.setup_for(st)
    assert len(loaded_setup["supports"]) == 5
    assert "rental_support" not in loaded_setup
    assert "challenge" not in loaded_setup

    from gk.exam import master
    if not (master.master_dir() / "produce_hajime_legend.json").is_file():
        pytest.skip("requires local data/master/produce_hajime_legend.json")

    # Real Rust `gk_py.produce_terminal` parses the normalized setup (and raw `rental_support: null`) cleanly.
    report = terminal.evaluate(st, [{"kind": "save"}, {"kind": "drink", "name": "初星ブーストエナジー"}], deals=1)
    assert "ranked" in report and len(report["ranked"]) == 2
    assert report["policy"] in ("distill", "heuristic")


def test_scout_replans_on_transient_input_settle_and_fails_on_persistent_drift():
    """Wave 18E regression (`20261220-220347` W4 post-lesson card_pick):
    1. Transient input settle (`p_points` 0 -> 80 after dismissing 獲得Pポイント) retries cleanly,
       re-simulates on the fresh settled inputs, and executes on the verified fresh state.
    2. Persistent input drift past `_INPUT_CHANGE_REPLAN_LIMIT` still fails closed with
       `wait_offer_changed` without mutating `state`.
    3. Slash-misread `"39145"` stamina + `"80"` P-points on W4 card_pick parses cleanly.
    """
    import asyncio
    import time
    from gk.agent import produce
    from gk.agent.scene import El, View

    # 3. Verify W4 post-lesson card_pick HUD (`39145` stamina + `80` P-points) parses cleanly.
    w4_view = View([
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "80", "secondary"),
        El("text", (0.4426, 0.0385, 0.1593, 0.0323), "39145"),
        El("text", (0.1759, 0.4781, 0.6259, 0.025), "受け取るスキルカードを選んでください。"),
    ], ts=1.0)
    ws = produce.parse_week_status(w4_view)
    assert ws.stamina == 39 and ws.max_stamina == 45 and ws.p_points == 80

    rust_p_points = []
    steps = []

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        rust_p_points.append(req["p_points"])
        return {"ranked": [{"index": 0, "mean_grade": 18000.0 + req["p_points"], "delta_vs_base": 0.0,
                            "win_rate_vs_base": 0.5, "paired_se_vs_base": 0.0}]}

    async def step(text):
        steps.append(text)

    async def fake_scout(run, view, trial, deals, guard):
        trial.p_points = view.p_points
        await asyncio.to_thread(terminal.evaluate, trial, [{"kind": "save"}], deals)
        label = "本番前夜" if trial.p_points == 80 else "キラメキ"
        pt = [0.50, 0.69] if trial.p_points == 80 else [0.31, 0.69]
        return {"screen": "card_pick", "planned_tap": {"label": label, "point": pt}}

    guard = NS(classify=lambda v: NS(dangerous=False))

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
        patch.object(produce, "_scout_live_scene", fake_scout),
    ):
        # 1. Transient settle: initial view has p_points=0, post-sim fresh views settle to p_points=80.
        st_settle = ProduceState(
            "wave18e-settle",
            terminal_version=1,
            week=4,
            stamina=39,
            max_stamina=45,
            p_points=0,
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 22}},
        )
        ts_box = {"t": time.time() + 1.0}

        async def read_settled(want, what):
            ts_box["t"] += 0.1
            v = NS(ts=ts_box["t"], p_points=80)
            assert want(v)
            return v

        run_settle = NS(scene=read_settled, step=step)
        initial_view = NS(ts=1.0, p_points=0)
        out_view, rep = asyncio.run(terminal.scout(run_settle, initial_view, st_settle, 32, guard))
        assert out_view.p_points == 80
        assert rep["planned_tap"]["label"] == "本番前夜"
        assert st_settle.p_points == 80
        assert rust_p_points == [0, 80]
        assert any("re-planning on fresh screen (1/2)" in s for s in steps)

        # 2. Persistent input drift: every fresh read produces a new p_points value -> fails closed.
        rust_p_points.clear()
        steps.clear()
        st_drift = ProduceState(
            "wave18e-drift",
            terminal_version=1,
            week=4,
            stamina=39,
            max_stamina=45,
            p_points=0,
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 22}},
        )
        drift_box = {"t": time.time() + 10.0, "pp": 0}

        async def read_drifting(want, what):
            drift_box["t"] += 0.1
            drift_box["pp"] += 10
            v = NS(ts=drift_box["t"], p_points=drift_box["pp"])
            assert want(v)
            return v

        run_drift = NS(scene=read_drifting, step=step)
        _, held = asyncio.run(terminal.scout(run_drift, NS(ts=1.0, p_points=0), st_drift, 32, guard))
        assert held["planned_tap"] is None
        assert held["recommendation"]["action"] == "wait_offer_changed"
        assert st_drift.p_points == 0
        assert len(rust_p_points) == terminal._INPUT_CHANGE_REPLAN_LIMIT + 1


def test_event_choice_routes_through_produce_terminal_and_rejects_sleepy():
    from gk.agent import produce
    from gk.agent.scene import El, View

    # 1. `parse_event_choice_spec` converts master `おでかけ`/`授業` and screen tooltips cleanly,
    #    and returns None (fail-closed fallback) on unsupported effects like `最大体力+4`.
    master_sample = {
        "events": {
            "suggestions": [
                {
                    "id": "outing-get",
                    "kind": "activity",
                    "action": "get_parameter_buff",
                    "p_point_cost": 80,
                    "stamina_cost": 0,
                    "effects": [
                        {"type": "stamina_recover_pct", "pct": 40.0},
                        {"type": "drink_select", "min_rarity": "SR"},
                        {"type": "card_select", "family": "parameter_buff"},
                    ],
                },
                {
                    "id": "outing-change",
                    "kind": "activity",
                    "action": "change_lesson_buff",
                    "p_point_cost": 0,
                    "stamina_cost": 0,
                    "effects": [
                        {"type": "stamina_recover_pct", "pct": 40.0},
                        {"type": "drink_select", "min_rarity": "SR"},
                        {"type": "card_change", "count": 1, "family": "lesson_buff", "upgraded": False},
                    ],
                },
            ]
        }
    }
    clean_spec = terminal.parse_event_choice_spec(
        {"matched_effect_id": "outing-get", "trouble_penalty": False},
        "映画館に行こうかと",
        master_data=master_sample,
    )
    assert clean_spec == {
        "kind": "event",
        "label": "映画館に行こうかと",
        "stamina_pct": 40.0,
        "points": -80,
        "add_random_drink": True,
        "drink_sr_plus": True,
        "add_random_card": True,
        "card_family": "parameter_buff",
        "event_kind": "activity",
    }
    sleepy_spec = terminal.parse_event_choice_spec(
        {"matched_effect_id": "outing-change", "trouble_penalty": True},
        "ライブに行きます",
        master_data=master_sample,
    )
    assert sleepy_spec == {
        "kind": "event",
        "label": "ライブに行きます",
        "stamina_pct": 40.0,
        "add_trouble": "眠気",
        "add_random_drink": True,
        "drink_sr_plus": True,
        "card_change": True,
        "card_change_family": "lesson_buff",
        "event_kind": "activity",
    }
    screen_spec = terminal.parse_event_choice_spec(
        {"matched_effect_id": None, "trouble_penalty": True},
        "休む",
        "体力+10 / トラブル追加",
    )
    assert screen_spec == {"kind": "event", "label": "休む", "hp": 10, "add_trouble": "眠気"}
    assert terminal.parse_event_choice_spec({"matched_effect_id": None}, "特訓", "最大体力+4") is None

    # Critic 19R-C regressions:
    # (a) All-stat `Vo/Da/Vi+N` must NOT double-count trailing `Vi+N`.
    assert terminal.parse_event_choice_spec({}, "特訓", "Vo/Da/Vi+20") == {
        "kind": "event",
        "label": "特訓",
        "stats": [20, 20, 20],
    }
    assert terminal.parse_event_choice_spec({}, "特訓", "ボーカル+10 / Vo/Da/Vi+20") == {
        "kind": "event",
        "label": "特訓",
        "stats": [30, 20, 20],
    }
    # (b) Duplicate `choice_text` and `tooltip` must NOT double-count, while omitted cost
    #     prefixes in `choice_text` are preserved.
    assert terminal.parse_event_choice_spec({}, "ボーカル+20", "ボーカル+20") == {
        "kind": "event",
        "label": "ボーカル+20",
        "stats": [20, 0, 0],
    }
    assert terminal.parse_event_choice_spec({}, "体力-5 / ボーカル+20", "ボーカル+20") == {
        "kind": "event",
        "label": "体力-5 / ボーカル+20",
        "stats": [20, 0, 0],
        "hp": -5,
    }
    assert terminal.parse_event_choice_spec({}, "体力-5 / ボーカル+20", "体力-5 / ボーカル+20") == {
        "kind": "event",
        "label": "体力-5 / ボーカル+20",
        "stats": [20, 0, 0],
        "hp": -5,
    }
    assert terminal.parse_event_choice_spec({}, "Pポイント-80 映画館に行こうかと", "最大体力の40%分回復") == {
        "kind": "event",
        "label": "Pポイント-80 映画館に行こうかと",
        "stamina_pct": 40.0,
        "points": -80,
    }
    # (c) Mixed screen tooltips with unsupported or unparsed clauses must fail closed to None.
    assert terminal.parse_event_choice_spec({}, "休む", "体力+10 / スキルカード1枚を強化") is None
    assert terminal.parse_event_choice_spec({}, "特訓", "ボーカル+20 / パラメータ上昇量+10%") is None
    assert terminal.parse_event_choice_spec({}, "特訓", "体力+10 / ランダムに1枚削除") is None
    assert terminal.parse_event_choice_spec({}, "特訓", "体力+10 / 未知の追加効果") is None
    assert terminal.parse_event_choice_spec({}, "体力+10 / スキルカード1枚を強化", None) is None
    assert terminal.parse_event_choice_spec({}, "ボーカル+20 / パラメータ上昇量+10%", None) is None
    # Valid master-style multi-clause tooltip still parses cleanly with zero residual.
    assert terminal.parse_event_choice_spec(
        {},
        "ライブに行きます",
        "最大体力の40%分回復 / Pドリンク(SR以上)を選択して獲得 / トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
    ) == {
        "kind": "event",
        "label": "ライブに行きます",
        "stamina_pct": 40.0,
        "add_random_drink": True,
        "drink_sr_plus": True,
        "card_change": True,
        "card_change_family": "lesson_buff",
    }

    # 2. Live `_review_event` with `terminal_version=1`: overrides heuristic winner (option 1 with 眠気)
    #    to option 0 (clean heal) when terminal E[Eval] prefers clean heal, preserving 2-tap review!
    st = ProduceState(
        run_id="t-ev-term",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=3,
        stamina=10,
        max_stamina=45,
        p_points=120,
        deck=["ステップの基本", "無自覚チャーム+"],
        terminal_version=1,
    )
    v_sel1 = View(
        [
            El("button", (0.04, 0.02, 0.22, 0.05), "おでかけ", "secondary"),
            El("button", (0.18, 0.42, 0.72, 0.06), "体力+25 / トラブル追加", "secondary"),
            El("button", (0.07, 0.52, 0.85, 0.06), "しっかり休む", "secondary"),
            El("button", (0.07, 0.60, 0.85, 0.06), "無理して続ける", "primary"),
            El("button", (0.79, 0.92, 0.17, 0.04), "早送り", "primary"),
        ],
        ts=10.0,
    )
    st.history.append(
        {
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "review": {
                    "week": 3,
                    "plan": "センス",
                    "labels": ["しっかり休む", "無理して続ける"],
                    "enabled": [True, True],
                    "previews": ["体力+10", None],
                    "expected": 1,
                },
            },
        }
    )
    fake_decide_rec = {
        "action": "confirm_choice",
        "reason": "Selected answer verified against all enabled alternatives",
        "choice_index": 1,
        "score": 55.0,
        "ranked": [
            {"choice_index": 1, "score": 55.0, "matched_effect_id": None, "trouble_penalty": True, "effect_source": "screen", "effect_summary": "体力+25 / トラブル追加"},
            {"choice_index": 0, "score": 45.0, "matched_effect_id": None, "trouble_penalty": False, "effect_source": "screen", "effect_summary": "体力+10"},
        ],
        "review": None,
    }
    seen_choices: list[list[dict]] = []

    def fake_eval(state, choices, deals):
        seen_choices.append(choices)
        assert choices[0]["hp"] == 10 and "add_trouble" not in choices[0]
        assert choices[1]["hp"] == 25 and choices[1]["add_trouble"] == "眠気"
        return {
            "best_index": 0,
            "ranked": [
                {"index": 0, "mean_grade": 18500.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.5},
                {"index": 1, "mean_grade": 17900.0, "delta_vs_base": -600.0, "paired_se_vs_base": 35.0, "win_rate_vs_base": 0.1},
            ],
        }

    ev = produce.parse_event_screen(v_sel1)
    assert len(ev.choices) == 2
    result = {"parsed": ev.to_dict()}
    fake_rust = _stub_rust(
        produce_event_decision=lambda *a, **k: dict(fake_decide_rec, ranked=[dict(r) for r in fake_decide_rec["ranked"]]),
    )
    with (
        patch.object(produce._rust, "load", return_value=fake_rust),
        patch.object(terminal, "evaluate", fake_eval),
    ):
        produce._review_event(v_sel1, ev, st, result, deals=8)
    assert len(seen_choices) == 1
    rec = result["recommendation"]
    # Option 1 was currently selected, so switching to option 0 must emit `preview_choice` with review.expected=0!
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 0
    assert rec["review"] is not None and rec["review"]["expected"] == 0
    assert result["planned_tap"]["label"] == "しっかり休む"

    # Next frame: option 0 is now selected -> confirms option 0 directly!
    st.history.append({"screen": "event_choice", "recommendation": rec})
    v_sel0 = View(
        [
            El("button", (0.04, 0.02, 0.22, 0.05), "おでかけ", "secondary"),
            El("button", (0.18, 0.42, 0.72, 0.06), "体力+10", "secondary"),
            El("button", (0.07, 0.52, 0.85, 0.06), "しっかり休む", "primary"),
            El("button", (0.07, 0.60, 0.85, 0.06), "無理して続ける", "secondary"),
            El("button", (0.79, 0.92, 0.17, 0.04), "早送り", "primary"),
        ],
        ts=11.0,
    )
    ev0 = produce.parse_event_screen(v_sel0)
    res0 = {"parsed": ev0.to_dict()}
    with (
        patch.object(produce._rust, "load", return_value=fake_rust),
        patch.object(terminal, "evaluate", fake_eval),
    ):
        produce._review_event(v_sel0, ev0, st, res0, deals=8)
    assert res0["recommendation"]["action"] == "confirm_choice"
    assert res0["recommendation"]["choice_index"] == 0
    assert res0["planned_tap"]["label"] == "しっかり休む"


def test_change_pick_routes_through_terminal_deck_actions():
    from gk.agent import produce
    from gk.agent.scene import El, View

    st = ProduceState(
        run_id="t-change-term",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=5,
        stamina=30,
        max_stamina=45,
        p_points=100,
        deck=["ステップの基本", "無自覚チャーム+", "眠気"],
        terminal_version=1,
        campaign_origin="origin-1",
    )
    # 1. Unselected `change_pick`: routes through `terminal.deck_actions` with `kind="change"`.
    v_unselected = View(
        [
            El("button", (0.0, 0.022, 0.396, 0.044), "チェンジ", "secondary"),
            El("button", (0.324, 0.876, 0.354, 0.062), "チェンジ", "dim"),
            El("text", (0.233, 0.177, 0.537, 0.021), "スキルカードが選択されていません"),
            El("tile", (0.113, 0.311, 0.165, 0.093), "ステップの基本", tile_class="card"),
            El("tile", (0.317, 0.311, 0.165, 0.093), "無自覚チャーム", tile_class="card"),
            El("tile", (0.522, 0.311, 0.165, 0.093), "眠気", tile_class="card"),
        ],
        ts=100.0,
    )
    seen_eval_choices: list[list[dict]] = []

    def fake_eval(state, choices, deals):
        seen_eval_choices.append(choices)
        return {
            "best_index": 0,
            "ranked": [
                {"index": 0, "mean_grade": 18200.0, "delta_vs_base": 0.0, "paired_se_vs_base": 20.0, "win_rate_vs_base": 0.8},
                {"index": 1, "mean_grade": 17600.0, "delta_vs_base": -600.0, "paired_se_vs_base": 20.0, "win_rate_vs_base": 0.1},
            ],
        }

    with patch.object(terminal, "evaluate", fake_eval):
        rep = produce.scout_scene(v_unselected, st, deals=8)
    assert rep["screen"] == "change_pick"
    assert seen_eval_choices == [[{"kind": "change", "index": 0}, {"kind": "change", "index": 1}]]
    assert rep["recommendation"]["change"] == "ステップの基本"
    assert rep["planned_tap"]["label"] == "ステップの基本"

    # 2. Pre-selected card (`無自覚チャーム+`) with a fresh state: switches via terminal E[Eval]
    #    without any hardcoded rarity veto or 150.0 switch margin (even a 50pt lead > 20 SE switches!).
    st.last_change_pick_base = None
    st.last_change_pick_point = None
    v_selected = View(
        [
            El("button", (0.0, 0.022, 0.396, 0.044), "チェンジ", "secondary"),
            El("text", (0.27, 0.09, 0.32, 0.03), "無自覚チャーム+"),
            El("button", (0.324, 0.876, 0.354, 0.062), "チェンジ", "primary"),
            El("tile", (0.113, 0.311, 0.165, 0.093), "ステップの基本", tile_class="card"),
            El("tile", (0.317, 0.311, 0.165, 0.093), "無自覚チャーム", tile_class="card"),
        ],
        ts=101.0,
    )

    def fake_eval_small_lead(state, choices, deals):
        return {
            "best_index": 0,
            "ranked": [
                {"index": 0, "mean_grade": 18050.0, "delta_vs_base": 50.0, "paired_se_vs_base": 20.0, "win_rate_vs_base": 0.7},
                {"index": 1, "mean_grade": 18000.0, "delta_vs_base": 0.0, "paired_se_vs_base": 20.0, "win_rate_vs_base": 0.5},
            ],
        }

    with patch.object(terminal, "evaluate", fake_eval_small_lead):
        rep_switch = produce.scout_scene(v_selected, st, deals=8)
    assert rep_switch["recommendation"]["change"] == "ステップの基本"
    assert rep_switch["planned_tap"]["label"] == "ステップの基本"
    assert rep_switch["planned_tap"]["point"][1] < 0.85

    # 3. Terminal failure on `change_pick` fails closed to `wait_change`.
    st.last_change_pick_base = None
    with patch.object(terminal, "evaluate", side_effect=RuntimeError("boom")):
        rep_err = produce.scout_scene(v_unselected, st, deals=8)
    assert rep_err["recommendation"] == {"action": "wait_change", "reason": "boom"}
    assert rep_err["planned_tap"] is None


def test_outing_event_choice_w3_seq834_wide_trouble_badge_and_5line_preview():
    """Exact live Run #2 Week 3 `おでかけ` replay (`seq=826/830/834`): wide right-corner
    `トラブル追加` / `トラプル追加` dim badge must not suppress the 5-line loose tooltip, so
    `review.previews[2]` populates, `parse_event_choice_spec` emits the structured
    `card_change_family='review'` + `add_trouble='眠気'` spec, and `scout_scene` evaluates
    all 3 choices via `terminal.event_choices` and plans the winning tap."""
    from gk.agent import produce
    from gk.agent.scene import El, View

    prior_review = {
        "enabled": [True, True, True],
        "expected": 2,
        "labels": [
            "切磋琢磨できていますね",
            "仲良しなんですね",
            "上手くやれているようですね",
        ],
        "plan": "ロジック",
        "previews": [
            "最大体力の40%分回復Pドリンク(SR以上)を選択して獲得好印象関係のスキルカードを選択して獲得",
            "最大体力の40%分回復Pドリンク(SR以上)を選択して獲得やる気関係のスキルカードを選択して獲得",
            None,
        ],
        "week": 3,
    }

    def _seq834_view(badge_text: str = "トラブル追加", bx: float = 0.5833, bw: float = 0.363) -> View:
        return View(
            [
                El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
                El("button", (0.2593, 0.049, 0.1519, 0.0292), "+5", "secondary"),
                El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基準 300", "secondary"),
                El("icon", (0.213, 0.1865, 0.15, 0.1073), "210"),
                El("icon", (0.437, 0.1844, 0.1444, 0.1073), "292"),
                El("icon", (0.6556, 0.1865, 0.1481, 0.1052), "302"),
                El("button", (0.0741, 0.5167, 0.8519, 0.0583), "切磋琢磨できていますね", "secondary"),
                El("icon", (0.813, 0.5125, 0.1111, 0.0948), "-80"),
                El("button", (0.0741, 0.5958, 0.8519, 0.0583), "仲良しなんですね", "secondary"),
                El("button", (bx, 0.6562, bw, 0.0344), badge_text, "dim"),
                El("button", (0.0556, 0.675, 0.8889, 0.0583), "上手くやれているようですね", "primary"),
                El("button", (0.7889, 0.9187, 0.1741, 0.0375), "Ⅷ早送り", "primary"),
                El("text", (0.4444, 0.0479, 0.1556, 0.0323), "40/45"),
                El("text", (0.5389, 0.0833, 0.0704, 0.0292), "80"),
                El("text", (0.2407, 0.2896, 0.0981, 0.0187), "13000"),
                El("text", (0.463, 0.2896, 0.0963, 0.0177), "3000"),
                El("text", (0.6796, 0.2875, 0.1037, 0.0219), "/3000"),
                El("text", (0.1074, 0.324, 0.3926, 0.0271), "最大体力の40%分回復"),
                El("text", (0.1074, 0.3573, 0.6352, 0.024), "Pドリンク（SR以上）を選択して獲得"),
                El("text", (0.1167, 0.3906, 0.7556, 0.024), "トラブルカード以外のスキルカードを選択し"),
                El("text", (0.113, 0.4229, 0.7519, 0.025), "て異なる好印象関係のスキルカードにチェン"),
                El("text", (0.1074, 0.4542, 0.05, 0.0271), "ジ"),
                El("text", (0.8667, 0.5062, 0.0519, 0.0198), "80"),
                El("text", (0.8019, 0.5833, 0.0426, 0.0219), "P"),
                El("text", (0.1, 0.7615, 0.4333, 0.0292), "いいですね。葛城さんは、"),
                El("text", (0.1037, 0.7917, 0.3074, 0.0271), "クラスの皆さんと-"),
            ],
            ts=1797600500.0,
        )

    for badge_text, bx, bw in [
        ("トラブル追加", 0.5074, 0.4389),  # seq 826
        ("トラプル追加", 0.5685, 0.3778),  # seq 830
        ("トラブル追加", 0.5833, 0.363),   # seq 834
    ]:
        st = ProduceState(
            run_id="20261221-222818-seq834",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            known_plan="ロジック",
            family="review",
            week=3,
            stamina=40,
            max_stamina=45,
            p_points=80,
            stats={"vo": 210, "da": 292, "vi": 302},
            drinks=["ブーストエキス"],
            deck=["笑顔の基本", "ファンサの基本+", "もう怖くないから", "みんな大好き+", "眠気"],
            terminal_version=1,
        )
        st.history.append({
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "choice_index": 2,
                "review": dict(prior_review, previews=list(prior_review["previews"])),
            },
        })
        seen_choices: list[list[dict]] = []

        def fake_eval(state, choices, deals):
            seen_choices.append(choices)
            return {
                "best_index": 0,
                "ranked": [
                    {"index": 0, "mean_grade": 19100.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.5},
                    {"index": 1, "mean_grade": 18850.0, "delta_vs_base": -250.0, "paired_se_vs_base": 40.0, "win_rate_vs_base": 0.2},
                    {"index": 2, "mean_grade": 18600.0, "delta_vs_base": -500.0, "paired_se_vs_base": 45.0, "win_rate_vs_base": 0.1},
                ],
            }

        with patch.object(terminal, "evaluate", fake_eval):
            rep = produce.scout_scene(_seq834_view(badge_text, bx, bw), st, deals=8, guard=produce.ProduceGuard())

        assert rep["screen"] == "event_choice"
        rec = rep["recommendation"]
        assert rec["action"] == "preview_choice"
        assert rec["choice_index"] == 0
        assert rec["review"] is not None
        assert rec["review"]["previews"][2] == (
            "最大体力の40%分回復Pドリンク(SR以上)を選択して獲得"
            "トラブルカード以外のスキルカードを選択して異なる好印象関係のスキルカードにチェンジ"
        )
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "切磋琢磨できていますね"
        assert len(seen_choices) == 1
        assert len(seen_choices[0]) == 3
        assert seen_choices[0][2] == {
            "kind": "event",
            "label": "上手くやれているようですね",
            "stamina_pct": 40.0,
            "add_trouble": "眠気",
            "add_random_drink": True,
            "drink_sr_plus": True,
            "card_change": True,
            "card_change_family": "review",
            "event_kind": "activity",
        }
        row2 = next(r for r in rec["ranked"] if r["choice_index"] == 2)
        assert row2["effect_source"] == "master"
        assert row2["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan2-change_review"
        assert row2["trouble_penalty"] is True
        assert row2["terminal"] is True


def test_event_choice_campaign_offer_icon_prefix_jitter_and_fail_closed():
    """Live regression (W2 授業 step 101): leading icon-glyph OCR jitter (`日 `/`□ `/`ロ `) on an
    `event_choice` label must not abort `terminal.scout`, while genuine choice/count/effect changes
    still fail closed."""
    import asyncio
    import time
    from gk.agent import produce

    assert terminal._event_choice_labels_equivalent("日 楽しい戦国時代を", "楽しい戦国時代を")
    assert terminal._event_choice_labels_equivalent("□ 楽しい戦国時代を", "楽しい戦国時代を")
    assert terminal._event_choice_labels_equivalent("ロ 楽しい戦国時代を", "楽しい戦国時代を")
    assert terminal._event_choice_labels_equivalent("-80大丈夫ですよ", "大丈夫ですよ")
    assert terminal._event_choice_labels_equivalent("-80 大丈夫ですよ", "大丈夫ですよ")
    assert terminal._event_choice_labels_equivalent("P-80大丈夫ですよ", "大丈夫ですよ")
    assert not terminal._event_choice_labels_equivalent("-80大丈夫ですよ", "-50大丈夫ですよ")
    assert not terminal._event_choice_labels_equivalent("楽しい戦国時代を", "別の選択肢です")
    assert not terminal._event_choice_labels_equivalent("1位を目指す", "2位を目指す")
    assert not terminal._event_choice_labels_equivalent("3回挑戦する", "挑戦する")
    assert not terminal._event_choice_labels_equivalent("赤にする", "青にする")

    def make_specs(choice0_label: str, *, stats0=None, drop_last: bool = False) -> list[dict]:
        specs = [
            {"kind": "event", "label": choice0_label, "stats": list(stats0 or [0, 30, 0]), "hp": -4, "event_kind": "school"},
            {"kind": "event", "label": "幕末の動乱を", "stats": [0, 0, 30], "hp": -4, "event_kind": "school"},
            {"kind": "event", "label": "阿国の逸話を", "stats": [30, 0, 0], "hp": -4, "event_kind": "school"},
        ]
        return specs[:-1] if drop_last else specs

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        n = len(req["choices"])
        return {
            "best_index": 0,
            "ranked": [
                {"index": i, "mean_grade": 18500.0 - 100.0 * i, "delta_vs_base": -100.0 * i,
                 "win_rate_vs_base": 0.5, "paired_se_vs_base": 10.0}
                for i in range(n)
            ],
        }

    async def step(text, kind="info"):
        pass

    guard = NS(classify=lambda v: NS(dangerous=False))

    def make_state():
        return ProduceState(
            "w2-class-jitter",
            terminal_version=1,
            week=2,
            p_points=100,
            deck=["笑顔の基本"],
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        )

    # 1. Leading icon-glyph jitter (`日 `, `□ `, `ロ `) on unselected or selected choice passes without replanning.
    for prefix in ("日 ", "□ ", "ロ "):
        for planned_is_choice0 in (False, True):
            rust_calls = []

            def counting_terminal(*a, **kw):
                rust_calls.append(a[2])
                return fake_terminal(*a, **kw)

            async def scout_jitter(run, view, trial, deals, gd):
                c0 = f"{prefix}楽しい戦国時代を" if view.kind == "pre" else "楽しい戦国時代を"
                await asyncio.to_thread(terminal.evaluate, trial, make_specs(c0), deals)
                tap_label = c0 if planned_is_choice0 else "幕末の動乱を"
                tap_point = [0.5, 0.55] if planned_is_choice0 else [0.5, 0.63]
                return {"screen": "event_choice", "planned_tap": {"label": tap_label, "point": tap_point}}

            async def read_fresh(want, what):
                v = NS(ts=time.time() + 1.0, kind="fresh")
                assert want(v)
                return v

            run = NS(scene=read_fresh, step=step)
            with (
                patch.object(terminal, "setup_for", return_value={}),
                patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
                patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=counting_terminal)),
                patch.object(produce, "_scout_live_scene", scout_jitter),
            ):
                out_v, rep = asyncio.run(terminal.scout(run, NS(ts=1.0, kind="pre"), make_state(), 8, guard))
            assert out_v.kind == "fresh"
            assert rep["screen"] == "event_choice"
            assert rep["planned_tap"]["label"] == ("楽しい戦国時代を" if planned_is_choice0 else "幕末の動乱を")
            assert len(rust_calls) == 1

    # 2. Pre-cached clean key + jittered pre-sim key shares one evaluation.
    st_cached = make_state()
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        _, _, clean_key = terminal.comparison_inputs(st_cached, make_specs("楽しい戦国時代を"), 8)
        _, _, jitter_key = terminal.comparison_inputs(st_cached, make_specs("日 楽しい戦国時代を"), 8)
        assert clean_key == jitter_key

    # 3. Only choice count and effects affect the evaluation key.
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        _, _, base_key = terminal.comparison_inputs(st_cached, make_specs("楽しい戦国時代を"), 8)
        _, _, diff_text_key = terminal.comparison_inputs(st_cached, make_specs("別の選択肢です"), 8)
        _, _, diff_count_key = terminal.comparison_inputs(st_cached, make_specs("楽しい戦国時代を", drop_last=True), 8)
        _, _, diff_eff_key = terminal.comparison_inputs(st_cached, make_specs("楽しい戦国時代を", stats0=[0, 40, 0]), 8)
        assert base_key == diff_text_key
        assert base_key != diff_count_key
        assert base_key != diff_eff_key

        # End-to-end `terminal.scout` fails closed on genuine offer or planned-tap changes.
        for mutated_specs, mutated_tap, seed_cache in (
            (make_specs("楽しい戦国時代を", drop_last=True), "幕末の動乱を", True),
            (make_specs("楽しい戦国時代を", stats0=[0, 40, 0]), "幕末の動乱を", True),
            (make_specs("楽しい戦国時代を"), "別の選択肢です", False),
        ):
            st_fail = make_state()
            pre_cache = {}
            if seed_cache:
                _, _, mut_key = terminal.comparison_inputs(st_fail, mutated_specs, 8)
                pre_cache[mut_key] = fake_terminal("", "", json.dumps({"choices": mutated_specs}), {}, None)

            async def scout_changed(run, view, trial, deals, gd):
                specs = make_specs("日 楽しい戦国時代を") if view.kind == "pre" else mutated_specs
                await asyncio.to_thread(terminal.evaluate, trial, specs, deals)
                lbl = "幕末の動乱を" if view.kind == "pre" else mutated_tap
                return {"screen": "event_choice", "planned_tap": {"label": lbl, "point": [0.5, 0.63]}}

            async def read_fresh_changed(want, what):
                v = NS(ts=time.time() + 1.0, kind="fresh")
                assert want(v)
                return v

            run_fail = NS(scene=read_fresh_changed, step=step, campaign_estimates=pre_cache)
            with patch.object(produce, "_scout_live_scene", scout_changed):
                _, held = asyncio.run(terminal.scout(run_fail, NS(ts=1.0, kind="pre"), st_fail, 8, guard))
                assert held["planned_tap"] is None
                assert held["recommendation"]["action"] == "wait_offer_changed"


def test_event_choice_short_label_icon_jitter_and_prior_history_resume():
    """Live regression (Run #7 W1 授業): 3-char choice `見守る` drifting to `县見守る`/`」見守る`
    and `ストレス解消に付き合う` <-> `ßストレス解消に付き合う` must pass `terminal.scout` and
    resume directly from `prior_history[-1]` to confirm `县見守る`."""
    import asyncio
    import time
    from gk.agent import produce
    from gk.agent.scene import El, View

    # 1. Short 3-char labels, known icon prefixes, and unseen single-char icon prefixes match.
    for a, b in (
        ("見守る", "县見守る"),
        ("見守る", "」見守る"),
        ("」見守る", "县見守る"),
        ("見守る", "以見守る"),
        ("見守る", "日 見守る"),
        ("見守る", "旧見守る"),
        ("」見守る", "旧見守る"),
        ("ストレス解消に付き合う", "ßストレス解消に付き合う"),
    ):
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    # Genuine semantic / numeric differences still fail closed.
    for a, b in (
        ("見守る", "休ませる"),
        ("赤にする", "青にする"),
        ("右を選ぶこと", "左を選ぶこと"),
        ("1位を目指す", "2位を目指す"),
        ("3回挑戦する", "挑戦する"),
        ("1回挑戦する", "回挑戦する"),
    ):
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)

    # 2. End-to-end `terminal.scout` passes without aborting or re-running Rust when `見守る`
    #    jitters to `县見守る` / `」見守る` and `ßストレス解消に付き合う` drops/adds `ß`.
    def make_specs(c0: str, c1: str) -> list[dict]:
        return [
            {
                "kind": "event",
                "label": c0,
                "stats": [100, 0, 0],
                "hp": -5,
                "add_random_card": True,
                "card_family": "parameter_buff",
                "event_kind": "school",
            },
            {
                "kind": "event",
                "label": c1,
                "stats": [0, 100, 0],
                "add_trouble": "眠気",
                "card_change": True,
                "card_change_family": "lesson_buff",
                "event_kind": "school",
            },
            {
                "kind": "event",
                "label": "適度に休憩させる",
                "stats": [0, 0, 100],
                "hp": -5,
                "add_random_card": True,
                "card_family": "lesson_buff",
                "event_kind": "school",
            },
        ]

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        n = len(req["choices"])
        return {
            "best_index": 0,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 14964.19 - 1000.0 * i,
                    "delta_vs_base": -1000.0 * i,
                    "win_rate_vs_base": 0.5,
                    "paired_se_vs_base": 100.0,
                }
                for i in range(n)
            ],
        }

    async def step(text, kind="info"):
        pass

    guard = NS(classify=lambda v: NS(dangerous=False))

    for pre_pair, post_pair in (
        (("見守る", "ßストレス解消に付き合う"), ("县見守る", "ßストレス解消に付き合う")),
        (("」見守る", "ストレス解消に付き合う"), ("县見守る", "ßストレス解消に付き合う")),
        (("見守る", "ßストレス解消に付き合う"), ("旧見守る", "ストレス解消に付き合う")),
    ):
        rust_calls = []

        def counting_terminal(*a, **kw):
            rust_calls.append(a[2])
            return fake_terminal(*a, **kw)

        async def scout_jitter(run, view, trial, deals, gd):
            c0, c1 = pre_pair if view.kind == "pre" else post_pair
            await asyncio.to_thread(terminal.evaluate, trial, make_specs(c0, c1), deals)
            return {
                "screen": "event_choice",
                "planned_tap": {"label": c0, "point": [0.5, 0.546], "reason": "confirm event choice (2nd tap)"},
            }

        async def read_fresh(want, what):
            v = NS(ts=time.time() + 1.0, kind="fresh")
            assert want(v)
            return v

        st = ProduceState(
            "run7-w1-class",
            terminal_version=1,
            week=1,
            p_points=100,
            deck=["笑顔の基本"],
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        )
        run = NS(scene=read_fresh, step=step)
        with (
            patch.object(terminal, "setup_for", return_value={}),
            patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
            patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=counting_terminal)),
            patch.object(produce, "_scout_live_scene", scout_jitter),
        ):
            out_v, rep = asyncio.run(terminal.scout(run, NS(ts=1.0, kind="pre"), st, 8, guard))
        assert out_v.kind == "fresh"
        assert rep["screen"] == "event_choice"
        assert rep["planned_tap"]["label"] == post_pair[0]
        assert len(rust_calls) == 1

    # 3. Resuming with empty `st.history` and `st.prior_history[-1]` containing the W1 `授業`
    #    review converges `見守る` -> `县見守る` and confirms `县見守る` directly.
    st_resume = ProduceState(
        run_id="run7-w1-resume",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        known_plan="センス",
        family="parameter_buff",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=100,
        stats={"vo": 100, "da": 226, "vi": 223},
        deck=["笑顔の基本"],
        terminal_version=1,
    )
    st_resume.prior_history.append(
        {
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "choice_index": 0,
                "review": {
                    "week": 1,
                    "plan": "センス",
                    "labels": ["見守る", "ストレス解消に付き合う", "適度に休憩させる"],
                    "enabled": [True, True, True],
                    "previews": [
                        "ボーカル上昇+100好調関係のスキルカードを選択して獲得",
                        "ダンス上昇+100トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
                        "ビジュアル上昇+100集中関係のスキルカードを選択して獲得",
                    ],
                    "expected": 0,
                },
            },
        }
    )
    v_parked = View(
        [
            El("button", (0.044, 0.029, 0.222, 0.092), "授業", "secondary"),
            El("button", (0.178, 0.407, 0.744, 0.092), "ボーカル上昇+100 好調関係のスキルカードを選択して獲得", "secondary"),
            El("button", (0.056, 0.517, 0.889, 0.058), "县見守る", "primary"),
            El("button", (0.074, 0.596, 0.852, 0.058), "ßストレス解消に付き合う", "secondary"),
            El("button", (0.074, 0.675, 0.852, 0.058), "適度に休憩させる", "secondary"),
            El("button", (0.789, 0.919, 0.174, 0.037), "以早送り", "primary"),
        ],
        ts=100.0,
    )
    with patch.object(
        terminal,
        "evaluate",
        lambda state, choices, deals: {
            "best_index": 0,
            "ranked": [
                {"index": i, "mean_grade": 14964.19 - 1000.0 * i, "delta_vs_base": -1000.0 * i,
                 "paired_se_vs_base": 100.0, "win_rate_vs_base": 0.5}
                for i in range(len(choices))
            ],
        },
    ):
        rep_resume = produce.scout_scene(v_parked, st_resume, deals=8, guard=produce.ProduceGuard())
    assert rep_resume["screen"] == "event_choice"
    assert rep_resume["recommendation"]["action"] == "confirm_choice"
    assert rep_resume["recommendation"]["choice_index"] == 0
    assert rep_resume["planned_tap"]["label"] == "县見守る"
    assert rep_resume["planned_tap"]["reason"] == "confirm event choice (2nd tap)"


def test_event_choice_latin_diacritic_and_icon_prefix_jitter():
    """Live regression (Run #8 W15 授業 step 103): Latin diacritic OCR jitter (`S` <-> `Š`)
    and leading icon-glyph jitter (`ß` <-> `区 ` <-> ``) must converge and pass `terminal.scout`
    without stripping Japanese kana dakuten (`が` vs `か`, `だ` vs `た`)."""
    import asyncio
    import time
    from gk.agent import ocr_norm, produce
    from gk.agent.scene import El, View

    # 1. Latin diacritics fold cleanly; Japanese kana dakuten/handakuten are NEVER stripped.
    assert ocr_norm.fold_latin_diacritics("Š極とN極が入れ替わる") == "S極とN極が入れ替わる"
    assert ocr_norm.fold_latin_diacritics("S\u030c極とN極が入れ替わる") == "S極とN極が入れ替わる"
    assert ocr_norm.fold_latin_diacritics("ÉÀÜÑçš") == "EAUNcs"
    assert ocr_norm.fold_latin_diacritics("がだばぱガダバパ") == "がだばぱガダバパ"
    assert ocr_norm.fold_latin_diacritics("が") != ocr_norm.fold_latin_diacritics("か")
    assert ocr_norm.fold_latin_diacritics("だ") != ocr_norm.fold_latin_diacritics("た")
    assert ocr_norm.fold_latin_diacritics("か\u3099た\u3099") == "か\u3099た\u3099"
    assert ocr_norm.fold_latin_diacritics("ß夜も太陽が沈まない") == "ß夜も太陽が沈まない"

    # 2. `_converge_choice_icon_prefix` converges Latin diacritics + icon prefixes, rejects kana dakuten diffs.
    assert produce._converge_choice_icon_prefix("S極とN極が入れ替わる", "Š極とN極が入れ替わる") == "S極とN極が入れ替わる"
    assert produce._converge_choice_icon_prefix("Š極とN極が入れ替わる", "S極とN極が入れ替わる") == "S極とN極が入れ替わる"
    assert produce._converge_choice_icon_prefix("日 Š極とN極が入れ替わる", "S極とN極が入れ替わる") == "S極とN極が入れ替わる"
    assert produce._converge_choice_icon_prefix("夜も太陽が沈まない", "ß夜も太陽が沈まない") == "夜も太陽が沈まない"
    assert produce._converge_choice_icon_prefix("区 夜も太陽が沈まない", "ß夜も太陽が沈まない") == "夜も太陽が沈まない"
    assert produce._converge_choice_icon_prefix("日 昼も太陽が昇らない", "昼も太陽が昇らない") == "昼も太陽が昇らない"
    assert produce._converge_choice_icon_prefix("がを選ぶ", "かを選ぶ") is None
    assert produce._converge_choice_icon_prefix("だを選ぶ", "たを選ぶ") is None

    # 3. `terminal._event_choice_labels_equivalent` handles S<->Š and ß<->区/unseen icon prefixes symmetrically.
    for a, b in (
        ("S極とN極が入れ替わる", "Š極とN極が入れ替わる"),
        ("日 Š極とN極が入れ替わる", "S極とN極が入れ替わる"),
        ("夜も太陽が沈まない", "ß夜も太陽が沈まない"),
        ("夜も太陽が沈まない", "区 夜も太陽が沈まない"),
        ("区 夜も太陽が沈まない", "ß夜も太陽が沈まない"),
        ("ß夜も太陽が沈まない", "旧夜も太陽が沈まない"),
        ("日 昼も太陽が昇らない", "昼も太陽が昇らない"),
    ):
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    # 4. End-to-end `terminal.scout` passes in a single Rust call when S<->Š and ß<->区 jitter post-sim.
    def make_specs(c1: str, c2: str) -> list[dict]:
        return [
            {
                "kind": "event",
                "label": "日 昼も太陽が昇らない",
                "stats": [200, 0, 0],
                "add_trouble": "眠気",
                "card_change": True,
                "card_change_family": "parameter_buff",
                "event_kind": "school",
            },
            {
                "kind": "event",
                "label": c1,
                "stats": [0, 200, 0],
                "hp": -8,
                "add_random_card": True,
                "card_family": "parameter_buff",
                "event_kind": "school",
            },
            {
                "kind": "event",
                "label": c2,
                "stats": [0, 0, 200],
                "hp": -8,
                "add_random_card": True,
                "card_family": "lesson_buff",
                "event_kind": "school",
            },
        ]

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        n = len(req["choices"])
        return {
            "best_index": 2,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 15000.0 + 300.0 * i,
                    "delta_vs_base": 300.0 * i,
                    "win_rate_vs_base": 0.6,
                    "paired_se_vs_base": 50.0,
                }
                for i in reversed(range(n))
            ],
        }

    async def step(text, kind="info"):
        pass

    guard = NS(classify=lambda v: NS(dangerous=False))

    for pre_pair, post_pair in (
        (("ß夜も太陽が沈まない", "S極とN極が入れ替わる"), ("区 夜も太陽が沈まない", "Š極とN極が入れ替わる")),
        (("区 夜も太陽が沈まない", "Š極とN極が入れ替わる"), ("ß夜も太陽が沈まない", "S極とN極が入れ替わる")),
    ):
        rust_calls = []

        def counting_terminal(*a, **kw):
            rust_calls.append(a[2])
            return fake_terminal(*a, **kw)

        async def scout_jitter(run, view, trial, deals, gd):
            c1, c2 = pre_pair if view.kind == "pre" else post_pair
            await asyncio.to_thread(terminal.evaluate, trial, make_specs(c1, c2), deals)
            return {
                "screen": "event_choice",
                "planned_tap": {"label": c2, "point": [0.5, 0.704], "reason": "confirm event choice (2nd tap)"},
            }

        async def read_fresh(want, what):
            v = NS(ts=time.time() + 1.0, kind="fresh")
            assert want(v)
            return v

        st = ProduceState(
            "run8-w15-class",
            terminal_version=1,
            week=15,
            p_points=530,
            deck=["笑顔の基本"],
            growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        )
        run = NS(scene=read_fresh, step=step)
        with (
            patch.object(terminal, "setup_for", return_value={}),
            patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
            patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=counting_terminal)),
            patch.object(produce, "_scout_live_scene", scout_jitter),
        ):
            out_v, rep = asyncio.run(terminal.scout(run, NS(ts=1.0, kind="pre"), st, 8, guard))
        assert out_v.kind == "fresh"
        assert rep["screen"] == "event_choice"
        assert rep["planned_tap"]["label"] == post_pair[1]
        assert len(rust_calls) == 1

    # 5. Resuming W15 授業 from prior_history[-1] with Š/ß/日 OCR drift preserves all 3 previews and confirms.
    st_resume = ProduceState(
        run_id="run8-w15-resume",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        known_plan="センス",
        family="parameter_buff",
        week=15,
        stamina=35,
        max_stamina=45,
        p_points=530,
        stats={"vo": 916, "da": 1072, "vi": 1292},
        deck=["笑顔の基本"],
        terminal_version=1,
    )
    st_resume.prior_history.append(
        {
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "choice_index": 2,
                "review": {
                    "week": 15,
                    "plan": "センス",
                    "labels": ["昼も太陽が昇らない", "夜も太陽が沈まない", "S極とN極が入れ替わる"],
                    "enabled": [True, True, True],
                    "previews": [
                        "ボーカル上昇+200トラブルカード以外のスキルカードを選択して異なる好調関係のスキルカードにチェンジ",
                        "ダンス上昇+200好調関係のスキルカードを選択して獲得",
                        None,
                    ],
                    "expected": 2,
                },
            },
        }
    )
    v_parked = View(
        [
            El("button", (0.0444, 0.0292, 0.2222, 0.0917), "授業", "secondary"),
            El("button", (0.1778, 0.4073, 0.7444, 0.0917), "ビジュアル上昇+200 集中関係のスキルカードを選択して獲得", "secondary"),
            El("button", (0.0741, 0.5167, 0.8519, 0.0583), "日 昼も太陽が昇らない", "secondary"),
            El("button", (0.0741, 0.5958, 0.8519, 0.0583), "ß夜も太陽が沈まない", "secondary"),
            El("button", (0.0556, 0.6750, 0.8889, 0.0583), "Š極とN極が入れ替わる", "primary"),
            El("button", (0.7889, 0.9187, 0.1741, 0.0375), "早送り", "primary"),
            El("text", (0.8944, 0.6615, 0.0463, 0.0219), "-8", ""),
        ],
        ts=100.0,
    )
    with patch.object(
        terminal,
        "evaluate",
        lambda state, choices, deals: {
            "best_index": 2,
            "ranked": [
                {"index": i, "mean_grade": 15000.0 + 300.0 * i, "delta_vs_base": 300.0 * i,
                 "paired_se_vs_base": 50.0, "win_rate_vs_base": 0.6}
                for i in reversed(range(len(choices)))
            ],
        },
    ):
        rep_resume = produce.scout_scene(v_parked, st_resume, deals=8, guard=produce.ProduceGuard())
    assert rep_resume["screen"] == "event_choice"
    assert rep_resume["recommendation"]["action"] == "confirm_choice"
    assert rep_resume["recommendation"]["choice_index"] == 2
    assert rep_resume["planned_tap"]["label"] == "Š極とN極が入れ替わる"
    assert rep_resume["planned_tap"]["reason"] == "confirm event choice (2nd tap)"


def test_consult_cancel_delete_pick_no_missing_campaign_comparison(monkeypatch):
    """Returning to `consult` after a cancelled `delete_pick` must re-run `terminal.shop`
    instead of stalling on `missing campaign comparison` when a card is still highlighted."""
    from gk.agent import produce, terminal
    from gk.agent.scene import El, View

    def _el(kind, text, x, y, w, h, *, state="", tile_class=""):
        return El(kind=kind, text=text, box=(x, y, w, h), state=state, tile_class=tile_class)

    def _make_consult_view(*, selected_name="ファンシーチャーム+"):
        return View(
            [
                _el("button", "相談", 0.02, 0.02, 0.14, 0.04, state="secondary"),
                _el("button", "640", 0.78, 0.02, 0.14, 0.04, state="dim"),
                _el("text", selected_name, 0.24, 0.22, 0.40, 0.04),
                _el("tile", "本番前夜", 0.09, 0.38, 0.18, 0.10, tile_class="card"),
                _el("button", "110", 0.09, 0.49, 0.18, 0.03, state="secondary"),
                _el("tile", "ファンシーチャーム+", 0.52, 0.38, 0.18, 0.10, tile_class="card"),
                _el("button", "110", 0.52, 0.49, 0.18, 0.03, state="secondary"),
                _el("tile", "気合十分！", 0.73, 0.38, 0.18, 0.10, tile_class="card"),
                _el("button", "100", 0.73, 0.49, 0.18, 0.03, state="secondary"),
                _el("button", "強化 100", 0.15, 0.73, 0.26, 0.05, state="primary"),
                _el("button", "削除 100", 0.58, 0.73, 0.26, 0.05, state="secondary"),
                _el("button", "交換する", 0.55, 0.88, 0.32, 0.06, state="primary"),
                _el("button", "×終了", 0.10, 0.88, 0.32, 0.06, state="secondary"),
            ],
            ts=200.0,
        )

    def _make_state():
        st = produce.ProduceState(
            run_id="test-consult-cancel",
            idol="葛城リーリヤ【白線】",
            week=8,
            p_points=640,
            deck=["笑顔の基本", "表現の基本", "ポーズの基本", "アピールの基本", "手拍子", "キラメキ", "挑戦+"],
            terminal_version=1,
            campaign_origin="origin-1",
            campaign_parent="origin-1",
        )
        st.consult_selected_target = None
        st.mark_consult_target_unavailable("delete", "セリフの基本")
        return st

    view = _make_consult_view()
    cs = produce.parse_consult_screen(view)
    fancy = next(c for c in cs.cards if c.name == "ファンシーチャーム+")
    kiai = next(c for c in cs.cards if c.name == "気合十分！")
    fancy_slot = produce._slot_key(fancy.point)

    # Case A: Highlighted card wins `terminal.shop` (even if its slot was prematurely marked bought
    # without a `confirm_exchange`) -> unmarks slot and taps `交換する` (`tap_exchange`).
    st_a = _make_state()
    st_a.consult_bought_slots = [list(fancy_slot)]

    def _shop_fancy(state, cs_, cards, drinks, deals, slot_key):
        assert any(c.name == "ファンシーチャーム+" for c in cards)
        best = {
            "kind": "buy_card",
            "target": "ファンシーチャーム+",
            "price": 110,
            "label": fancy.el.text,
            "point": list(fancy.point),
            "slot": slot_key(fancy.point),
            "delta_vs_base": 1199.9,
            "forecast": True,
            "terminal": True,
        }
        return [best], {"best_index": 1}, [{"kind": "exit"}, best]

    monkeypatch.setattr(terminal, "shop", _shop_fancy)
    rep_a = produce.scout_scene(view, st_a)
    assert rep_a["recommendation"].get("action") is None
    assert rep_a["recommendation"]["best"]["kind"] == "tap_exchange"
    assert rep_a["recommendation"]["best"]["target"] == "ファンシーチャーム+"
    assert rep_a["planned_tap"]["label"] == "交換する"
    assert st_a.consult_bought_slots == []

    # Case B: A different shop action wins -> selects that action instead of tapping `交換する`.
    st_b = _make_state()

    def _shop_other(state, cs_, cards, drinks, deals, slot_key):
        best = {
            "kind": "buy_card",
            "target": "気合十分！",
            "price": 100,
            "label": kiai.el.text,
            "point": list(kiai.point),
            "slot": slot_key(kiai.point),
            "delta_vs_base": 1400.0,
            "forecast": True,
            "terminal": True,
        }
        return [best], {"best_index": 1}, [{"kind": "exit"}, best]

    monkeypatch.setattr(terminal, "shop", _shop_other)
    rep_b = produce.scout_scene(view, st_b)
    assert rep_b["recommendation"]["best"]["kind"] == "buy_card"
    assert rep_b["recommendation"]["best"]["target"] == "気合十分！"
    assert rep_b["planned_tap"]["label"] == "気合十分！"

    # Case C: Saving points (`exit`) wins -> taps `×終了`.
    st_c = _make_state()
    monkeypatch.setattr(terminal, "shop", lambda *a, **kw: ([], {"best_index": 0}, [{"kind": "exit"}]))
    rep_c = produce.scout_scene(view, st_c)
    assert rep_c["recommendation"]["best"]["kind"] == "exit"
    assert rep_c["planned_tap"]["label"] == "×終了"

    # Case D: Existing safety guard — non-terminal `consult_selected_target` still waits with
    # `missing campaign comparison`.
    st_d = _make_state()
    st_d.consult_selected_target = {
        "kind": "buy_card",
        "target": "ファンシーチャーム+",
        "price": 110,
        "slot": list(fancy_slot),
    }
    rep_d = produce.scout_scene(view, st_d)
    assert rep_d["recommendation"] == {"action": "wait_shop", "reason": "missing campaign comparison"}
    assert rep_d["planned_tap"] is None

    # Case E: Safety guard — mismatched `+` upgrade state on the same card base name waits closed.
    st_e = _make_state()

    def _shop_unupgraded(state, cs_, cards, drinks, deals, slot_key):
        best = {
            "kind": "buy_card",
            "target": "ファンシーチャーム",
            "price": 110,
            "label": "ファンシーチャーム",
            "point": list(fancy.point),
            "slot": slot_key(fancy.point),
            "delta_vs_base": 500.0,
            "forecast": True,
            "terminal": True,
        }
        return [best], {"best_index": 1}, [{"kind": "exit"}, best]

    monkeypatch.setattr(terminal, "shop", _shop_unupgraded)
    rep_e = produce.scout_scene(view, st_e)
    assert rep_e["recommendation"] == {"action": "wait_shop", "reason": "unverified exchange preview"}
    assert rep_e["planned_tap"] is None


def test_resume_preview_after_consult_cancel_delete_pick(monkeypatch):
    """`shop_target.resume_preview` walks back over a cancelled `delete_pick` round-trip
    at unchanged `p_points` to verify the still-highlighted `相談` card preview."""
    import asyncio
    from types import SimpleNamespace
    import pytest
    from gk.agent import produce, shop_target
    from gk.agent.scene import El, View

    st = produce.ProduceState(
        run_id="test-resume-cancel-delete",
        idol="葛城リーリヤ【白線】",
        week=8,
        p_points=640,
        terminal_version=1,
        campaign_origin="origin-1",
        campaign_parent="origin-1",
    )
    fancy_pt = [0.6074, 0.426]
    fancy_slot = produce._slot_key(fancy_pt)
    st.prior_history = [
        {
            "week": 8,
            "screen": "consult",
            "p_points": 640,
            "recommendation": {
                "best": {
                    "kind": "buy_card",
                    "target": "ファンシーチャーム+",
                    "price": 110,
                    "slot": fancy_slot,
                    "terminal": True,
                }
            },
            "planned_tap": {"label": "ファンシーチャーム+", "point": fancy_pt},
        },
        {
            "week": 8,
            "screen": "consult",
            "p_points": 640,
            "recommendation": {
                "best": {
                    "kind": "delete",
                    "target": "セリフの基本",
                    "price": 100,
                    "terminal": True,
                }
            },
            "planned_tap": {"label": "削除 100", "point": [0.72, 0.76]},
        },
        {
            "week": 8,
            "screen": "delete_pick",
            "p_points": 640,
            "recommendation": {
                "action": "cancel_delete",
                "target": "セリフの基本",
                "missing_target": True,
            },
            "planned_tap": {"label": "キャンセル", "point": [0.30, 0.91]},
        },
    ]

    v1 = View([], ts=100.0)
    v2 = View([], ts=101.0)
    tile = El(kind="tile", text="ファンシーチャーム+", box=(0.52, 0.38, 0.18, 0.10), tile_class="card")
    offer = produce.OfferCandidate("ファンシーチャーム+", "ファンシーチャーム+", 1.0, tile.box, fancy_pt, tile, 110, "card")
    monkeypatch.setattr(shop_target, "selected_stock", lambda view, frame, state, pick: [offer])

    run = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=object()),
        scene=lambda *a, **kw: asyncio.sleep(0, result=v2),
    )
    out = asyncio.run(shop_target.resume_preview(run, v1, st))
    assert out is v2
    assert st.consult_selected_target["target"] == "ファンシーチャーム+"
    assert st.consult_selected_target["review_stock"] == [("ファンシーチャーム+", 110, fancy_slot)]
    assert st.consult_skip_targets == {"delete": {"セリフの基本"}}
    assert st.consult_skip_actions == set()

    # Fail closed if `p_points` changed before the cancel.
    st.p_points = 540
    with pytest.raises(ValueError, match="no recorded selection"):
        asyncio.run(shop_target.resume_preview(run, v1, st))


def test_activity_sets_adaptive_paired_se_refinement_and_merges_extra_seeds():
    import pytest

    st = ProduceState("w12-adapt", week=12, stamina=40, max_stamina=45, p_points=200,
                      deck=["眠気"], terminal_version=1)
    options = [
        {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン", "point": [0.4, 0.8]},
        {"kind": "lesson", "stat": "vi", "sp": True, "label": "Vi.レッスン", "point": [0.6, 0.8]},
    ]
    seen_reqs = []

    def fake_terminal(master_dir, rules_dir, request_json, setup_json, model):
        req = json.loads(request_json)
        seen_reqs.append(req)
        n = len(req["choices"])
        if n == 1:
            return {
                "best_index": 0,
                "ranked": [{"index": 0, "mean_grade": 14600.0, "seeds_evaluated": len(req["seeds"])}],
            }
        return {
            "best_index": 1,
            "ranked": [
                {"index": 1, "mean_grade": 15100.0, "seeds_evaluated": 32},
                {"index": 0, "mean_grade": 14600.0, "seeds_evaluated": 32},
            ],
            "extra_seeds": [1016, 1017],
            "adaptive_rounds": 1,
        }

    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)):
        # W12 is mid-campaign (<= 12): week_schedule uses max_deals=32, evpi_eval=120.0.
        rec, report = terminal.activity(st, options, 16)
        assert rec.kind == "lesson" and rec.stat == "vi" and rec.score == 15100.0
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 120.0
        assert report["seeds"][-2:] == [1016, 1017]
        assert len(report["seeds"]) == 18

        # Already at/above the W12 32-deal cap does NOT request adaptive refinement.
        terminal.activity(st, options, 32)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # W13+ retains the 48-deal cap and 50.0 EVPI threshold.
        st_late = ProduceState("w13-adapt", week=13, stamina=40, max_stamina=45, p_points=200,
                               deck=["眠気"], terminal_version=1)
        terminal.activity(st_late, options, 16)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 48
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0

        # 32 deals on W13+ still extends up to the 48-deal week_schedule cap when contenders are close.
        terminal.activity(st_late, options, 32)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 48
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0

        # Single-option week_schedule does NOT request adaptive refinement.
        terminal.activity(st_late, [options[0]], 16)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # Already at/above the 48-deal cap does NOT request adaptive refinement.
        terminal.activity(st_late, options, 48)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # Subsequent non-activity terminal.evaluate must NOT inherit adaptive_max_seeds.
        terminal.evaluate(st, [{"kind": "save"}], 16)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

    # Reset ContextVar even when produce_terminal raises.
    def failing_terminal(*args):
        raise RuntimeError("boom")

    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=failing_terminal)):
        with pytest.raises(RuntimeError, match="boom"):
            terminal.activity(st, options, 16)
        assert terminal._adaptive_spec.get() is None


def test_rewards_card_pick_drink_pick_shop_and_legend_pick_adaptive_and_effort_floor(monkeypatch):
    import pytest
    from gk.agent import legend_reward, produce
    from gk.agent.scene import El, View

    st = ProduceState(
        "w10-adapt",
        idol="葛城リーリヤ【Agitato】",
        week=10,
        stamina=40,
        max_stamina=45,
        p_points=250,
        deck=["眠気"],
        midterm_result={"midterm_rank": 1, "midterm_score": 40000},
        terminal_version=1,
    )
    seen_reqs = []

    def fake_terminal(master_dir, rules_dir, request_json, setup_json, model):
        req = json.loads(request_json)
        seen_reqs.append(req)
        n = len(req["choices"])
        return {
            "best_index": 0,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 16000.0 - i * 50.0,
                    "delta_vs_base": -float(i * 50.0),
                    "win_rate_vs_base": 0.5,
                    "paired_se_vs_base": 100.0,
                    "seeds_evaluated": len(req["seeds"]),
                }
                for i in range(n)
            ],
        }

    monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)):
        # 1. W10 (mid-campaign <= 12) card_pick passes adaptive_max_seeds=24, adaptive_z=1.28, adaptive_evpi_eval=120.0.
        terminal.rewards(st, ["存在感", "ハイタッチ"], 16, "card", True)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 24
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 120.0
        assert seen_reqs[-1]["effort"] == "semifast"
        assert terminal._adaptive_spec.get() is None

        # Single-choice card_pick or deals >= 24 (W10) does not enable adaptive refinement.
        terminal.rewards(st, ["存在感"], 16, "card", False)
        assert "adaptive_max_seeds" not in seen_reqs[-1]
        terminal.rewards(st, ["存在感", "ハイタッチ"], 24, "card", True)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # 2. W10 drink_pick passes adaptive_max_seeds=24, adaptive_z=1.28, adaptive_evpi_eval=120.0.
        terminal.rewards(st, ["アイスコーヒー", "ブーストエキス"], 16, "drink", True)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 24
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 120.0
        assert seen_reqs[-1]["effort"] == "semifast"
        assert terminal._adaptive_spec.get() is None

        # 3. W10 shop passes adaptive_max_seeds=24, adaptive_z=1.28, adaptive_evpi_eval=120.0 under semifast.
        cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
        cards = [
            NS(name=n, price=50, el=NS(state="", kind="tile", text=n, centre=(0.2 + i * 0.2, 0.3)))
            for i, n in enumerate(("存在感", "ハイタッチ"))
        ]
        terminal.shop(st, cs, cards, [], 16, list)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 24
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 120.0
        assert seen_reqs[-1]["effort"] == "semifast"
        assert terminal._adaptive_spec.get() is None

        # W13+ keeps 32-deal cap and 50.0 EVPI under semifast; W17 consult also raises effort_floor("balanced").
        st_w13 = ProduceState(
            "w13-adapt",
            idol="葛城リーリヤ【Agitato】",
            week=13,
            stamina=40,
            max_stamina=45,
            p_points=250,
            deck=["眠気"],
            midterm_result={"midterm_rank": 1, "midterm_score": 40000},
            terminal_version=1,
        )
        terminal.rewards(st_w13, ["存在感", "ハイタッチ"], 16, "card", True)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert seen_reqs[-1]["effort"] == "semifast"

        terminal.shop(st_w13, cs, cards, [], 16, list)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert seen_reqs[-1]["effort"] == "semifast"

        st_w17 = ProduceState(
            "w17-adapt",
            idol="葛城リーリヤ【Agitato】",
            week=17,
            stamina=40,
            max_stamina=45,
            p_points=250,
            deck=["眠気"],
            midterm_result={"midterm_rank": 1, "midterm_score": 40000},
            terminal_version=1,
        )
        terminal.shop(st_w17, cs, cards, [], 16, list)
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert seen_reqs[-1]["effort"] == "balanced"
        assert terminal._effort_floor.get() is None

        # Shop with only exit (no affordable offers) does not enable adaptive refinement.
        st_broke = ProduceState("broke", week=10, p_points=10, deck=["眠気"], terminal_version=1)
        terminal.shop(st_broke, cs, cards, [], 16, list)
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # 4. legend_pick raises effort floor to balanced under semifast + enables adaptive refinement.
        names = ["最高傑作", "完全無欠", "天下無双"]
        header = El("button", (0.01, 0.02, 0.3, 0.04), "SELECT 獲得", "secondary")
        preview = El("text", (0.25, 0.15, 0.4, 0.04), "選択されていません")
        confirm = El("button", (0.4, 0.86, 0.26, 0.06), "獲得", "dim")
        tiles = [
            El("tile", (0.05 + 0.22 * i, 0.36, 0.18, 0.12), n, tile_class="card")
            for i, n in enumerate(names)
        ]
        grid = View([header, preview, confirm, *tiles], 1)
        cp = NS(confirm_el=confirm, selected_name=None)
        report = {"parsed": {}}
        legend_reward.card_grid(grid, st, cp, report, 16)
        assert seen_reqs[-1]["effort"] == "balanced"
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert terminal._adaptive_spec.get() is None
        assert terminal._effort_floor.get() is None

        # Higher configured effort (high / lossless) is NOT downgraded by legend_pick.
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "high")
        legend_reward.card_grid(grid, st, cp, {"parsed": {}}, 16)
        assert seen_reqs[-1]["effort"] == "high"
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert terminal._effort_floor.get() is None

        monkeypatch.setenv("GK_TERMINAL_EFFORT", "lossless")
        legend_reward.card_grid(grid, st, cp, {"parsed": {}}, 16)
        assert "effort" not in seen_reqs[-1]
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert terminal._effort_floor.get() is None

        # Subsequent plain evaluate does not inherit adaptive_max_seeds or effort floor.
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
        terminal.evaluate(st, [{"kind": "save"}], 16)
        assert seen_reqs[-1]["effort"] == "semifast"
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # 5. Early-campaign W1-W6 steps semifast down to fast + tightens adaptive caps (16/24, evpi=150.0).
        st_w4 = ProduceState(
            "w4-early",
            idol="葛城リーリヤ【Agitato】",
            week=4,
            stamina=40,
            max_stamina=45,
            p_points=250,
            deck=["眠気"],
            terminal_version=1,
        )
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
        assert terminal.terminal_effort(st_w4) == "fast"
        assert terminal.terminal_effort(st) == "semifast"
        terminal.rewards(st_w4, ["存在感", "ハイタッチ"], 16, "card", True)
        assert seen_reqs[-1]["effort"] == "fast"
        assert "adaptive_max_seeds" not in seen_reqs[-1]  # deals == 16 == early cap
        terminal.rewards(st_w4, ["存在感", "ハイタッチ"], 12, "drink", True)
        assert seen_reqs[-1]["effort"] == "fast"
        assert seen_reqs[-1]["adaptive_max_seeds"] == 16
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 150.0
        terminal.activity(
            st_w4,
            [
                {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン", "point": [0.4, 0.8]},
                {"kind": "lesson", "stat": "vi", "sp": True, "label": "Vi.レッスン", "point": [0.6, 0.8]},
            ],
            16,
        )
        assert seen_reqs[-1]["effort"] == "fast"
        assert seen_reqs[-1]["adaptive_max_seeds"] == 24
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 150.0

        # Effort floor overrides early-week fast downgrade and restores 32/48 & 50.0 EVPI.
        with terminal.effort_floor("balanced"):
            assert terminal.terminal_effort(st_w4) == "balanced"
            terminal.rewards(st_w4, ["存在感", "ハイタッチ"], 16, "card", True)
            assert seen_reqs[-1]["effort"] == "balanced"
            assert seen_reqs[-1]["adaptive_max_seeds"] == 32
            assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert terminal._effort_floor.get() is None

        # Higher configured tiers (balanced / high / lossless) are NOT downgraded on W1-W6.
        for tier in ("balanced", "high"):
            monkeypatch.setenv("GK_TERMINAL_EFFORT", tier)
            assert terminal.terminal_effort(st_w4) == tier
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "lossless")
        assert terminal.terminal_effort(st_w4) == "lossless"
        monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")

    # Reset both ContextVars in finally even when produce_terminal raises.
    def failing_terminal(*args):
        raise RuntimeError("boom")

    monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=failing_terminal)):
        with pytest.raises(RuntimeError, match="boom"):
            terminal.rewards(st, ["存在感", "ハイタッチ"], 16, "card", True)
        assert terminal._adaptive_spec.get() is None

        with pytest.raises(RuntimeError, match="boom"):
            terminal.shop(ProduceState("shop-err", week=10, p_points=250, deck=["眠気"], terminal_version=1),
                          cs, cards, [], 16, list)
        assert terminal._adaptive_spec.get() is None

        err_report = {"parsed": {}}
        legend_reward.card_grid(grid, st, cp, err_report, 16)
        assert err_report["recommendation"]["action"] == "wait_legend"
        assert terminal._adaptive_spec.get() is None
        assert terminal._effort_floor.get() is None


def test_shop_uses_paired_delta_vs_base_when_base_rep_pruned_earlier():
    """When adaptive EVPI pruning stops base_rep (save) at 16 seeds while top contenders
    refine to 32 seeds, terminal.shop must use Rust's paired delta_vs_base rather than
    subtracting mismatched-seed mean_grades."""
    st = ProduceState("shop-paired", idol="葛城リーリヤ【Agitato】", week=13, p_points=250, deck=["眠気"], terminal_version=1)
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    cards = [
        NS(name=n, price=50, el=NS(state="", kind="tile", text=n, centre=(0.2 + i * 0.2, 0.3)))
        for i, n in enumerate(("存在感", "ハイタッチ"))
    ]

    def fake_terminal(*_args):
        # Refined winner (index 1, 32 seeds) has lower raw 32-seed mean than 16-seed save mean
        # due to harder continuation seeds, but positive paired delta_vs_base (+420.0) on shared 16 seeds.
        return {
            "best_index": 1,
            "ranked": [
                {"index": 1, "mean_grade": 15800.0, "delta_vs_base": 420.0, "paired_se_vs_base": 90.0, "win_rate_vs_base": 0.75, "seeds_evaluated": 32},
                {"index": 2, "mean_grade": 15750.0, "delta_vs_base": 370.0, "paired_se_vs_base": 95.0, "win_rate_vs_base": 0.70, "seeds_evaluated": 32},
                {"index": 0, "mean_grade": 15900.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.0, "seeds_evaluated": 16},
            ],
        }

    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)):
        picks, _report, options = terminal.shop(st, cs, cards, [], 16, list)
        assert len(picks) == 1
        assert picks[0]["target"] == "存在感"
        assert picks[0]["delta_vs_base"] == 420.0
        assert options[1]["delta_vs_base"] == 420.0


def test_w17_consult_prunes_exam_excluded_basics_when_remove_basic_active():
    """At W17 consult with an active remove_basic item and R+ >= 21, 基本 upgrade/delete choices are pruned."""
    from gk.agent.scene import El

    card_db = terminal.rulelang.card_db()
    r_plus_cards = [
        name for name, info in card_db.items()
        if not name.endswith("+")
        and (name + "+") in card_db
        and str(info.get("rarity") or "").upper() in ("R", "SR", "SSR")
        and "基本" not in name
    ][:21]
    assert len(r_plus_cards) == 21
    basics = ["ステップの基本", "アピールの基本", "ポーズの基本+"]
    assert all((b in card_db or b.removesuffix("+") in card_db) for b in basics)

    cs = NS(
        cards=[],
        drinks=[],
        upgrade_el=El("button", (0.1, 0.8, 0.2, 0.06), "スキルカード強化"),
        upgrade_cost=100,
        delete_el=El("button", (0.4, 0.8, 0.2, 0.06), "スキルカード削除"),
        delete_cost=100,
        confirm_el=None,
        exit_el=El("button", (0.7, 0.8, 0.2, 0.06), "終了"),
        selected_name=None,
    )

    def _run_shop(st: ProduceState) -> tuple[list[dict], list[dict]]:
        seen: list[list[dict]] = []

        def fake_eval(_state, choices, _deals):
            seen.append(list(choices))
            return {
                "best_index": 0,
                "ranked": [
                    {"index": i, "mean_grade": 15000.0 - i, "delta_vs_base": -float(i), "seeds_evaluated": 16}
                    for i in range(len(choices))
                ],
            }

        with patch.object(terminal, "evaluate", side_effect=fake_eval):
            _, _, options = terminal.shop(st, cs, [], [], 16, list)
        return seen[0], options

    # Positive: W17 + remove_basic item + R+ == 21 -> prune all 基本 upgrades & deletes.
    st_w17 = ProduceState(
        "w17-prune",
        week=17,
        total_weeks=18,
        p_points=250,
        deck=list(r_plus_cards) + list(basics),
        items=["はつぼしメダル（橙）"],
        terminal_version=1,
    )
    assert terminal.prune_exam_excluded_basics(st_w17) is True
    # Half-width paren alias and other plan medals also derive from items.json rules.
    assert terminal.prune_exam_excluded_basics(
        ProduceState("w17-alias", week=17, total_weeks=18, deck=list(r_plus_cards) + list(basics), items=["はつぼしメダル(橙)"])
    ) is True
    assert terminal.prune_exam_excluded_basics(
        ProduceState("w17-logic", week=17, total_weeks=18, deck=list(r_plus_cards) + list(basics), items=["はつぼしメダル（白）"])
    ) is True
    assert terminal.prune_exam_excluded_basics(
        ProduceState("w17-anom", week=17, total_weeks=18, deck=list(r_plus_cards) + list(basics), items=["ガラスはつみ（黒）"])
    ) is True

    _, opts_w17 = _run_shop(st_w17)
    up_targets = {o["target"] for o in opts_w17 if o["kind"] == "upgrade"}
    del_targets = {o["target"] for o in opts_w17 if o["kind"] == "delete"}
    assert not any("基本" in t for t in up_targets)
    assert not any("基本" in t for t in del_targets)
    assert r_plus_cards[0] in up_targets
    assert r_plus_cards[0] in del_targets

    # Negative 1: Before W17 (e.g. W13) -> NOT pruned.
    st_w13 = ProduceState(
        "w13-keep",
        week=13,
        total_weeks=18,
        p_points=250,
        deck=list(r_plus_cards) + list(basics),
        items=["はつぼしメダル（橙）"],
        terminal_version=1,
    )
    assert terminal.prune_exam_excluded_basics(st_w13) is False
    _, opts_w13 = _run_shop(st_w13)
    assert "ステップの基本" in {o["target"] for o in opts_w13 if o["kind"] == "upgrade"}
    assert "ステップの基本" in {o["target"] for o in opts_w13 if o["kind"] == "delete"}

    # Negative 2: W17 with R+ == 20 (< 21) -> NOT pruned.
    st_r20 = ProduceState(
        "w17-r20",
        week=17,
        total_weeks=18,
        p_points=250,
        deck=list(r_plus_cards[:20]) + list(basics),
        items=["はつぼしメダル（橙）"],
        terminal_version=1,
    )
    assert terminal.prune_exam_excluded_basics(st_r20) is False
    _, opts_r20 = _run_shop(st_r20)
    assert "ステップの基本" in {o["target"] for o in opts_r20 if o["kind"] == "upgrade"}
    assert "ステップの基本" in {o["target"] for o in opts_r20 if o["kind"] == "delete"}

    # Negative 3: W17 with R+ >= 21 but NO remove_basic item -> NOT pruned.
    st_no_item = ProduceState(
        "w17-no-item",
        week=17,
        total_weeks=18,
        p_points=250,
        deck=list(r_plus_cards) + list(basics),
        items=[],
        terminal_version=1,
    )
    assert terminal.prune_exam_excluded_basics(st_no_item) is False
    _, opts_no_item = _run_shop(st_no_item)
    assert "ステップの基本" in {o["target"] for o in opts_no_item if o["kind"] == "upgrade"}
    assert "ステップの基本" in {o["target"] for o in opts_no_item if o["kind"] == "delete"}


def test_terminal_evaluate_allows_missing_or_disabled_model_with_heuristic_fallback(monkeypatch, tmp_path):
    """Unset/disabled distilled policy falls back to pure Heuristic cleanly."""
    st = ProduceState(
        "case",
        week=8,
        stamina=20,
        p_points=100,
        deck=["眠気"],
        growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
    )
    seen_models = []

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        seen_models.append(model)
        return {"best_index": 0, "ranked": [{"index": 0, "mean_grade": 1000.0}]}

    # 1. Explicit GK_DISTILL_POLICY=none passes model=None and tags policy="heuristic".
    monkeypatch.setenv("GK_DISTILL_POLICY", "none")
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        rep_none = terminal.evaluate(st, [{"kind": "save"}], 4)
    assert seen_models == [None]
    assert rep_none["policy"] == "heuristic"

    # 2. Unset distilled policy (resolve_policy_model -> None) falls back cleanly instead of raising.
    monkeypatch.delenv("GK_DISTILL_POLICY", raising=False)
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=None),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        rep_absent = terminal.evaluate(st, [{"kind": "save"}], 4)
    assert seen_models == [None, None]
    assert rep_absent["policy"] == "heuristic"

    # 3. Present model passes model through and tags policy="distill".
    sentinel = object()
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=sentinel),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        rep_distill = terminal.evaluate(st, [{"kind": "save"}], 4)
    assert seen_models == [None, None, sentinel]
    assert rep_distill["policy"] == "distill"

    # 4. Real Rust produce_terminal accepts model=None under GK_DISTILL_POLICY=none when masterdata + loadout exist.
    from gk.exam import master

    data_root = master.master_dir().parent
    loadout_path = data_root / "produce" / "loadout_hakusen.json"
    if not ((master.master_dir() / "produce_hajime_legend.json").is_file() and loadout_path.is_file()):
        return

    raw_setup = json.loads(loadout_path.read_text())
    # Rebind memories from live inventory so this test stays immune to inventory index shifts.
    raw_setup["memories"] = _live_plan_memories("ロジック")
    idol_name = raw_setup.get("idol") or "葛城リーリヤ【白線】"
    origin_id = "20261225-000001-heuristic"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    origin_payload = {
        "run_id": origin_id,
        "idol": idol_name,
        "plan": "ロジック",
        "dry_run": False,
        "terminal_setup": raw_setup,
        "history": [
            {
                "recommendation": {"action": "start_produce", "challenge_empty_slots": 0},
                "planned_tap": {"label": "開始", "point": [0.5, 0.8]},
            }
        ],
    }
    (runs_dir / f"{origin_id}.json").write_text(json.dumps(origin_payload, ensure_ascii=False))
    real_st = ProduceState(
        "real-heuristic",
        idol=idol_name,
        plan="ロジック",
        week=17,
        total_weeks=18,
        stamina=30,
        max_stamina=40,
        p_points=100,
        stats={"vo": 500, "da": 500, "vi": 500},
        deck=["笑顔の基本", "セリフの基本", "ファンサの基本", "目線の基本", "もう怖くないから"],
        midterm_result={"midterm_rank": 1, "midterm_score": 40000},
        campaign_origin=origin_id,
        terminal_version=1,
    )
    real_st.run_data_dir = tmp_path
    monkeypatch.setenv("GK_DISTILL_POLICY", "none")
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "turbofast")
    real_rep = terminal.evaluate(real_st, [{"kind": "save"}], deals=1)
    assert real_rep["policy"] == "heuristic"
    assert "ranked" in real_rep and len(real_rep["ranked"]) == 1


def test_event_choices_and_change_pick_adaptive_evpi_refinement():
    st = ProduceState(
        "w13-event-change-adapt",
        idol="葛城リーリヤ【Agitato】",
        week=13,
        stamina=35,
        max_stamina=45,
        p_points=200,
        deck=["シュプレヒコール+", "視線の基本", "眠気"],
        terminal_version=1,
    )
    seen_reqs = []

    def fake_terminal(master_dir, rules_dir, request_json, setup_json, model):
        req = json.loads(request_json)
        seen_reqs.append(req)
        n = len(req["choices"])
        return {
            "best_index": 0,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 18000.0 - i * 100.0,
                    "delta_vs_base": -float(i * 100.0),
                    "win_rate_vs_base": 0.5,
                    "paired_se_vs_base": 150.0,
                    "seeds_evaluated": len(req["seeds"]),
                }
                for i in range(n)
            ],
        }

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        # 1. event_choices with trouble/card-change difference enables adaptive EVPI refinement (max=32, z=1.28, evpi=50.0).
        els_trouble = [
            NS(text="Pポイント消費80"),
            NS(text="トラブルカード「眠気」を追加 スキルカードをチェンジ"),
        ]
        rows_trouble = [
            {"choice_index": 0, "available": True, "target": els_trouble[0].text},
            {"choice_index": 1, "available": True, "target": els_trouble[1].text, "trouble_penalty": True},
        ]
        res = terminal.event_choices(st, els_trouble, rows_trouble, [None, None], 16)
        assert res is not None
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert terminal._adaptive_spec.get() is None

        # 2. event_choices with pure stat-only choices (no card/trouble difference) does NOT enable adaptive refinement.
        els_stats = [
            NS(text="ボーカル+150 体力消費6"),
            NS(text="ダンス+150 体力消費6"),
        ]
        rows_stats = [
            {"choice_index": 0, "available": True, "target": els_stats[0].text},
            {"choice_index": 1, "available": True, "target": els_stats[1].text},
        ]
        res_stats = terminal.event_choices(st, els_stats, rows_stats, [None, None], 16)
        assert res_stats is not None
        assert "adaptive_max_seeds" not in seen_reqs[-1]
        assert terminal._adaptive_spec.get() is None

        # 3. deck_actions with kind="change" (change_pick) enables adaptive EVPI refinement at deals=16.
        terminal.deck_actions(
            st,
            [("シュプレヒコール+", "シュプレヒコール+", {"kind": "change"}), ("視線の基本", "視線の基本", {"kind": "change"})],
            16,
            False,
        )
        assert seen_reqs[-1]["adaptive_max_seeds"] == 32
        assert seen_reqs[-1]["adaptive_z"] == 1.28
        assert seen_reqs[-1]["adaptive_evpi_eval"] == 50.0
        assert terminal._adaptive_spec.get() is None

        # Single-option change_pick or deals >= 32 does NOT enable adaptive refinement.
        terminal.deck_actions(
            st,
            [("シュプレヒコール+", "シュプレヒコール+", {"kind": "change"})],
            16,
            False,
        )
        assert "adaptive_max_seeds" not in seen_reqs[-1]
        terminal.deck_actions(
            st,
            [("シュプレヒコール+", "シュプレヒコール+", {"kind": "change"}), ("視線の基本", "視線の基本", {"kind": "change"})],
            32,
            False,
        )
        assert "adaptive_max_seeds" not in seen_reqs[-1]

        # Non-change deck_actions (e.g. delete) does NOT request adaptive refinement.
        terminal.deck_actions(
            st,
            [("シュプレヒコール+", "シュプレヒコール+", {"kind": "delete"}), ("視線の基本", "視線の基本", {"kind": "delete"})],
            16,
            True,
        )
        assert "adaptive_max_seeds" not in seen_reqs[-1]


def test_event_choice_trailing_truncation_equivalence_and_fail_closed():
    """Live regression (Run #26 W3 おでかけ): 1-char trailing OCR truncation on a highlighted
    primary choice (`つくねハンバー` <-> `つくねハンバーグ`) must hit cached event keys and
    pass `terminal.scout()`, while genuine offer/effect/balance changes still fail closed."""
    import asyncio
    import time
    from pathlib import Path
    from gk.agent import produce
    from gk.agent.actions import El, View
    from gk.agent.produce_guard import ProduceGuard

    # 1. Symmetric positive cases: 1-char trailing truncation on >=4-char labels (with optional icon prefix).
    for a, b in (
        ("つくねハンバー", "つくねハンバーグ"),
        ("日 つくねハンバー", "つくねハンバーグ"),
        ("ヨーグルトパフ", "ヨーグルトパフェ"),
        ("ドリンクバ", "ドリンクバー"),
    ):
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    # 2. Strictly fail-closed negative cases: multi-char truncation, <4-char stems, digits,
    #    upgrade/sign/tier suffixes, and semantic swaps.
    for a, b in (
        ("つくねハンバ", "つくねハンバーグ"),
        ("見守る", "見守るな"),
        ("休む", "休むな"),
        ("選択肢1", "選択肢10"),
        ("テスト選択", "テスト選択2"),
        ("カード強化", "カード強化+"),
        ("カード強化", "カード強化＋"),
        ("体力回復", "体力回復-"),
        ("プラン選択", "プラン選択A"),
        ("赤にする", "青にする"),
    ):
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert not terminal._event_choice_labels_equivalent(b, a), (b, a)

    def make_specs(choice1_label: str, *, points1: int = -80) -> list[dict]:
        return [
            {
                "kind": "event",
                "label": "ヨーグルトパフェ",
                "stamina_pct": 40.0,
                "points": -80,
                "add_random_drink": True,
                "drink_sr_plus": True,
                "add_random_card": True,
                "card_family": "parameter_buff",
                "event_kind": "activity",
            },
            {
                "kind": "event",
                "label": choice1_label,
                "stamina_pct": 40.0,
                "points": points1,
                "add_random_drink": True,
                "drink_sr_plus": True,
                "add_random_card": True,
                "card_family": "lesson_buff",
                "event_kind": "activity",
            },
            {
                "kind": "event",
                "label": "ドリンクバー",
                "stamina_pct": 40.0,
                "add_trouble": "眠気",
                "add_random_drink": True,
                "drink_sr_plus": True,
                "card_change": True,
                "card_change_family": "parameter_buff",
                "event_kind": "activity",
            },
        ]

    def fake_terminal(master_dir, rules_dir, request, setup, model):
        req = json.loads(request)
        scores = [15157.06, 15474.44, 14609.25]
        ranked = sorted(
            [
                {
                    "index": i,
                    "mean_grade": scores[i],
                    "delta_vs_base": scores[i] - scores[0],
                    "win_rate_vs_base": 0.625 if i == 1 else 0.5,
                    "paired_se_vs_base": 100.0,
                }
                for i in range(len(req["choices"]))
            ],
            key=lambda r: -r["mean_grade"],
        )
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    async def step(text, kind="info"):
        pass

    guard = NS(classify=lambda v: NS(dangerous=False))

    def make_state(*, p_points: int = 160):
        return ProduceState(
            "w3-outing-trunc",
            terminal_version=1,
            week=3,
            p_points=p_points,
            stamina=20,
            max_stamina=30,
            deck=["笑顔の基本"],
            growth_reading={"growth_pct": {"vo": 21.1, "da": 17.6, "vi": 33.5}},
        )

    # 3. Cold-cache Step 12: pre-sim reads `つくねハンバー`, fresh reads `つくねハンバーグ` -> passes.
    rust_calls = []

    def counting_terminal(*a, **kw):
        rust_calls.append(a[2])
        return fake_terminal(*a, **kw)

    async def scout_trunc_to_full(run, view, trial, deals, gd):
        lbl = "つくねハンバー" if view.kind == "pre" else "つくねハンバーグ"
        await asyncio.to_thread(terminal.evaluate, trial, make_specs(lbl), deals)
        return {
            "screen": "event_choice",
            "planned_tap": {"label": lbl, "point": [0.50005, 0.62495], "reason": "confirm event choice (2nd tap)"},
        }

    async def read_fresh(want, what):
        v = NS(ts=time.time() + 1.0, kind="fresh")
        assert want(v)
        return v

    def _wrap_rust(produce_terminal_fn):
        real_mod = terminal._rust.load()
        wrapper = NS(**{k: getattr(real_mod, k) for k in dir(real_mod) if not k.startswith("__")})
        wrapper.produce_terminal = produce_terminal_fn
        return wrapper

    run_cold = NS(scene=read_fresh, step=step)
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_wrap_rust(counting_terminal)),
        patch.object(produce, "_scout_live_scene", scout_trunc_to_full),
    ):
        out_v, rep = asyncio.run(terminal.scout(run_cold, NS(ts=1.0, kind="pre"), make_state(), 16, guard))
    assert out_v.kind == "fresh"
    assert rep["screen"] == "event_choice"
    assert rep["planned_tap"]["label"] == "つくねハンバーグ"
    assert len(rust_calls) == 1

    # 4. Warm-cache Step 11 -> Step 12: pre-cached `つくねハンバーグ` key hits immediately on `つくねハンバー`.
    async def fail_if_scene_called(want, what):
        raise AssertionError("Expected semantic cache hit")

    run_warm = NS(scene=fail_if_scene_called, step=step, campaign_estimates=dict(run_cold.campaign_estimates))
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=_wrap_rust(counting_terminal)),
        patch.object(produce, "_scout_live_scene", scout_trunc_to_full),
    ):
        out_v2, rep2 = asyncio.run(terminal.scout(run_warm, NS(ts=1.0, kind="pre"), make_state(), 16, guard))
    assert out_v2.kind == "pre"
    assert rep2["planned_tap"]["label"] == "つくねハンバー"
    assert len(rust_calls) == 1  # zero extra Rust calls!

    # A label-only change needs a cold evaluation to exercise the independent
    # fresh tap check. Different prices and balances use distinct cache keys.
    for mutated_specs, mutated_points, mutated_tap in (
        (make_specs("別のメニューです"), 160, "別のメニューです"),
        (make_specs("つくねハンバーグ", points1=-50), 160, "つくねハンバーグ"),
        (make_specs("つくねハンバーグ"), 80, "つくねハンバーグ"),
    ):
        st_fail = make_state(p_points=160)
        st_mut = make_state(p_points=mutated_points)
        pre_cache = {}
        with (
            patch.object(terminal, "setup_for", return_value={}),
            patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
            patch.object(terminal._rust, "load", return_value=_wrap_rust(fake_terminal)),
        ):
            _, _, mut_key = terminal.comparison_inputs(st_mut, mutated_specs, 16)
            if mutated_tap == "つくねハンバーグ":
                pre_cache[mut_key] = fake_terminal("", "", json.dumps({"choices": mutated_specs}), {}, None)

            async def scout_mutated(run, view, trial, deals, gd):
                if view.kind == "pre":
                    await asyncio.to_thread(terminal.evaluate, trial, make_specs("つくねハンバー"), deals)
                    return {"screen": "event_choice", "planned_tap": {"label": "つくねハンバー", "point": [0.50005, 0.62495]}}
                trial.p_points = mutated_points
                await asyncio.to_thread(terminal.evaluate, trial, mutated_specs, deals)
                return {"screen": "event_choice", "planned_tap": {"label": mutated_tap, "point": [0.50005, 0.62495]}}

            run_fail = NS(scene=read_fresh, step=step, campaign_estimates=pre_cache)
            with patch.object(produce, "_scout_live_scene", scout_mutated):
                _, held = asyncio.run(terminal.scout(run_fail, NS(ts=1.0, kind="pre"), st_fail, 16, guard))
                assert held["planned_tap"] is None
                assert held["recommendation"]["action"] == "wait_offer_changed"

    # 6. Inline + saved `/tmp/run26_meta_paused6_scene.json` fixture: highlighted `つくねハンバーグ`
    #    with `国トラプル追加` on `ドリンクバー` parses cleanly and passes `ProduceGuard.check_tap == "allow"`.
    paused6_path = Path("/tmp/run26_meta_paused6_scene.json")
    if paused6_path.exists():
        raw_p6 = json.loads(paused6_path.read_text())["payload"]["elements"]
    else:
        raw_p6 = [
            {"kind": "button", "box": [0.0444, 0.0292, 0.2222, 0.0917], "text": "おでかけ", "state": "secondary", "score": 0.96},
            {"kind": "button", "box": [0.1778, 0.374, 0.7444, 0.125], "text": "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得", "state": "secondary", "score": 0.96},
            {"kind": "button", "box": [0.0741, 0.5167, 0.8519, 0.0583], "text": "ヨーグルトパフェ", "state": "secondary", "score": 1.0},
            {"kind": "button", "box": [0.0556, 0.5958, 0.8889, 0.0583], "text": "つくねハンバーグ", "state": "primary", "score": 1.0},
            {"kind": "button", "box": [0.0741, 0.675, 0.8519, 0.0583], "text": "ドリンクバー", "state": "secondary", "score": 1.0},
            {"kind": "text", "box": [0.6889, 0.6583, 0.2315, 0.0302], "text": "国トラプル追加", "score": 0.81},
        ]
    vp6 = View(
        [
            El(
                kind=e.get("kind", ""),
                text=e.get("text", ""),
                box=tuple(e.get("box", (0, 0, 0, 0))),
                state=e.get("state", ""),
                badge=bool(e.get("badge", False)),
                score=float(e.get("score", 0.0)),
            )
            for e in raw_p6
        ],
        130.0,
    )
    real_guard = ProduceGuard()
    ev_p6 = produce.parse_event_screen(vp6)
    assert [c.text for c in ev_p6.choices] == ["ヨーグルトパフェ", "つくねハンバーグ", "ドリンクバー"]
    assert ev_p6.selected_choice is not None and ev_p6.selected_choice.text == "つくねハンバーグ"
    chk = real_guard.check_tap(vp6, ev_p6.selected_choice.text, list(ev_p6.selected_choice.centre))
    assert chk["decision"] == "allow"


def test_reconcile_offered_unique_cards_positive_and_fail_closed_guards():
    """Wave 67K: multi-tile `card_pick` reconciles phantom uncustomized non-Legend `unique`
    cards from `state.deck`, while preserving all fail-closed guards."""
    card_db = {
        "鳴り止まない拍手": {"flags": ["once", "unique"], "rarity": "Ssr"},
        "鳴り止まない拍手+": {"flags": ["once", "unique"], "rarity": "Ssr"},
        "軌道修正": {"flags": ["once"], "rarity": "R"},
        "情熱ターン+": {"flags": [], "rarity": "Sr"},
        "天下無双": {"flags": ["unique"], "rarity": "Legend"},
    }

    # 1. Positive: multi-tile offer drops phantom uncustomized unique card.
    st = ProduceState("w67k-pos", deck=["パフォーマンスの基本", "鳴り止まない拍手", "情熱ターン+"])
    removed = terminal.reconcile_offered_unique_cards(
        st, ["鳴り止まない拍手+", "軌道修正", "情熱ターン+"], card_db=card_db,
    )
    assert removed == ["鳴り止まない拍手"]
    assert st.deck == ["パフォーマンスの基本", "情熱ターン+"]

    # 2. Fail-closed: single-tile reveal overlay must NEVER prune a real just-acquired card.
    st_single = ProduceState("w67k-single", deck=["パフォーマンスの基本", "鳴り止まない拍手"])
    assert terminal.reconcile_offered_unique_cards(st_single, ["鳴り止まない拍手+"], card_db=card_db) == []
    assert "鳴り止まない拍手" in st_single.deck

    # 3. Fail-closed: duplicate-base tiles (1 distinct base) must NOT prune.
    st_dup = ProduceState("w67k-dup", deck=["パフォーマンスの基本", "鳴り止まない拍手"])
    assert terminal.reconcile_offered_unique_cards(
        st_dup, ["鳴り止まない拍手", "鳴り止まない拍手+"], card_db=card_db,
    ) == []
    assert "鳴り止まない拍手" in st_dup.deck

    # 4. Fail-closed: Legend cards are NEVER pruned (preserves max_legend_card_count guard).
    st_leg = ProduceState("w67k-leg", deck=["パフォーマンスの基本", "天下無双"])
    assert terminal.reconcile_offered_unique_cards(
        st_leg, ["天下無双", "軌道修正"], card_db=card_db,
    ) == []
    assert "天下無双" in st_leg.deck

    # 5. Fail-closed: verified 特別指導 customized cards are NEVER pruned.
    for attr in ("custom_cards", "custom_card_slots", "custom_receipts"):
        st_cust = ProduceState("w67k-cust", deck=["パフォーマンスの基本", "鳴り止まない拍手+"])
        setattr(st_cust, attr, {"鳴り止まない拍手+": {"pick_counts": [1]}})
        assert terminal.reconcile_offered_unique_cards(
            st_cust, ["鳴り止まない拍手+", "軌道修正"], card_db=card_db,
        ) == []
        assert "鳴り止まない拍手+" in st_cust.deck

    # 6. Fail-closed: non-unique cards, unknown names, and 1-card deck are never pruned.
    st_non_u = ProduceState("w67k-nonu", deck=["パフォーマンスの基本", "情熱ターン+"])
    assert terminal.reconcile_offered_unique_cards(
        st_non_u, ["情熱ターン+", "未知カード"], card_db=card_db,
    ) == []
    assert st_non_u.deck == ["パフォーマンスの基本", "情熱ターン+"]

    st_only = ProduceState("w67k-only", deck=["鳴り止まない拍手"])
    assert terminal.reconcile_offered_unique_cards(
        st_only, ["鳴り止まない拍手+", "軌道修正"], card_db=card_db,
    ) == []
    assert st_only.deck == ["鳴り止まない拍手"]


def test_wave67k_w15_card_pick_reconciles_phantom_unique_and_plans_legal_tap():
    """Wave 67K regression (Run #26 W15 `card_pick`, `鳴り止まない拍手+` vs phantom `鳴り止まない拍手`):
    `scout_scene` reconciles the phantom unique card before `terminal.rewards`, plans a legal tap
    passing `ProduceGuard.check_tap == 'allow'`, while `terminal.shop` keeps skipping held uniques."""
    from pathlib import Path
    from gk.agent import produce
    from gk.agent.produce import ProduceGuard

    paused8_path = Path("/tmp/run26_meta_paused8_scene.json")
    if paused8_path.exists():
        scene = json.loads(paused8_path.read_text())["payload"]
    else:
        scene = {
            "ms": 345,
            "size": [540, 960],
            "elements": [
                {"kind": "button", "box": [0.0444, 0.0292, 0.2222, 0.0917], "text": "授業", "score": 1.0, "state": "secondary"},
                {"kind": "button", "box": [0.7333, 0.0292, 0.2222, 0.0917], "text": "審查基准 950", "score": 0.899, "state": "secondary"},
                {"kind": "button", "box": [0.3222, 0.825, 0.3556, 0.0615], "text": "受け取る", "score": 1.0, "state": "dim"},
                {"kind": "text", "box": [0.4519, 0.051, 0.1481, 0.0281], "text": "22/30", "score": 0.996},
                {"kind": "text", "box": [0.5056, 0.0802, 0.1074, 0.0365], "text": "145", "score": 0.999},
                {"kind": "text", "box": [0.1759, 0.4781, 0.6278, 0.025], "text": "受け取るスキルカードを選んでください。", "score": 1.0},
                {"kind": "badge", "box": [0.3556, 0.6802, 0.0204, 0.0115], "score": 1.0},
                {"kind": "badge", "box": [0.7407, 0.6802, 0.0204, 0.0115], "score": 1.0},
                {"kind": "tile", "box": [0.4111, 0.6406, 0.1778, 0.1], "detected": 0.987, "class": "card", "text": "軌道修正", "score": 0.783},
                {"kind": "tile", "box": [0.2185, 0.6406, 0.1778, 0.1], "detected": 0.986, "class": "card", "text": "鳴り止まない拍手", "score": 0.846},
                {"kind": "tile", "box": [0.6037, 0.6406, 0.1778, 0.1], "detected": 0.985, "class": "card", "text": "情熱ターン", "score": 0.724},
            ],
            "ts": 1798536435.7,
        }

    st = ProduceState(
        run_id="w67k-replay",
        idol="氷渡香名江【メタモルフォーゼ】",
        plan="センス",
        week=15,
        stamina=22,
        max_stamina=30,
        p_points=145,
        deck=["パフォーマンスの基本", "鳴り止まない拍手", "エキサイト+"],
        terminal_version=1,
    )
    seen_requests: list[dict] = []

    def fake_terminal(_master, _rules, req_json, _setup_json, _model):
        req = json.loads(req_json)
        seen_requests.append(req)
        assert "鳴り止まない拍手" not in req["deck"]
        return {
            "best_index": 0,
            "ranked": [
                {"index": i, "mean_grade": 18070.0 - i * 160.0, "delta_vs_base": -i * 160.0,
                 "paired_se_vs_base": 0.0 if i == 0 else 120.0, "win_rate_vs_base": 0.5}
                for i in range(len(req["choices"]))
            ],
        }

    guard = ProduceGuard()
    real_ext = terminal._rust.load()

    class _ProxyExt:
        def __init__(self, fn):
            self._fn = fn

        def produce_terminal(self, *args, **kwargs):
            return self._fn(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(real_ext, name)

    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_ProxyExt(fake_terminal)):
        rep = produce.scout_scene(scene, st, deals=16, guard=guard)

    assert rep["screen"] == "card_pick"
    assert rep["parsed"].get("reconciled_unique_cards") == ["鳴り止まない拍手"]
    assert "鳴り止まない拍手" not in st.deck
    assert len(seen_requests) == 1
    assert any(c.get("name") == "鳴り止まない拍手+" for c in seen_requests[0]["choices"])
    assert rep["recommendation"]["action"] == "select_card"
    assert rep["recommendation"]["pick"] == "鳴り止まない拍手+"
    tap = rep["planned_tap"]
    assert tap is not None
    chk = guard.check_tap(produce._as_view(scene), tap["label"], tap["point"])
    assert chk["decision"] == "allow"

    # terminal.shop still skips already-held unique cards without dropping them from state.deck.
    st_shop = ProduceState(
        run_id="w67k-shop",
        idol="氷渡香名江【メタモルフォーゼ】",
        plan="センス",
        week=15,
        p_points=250,
        deck=["パフォーマンスの基本", "鳴り止まない拍手"],
        terminal_version=1,
    )
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    shop_cards = [
        NS(name="鳴り止まない拍手+", price=100, el=NS(state="", kind="tile", text="鳴り止まない拍手", centre=(0.25, 0.3))),
        NS(name="情熱ターン", price=80, el=NS(state="", kind="tile", text="情熱ターン", centre=(0.55, 0.3))),
    ]
    shop_choices: list[list[dict]] = []

    def fake_shop_terminal(_m, _r, req_json, _s, _mod):
        req = json.loads(req_json)
        shop_choices.append(req["choices"])
        return {
            "best_index": 0,
            "ranked": [
                {"index": i, "mean_grade": 17000.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.5}
                for i in range(len(req["choices"]))
            ],
        }

    with patch.object(terminal, "setup_for", return_value={}), patch.object(
            terminal._rust, "resolve_policy_model", return_value=object()), patch.object(
            terminal._rust, "load", return_value=_ProxyExt(fake_shop_terminal)):
        terminal.shop(st_shop, cs, shop_cards, [], 16, list)
    assert "鳴り止まない拍手" in st_shop.deck
    assert [c.get("name") for c in shop_choices[0] if c.get("kind") == "card"] == ["情熱ターン"]


def test_wave69b_full_bag_drink_swap_dedup_and_skip_tiebreak():
    """Full-bag duplicate-drink swaps evaluate only unique sorted drink multisets,
    prefer `skip` over no-op self-swaps when no DrinkGet trigger exists, prefer
    the lowest slot index on duplicate slots, and stay fail-closed when a DrinkGet
    trigger is equipped."""
    held = ["初星水", "初星水", "烏龍茶"]
    st = ProduceState(
        run_id="w69b-drink-dedup",
        week=14,
        stamina=30,
        max_stamina=45,
        p_points=150,
        deck=["眠気", "存在感+"],
        drinks=list(held),
        growth_reading={"growth_pct": {"vo": 20, "da": 20, "vi": 20}},
        terminal_version=1,
    )

    seen_reqs: list[dict] = []

    def fake_terminal(_m, _r, req_json, _s, _mod):
        req = json.loads(req_json)
        seen_reqs.append(req)
        # Score each unique choice distinctly based on resulting bag.
        scores = {
            ("save", None, None): 18000.0,
            ("drink", "パワフル漢方ドリンク", 0): 18500.0,  # replace 初星水
            ("drink", "パワフル漢方ドリンク", 2): 18200.0,  # replace 烏龍茶
            ("drink", "初星水", 0): 18010.0,             # only evaluated when DrinkGet trigger active
            ("drink", "初星水", 2): 17800.0,             # worse than keeping 烏龍茶
        }
        ranked = []
        base = 18000.0
        for idx, ch in enumerate(req["choices"]):
            val = scores.get((ch["kind"], ch.get("name"), ch.get("index")), 17900.0)
            ranked.append({
                "index": idx,
                "mean_grade": val,
                "delta_vs_base": val - base,
                "win_rate_vs_base": 0.5 if val == base else (0.8 if val > base else 0.2),
                "paired_se_vs_base": 0.0 if val == base else 50.0,
                "seeds_evaluated": 16,
                "eliminated": False,
            })
        ranked.sort(key=lambda r: (-r["mean_grade"], r["index"]))
        return {"best_index": ranked[0]["index"], "ranked": ranked}

    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=NS(produce_terminal=fake_terminal)),
    ):
        # 1. Incoming パワフル漢方ドリンク: 4 options (save + slots 0,1,2) -> 3 unique bags evaluated!
        rows, report = terminal.rewards(st, ["パワフル漢方ドリンク"], 16, "drink", True)
        assert len(seen_reqs) == 1
        assert len(seen_reqs[0]["choices"]) == 3
        assert seen_reqs[0]["choices"] == [
            {"kind": "save"},
            {"kind": "drink", "name": "パワフル漢方ドリンク", "index": 0},
            {"kind": "drink", "name": "パワフル漢方ドリンク", "index": 2},
        ]
        # Expanded report covers all 4 original choices with exact fanned values and lowest slot first.
        assert len(report["choices"]) == 4
        assert len(rows) == 4
        assert rows[0].candidate == "パワフル漢方ドリンク" and rows[0].replace_slot == 0
        assert rows[1].candidate == "パワフル漢方ドリンク" and rows[1].replace_slot == 1
        assert rows[0].mean_score == rows[1].mean_score == 18500.0
        assert rows[0].delta_vs_base == rows[1].delta_vs_base == 500.0
        assert report["best_index"] == 1

        # 2. Incoming 初星水 (no DrinkGet trigger): slots 0 & 1 are no-op == save -> only 2 unique bags evaluated!
        seen_reqs.clear()
        rows_self, rep_self = terminal.rewards(st, ["初星水"], 16, "drink", True)
        assert len(seen_reqs) == 1
        assert len(seen_reqs[0]["choices"]) == 2
        assert seen_reqs[0]["choices"] == [
            {"kind": "save"},
            {"kind": "drink", "name": "初星水", "index": 2},
        ]
        # Deterministic tie-break prefers `skip` (candidate=None, index=0) over no-op self-swaps!
        assert rep_self["best_index"] == 0
        assert rows_self[0].candidate is None and rows_self[0].mean_score == 18000.0
        assert rows_self[1].candidate == "初星水" and rows_self[1].replace_slot == 0 and rows_self[1].mean_score == 18000.0
        assert rows_self[2].candidate == "初星水" and rows_self[2].replace_slot == 1 and rows_self[2].mean_score == 18000.0

    # 3. With an active DrinkGet support (`s_card-3-0064`), self-swap MUST NOT merge with `save`,
    #    while duplicate slots 0 and 1 STILL merge cleanly (4 -> 3 unique choices).
    dg_setup = {"supports": [{"id": "s_card-3-0064", "name": "いつも頑張ってるね。"}]}
    seen_reqs.clear()
    with (
        patch.object(terminal, "setup_for", return_value=dg_setup),
        patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
        patch.object(terminal._rust, "load", return_value=NS(produce_terminal=fake_terminal)),
    ):
        rows_dg, _ = terminal.rewards(st, ["初星水"], 16, "drink", True)
        assert len(seen_reqs) == 1
        assert seen_reqs[0]["choices"] == [
            {"kind": "save"},
            {"kind": "drink", "name": "初星水", "index": 0},
            {"kind": "drink", "name": "初星水", "index": 2},
        ]
        assert len(rows_dg) == 4


def test_wave69b_dedup_negative_never_merges_distinct_options():
    """Options differing in drink, card upgrade (`+` vs base), P-point cost, reroll,
    or event effects MUST NOT be deduplicated."""
    st = ProduceState(
        run_id="w69b-neg",
        week=14,
        stamina=30,
        max_stamina=45,
        p_points=200,
        deck=["ハイタッチ", "存在感+"],
        drinks=["初星水", "烏龍茶"],
        terminal_version=1,
    )
    distinct_choices = [
        {"kind": "save"},
        {"kind": "drink", "name": "初星水", "price": 0},
        {"kind": "drink", "name": "烏龍茶", "price": 0},
        {"kind": "drink", "name": "初星水", "price": 40},
        {"kind": "drink", "name": "初星水", "price": 60},
        {"kind": "card", "name": "ハイタッチ", "price": 0},
        {"kind": "card", "name": "ハイタッチ+", "price": 0},
        {"kind": "card", "name": "ハイタッチ", "price": 50},
        {"kind": "card", "name": "ハイタッチ", "price": 80},
        {"kind": "reroll", "allow_skip": True},
        {"kind": "reroll", "allow_skip": False},
        {"kind": "event", "label": "A", "stats": [10, 0, 0]},
        {"kind": "event", "label": "B", "stats": [0, 10, 0]},
        {"kind": "event", "label": "C", "stats": [10, 0, 0], "add_trouble": "眠気"},
    ]
    uniq, rep_of = terminal._deduplicate_choices(st, distinct_choices, setup={})
    assert uniq == list(range(len(distinct_choices)))
    assert rep_of == list(range(len(distinct_choices)))

    # Identical duplicate card offers and label-only event duplicates DO deduplicate.
    dup_choices = [
        {"kind": "save"},
        {"kind": "card", "name": "ハイタッチ+", "price": 0},
        {"kind": "card", "name": "ハイタッチ+", "price": 0},
        {"kind": "event", "label": "選択肢A", "stats": [10, 0, 0], "hp": -5},
        {"kind": "event", "label": "選択肢B", "stats": [10, 0, 0], "hp": -5},
    ]
    uniq_dup, rep_dup = terminal._deduplicate_choices(st, dup_choices, setup={})
    assert uniq_dup == [0, 1, 3]
    assert rep_dup == [0, 1, 1, 2, 2]


def test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal(monkeypatch):
    """Bit-exact parity test: deduplicated `terminal.evaluate` produces the exact same
    best option, mean_grade, grades, and delta_vs_base as full Rust evaluation."""
    import pytest
    from pathlib import Path

    try:
        terminal._rust.load()
        mdir = terminal.master.master_dir()
    except Exception:
        pytest.skip("gk_py or masterdata unavailable")
    if not (mdir / "supports.json").is_file():
        pytest.skip("masterdata supports.json unavailable")

    # Use a real saved Run #27 setup if present, else skip.
    run_file = mdir.parent / "produce" / "runs" / "20261229-123354-初-legend-氷渡香名江_メタモルフォーゼ_.json"
    if not run_file.is_file():
        pytest.skip("saved Run #27 setup unavailable")
    run_data = json.loads(run_file.read_text())
    setup = terminal._normalize_setup(run_data["terminal_setup"])
    # Both parity arms need the same valid inventory, independent of the archived scan.
    setup["memories"] = _live_plan_memories(run_data["plan"])

    st = ProduceState(
        run_id="w69b-parity",
        idol=run_data["idol"],
        plan="センス",
        week=14,
        stamina=30,
        max_stamina=45,
        p_points=200,
        stats={"vo": 700, "da": 1200, "vi": 1100},
        deck=["眠気", "存在感+", "ハイタッチ+", "楽観的+", "国民的アイドル+", "シュプレヒコール+"],
        drinks=["フレッシュビネガー", "パワフル漢方ドリンク", "パワフル漢方ドリンク"],
        items=["天性の才能"],
        midterm_result={"midterm_rank": 1, "midterm_score": 40000},
        growth_reading={"growth_pct": {"vo": 20.1, "da": 28.9, "vi": 20.1}},
        terminal_version=1,
    )
    choices = [
        {"kind": "save"},
        {"kind": "drink", "name": "初星水", "index": 0, "price": 0},
        {"kind": "drink", "name": "初星水", "index": 1, "price": 0},
        {"kind": "drink", "name": "初星水", "index": 2, "price": 0},
    ]
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "fast")

    with patch.object(terminal, "setup_for", return_value=setup):
        # Deduplicated evaluation (3 unique choices evaluated instead of 4).
        dedup_rep = terminal.evaluate(st, choices, 4)
        # Full evaluation with deduplication bypassed.
        with patch.object(
            terminal,
            "_deduplicate_choices",
            return_value=(list(range(len(choices))), list(range(len(choices)))),
        ):
            full_rep = terminal.evaluate(st, choices, 4)

    assert dedup_rep["best_index"] == full_rep["best_index"]
    dedup_by_idx = {r["index"]: r for r in dedup_rep["ranked"]}
    full_by_idx = {r["index"]: r for r in full_rep["ranked"]}
    assert set(dedup_by_idx) == set(full_by_idx) == {0, 1, 2, 3}
    for i in range(4):
        assert dedup_by_idx[i]["grades"] == full_by_idx[i]["grades"]
        assert dedup_by_idx[i]["mean_grade"] == full_by_idx[i]["mean_grade"]
        assert dedup_by_idx[i]["delta_vs_base"] == full_by_idx[i]["delta_vs_base"]
        assert dedup_by_idx[i]["paired_se_vs_base"] == full_by_idx[i]["paired_se_vs_base"]
        assert dedup_by_idx[i]["win_rate_vs_base"] == full_by_idx[i]["win_rate_vs_base"]


def test_normalize_setup_preserves_and_strips_plan_weights_and_battle_policy():
    stripped = terminal._normalize_setup({
        "idol": "idol_a",
        "supports": [{"id": "s1"}, None],
        "memories": [],
        "rental_support": None,
        "plan_weights": None,
        "battle_policy": None,
    })
    assert "plan_weights" not in stripped
    assert "battle_policy" not in stripped
    assert stripped["supports"] == [{"id": "s1"}]

    preserved = terminal._normalize_setup({
        "idol": "idol_a",
        "supports": [],
        "memories": [],
        "plan_weights": {"focus": 8.5, "timed": True},
        "battle_policy": "heuristic",
    })
    assert preserved["plan_weights"] == {"focus": 8.5, "timed": True}
    assert preserved["battle_policy"] == "heuristic"


def test_attach_loadout_battle_policy_copies_only_present_fields():
    from gk.agent import produce

    st = ProduceState(
        "case",
        terminal_setup={
            "idol": "idol_a",
            "plan_weights": {"focus": 8.5, "timed": True},
            "battle_policy": "heuristic",
        },
    )
    spec: dict = {"kind": "final"}
    produce._attach_loadout_battle_policy(spec, st)
    assert spec["plan_weights"] == {"focus": 8.5, "timed": True}
    assert spec["battle_policy"] == "heuristic"

    st_empty = ProduceState("case", terminal_setup={"idol": "idol_a", "plan_weights": None, "battle_policy": None})
    spec_empty: dict = {"kind": "final"}
    produce._attach_loadout_battle_policy(spec_empty, st_empty)
    assert "plan_weights" not in spec_empty
    assert "battle_policy" not in spec_empty


def test_to_state_cfg_preserves_plan_weights_and_battle_policy():
    st = ProduceState(
        "case",
        plan="センス",
        week=5,
        stamina=25,
        max_stamina=30,
        deck=["眠気"],
        terminal_setup={
            "idol": "idol_a",
            "plan_weights": {"focus": 8.5, "timed": True},
            "battle_policy": "heuristic",
        },
    )
    cfg = st.to_state_cfg()
    assert cfg["plan_weights"] == {"focus": 8.5, "timed": True}
    assert cfg["battle_policy"] == "heuristic"
    # Mutating returned cfg must not alias terminal_setup.
    cfg["plan_weights"]["focus"] = 1.0
    assert st.terminal_setup["plan_weights"]["focus"] == 8.5

    st_none = ProduceState("case", plan="センス", week=5, stamina=25, max_stamina=30, deck=["眠気"])
    cfg_none = st_none.to_state_cfg()
    assert "plan_weights" not in cfg_none
    assert "battle_policy" not in cfg_none


def test_setup_for_allows_explicit_state_terminal_setup_on_keep_origin(tmp_path):
    import pytest

    idol = "花海咲季【Agitato】"
    challenge = ["メイクアップミラー", "アイドルレポ（赤）", "初星名刺ケース（白）"]
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    origin_id = "20261230-113209-初-legend-花海咲季_Agitato_"

    def write_origin(*, terminal_setup=None, has_start_produce=True):
        history = (
            [{
                "recommendation": {"action": "start_produce", "challenge_empty_slots": 0},
                "planned_tap": {"label": "プロデュース開始"},
            }]
            if has_start_produce
            else []
        )
        payload = {
            "run_id": origin_id,
            "idol": idol,
            "plan": "ロジック",
            "dry_run": False,
            "terminal_setup": terminal_setup,
            "history": history,
        }
        (runs_dir / f"{origin_id}.json").write_text(json.dumps(payload, ensure_ascii=False))

    explicit_setup = {
        "idol": idol,
        "plan": "ロジック",
        "supports": [],
        "memories": [],
        "challenge": challenge,
        "rental_support": None,
    }
    write_origin(terminal_setup=None)

    # Positive: loadout=keep origin (`terminal_setup: None`) + explicit matching `state.terminal_setup` succeeds.
    st = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup=dict(explicit_setup),
    )
    st.run_data_dir = tmp_path
    loaded = terminal.setup_for(st)
    assert loaded["idol"] == idol
    assert loaded["challenge"] == challenge
    assert "rental_support" not in loaded

    # Fail-closed: wrong idol in `state.terminal_setup` still raises.
    st_wrong_idol = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup={**explicit_setup, "idol": "藤田ことね【ガラクタロード】"},
    )
    st_wrong_idol.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="unrecorded campaign formation"):
        terminal.setup_for(st_wrong_idol)

    # Fail-closed: wrong plan in `state.terminal_setup` still raises.
    st_wrong_plan = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup={**explicit_setup, "plan": "センス"},
    )
    st_wrong_plan.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="unrecorded campaign formation"):
        terminal.setup_for(st_wrong_plan)

    # Fail-closed: missing `state.terminal_setup` still raises `unrecorded campaign formation`.
    st_missing = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup=None,
    )
    st_missing.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="unrecorded campaign formation"):
        terminal.setup_for(st_missing)

    # Fail-closed: challenge items mismatch still raises even with explicit `state.terminal_setup`.
    st_bad_challenge = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=["メイクアップミラー"],
        terminal_setup=dict(explicit_setup),
    )
    st_bad_challenge.run_data_dir = tmp_path
    with pytest.raises(ValueError, match="campaign challenge items disagree"):
        terminal.setup_for(st_bad_challenge)

    # Fail-closed: missing `start_produce` evidence in origin still raises.
    write_origin(terminal_setup=None, has_start_produce=False)
    with pytest.raises(ValueError, match="missing campaign setup evidence"):
        terminal.setup_for(st)

    # Recorded origin `terminal_setup` always takes precedence over `state.terminal_setup`.
    recorded_setup = {**explicit_setup, "producer_level": 66}
    write_origin(terminal_setup=recorded_setup, has_start_produce=True)
    st_override = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup={**explicit_setup, "producer_level": 99},
    )
    st_override.run_data_dir = tmp_path
    assert terminal.setup_for(st_override)["producer_level"] == 66


def test_hydrate_state_from_loadout_populates_terminal_setup_only_for_explicit_path(tmp_path):
    from gk.agent import produce

    idol = "花海咲季【Agitato】"
    challenge = ["メイクアップミラー", "アイドルレポ（赤）", "初星名刺ケース（白）"]
    produce_dir = tmp_path / "produce"
    runs_dir = produce_dir / "runs"
    runs_dir.mkdir(parents=True)
    origin_id = "20261230-113209-初-legend-花海咲季_Agitato_"
    (runs_dir / f"{origin_id}.json").write_text(json.dumps({
        "run_id": origin_id,
        "idol": idol,
        "plan": "ロジック",
        "dry_run": False,
        "terminal_setup": None,
        "history": [{
            "recommendation": {"action": "start_produce", "challenge_empty_slots": 0},
            "planned_tap": {"label": "プロデュース開始"},
        }],
    }, ensure_ascii=False))

    loadout_payload = {
        "idol": idol,
        "plan": "ロジック",
        "supports": [],
        "memories": [],
        "challenge": challenge,
    }
    loadout_file = produce_dir / "loadout_saki_agitato.json"
    loadout_file.write_text(json.dumps(loadout_payload, ensure_ascii=False))

    # `loadout=auto` and `loadout=keep` must NOT silently populate `state.terminal_setup`.
    for non_explicit in ("auto", "keep"):
        st_auto = ProduceState(
            "resume",
            idol=idol,
            plan="ロジック",
            campaign_origin=origin_id,
            setup_challenge_equipped=list(challenge),
            terminal_setup=None,
        )
        st_auto.run_data_dir = tmp_path
        produce._hydrate_state_from_loadout(st_auto, non_explicit, tmp_path)
        assert st_auto.terminal_setup is None

    # Explicit loadout path hydrates `state.terminal_setup` cleanly and unblocks `terminal.setup_for`.
    st = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup=None,
    )
    st.run_data_dir = tmp_path
    assert produce._hydrate_state_from_loadout(st, str(loadout_file), tmp_path) is True
    assert st.terminal_setup == loadout_payload
    assert terminal.setup_for(st)["challenge"] == challenge

    # Existing recorded `state.terminal_setup` must NOT be overwritten.
    existing = {**loadout_payload, "producer_level": 66}
    st_existing = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup=dict(existing),
    )
    st_existing.run_data_dir = tmp_path
    produce._hydrate_state_from_loadout(st_existing, str(loadout_file), tmp_path)
    assert st_existing.terminal_setup == existing

    # Explicit loadout for a different idol fails closed and leaves `state.terminal_setup` as None.
    wrong_file = produce_dir / "loadout_wrong_idol.json"
    wrong_file.write_text(json.dumps({**loadout_payload, "idol": "藤田ことね【ガラクタロード】"}, ensure_ascii=False))
    st_wrong = ProduceState(
        "resume",
        idol=idol,
        plan="ロジック",
        campaign_origin=origin_id,
        setup_challenge_equipped=list(challenge),
        terminal_setup=None,
    )
    st_wrong.run_data_dir = tmp_path
    assert produce._hydrate_state_from_loadout(st_wrong, str(wrong_file), tmp_path) is False
    assert st_wrong.terminal_setup is None


def test_wave73i_strip_trailing_choice_chevron_and_equivalence():
    """Wave 73I: whitespace-separated trailing confirm-chevron glyphs (` +`, ` >>`, ` »`) on selected
    event_choice buttons converge cleanly while attached upgrade/sign suffixes and semantic changes fail closed."""
    from gk.agent import ocr_norm, produce

    # Positive unit cases: whitespace-separated confirm chevron on >=2-char core.
    for raw, clean in (
        ("スポーツ +", "スポーツ"),
        ("スポーツ ＋", "スポーツ"),
        ("スポーツ >>", "スポーツ"),
        ("スポーツ >", "スポーツ"),
        ("スポーツ ＞＞", "スポーツ"),
        ("スポーツ ＞", "スポーツ"),
        ("スポーツ ≫", "スポーツ"),
        ("スポーツ »", "スポーツ"),
        ("演劇 +", "演劇"),
        ("日 スポーツ +", "日 スポーツ"),
    ):
        assert ocr_norm.strip_trailing_choice_chevron(raw) == clean, raw

    for a, b in (
        ("スポーツ +", "スポーツ"),
        ("スポーツ ＋", "スポーツ"),
        ("スポーツ >>", "スポーツ"),
        ("スポーツ >", "スポーツ"),
        ("スポーツ ≫", "スポーツ"),
        ("スポーツ »", "スポーツ"),
        ("演劇 +", "演劇"),
        ("日 スポーツ +", "スポーツ"),
        ("スポーツ +", "スポーツ >>"),
    ):
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)
        assert produce._converge_choice_icon_prefix(a, b) is not None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is not None, (b, a)

    # Strictly fail-closed negative cases: attached upgrade/sign suffixes, non-chevron tokens,
    # 1-char stems, numeric diffs, and semantic swaps.
    for unchanged in (
        "カード強化+",
        "カード強化＋",
        "体力回復-",
        "体力回復 -",
        "プラン選択 A",
        "選択肢 1",
        "体力 +10",
        "A +",
        "+",
    ):
        assert ocr_norm.strip_trailing_choice_chevron(unchanged) == unchanged, unchanged

    for a, b in (
        ("カード強化", "カード強化+"),
        ("カード強化", "カード強化＋"),
        ("体力回復", "体力回復-"),
        ("体力回復", "体力回復 -"),
        ("プラン選択", "プラン選択 A"),
        ("選択肢", "選択肢 1"),
        ("体力", "体力 +10"),
        ("A", "A +"),
        ("スポーツ +", "演劇"),
        ("スポーツ +", "水泳"),
        ("赤にする +", "青にする"),
    ):
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert not terminal._event_choice_labels_equivalent(b, a), (b, a)


def test_wave73i_event_choice_trailing_chevron_scout_replay_and_fail_closed(monkeypatch, tmp_path):
    """Wave 73I: `tmp_path`-isolated replay of W13 おでかけ (`スポーツ +` pre-sim -> `スポーツ` post-sim)
    passes `terminal.scout` with a cache hit and `ProduceGuard == allow`, while genuine offer/label changes fail closed."""
    import asyncio
    import time
    from gk.agent import produce
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View

    def make_w13_outing_view(
        ts: float,
        *,
        choice1_text: str = "スポーツ",
        cost1_text: str = "P -80",
        trouble_text: str = "回トラプル追加",
    ) -> View:
        return View(
            [
                El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", state="secondary"),
                El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基准 950", state="secondary"),
                El("button", (0.2593, 0.049, 0.1519, 0.0292), "+12", state="secondary"),
                El("button", (0.2352, 0.0854, 0.1519, 0.0292), "-80", state="secondary"),
                El("icon", (0.2389, 0.201, 0.1222, 0.0906), "414"),
                El("icon", (0.4333, 0.1865, 0.1481, 0.1052), "886"),
                El("icon", (0.6556, 0.1865, 0.163, 0.1042), "1328"),
                El(
                    "button",
                    (0.1407, 0.374, 0.7815, 0.125),
                    "最大体力の60%分回復 Pドリンク(SR以上）を選択して獲得 やる気関係のスキルカードを選択して獲得",
                    state="secondary",
                ),
                El("button", (0.0741, 0.5167, 0.8519, 0.0583), "演劇", state="secondary"),
                El("button", (0.7741, 0.5771, 0.1722, 0.0344), cost1_text, state="dim"),
                El("button", (0.0556, 0.5958, 0.8889, 0.0583), choice1_text, state="primary"),
                El("button", (0.0741, 0.675, 0.8519, 0.0583), "キャンプ", state="secondary"),
                El("button", (0.7907, 0.9187, 0.1722, 0.0375), "Ⅷ早送り", state="primary"),
                El("text", (0.4481, 0.051, 0.1519, 0.0281), "19/31"),
                El("text", (0.5093, 0.0823, 0.1037, 0.0302), "230"),
                El("text", (0.2352, 0.2875, 0.1074, 0.025), "/3000"),
                El("text", (0.4537, 0.2865, 0.1093, 0.025), "/3000"),
                El("text", (0.6704, 0.2865, 0.1148, 0.025), "/3000"),
                El("text", (0.8037, 0.5042, 0.0407, 0.0229), "P"),
                El("text", (0.8685, 0.5083, 0.0463, 0.0156), "80"),
                El("text", (0.6926, 0.6615, 0.2241, 0.024), trouble_text),
                El("text", (0.1056, 0.7646, 0.5981, 0.024), "身体を動かすもので運動会じゃない"),
                El("text", (0.1056, 0.7937, 0.4815, 0.024), "イベントに心当たりはある？"),
            ],
            ts,
        )

    def make_state():
        st = produce.ProduceState(
            run_id="wave73i-replay",
            scenario="初",
            difficulty="legend",
            idol="十王星南【赤裸々】",
            plan="ロジック",
            specialty="やる気",
            family="card_play_aggressive",
            dry_run=False,
            week=13,
            total_weeks=18,
            midterm_week=10,
            stamina=19,
            max_stamina=31,
            p_points=230,
            stats={"vo": 414, "da": 886, "vi": 1328},
            stat_weights={"vo": 0.9603, "da": 0.7497, "vi": 1.29},
            growth_reading={"source": "week_schedule", "idol_id": "i_card-jsna-3-015", "growth_pct": {"vo": 15.4, "da": 9.5, "vi": 35.9}},
            deck=["リズミカル+", "やる気は満点+", "ひなたぼっこ", "イメトレ"],
            items=["最初の鳥"],
            drinks=["ブーストエキス", "厳選初星ブレンド"],
            history=[
                {
                    "screen": "event_choice",
                    "week": 13,
                    "recommendation": {
                        "action": "preview_choice",
                        "choice_index": 1,
                        "review": {
                            "enabled": [True, True, True],
                            "expected": 1,
                            "labels": ["演劇", "スポーツ", "キャンプ"],
                            "plan": "ロジック",
                            "previews": [
                                "最大体力の60%分回復Pドリンク(SR以上)を選択して獲得好印象関係のスキルカードを選択して獲得",
                                "最大体力の60%分回復Pドリンク(SR以上)を選択して獲得やる気関係のスキルカードを選択して獲得",
                                "最大体力の60%分回復Pドリンク(SR以上)を選択して獲得トラブルカード以外のスキルカードを選択して異なるやる気関係のスキルカードにチェンジ",
                            ],
                            "week": 13,
                        },
                    },
                }
            ],
            campaign_origin="origin-wave73i",
            terminal_version=2,
            terminal_setup={
                "idol": "十王星南【赤裸々】",
                "plan": "ロジック",
                "supports": [],
                "memories": [],
                "challenge": [],
                "producer_level": 65,
            },
        )
        st.run_data_dir = tmp_path
        return st

    class _ReplayRun:
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.steps: list[str] = []

        async def step(self, msg: str, *a, **kw):
            self.steps.append(msg)

        async def scene(self, pred, desc: str) -> View:
            while self._views:
                v = self._views.pop(0)
                if pred(v):
                    return v
            raise RuntimeError(f"out of views waiting for {desc}")

        async def frame_jpeg(self):
            return None

    rust_calls = {"n": 0}
    real_rust = terminal._rust.load()

    class _FakeRust:
        def __getattr__(self, name):
            return getattr(real_rust, name)

        def produce_terminal(self, master_dir, rules_dir, req, *extra):
            rust_calls["n"] += 1
            req_d = json.loads(req) if isinstance(req, str) else req
            choices = req_d["choices"]
            return {
                "best_index": 1,
                "choices": choices,
                "ranked": [
                    {"index": 1, "mean_grade": 11466.88, "delta_vs_base": 202.62, "p10": 10707.0, "p90": 12158.5, "paired_se_vs_base": 173.28, "win_rate_vs_base": 0.5938, "seeds_evaluated": 16},
                    {"index": 0, "mean_grade": 11264.25, "delta_vs_base": 0.0, "p10": 10726.5, "p90": 11879.5, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.5, "seeds_evaluated": 16},
                    {"index": 2, "mean_grade": 10802.75, "delta_vs_base": -814.0, "p10": 10224.1, "p90": 11534.0, "paired_se_vs_base": 278.26, "win_rate_vs_base": 0.125, "seeds_evaluated": 8},
                ],
                "effort": "semifast",
            }

    monkeypatch.setattr(terminal._rust, "load", lambda: _FakeRust())
    monkeypatch.setattr(terminal, "setup_for", lambda state: {
        "idol": "十王星南【赤裸々】",
        "plan": "ロジック",
        "supports": [],
        "memories": [],
        "challenge": [],
        "producer_level": 65,
    })

    guard = ProduceGuard()
    now = time.time()

    # 1. Exact incident replay: pre-sim `スポーツ +` -> post-sim `スポーツ` (cache hit, guard allow).
    v_pre = make_w13_outing_view(now, choice1_text="スポーツ +", trouble_text="トラプル追加")
    v_post = make_w13_outing_view(now + 10.0, choice1_text="スポーツ", trouble_text="回トラプル追加")
    run = _ReplayRun([v_post])
    fresh_v, report = asyncio.run(terminal.scout(run, v_pre, make_state(), 8, guard))
    assert report["screen"] == "event_choice"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "スポーツ"
    assert report["planned_tap"]["reason"] == "confirm event choice (2nd tap)"
    assert rust_calls["n"] == 1
    assert guard.check_tap(fresh_v, report["planned_tap"]["point"])["decision"] == "allow"

    # 2. Negative fail-closed: genuine attached upgrade suffix mismatch (`スポーツ+` vs `スポーツ`)
    #    must still fail closed on `terminal.scout`.
    def make_specs(label1: str, *, points1: int = -80) -> list[dict]:
        return [
            {"kind": "event", "label": "演劇", "stamina_pct": 60.0, "points": -80, "add_random_drink": True, "drink_sr_plus": True, "add_random_card": True, "card_family": "review", "event_kind": "activity"},
            {"kind": "event", "label": label1, "stamina_pct": 60.0, "points": points1, "add_random_drink": True, "drink_sr_plus": True, "add_random_card": True, "card_family": "card_play_aggressive", "event_kind": "activity"},
            {"kind": "event", "label": "キャンプ", "stamina_pct": 60.0, "add_trouble": "眠気", "add_random_drink": True, "drink_sr_plus": True, "card_change": True, "card_change_family": "card_play_aggressive", "event_kind": "activity"},
        ]

    for bad_label, bad_points in (("スポーツ+", -80), ("水泳", -80), ("スポーツ", -50)):
        bad_specs = make_specs(bad_label, points1=bad_points)
        st_neg = make_state()
        _, _, bad_key = terminal.comparison_inputs(st_neg, bad_specs, 8)
        pre_cache = {
            bad_key: _FakeRust().produce_terminal("", "", json.dumps({"choices": bad_specs})),
        }
        seq = [make_specs("スポーツ +"), bad_specs, bad_specs]
        idx = {"i": 0}

        async def fake_scout_live(run_arg, view_arg, state_arg, deals_arg, guard_arg):
            specs = seq[min(idx["i"], len(seq) - 1)]
            idx["i"] += 1
            rep = terminal.evaluate(state_arg, specs, deals_arg)
            best = specs[rep["best_index"]]
            return {
                "screen": "event_choice",
                "recommendation": {"action": "confirm_choice", "choice": best["label"]},
                "planned_tap": {"label": best["label"], "point": [0.5, 0.625], "reason": "confirm event choice (2nd tap)"},
            }

        monkeypatch.setattr(produce, "_scout_live_scene", fake_scout_live)
        t_neg = time.time()
        neg_run = _ReplayRun([make_w13_outing_view(t_neg + 10.0), make_w13_outing_view(t_neg + 20.0)])
        neg_run.campaign_estimates = pre_cache if bad_points != -80 else {}
        _, held = asyncio.run(terminal.scout(neg_run, make_w13_outing_view(t_neg), st_neg, 8, guard))
        assert held["planned_tap"] is None
        assert held["recommendation"]["action"] == "wait_offer_changed"


def test_wave73m_strip_trailing_choice_ellipsis_and_equivalence():
    """Wave 73M: trailing ellipsis/dot OCR jitter (`……`, `…`, `·`, `•`, `...`) on selected
    event_choice buttons converges cleanly while short stems, `?`/`!`, upgrade/sign suffixes,
    numeric diffs, and semantic swaps fail closed."""
    from gk.agent import ocr_norm, produce

    for raw, clean in (
        ("月村さんとは……", "月村さんとは"),
        ("月村さんとは…", "月村さんとは"),
        ("月村さんとは·", "月村さんとは"),
        ("月村さんとは•", "月村さんとは"),
        ("月村さんとは・", "月村さんとは"),
        ("月村さんとは･", "月村さんとは"),
        ("月村さんとは...", "月村さんとは"),
        ("月村さんとは‥", "月村さんとは"),
        ("月村さんとは⋯", "月村さんとは"),
        ("月村さんとは …", "月村さんとは"),
    ):
        assert ocr_norm.strip_trailing_choice_ellipsis(raw) == clean, raw
        assert ocr_norm.strip_trailing_choice_artifacts(raw) == clean, raw

    # Combined trailing confirm-chevron + trailing ellipsis.
    assert ocr_norm.strip_trailing_choice_artifacts("月村さんとは…… >>") == "月村さんとは"
    assert ocr_norm.strip_trailing_choice_artifacts("月村さんとは… +") == "月村さんとは"

    for a, b in (
        ("月村さんとは……", "月村さんとは"),
        ("月村さんとは……", "月村さんとは…"),
        ("月村さんとは……", "月村さんとは·"),
        ("月村さんとは……", "月村さんとは•"),
        ("月村さんとは……", "月村さんとは..."),
        ("月村さんとは……", "月村さんとは…… >>"),
        ("月村さんとは·", "月村さんとは•"),
        ("日 月村さんとは……", "月村さんとは·"),
        ("P-80月村さんとは……", "月村さんとは"),
    ):
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)
        assert produce._converge_choice_icon_prefix(a, b) is not None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is not None, (b, a)

    # Strictly fail-closed negative cases: standalone ellipsis, 1-char stems, `?`/`!`, upgrade/sign suffixes.
    for unchanged in (
        "……",
        "...",
        "·",
        "A.",
        "1.",
        "どんなことを?",
        "どんなことを？",
        "はい!",
        "カード強化+",
        "体力回復-",
        "プラン選択 A",
        "選択肢 1",
    ):
        assert ocr_norm.strip_trailing_choice_ellipsis(unchanged) == unchanged, unchanged

    for a, b in (
        ("月村さんとは……", "別の話題にする"),
        ("選択肢1……", "選択肢2……"),
        ("選択肢1", "選択肢10"),
        ("カード強化", "カード強化+"),
        ("体力回復", "体力回復-"),
        ("A.", "A"),
        ("……", ""),
        ("赤にする……", "青にする……"),
    ):
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert not terminal._event_choice_labels_equivalent(b, a), (b, a)
        assert produce._converge_choice_icon_prefix(a, b) is None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is None, (b, a)
    assert produce._converge_choice_icon_prefix("月村さんとは……", "月村さんとは?") is None
    assert produce._converge_choice_icon_prefix("はい……", "はい?") is None


def test_wave73m_event_choice_trailing_ellipsis_replay_and_fail_closed(tmp_path):
    """Wave 73M: `tmp_path`-isolated saved-frame replay of W13 おでかけ (`月村さんとは……` ->
    `月村さんとは` / `月村さんとは•` / `月村さんとは·`) converges cleanly and passes `ProduceGuard == allow`,
    while genuine mid-review text/numeric/selection changes remain fail-closed."""
    from gk.agent import produce
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View

    def make_paused38_view(
        choice1_text: str,
        *,
        choice0_state: str = "secondary",
        choice1_state: str = "primary",
        choice2_text: str = "どんなことを?",
    ) -> View:
        return View(
            [
                El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", state="secondary", fill=(255, 255, 255)),
                El("button", (0.2593, 0.049, 0.1519, 0.0292), "+15", state="secondary", fill=(255, 255, 255)),
                El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基準 950", state="secondary", fill=(255, 255, 255)),
                El("button", (0.2352, 0.0854, 0.1519, 0.0292), "-80", state="secondary", fill=(255, 255, 255)),
                El("icon", (0.2093, 0.1865, 0.15, 0.1062), "810"),
                El("icon", (0.4333, 0.1865, 0.1426, 0.1052), "977"),
                El("icon", (0.6556, 0.1865, 0.1463, 0.1052), "732"),
                El(
                    "button",
                    (0.1407, 0.374, 0.7815, 0.125),
                    "最大体力の60%分回復 Pドリンク（SR以上）を選択して獲得 やる気関係のスキルカードを選択して獲得",
                    state="secondary",
                    fill=(246, 245, 245),
                ),
                El("button", (0.0741, 0.5167, 0.8519, 0.0583), "安心しました", state=choice0_state, fill=(214, 214, 214)),
                El("button", (0.8037, 0.5771, 0.1407, 0.0344), "P -80", state="dim", fill=(64, 61, 46)),
                El("button", (0.0574, 0.5958, 0.8852, 0.0583), choice1_text, state=choice1_state, fill=(255, 156, 71)),
                El("button", (0.0741, 0.675, 0.8519, 0.0583), choice2_text, state="secondary", fill=(208, 217, 218)),
                El("button", (0.7889, 0.9187, 0.1741, 0.0375), "Ⅷ早送り", state="primary", fill=(238, 121, 55)),
                El("text", (0.4093, 0.0479, 0.1907, 0.0312), "15/30"),
                El("text", (0.5111, 0.0823, 0.1, 0.0312), "530"),
                El("text", (0.2259, 0.2854, 0.1167, 0.0271), "/3000"),
                El("text", (0.4389, 0.2833, 0.1259, 0.0312), "/3000"),
                El("text", (0.6611, 0.2854, 0.1259, 0.0281), "/3000"),
                El("text", (0.8648, 0.5042, 0.0556, 0.024), "80"),
                El("text", (0.6944, 0.6594, 0.2259, 0.0271), "団トラプル追加"),
                El("text", (0.1019, 0.7604, 0.5056, 0.0302), "そうですね……教室や寮では、"),
                El("text", (0.1019, 0.7896, 0.4667, 0.0302), "よくおしゃべりしています。"),
            ],
            ts=1798668741.0,
        )

    def make_state_with_step21_review(labels: list[str] | None = None) -> produce.ProduceState:
        st = produce.ProduceState(
            run_id=f"wave73m-{tmp_path.name}",
            idol="秦谷美鈴【ENDLESS DANCE】",
            plan="ロジック",
            week=13,
            stamina=15,
            max_stamina=30,
            p_points=530,
            stats={"vo": 810, "da": 977, "vi": 732},
        )
        st.history.append({
            "screen": "event_choice",
            "recommendation": {
                "action": "preview_choice",
                "choice_index": 1,
                "review": {
                    "enabled": [True, True, True],
                    "expected": 1,
                    "labels": labels or ["安心しました", "月村さんとは……", "どんなことを?"],
                    "plan": "ロジック",
                    "previews": [
                        "最大体力の60%分回復Pドリンク(SR以上)を選択して獲得好印象関係のスキルカードを選択して獲得",
                        None,
                        None,
                    ],
                    "week": 13,
                },
            },
        })
        return st

    guard = ProduceGuard()

    # 1. All 3 incident OCR variants (steps 22, 23, 24/25) converge cleanly and allow previewing choice 2.
    for variant in ("月村さんとは", "月村さんとは•", "月村さんとは·", "月村さんとは…"):
        view = make_paused38_view(variant)
        rep = produce.scout_scene(view, make_state_with_step21_review())
        assert rep["screen"] == "event_choice"
        assert rep["recommendation"]["action"] == "preview_choice", (variant, rep["recommendation"])
        assert rep["recommendation"]["choice_index"] == 2
        assert rep["recommendation"]["review"]["labels"][1] == "月村さんとは"
        assert rep["recommendation"]["review"]["previews"][1] is not None
        tap = rep["planned_tap"]
        assert tap is not None and tap["label"] == "どんなことを?"
        verdict = guard.check_tap(view, tap["label"], tap["reason"])
        assert verdict["decision"] == "allow", verdict

    # 2. Negative fail-closed: genuine mid-review label change must still reject.
    rep_changed = produce.scout_scene(
        make_paused38_view("別の選択肢です"),
        make_state_with_step21_review(),
    )
    assert rep_changed["recommendation"]["action"] == "wait_event_effects"
    assert rep_changed["recommendation"]["reason"] == "Event or selection changed unexpectedly"
    assert rep_changed["planned_tap"] is None

    # 3. Negative fail-closed: numeric change on ellipsis label must still reject.
    rep_num = produce.scout_scene(
        make_paused38_view("選択肢2·"),
        make_state_with_step21_review(["安心しました", "選択肢1……", "どんなことを?"]),
    )
    assert rep_num["recommendation"]["action"] == "wait_event_effects"
    assert rep_num["recommendation"]["reason"] == "Event or selection changed unexpectedly"
    assert rep_num["planned_tap"] is None

    # 4. Negative fail-closed: unexpected selection index must still reject.
    rep_sel = produce.scout_scene(
        make_paused38_view("月村さんとは·", choice0_state="primary", choice1_state="secondary"),
        make_state_with_step21_review(),
    )
    assert rep_sel["recommendation"]["action"] == "wait_event_effects"
    assert rep_sel["recommendation"]["reason"] == "Event or selection changed unexpectedly"
    assert rep_sel["planned_tap"] is None


def test_wave73v_week_schedule_icon_text_jitter_order_and_same_tap(monkeypatch):
    """Wave 73V: `parse_week_status` sorts schedule options deterministically across `icon`/`text`
    element-kind jitter, and `_same_planned_tap` tolerates vertical tile-icon vs bottom-label
    centre shift exclusively on `week_schedule` while keeping X-shift, large Y-shift, label
    mismatch, and non-`week_schedule` screens strictly fail-closed."""
    from gk.agent import produce
    from gk.agent.scene import View

    def _make_w4_view(*, vi_as_icon: bool) -> View:
        els = [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "中間まで 6週", "state": "secondary"},
            {"kind": "button", "box": [0.3889, 0.0729, 0.2222, 0.0333], "text": "70", "state": "dim"},
            {"kind": "text", "box": [0.4444, 0.0385, 0.1574, 0.0323], "text": "33/33"},
            {"kind": "text", "box": [0.25, 0.526, 0.11, 0.035], "text": "190"},
            {"kind": "text", "box": [0.45, 0.526, 0.11, 0.035], "text": "252"},
            {"kind": "icon", "box": [0.6093, 0.4583, 0.1667, 0.1052], "text": "348"},
            {"kind": "text", "box": [0.3407, 0.6635, 0.2074, 0.024], "text": "行動を選択して"},
        ]
        if vi_as_icon:
            # Mirrors perception emitting `icon` elements before `text` elements (evidence scenes 66/68).
            els.append({"kind": "icon", "box": [0.6296, 0.7510, 0.1852, 0.1052], "text": "Vi.レッスン"})
            els.append({"kind": "text", "box": [0.1759, 0.8313, 0.1944, 0.0250], "text": "Vo.レッスン"})
            els.append({"kind": "text", "box": [0.3981, 0.8302, 0.2019, 0.0281], "text": "Da.レッスン"})
        else:
            # Mirrors evidence scenes 64/70/72 (`/tmp/speedrun_paused47_scene.json`).
            els.append({"kind": "text", "box": [0.1759, 0.8313, 0.1944, 0.0250], "text": "Vo.レッスン"})
            els.append({"kind": "text", "box": [0.3981, 0.8302, 0.2019, 0.0281], "text": "Da.レッスン"})
            els.append({"kind": "text", "box": [0.6278, 0.8292, 0.1870, 0.0271], "text": "Vi.レッスン"})
        return View.parse({"ts": 1000.0, "size": [540, 960], "elements": els})

    ws_text = produce.parse_week_status(_make_w4_view(vi_as_icon=False))
    ws_icon = produce.parse_week_status(_make_w4_view(vi_as_icon=True))

    assert [(o.kind, o.stat) for o in ws_text.options] == [("lesson", "vo"), ("lesson", "da"), ("lesson", "vi")]
    assert [(o.kind, o.stat) for o in ws_icon.options] == [("lesson", "vo"), ("lesson", "da"), ("lesson", "vi")]

    monkeypatch.setattr(terminal, "setup_for", lambda state: {
        "idol": "姫崎莉波【L.U.V】",
        "plan": "ロジック",
        "supports": [],
        "memories": [],
        "challenge": [],
        "producer_level": 65,
    })
    st = ProduceState(
        run_id="w73v-order",
        idol="姫崎莉波【L.U.V】",
        plan="ロジック",
        week=4,
        stamina=33,
        max_stamina=33,
        p_points=70,
        stats={"vo": 190, "da": 252, "vi": 348},
        deck=["基本"],
        drinks=[],
        items=[],
    )
    _, _, key_text = terminal.comparison_inputs(st, [terminal._activity_choice(o.to_pick_dict()) for o in ws_text.options], 8)
    _, _, key_icon = terminal.comparison_inputs(st, [terminal._activity_choice(o.to_pick_dict()) for o in ws_icon.options], 8)
    assert key_text == key_icon

    # Same tile (`Vi.レッスン`) icon centre vs bottom text label centre: dy=0.0391 <= 0.07, dx=0.0009 <= 0.03.
    rep_icon = {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.7222, 0.8036]}}
    rep_text = {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.7213, 0.8427]}}
    assert terminal._same_planned_tap(rep_icon, rep_text) is True
    assert terminal._same_planned_tap(rep_text, rep_icon) is True
    assert terminal._same_planned_tap(
        rep_icon,
        {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.7520, 0.8735]}},
    ) is True

    # Negative fail-closed checks:
    # 1. Horizontal shift > 0.03 on week_schedule rejects.
    assert terminal._same_planned_tap(
        rep_icon,
        {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.755, 0.8036]}},
    ) is False
    # 2. Vertical shift > 0.07 on week_schedule rejects.
    assert terminal._same_planned_tap(
        rep_icon,
        {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.7222, 0.88]}},
    ) is False
    # 3. Different canonical schedule label at identical coordinates rejects.
    assert terminal._same_planned_tap(
        rep_icon,
        {"screen": "week_schedule", "planned_tap": {"label": "Da.レッスン", "point": [0.7222, 0.8036]}},
    ) is False
    # 4. Non-week_schedule screens still strictly enforce dy <= 0.03.
    for other_screen in ("card_pick", "event_choice", "consult", "drink_pick"):
        assert terminal._same_planned_tap(
            {"screen": other_screen, "planned_tap": {"label": "Vi.レッスン", "point": [0.7222, 0.8036]}},
            {"screen": other_screen, "planned_tap": {"label": "Vi.レッスン", "point": [0.7213, 0.8427]}},
        ) is False
    # 5. Malformed tap point rejects.
    assert terminal._same_planned_tap(
        rep_icon,
        {"screen": "week_schedule", "planned_tap": {"label": "Vi.レッスン", "point": [0.7222]}},
    ) is False


def test_wave73v_terminal_scout_replay_week_schedule_icon_text_jitter(monkeypatch, tmp_path):
    """Wave 73V `tmp_path`-isolated replay of Speedrun Idol #8 W4 `week_schedule`
    (`20261231-010010-初-legend-姫崎莉波_L_U_V_`, evidence scenes 64/66/68/70/72):
    both `text -> icon` and `icon -> text` transitions on `Vi.レッスン` converge on the
    first fresh check with 0 replans, 1 Rust evaluation, and `ProduceGuard.check_tap == 'allow'`,
    while genuine offer/position changes still fail closed."""
    import asyncio
    import time
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import View

    def _make_state() -> ProduceState:
        st = ProduceState(
            run_id="w73v-replay",
            idol="姫崎莉波【L.U.V】",
            plan="ロジック",
            week=4,
            stamina=33,
            max_stamina=33,
            p_points=70,
            stats={"vo": 190, "da": 252, "vi": 348},
            deck=["基本"],
            drinks=[],
            items=[],
            terminal_version=1,
            terminal_setup={
                "idol": "姫崎莉波【L.U.V】",
                "plan": "ロジック",
                "supports": [],
                "memories": [],
                "challenge": [],
                "producer_level": 65,
            },
        )
        st.run_data_dir = tmp_path
        return st

    def _make_scene(ts: float, *, vi_as_icon: bool, swap_vi_to_outing: bool = False, shift_vi_x: float = 0.0) -> View:
        els = [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "中間まで 6週", "state": "secondary"},
            {"kind": "button", "box": [0.3889, 0.0729, 0.2222, 0.0333], "text": "70", "state": "dim"},
            {"kind": "text", "box": [0.4444, 0.0385, 0.1574, 0.0323], "text": "33/33"},
            {"kind": "text", "box": [0.25, 0.526, 0.11, 0.035], "text": "190"},
            {"kind": "text", "box": [0.45, 0.526, 0.11, 0.035], "text": "252"},
            {"kind": "icon", "box": [0.6093, 0.4583, 0.1667, 0.1052], "text": "348"},
            {"kind": "text", "box": [0.3407, 0.6635, 0.2074, 0.024], "text": "行動を選択して"},
        ]
        vi_label = "おでかけ" if swap_vi_to_outing else "Vi.レッスン"
        if vi_as_icon:
            els.append({"kind": "icon", "box": [0.6296 + shift_vi_x, 0.7510, 0.1852, 0.1052], "text": vi_label})
            els.append({"kind": "text", "box": [0.1759, 0.8313, 0.1944, 0.0250], "text": "Vo.レッスン"})
            els.append({"kind": "text", "box": [0.3981, 0.8302, 0.2019, 0.0281], "text": "Da.レッスン"})
        else:
            els.append({"kind": "text", "box": [0.1759, 0.8313, 0.1944, 0.0250], "text": "Vo.レッスン"})
            els.append({"kind": "text", "box": [0.3981, 0.8302, 0.2019, 0.0281], "text": "Da.レッスン"})
            els.append({"kind": "text", "box": [0.6278 + shift_vi_x, 0.8292, 0.1870, 0.0271], "text": vi_label})
        return View.parse({"ts": ts, "size": [540, 960], "elements": els})

    rust_calls = {"n": 0}
    real_rust = terminal._rust.load()

    class _FakeRust:
        def __getattr__(self, name):
            return getattr(real_rust, name)

        def produce_terminal(self, _master_dir, _rules_dir, req, *extra):
            rust_calls["n"] += 1
            req_d = json.loads(req) if isinstance(req, str) else req
            choices = req_d["choices"]
            # Rank `vi` lesson (index 2 in sorted [vo, da, vi]) highest so planned_tap is `Vi.レッスン`.
            vi_idx = next((i for i, c in enumerate(choices) if c.get("stat") == "vi"), 0)
            ranked = [
                {
                    "index": i,
                    "mean_grade": 15200.0 if i == vi_idx else 14800.0 - 50.0 * i,
                    "delta_vs_base": 400.0 if i == vi_idx else 0.0,
                    "p10": 14000.0,
                    "p90": 16000.0,
                    "paired_se_vs_base": 50.0,
                    "win_rate_vs_base": 0.9 if i == vi_idx else 0.5,
                    "seeds_evaluated": 8,
                }
                for i in range(len(choices))
            ]
            ranked.sort(key=lambda r: -r["mean_grade"])
            return {
                "best_index": ranked[0]["index"],
                "choices": choices,
                "ranked": ranked,
                "effort": "fast",
            }

    monkeypatch.setattr(terminal._rust, "load", lambda: _FakeRust())
    monkeypatch.setattr(terminal, "setup_for", lambda state: {
        "idol": "姫崎莉波【L.U.V】",
        "plan": "ロジック",
        "supports": [],
        "memories": [],
        "challenge": [],
        "producer_level": 65,
    })

    class _ReplayRun:
        def __init__(self, fresh_views):
            self._views = list(fresh_views)
            self.steps = []
            self.service = None

        async def step(self, text):
            self.steps.append(text)

        async def scene(self, pred, desc):
            while self._views:
                v = self._views.pop(0)
                if pred(v):
                    return v
            raise AssertionError(f"no fresh scene for {desc}")

    guard = ProduceGuard()

    # 1. Both directions (`text -> icon` and `icon -> text`) succeed on first fresh check with 0 replans.
    for init_icon, fresh_icon in ((False, True), (True, False)):
        rust_calls["n"] = 0
        now = time.time()
        init_v = _make_scene(now, vi_as_icon=init_icon)
        fresh_v = _make_scene(now + 10.0, vi_as_icon=fresh_icon)
        run = _ReplayRun([fresh_v])
        view_out, report = asyncio.run(terminal.scout(run, init_v, _make_state(), 8, guard))
        assert report["screen"] == "week_schedule"
        assert report["planned_tap"] is not None
        assert report["planned_tap"]["label"] == "Vi.レッスン"
        assert rust_calls["n"] == 1
        assert not any("re-planning" in s for s in run.steps), run.steps
        verdict = guard.check_tap(view_out, report["planned_tap"]["label"], report["planned_tap"]["reason"])
        assert verdict["decision"] == "allow", verdict

    # 2. Negative fail-closed: horizontal shift > 0.03 of `Vi.レッスン` on fresh screen must still fail closed.
    now = time.time()
    init_v = _make_scene(now, vi_as_icon=True)
    shifted_v1 = _make_scene(now + 10.0, vi_as_icon=False, shift_vi_x=0.06)
    shifted_v2 = _make_scene(now + 20.0, vi_as_icon=False, shift_vi_x=0.06)
    run_shift = _ReplayRun([shifted_v1, shifted_v2])
    _, held = asyncio.run(terminal.scout(run_shift, init_v, _make_state(), 8, guard))
    assert held["planned_tap"] is None
    assert held["recommendation"]["action"] == "wait_offer_changed"

    # 3. Negative fail-closed: genuine schedule offer change (`Vi.レッスン` <-> `おでかけ`) must still fail closed.
    now = time.time()
    init_v = _make_scene(now, vi_as_icon=False)
    changed_views = [
        _make_scene(now + 10.0, vi_as_icon=False, swap_vi_to_outing=True),
        _make_scene(now + 20.0, vi_as_icon=False, swap_vi_to_outing=True),
        _make_scene(now + 30.0, vi_as_icon=False, swap_vi_to_outing=False),
        _make_scene(now + 40.0, vi_as_icon=False, swap_vi_to_outing=False),
    ]
    run_chg = _ReplayRun(changed_views)
    _, held = asyncio.run(terminal.scout(run_chg, init_v, _make_state(), 8, guard))
    assert held["planned_tap"] is None
    assert held["recommendation"]["action"] == "wait_offer_changed"


def test_wave74d_card_buy_legal_mirrors_future_deck_rules():
    """Wave 74D: `terminal._card_buy_legal` rejects unknown, off-plan, duplicate-unique,
    and over-cap legend cards while allowing plan-legal shop offers."""
    card_db = terminal.rulelang.card_db()
    sense_card = next(
        n for n, info in card_db.items()
        if not n.endswith("+")
        and info.get("plan") == "センス"
        and "unique" not in (info.get("flags") or ())
        and str(info.get("rarity") or "").lower() != "legend"
    )
    free_card = next(
        n for n, info in card_db.items()
        if not n.endswith("+")
        and info.get("plan") == "フリー"
        and "unique" not in (info.get("flags") or ())
        and str(info.get("rarity") or "").lower() != "legend"
    )
    logic_card = next(
        n for n, info in card_db.items()
        if not n.endswith("+")
        and info.get("plan") == "ロジック"
        and "unique" not in (info.get("flags") or ())
    )
    unique_sense = next(
        n for n, info in card_db.items()
        if not n.endswith("+")
        and info.get("plan") in ("センス", "フリー")
        and "unique" in (info.get("flags") or ())
        and str(info.get("rarity") or "").lower() != "legend"
    )
    legend_sense = next(
        n for n, info in card_db.items()
        if not n.endswith("+")
        and info.get("plan") in ("センス", "フリー")
        and str(info.get("rarity") or "").lower() == "legend"
    )

    st = ProduceState("w74d-legal", plan="センス", week=8, p_points=520, deck=["パフォーマンスの基本"])
    assert terminal._card_buy_legal(st, sense_card, card_db) is True
    assert terminal._card_buy_legal(st, free_card, card_db) is True
    assert terminal._card_buy_legal(st, logic_card, card_db) is False
    assert terminal._card_buy_legal(st, "存在しないカード名", card_db) is False

    # Unique card: allowed when absent, rejected when base or `+` is already held.
    assert terminal._card_buy_legal(st, unique_sense, card_db) is True
    st_dup_base = ProduceState("w74d-dup-base", plan="センス", week=8, p_points=520, deck=[unique_sense])
    assert terminal._card_buy_legal(st_dup_base, unique_sense, card_db) is False
    st_dup_plus = ProduceState("w74d-dup-plus", plan="センス", week=8, p_points=520, deck=[f"{unique_sense}+"])
    assert terminal._card_buy_legal(st_dup_plus, unique_sense, card_db) is False

    # Legend card cap from masterdata (`max_legend_card_count = 1`).
    assert terminal._card_buy_legal(st, legend_sense, card_db) is True
    st_legend = ProduceState("w74d-legend", plan="センス", week=8, p_points=520, deck=[legend_sense])
    assert terminal._card_buy_legal(st_legend, legend_sense, card_db) is False


def test_wave74d_shop_filters_off_plan_tile_and_keeps_fail_closed_guards():
    """Wave 74D: `terminal.shop` excludes off-plan card icon misreads from `choices`
    while keeping unverified-price and unverified-offer fail-closed raises intact."""
    import pytest

    st = ProduceState(
        "w74d-shop",
        idol="紫雲清夏【Tame-Lie-One-Step】",
        plan="センス",
        week=8,
        p_points=520,
        deck=["パフォーマンスの基本", "存在感"],
        terminal_version=1,
    )
    cs = NS(upgrade_el=None, delete_el=None, delete_cost=None, upgrade_cost=None)
    offers = [
        NS(name="スタンドプレー", price=35, el=NS(state="", kind="tile", text="スタンドプレー", centre=(0.18, 0.42))),
        NS(name="おまもりミラクル", price=100, el=NS(state="", kind="tile", text="おまもりミラクル", centre=(0.39, 0.42))),
        NS(name="バズワード", price=150, el=NS(state="", kind="tile", text="バズワード", centre=(0.61, 0.42))),
    ]
    seen_choices: list[list[dict]] = []

    def fake_eval(_state, choices, _deals):
        seen_choices.append(list(choices))
        return {
            "best_index": 2,
            "ranked": [
                {"index": i, "mean_grade": 15000.0 + (200.0 if i == 2 else 0.0), "delta_vs_base": 200.0 if i == 2 else 0.0}
                for i in range(len(choices))
            ],
        }

    with patch.object(terminal, "evaluate", side_effect=fake_eval):
        picks, _report, options = terminal.shop(st, cs, offers, [], 8, list)
    card_names = [c["name"] for c in seen_choices[0] if c["kind"] == "card"]
    assert card_names == ["スタンドプレー", "バズワード"]
    assert "おまもりミラクル" not in card_names
    assert len(picks) == 1 and picks[0]["target"] == "バズワード"
    assert len(options) == 3  # exit + 2 legal cards

    # Fail-closed negative 1: missing/zero price raises ValueError.
    bad_price = [NS(name="バズワード", price=None, el=NS(state="", kind="tile", text="バズワード", centre=(0.61, 0.42)))]
    with pytest.raises(ValueError, match="unverified shop price"):
        terminal.shop(st, cs, bad_price, [], 8, list)

    # Fail-closed negative 2: mismatched tile text vs offer.name raises ValueError.
    bad_offer = [NS(name="バズワード", price=150, el=NS(state="", kind="tile", text="存在感", centre=(0.61, 0.42)))]
    with pytest.raises(ValueError, match="unverified shop offer"):
        terminal.shop(st, cs, bad_offer, [], 8, list)


def test_wave74d_consult_saved_frame_replay_filters_off_plan_tile_and_allows_guard(tmp_path):
    """Wave 74D: `tmp_path`-isolated replay of Speedrun Idol #9 W8 `consult`
    (`/tmp/speedrun_paused59_scene.json`) filters the off-plan `おまもりミラクル` tile
    misread, evaluates all legal offers, returns a guard-allowed planned tap, and stays
    fail-closed on unverified exchange previews."""
    from copy import deepcopy
    from gk.agent import produce
    from gk.agent.produce_guard import ProduceGuard

    scene = {
        "ms": 534,
        "size": [540, 960],
        "ts": 1798691525.0795941,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "相談", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基准 300", "score": 0.941, "state": "secondary"},
            {"kind": "button", "box": [0.3889, 0.0729, 0.2222, 0.0333], "text": "520", "score": 0.996, "state": "dim"},
            {"kind": "button", "box": [0.0815, 0.4823, 0.1926, 0.025], "text": "P 50 35", "score": 0.595, "state": "secondary"},
            {"kind": "button", "box": [0.2963, 0.4823, 0.1926, 0.025], "text": "100", "score": 0.992, "state": "secondary"},
            {"kind": "button", "box": [0.5111, 0.4823, 0.1926, 0.025], "text": "150", "score": 0.997, "state": "secondary"},
            {"kind": "button", "box": [0.7259, 0.4823, 0.1926, 0.025], "text": "100", "score": 0.965, "state": "secondary"},
            {"kind": "button", "box": [0.0815, 0.6271, 0.1926, 0.025], "text": "P 50 35", "score": 0.934, "state": "secondary"},
            {"kind": "button", "box": [0.2963, 0.6271, 0.1926, 0.025], "text": "50", "score": 0.998, "state": "secondary"},
            {"kind": "button", "box": [0.7259, 0.6271, 0.1926, 0.025], "text": "50", "score": 0.996, "state": "secondary"},
            {"kind": "button", "box": [0.1296, 0.6813, 0.7407, 0.0375], "text": "持っているスキルカードの強化や削除ができます。", "score": 0.999, "state": "secondary"},
            {"kind": "button", "box": [0.0741, 0.7292, 0.413, 0.0563], "text": "☃ 強化 100", "score": 0.558, "state": "primary"},
            {"kind": "button", "box": [0.513, 0.7292, 0.413, 0.0563], "text": "削除 100", "score": 1.0, "state": "secondary"},
            {"kind": "button", "box": [0.3333, 0.8167, 0.3352, 0.0625], "text": "交換する", "score": 0.998, "state": "dim"},
            {"kind": "button", "box": [0.7852, 0.8167, 0.2148, 0.0625], "text": "終了", "score": 1.0, "state": "secondary"},
            {"kind": "text", "box": [0.4463, 0.0385, 0.1556, 0.0312], "text": "14/30", "score": 0.993},
            {"kind": "text", "box": [0.1685, 0.2292, 0.663, 0.024], "text": "Pポイントと交換するものを選んでください", "score": 0.998},
            {"kind": "text", "box": [0.1389, 0.4688, 0.0778, 0.0187], "text": "SALE", "score": 0.994},
            {"kind": "text", "box": [0.1333, 0.6125, 0.0889, 0.0219], "text": "SALE", "score": 0.985},
            {"kind": "text", "box": [0.5852, 0.625, 0.0648, 0.0281], "text": "75", "score": 0.984},
            {"kind": "tile", "box": [0.0907, 0.376, 0.1759, 0.1], "class": "card", "text": "スタンドプレ一", "score": 0.59},
            {"kind": "tile", "box": [0.3037, 0.376, 0.1778, 0.1], "class": "card", "text": "おまもりミラクル", "score": 0.474},
            {"kind": "tile", "box": [0.5185, 0.376, 0.1778, 0.1], "class": "card", "text": "バズワード", "score": 0.778},
            {"kind": "tile", "box": [0.7333, 0.376, 0.1778, 0.1], "class": "card", "text": "コール&レスポンス", "score": 0.836},
            {"kind": "tile", "box": [0.0907, 0.5208, 0.1759, 0.1], "class": "drink", "text": "ビタミンドリンク", "score": 0.987},
            {"kind": "tile", "box": [0.3056, 0.5208, 0.1778, 0.1], "class": "drink", "text": "初星水", "score": 0.989},
            {"kind": "tile", "box": [0.5185, 0.5208, 0.1778, 0.1], "class": "drink", "text": "パワフル漢方ドリンク", "score": 0.963},
            {"kind": "tile", "box": [0.7333, 0.5208, 0.1778, 0.1], "class": "drink", "text": "烏龍茶", "score": 1.0},
        ],
    }
    st = ProduceState(
        run_id="w74d-replay",
        idol="紫雲清夏【Tame-Lie-One-Step】",
        plan="センス",
        week=8,
        stamina=14,
        max_stamina=30,
        p_points=520,
        deck=[
            "パフォーマンスの基本", "パフォーマンスの基本", "落ち着きの基本", "思考の基本",
            "タイミングの基本", "リアクションの基本", "眠気", "ワンモアステップ", "存在感",
            "深呼吸", "準備運動", "準備運動", "大胆不敵", "魅惑の視線+", "アイドル宣言+",
            "奥義、受け流し！+", "飛躍+", "静かな意志+", "覚醒", "国民的アイドル",
        ],
        drinks=["ブーストエキス", "ミックススムージー", "ブーストエキス"],
        terminal_version=1,
    )
    st.run_data_dir = tmp_path

    seen_choices: list[list[dict]] = []

    def fake_eval(_state, choices, _deals):
        seen_choices.append(list(choices))
        up_idx = next(i for i, c in enumerate(choices) if c.get("kind") == "upgrade")
        return {
            "best_index": up_idx,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 16500.0 if i == up_idx else 15828.5,
                    "delta_vs_base": 671.5 if i == up_idx else 0.0,
                }
                for i in range(len(choices))
            ],
        }

    with patch.object(terminal, "evaluate", side_effect=fake_eval):
        rep = produce.scout_scene(scene, st, deals=4)

    assert rep["screen"] == "consult"
    assert rep["parsed"]["incompatible_tiles"] == ["おまもりミラクル"]
    eval_cards = [c["name"] for c in seen_choices[0] if c["kind"] == "card"]
    assert eval_cards == ["スタンドプレー", "バズワード", "コール＆レスポンス"]
    assert "おまもりミラクル" not in eval_cards
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == "☃ 強化 100"
    verdict = ProduceGuard().check_tap(produce._as_view(scene), tap["label"], tap["point"])
    assert verdict["decision"] == "allow", verdict

    # Fail-closed negative: if `交換する` is primary with a mismatched selected preview,
    # never fall through to an unverified exchange tap even after filtering off-plan tiles.
    confirm_scene = deepcopy(scene)
    for el in confirm_scene["elements"]:
        if el.get("text") == "交換する":
            el["state"] = "primary"
    st_bad = deepcopy(st)
    st_bad.consult_selected_target = {"kind": "buy_card", "target": "バズワード", "price": 150, "terminal": True}
    with patch.object(terminal, "evaluate", side_effect=fake_eval):
        rep_bad = produce.scout_scene(confirm_scene, st_bad, deals=4)
    assert rep_bad["planned_tap"] is None
    assert rep_bad["recommendation"]["action"] == "wait_shop"


def test_w17_training_deck_actions_budget_effort_floor_and_training_used(monkeypatch):
    """Wave 76T: W17 特別指導 raises effort floor to balanced, bumps deals to >=32 with
    adaptive cap 48, passes `training_used` for other cards customized this visit, and
    still respects `farm_budget`."""
    from gk.agent import terminal

    seen_reqs: list[dict] = []

    def fake_terminal(_m, _r, req_json, _setup, _model):
        req = json.loads(req_json)
        seen_reqs.append(req)
        return {
            "best_index": 0,
            "ranked": [
                {
                    "index": i,
                    "mean_grade": 15000.0,
                    "delta_vs_base": 0.0,
                    "win_rate_vs_base": 0.5,
                    "paired_se_vs_base": 0.0,
                    "seeds_evaluated": len(req["seeds"]),
                    "eliminated": False,
                }
                for i in range(len(req["choices"]))
            ],
        }

    st_w17 = ProduceState(
        "w76t-w17-budget",
        idol="藤田ことね【ガラクタロード】",
        week=17,
        total_weeks=18,
        stamina=30,
        max_stamina=36,
        p_points=320,
        deck=["ゆめみごこち+", "ワクワクが止まらない+"],
        midterm_result={"midterm_rank": 1, "midterm_score": 50000},
        terminal_version=1,
    )
    st_w17.history.append({
        "week": 17,
        "planned_tap": {"label": "実行する"},
        "recommendation": {"best": {"kind": "confirm_customize", "target": "ゆめみごこち+"}},
    })
    st_w17.history.append({
        "week": 17,
        "planned_tap": {"label": "実行する"},
        "recommendation": {"best": {"kind": "confirm_customize", "target": "ワクワクが止まらない+"}},
    })
    actions = [("ワクワクが止まらない+", "やる気+ Lv1", dict(kind="training", picks=[1, 0, 1], price=40))]

    monkeypatch.setenv("GK_TERMINAL_EFFORT", "semifast")
    with (
        patch.object(terminal, "setup_for", return_value={}),
        patch.object(terminal, "custom_slots", return_value={"0": [1, 0], "1": [1, 0, 0]}),
        patch.object(terminal._rust, "resolve_policy_model", return_value=None),
        patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
    ):
        terminal.deck_actions(st_w17, actions, 16, True)
        req = seen_reqs[-1]
        assert req["effort"] == "balanced"
        assert len(req["seeds"]) == 32
        assert req["adaptive_max_seeds"] == 48
        assert req["training_used"] == [0]
        assert terminal._effort_floor.get() is None
        assert terminal._adaptive_spec.get() is None

        # Farm budget still caps effort and seeds (POLICY[FARM-05]).
        with terminal.farm_budget(8):
            terminal.deck_actions(st_w17, actions, 16, True)
        req_farm = seen_reqs[-1]
        assert req_farm["effort"] == "turbofast"
        assert len(req_farm["seeds"]) == 8
        assert "adaptive_max_seeds" not in req_farm

        # W9 keeps semifast and caller deals=16 (no W17 boost).
        st_w9 = ProduceState(
            "w76t-w9-budget",
            idol="藤田ことね【ガラクタロード】",
            week=9,
            total_weeks=18,
            stamina=30,
            max_stamina=36,
            p_points=320,
            deck=["ゆめみごこち+", "ワクワクが止まらない+"],
            terminal_version=1,
        )
        terminal.deck_actions(st_w9, actions, 16, True)
        req_w9 = seen_reqs[-1]
        assert req_w9["effort"] == "semifast"
        assert len(req_w9["seeds"]) == 16
        assert "adaptive_max_seeds" not in req_w9
        assert "training_used" not in req_w9


def _make_static_ui_fixture():
    """Build a synthetic 540x960 BGR frame, View, and report with top HUD + bottom offers."""
    import numpy as np
    from gk.agent.scene import El, View

    frame = np.full((960, 540, 3), 120, dtype=np.uint8)
    # Paint distinct HUD & offer regions so diffs/dims are unambiguous.
    # Top HUD stamina (cy < 0.16)
    frame[48:78, 240:320] = (220, 220, 220)
    # Top HUD P-points (cy < 0.16)
    frame[82:112, 270:340] = (240, 230, 200)
    # Bottom offer tiles & primary confirm button
    frame[620:760, 40:180] = (180, 140, 90)
    frame[620:760, 200:340] = (90, 180, 140)
    frame[800:865, 180:360] = (40, 140, 245)  # orange primary button

    view = View(
        [
            El("text", (240 / 540, 48 / 960, 80 / 540, 30 / 960), "24/32"),
            El("text", (270 / 540, 82 / 960, 70 / 540, 30 / 960), "590"),
            El("tile", (40 / 540, 620 / 960, 140 / 540, 140 / 960), "ハイタッチ", tile_class="card"),
            El("tile", (200 / 540, 620 / 960, 140 / 540, 140 / 960), "存在感", tile_class="card"),
            El("button", (180 / 540, 800 / 960, 180 / 540, 65 / 960), "受け取る", "primary"),
        ],
        ts=1.0,
        size=(540, 960),
    )
    report = {
        "screen": "card_pick",
        "planned_tap": {"label": "受け取る", "point": [270 / 540, 832.5 / 960]},
    }
    return frame, view, report


def test_ui_regions_static_allows_animated_3d_center_and_fails_closed_on_ui_or_scrim():
    import numpy as np
    from gk.agent.scene import El, View

    pre, view, report = _make_static_ui_fixture()
    safe_guard = NS(classify=lambda v: NS(dangerous=False))
    danger_guard = NS(classify=lambda v: NS(dangerous=True))

    # 1. Positive control: dramatic animated 3D idol center background (zero-mean checkerboard
    #    flip of +/-80 across 260x360 center pixels) with untouched UI/HUD/offer regions.
    post_anim = pre.copy()
    yy, xx = np.indices((360, 260))
    pattern = np.where((yy + xx) % 2 == 0, 200, 40).astype(np.uint8)
    post_anim[200:560, 140:400, 0] = pattern
    post_anim[200:560, 140:400, 1] = np.roll(pattern, 1, axis=1)
    post_anim[200:560, 140:400, 2] = 240 - pattern
    # Full-frame mean abs diff would have been >> 1.2 (~14.5), yet anchor-masked check stays True.
    assert float(np.abs(pre.astype(np.int16) - post_anim.astype(np.int16)).mean()) > 10.0
    assert terminal._ui_regions_static(pre, post_anim, view, report, guard=safe_guard) is True
    assert terminal._ui_regions_static(pre, post_anim, view, report) is True

    # 2. Negative control: dark modal scrim (full-frame dim).
    post_scrim = (pre.astype(np.float32) * 0.55).astype(np.uint8)
    assert terminal._ui_regions_static(pre, post_scrim, view, report, guard=safe_guard) is False

    # 3. Negative control: background-only dark scrim outside all UI boxes shifting global luma >= 6.0.
    post_bg_scrim = pre.copy()
    post_bg_scrim[160:600, :] = np.maximum(0, post_bg_scrim[160:600, :].astype(np.int16) - 25).astype(np.uint8)
    assert terminal._ui_regions_static(pre, post_bg_scrim, view, report, guard=safe_guard) is False

    # 4. Negative control: HUD P-point digit change inside top HUD box (cy < 0.16).
    post_hud = pre.copy()
    post_hud[88:106, 285:325] = (40, 40, 40)
    assert terminal._ui_regions_static(pre, post_hud, view, report, guard=safe_guard) is False

    # 5. Negative control: offer tile change inside a card offer box.
    post_tile = pre.copy()
    post_tile[640:740, 60:160] = (60, 60, 220)
    assert terminal._ui_regions_static(pre, post_tile, view, report, guard=safe_guard) is False

    # 6. Negative control: planned_tap button dims/shifts (orange primary -> gray dim).
    post_tap_dim = pre.copy()
    post_tap_dim[800:865, 180:360] = (140, 140, 140)
    assert terminal._ui_regions_static(pre, post_tap_dim, view, report, guard=safe_guard) is False

    # 7. Negative control: planned_tap targeting a non-HUD text element below y=0.16 catches change.
    text_choice_view = View(
        list(view.elements) + [El("text", (80 / 540, 480 / 960, 380 / 540, 50 / 960), "映画館に行こうかと")],
        ts=1.0,
        size=(540, 960),
    )
    text_tap_report = {
        "screen": "event_choice",
        "planned_tap": {"label": "映画館に行こうかと", "point": [270 / 540, 505 / 960]},
    }
    post_choice_shift = pre.copy()
    post_choice_shift[485:525, 100:440] = (200, 180, 160)
    assert terminal._ui_regions_static(pre, post_choice_shift, text_choice_view, text_tap_report, guard=safe_guard) is False

    # 8. Negative control: planned_tap with point not backed by any element box fails closed.
    unbacked_report = {
        "screen": "card_pick",
        "planned_tap": {"label": "phantom", "point": [0.95, 0.50]},
    }
    assert terminal._ui_regions_static(pre, pre.copy(), view, unbacked_report, guard=safe_guard) is False

    # 9. Negative control: view.dialog present fails closed even with identical frames.
    dialog_view = View(
        list(view.elements) + [El("dialog", (0.05, 0.35, 0.90, 0.40), "確認")],
        ts=1.0,
        size=(540, 960),
    )
    assert terminal._ui_regions_static(pre, pre.copy(), dialog_view, report, guard=safe_guard) is False

    # 10. Negative control: guard.classify(view).dangerous fails closed.
    assert terminal._ui_regions_static(pre, pre.copy(), view, report, guard=danger_guard) is False

    # 11. Negative control: fewer than 2 UI anchor boxes fails closed.
    one_anchor_view = View([view.elements[-1]], ts=1.0, size=(540, 960))
    assert terminal._ui_regions_static(pre, pre.copy(), one_anchor_view, report, guard=safe_guard) is False

    # 12. Negative control: missing or shape-mismatched frames fail closed.
    assert terminal._ui_regions_static(None, pre, view, report, guard=safe_guard) is False
    assert terminal._ui_regions_static(pre, None, view, report, guard=safe_guard) is False
    assert terminal._ui_regions_static(pre, pre[:100, :100], view, report, guard=safe_guard) is False


def test_scout_skips_fresh_scene_on_animated_center_and_falls_back_on_ui_change():
    import asyncio
    import time
    import numpy as np
    from gk.agent import produce

    pre, view, base_report = _make_static_ui_fixture()
    post_anim = pre.copy()
    yy, xx = np.indices((360, 260))
    pattern = np.where((yy + xx) % 2 == 0, 200, 40).astype(np.uint8)
    post_anim[200:560, 140:400, 0] = pattern
    post_anim[200:560, 140:400, 1] = 240 - pattern
    post_hud_changed = pre.copy()
    post_hud_changed[88:106, 285:325] = (30, 30, 30)

    def run_case(frames_seq):
        scene_calls = 0
        eval_calls = 0
        idx = {"n": 0}

        def grab():
            f = frames_seq[min(idx["n"], len(frames_seq) - 1)]
            idx["n"] += 1
            return f

        async def read_scene(want, what):
            nonlocal scene_calls
            scene_calls += 1
            fresh = NS(
                ts=time.time() + 1.0 + scene_calls * 0.01,
                elements=view.elements,
                dialog=None,
            )
            assert want(fresh)
            return fresh

        async def step(text):
            pass

        def fake_terminal(master_dir, rules_dir, request, setup, model):
            nonlocal eval_calls
            eval_calls += 1
            return {"ranked": []}

        async def fake_scout_live(run, v, trial, deals, guard):
            await asyncio.to_thread(terminal.evaluate, trial, [{"kind": "save"}], deals)
            return dict(base_report)

        state = ProduceState(
            "w78l1-static",
            terminal_version=1,
            p_points=590,
            growth_reading={"growth_pct": {"vo": 20, "da": 21, "vi": 22}},
        )
        guard = NS(classify=lambda v: NS(dangerous=False))
        run = NS(
            service=NS(grabber=NS(grab=grab)),
            scene=read_scene,
            step=step,
        )
        with (
            patch.object(terminal, "setup_for", return_value={}),
            patch.object(terminal._rust, "resolve_policy_model", return_value=object()),
            patch.object(terminal._rust, "load", return_value=_stub_rust(produce_terminal=fake_terminal)),
            patch.object(produce, "_scout_live_scene", fake_scout_live),
        ):
            out_view, out_report = asyncio.run(terminal.scout(run, view, state, 16, guard))
        return scene_calls, eval_calls, out_view, out_report

    # Animated center background: 0 fresh run.scene() calls, 1 eval call (0 re-plans).
    scene_calls, eval_calls, out_view, out_report = run_case([pre, post_anim])
    assert scene_calls == 0
    assert eval_calls == 1
    assert out_view is view
    assert out_report["planned_tap"] == base_report["planned_tap"]

    # Changed HUD P-point digits: fails closed -> runs fresh run.scene() verification.
    scene_calls2, eval_calls2, out_view2, _ = run_case([pre, post_hud_changed])
    assert scene_calls2 == 1
    assert eval_calls2 == 1
    assert out_view2.ts > view.ts
