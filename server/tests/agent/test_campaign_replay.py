"""Sparse W1–18 route through ONE real Produce loop. Never opens a game connection.

Schedule bodies are intentionally omitted. A recorded choice is the only candidate
in each reconstructed schedule, so this tests progression and never policy quality.
"""
import asyncio
from copy import deepcopy
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import actions, produce as p, terminal, training_debit
from gk.agent.scene import El, View
from test_reward_transitions import Replay, saved, reader, ARCHIVE, CLASS
from test_slot20 import scene
import test_training_journey as training
from test_post_exam_run import synthetic_home, post_frames, IDOL


def schedules():
    route = {}
    for path in sorted((ARCHIVE / "runs").glob("20261212-*Agitato*.json")):
        if not "101342" <= path.name[9:15] <= "201257":
            continue
        segment = json.loads(path.read_text())
        if segment["dry_run"]:
            continue
        assert segment["idol"] == IDOL
        for event in segment["history"]:
            if event["screen"] != "week_schedule" or not event["planned_tap"]:
                continue
            choice = event["recommendation"].get("action")
            if not isinstance(choice, dict) or "box" not in choice:
                continue
            assert event["planned_tap"]["label"] == choice["label"]
            # The outing after the midterm was logged with the previous week.
            week = 11 if event["week"] == 10 else event["week"]
            route.setdefault(week, event)
    if not route:
        pytest.skip("missing second Agitato campaign")
    assert set(route) == set(range(1, 19)) - {10, 18}
    assert all(a["ts"] < b["ts"] for a,b in zip(list(route.values()), list(route.values())[1:]))
    return route


def schedule(week, row, template):
    # Use measured W7 boxes for HUD labels, the logged control's own OCR box
    # for the action, and a W7 lesson box as the synthetic exam entry.
    phase = "中間" if week <= 10 else "最終"
    remaining = (10 if week <= 10 else 18) - week
    def at(label, text, kind="text"):
        return El(kind, template.find(label).box, text)
    elements = [at("中間まで 3週", f"{phase}まで {remaining}週", "button"),
                at("行動を選択してください", "行動を選択してください")]
    if row:
        action = row["recommendation"]["action"]
        elements += [at("19/36", f'{row["stamina"]}/{row["max_stamina"]}'), at("330", str(row["p_points"])),
                     El("button", tuple(action["box"]), action["label"])]
    else:
        elements.append(at("Da.レッスン", phase + "試験", "button"))
    return View(elements, 0), None


def journey(faults, reader):
    template = saved("reopen-w7start")[0]
    route = schedules()
    # A same-idol setup template with the three empty OCR labels replaced
    # by our actual equipped items. No claims about navigating preset selection.
    setup = View.parse(scene("step4-confirm"))
    slots = [e for e in setup.elements if e.text == "未股定"]
    equipped = training.record("101342")["setup_challenge_equipped"]
    for slot, item in zip(slots, equipped, strict=True):
        slot.text = item
    setup.find("プロデュース開始").text = "プロデュース開始"
    setup.elements = [e for e in setup.elements if "%" not in e.text]
    frames = [(synthetic_home(), None), (setup, None)]
    for week in range(1, 19):
        if week == 17:
            # The shop was also available. Dim it in this control to isolate
            # navigation from the strategic forecast tested separately.
            card = schedule(week, route[week], template)[0]
            card.elements.append(El("button", tuple(route[11]["recommendation"]["action"]["box"]), "相談", "dim"))
            selected = deepcopy(card)
            choice = selected.find("特别指導")
            choice.text, choice.state = "特別指導", "selected"
            frames += [(card, None), (selected, None)]
            scenes = training.journey()
            frames += [scenes[k] for k in training.ORDER]
            break
        frames.append(schedule(week, route.get(week), template))
        if week == 11:
            # The journal retained the three offers but only two action boxes.
            # Borrow a lesson tile for the missing allowance control.
            menu = frames[-1][0]
            menu.elements += [El("button", tuple(route[8]["recommendation"]["action"]["box"]), "休む"),
                              El("button", template.find("Vi.レッスン").box, "活動支給")]
            if faults:
                partial = deepcopy(menu)
                partial.elements.remove(partial.find("おでかけ"))
                frames.extend((deepcopy(partial), None) for _ in range(5))
            frames.append((deepcopy(menu), None))
        if week == 6:
            frames += [saved(CLASS + suffix) for suffix in ("17166", "18767", "21280", "23582", "33323")]
            frames.append(saved("reopen-w6stop"))
        if week == 10:
            ranking = saved("reopen-w10ranking")
            assert not ranking[0].find("次へ")
            frames += [ranking, saved("reopen-w10popup")]
        if week == 16:
            # The original points image was not retained. This is an older lesson.
            path = ARCHIVE.parent / "shots/produce/25_lesson_perfect_ppoints.jpg"
            if not path.exists():
                pytest.skip("requires older lesson image")
            image = cv2.imread(str(path))
            points = p._as_view(dict(reader(image), ts=1)), image
            frames += [points, points, saved("w16post"), saved("w16post2")]
    ending = post_frames()[7:]
    for path, view in ending:
        frames.append((view, cv2.imread(str(path.with_suffix(".jpg"))) if path else None))
        if faults and path and "-11595-" in path.name:
            # An extended result animation is within the post-result budget
            # but brings the whole route over the previous 200-step ceiling.
            frames += [(View([], 0), None) for _ in range(130)]
    frames.append((synthetic_home(), None))
    # Synthetic delivery times, original scene order. Duplicate/reordered frames
    # must fail freshness while genuinely new reads of lingering prompts pass.
    result = []
    virtual_ts = 1000
    for index, (view, image) in enumerate(frames):
        view = deepcopy(view)
        virtual_ts += 10 if view.elements else 1
        view.ts = virtual_ts
        if faults and index == 1:
            # Simulate a missing AP-spending start button, then a slow redraw
            # after the authorized start. Neither should receive an input.
            missing = deepcopy(view)
            missing.ts -= 2
            missing.elements.remove(missing.find("プロデュース開始"))
            result.append((missing, None))
        if faults and index in (5, 8, 18, 25):
            result.append((View([], view.ts - 4), None))
        if faults and index == 18:
            # OCR loses the log anchor, with a clipped Next label that remains
            # unreadable. Only the later clean image can restore the control.
            clipped = deepcopy(view)
            clipped.ts -= 2
            clipped.find("ログ").text = "ロ"
            result.append((clipped, image))
        if faults and index == len(frames) - 2:
            hidden = deepcopy(view)
            hidden.ts -= 2
            hidden.elements.remove(hidden.find("次"))
            result.append((hidden, image))
        result.append((view, image))
        if faults and index == 1:
            repeated = deepcopy(view)
            repeated.ts += 2
            result.append((repeated, None))
        if faults and index in (5, 8, 18, 25, len(frames)-2):
            result.append((view, image))
    return result


class Route(Replay):
    async def tap(self, el, why, point=None, *, hold=None):
        if hold is not None:
            assert el.text == "生成" and hold == p.MEMORY_GENERATE_TAP_HOLD_S
        await super().tap(el, why, point)

    async def read(self):
        try:
            await super().read()
        except RuntimeError as exc:
            raise AssertionError(self.steps[-5:]) from exc


@pytest.mark.parametrize("case", ["clean", "disturbed", "overwrite", "changed_price"])
def test_sparse_campaign(tmp_path, monkeypatch, reader, case):
    frames = journey(case == "disturbed", reader)
    if case == "overwrite":
        # Change the photo confirmation before the first 決定, not after it.
        prompt = next(v for v, _ in frames if v.find("決定") and v.find("選択したフォトをメモリー"))
        prompt.elements.append(El("text", prompt.find("決定").box, "既存のメモリーを上書き"))
    if case == "changed_price":
        altered = 0
        for view, _ in frames:
            if training_debit.present(view) and (fee := next((e for e in view.elements if e.text == "-70"), None)):
                fee.text = "-80"
                altered += 1
        assert altered == 2
    run = Route(tmp_path, frames, len(frames), reader)
    loadout = Path(__file__).resolve().parents[3] / "tools/exam/agitato_dance_early.json"
    run.args.update(idol=IDOL, plan="センス", loadout=str(loadout))
    run.args.pop("max_steps")  # exercise the same default as the unattended action
    for mod in (p, actions):
        monkeypatch.setattr(mod, "time", SimpleNamespace(time=lambda: run.now))
        monkeypatch.setattr(mod, "asyncio", SimpleNamespace(**dict(vars(asyncio), sleep=run.sleep)))
    monkeypatch.setattr(p.weekly, "queue", lambda *args, **kwargs: None)
    (tmp_path / "master").mkdir()
    shutil.copyfile(ARCHIVE.parent / "master/customs.json", tmp_path / "master/customs.json")
    original = terminal.scout
    ledger, battles, bridges = [], [], []
    sample = p.ProduceState.from_dict(training.record(training.ROUTE["opening"]))
    estimates = {}
    for stamp in training.ROUTE["ranking_samples"]:
        event = next(e for e in training.record(stamp)["history"] if (e.get("training") or {}).get("ranked"))
        estimates[event["p_points"]] = {(r["target"],r["candidate"]):r["delta_vs_base"]
                                        for r in event["training"]["ranked"]}

    async def observe(run, view, state, deals, guard):
        if state.final_visit_confirmed and not bridges:
            # Restore only the resources missing from omitted lessons, shops,
            # etc. No history, payment state, pending input or receipt is seeded.
            assert state.week == 17
            for field in ("deck", "stats", "drinks", "items", "stamina", "max_stamina",
                          "p_points", "challenge_triggers", "setup_challenge_equipped"):
                setattr(state, field, deepcopy(getattr(sample, field)))
            assert state.campaign_origin == state.run_id
            bridges.append(state.week)
        ledger.append(state)
        return await original(run, view, state, deals, guard)

    route = schedules()

    def evaluate(state, choices, deals):
        # Replay the recorded route and comparisons. The sparse tape omits
        # growth and intervening lessons required for a fresh simulation.
        setup = terminal.setup_for(state) if state.final_visit_confirmed else None
        ranked = []
        for index, choice in enumerate(choices):
            if choice["kind"] == "activity":
                expected = route[state.week]["recommendation"]["action"]["kind"]
                score = int(choice["name"] == expected)
            elif choice["kind"] == "lesson":
                expected = route[state.week]["recommendation"]["action"]
                assert isinstance(choice["sp"], bool)
                score = int(expected["kind"] == "lesson" and choice["stat"] == expected["stat"])
            elif choice["kind"] == "save":
                score = 0
            else:
                assert choice["kind"] == "training"
                assert sorted(setup["challenge"]) == sorted(state.setup_challenge_equipped)
                name = state.deck[choice["index"]]
                step, = [s for s in p._training_steps(name, state) if s["next_picks"] == choice["picks"]]
                score = estimates[state.p_points][name, step["step_label"]]
            ranked.append(dict(index=index, mean_grade=score, delta_vs_base=score,
                               win_rate_vs_base=.5, paired_se_vs_base=0))
        return {"ranked": sorted(ranked, key=lambda row: -row["mean_grade"])}

    async def battle(run, think, **kwargs):
        battles.append(kwargs["battle_spec"])
        return "offline final"

    monkeypatch.setattr(terminal, "scout", observe)
    monkeypatch.setattr(terminal, "evaluate", evaluate)
    monkeypatch.setattr(p.road, "play_battle", battle)
    monkeypatch.setattr(p, "_is_post_produce_memory_screen", lambda *_a, **_kw: False)
    reason = asyncio.run(p.produce_play(run))
    path, = p.runs_dir(tmp_path).glob("*.json")
    doc = json.loads(path.read_text())
    if case == "stalled_start":
        assert reason.endswith("no planned tap 10 times")
        assert doc["status"] == "stopped" and not battles
        assert [tap[0] for tap in run.taps] == ["プロデュース", "プロデュース開始"]
        return
    if case in ("changed_price", "expired_training"):
        assert reason.startswith("stopped safely") and not battles
        assert doc["p_points"] == 270 and not doc.get("custom_receipts")
        assert [tap[0] for tap in run.taps][27:] == ["楽観的", "カスタマイズ", "パラメータ追加", "実行する"]
        return
    if case == "overwrite":
        assert "existing memory needs review" in reason and not doc["memory_generated"]
        assert not {"決定", "生成"}.intersection(tap[0] for tap in run.taps)
        return
    assert reason.startswith("produce complete:"), (reason, run.steps[-2:])
    assert next(run.frames, None) is None and not run.drags
    history = doc["history"]
    assert doc["status"] == "done" and doc["week"] == 18
    assert (doc["final_score"], doc["final_rank"], doc["memory_generated"]) == (13607, "S", True)
    assert doc["midterm_result"] == {"midterm_score": 36833, "midterm_rank": 1}
    assert bridges == [17] and all(state is ledger[0] for state in ledger)
    assert list(dict.fromkeys(e["week"] for e in history)) == list(range(1, 19))
    assert history[-1]["home_after_exit"]["observed"] and history[-1]["planned_tap"] is None
    assert history[-1]["home_after_exit"]["home_ts"] > history[-1]["home_after_exit"]["summary_ts"]
    assert [x["ts"] for x in history] == sorted(set(x["ts"] for x in history))
    if case == "disturbed":
        assert sum((e.get("recommendation") or {}).get("action") == "wait_start" for e in history) == 2
        assert len(run.accepted) == len(frames) - 5
        assert len(history) > 200
    labels = [e["planned_tap"]["label"] for e in history if e["planned_tap"]]
    assert [t[0] for t in run.taps] == labels
    assert [e["label"] for e in doc["guard_audit"] if e["decision"] == "allow"] == labels
    assert labels[:27] == [
        "プロデュース", "プロデュース開始", "授業", "授業", "活動支給", "Viレッスン", "相談", "授業",
        "受け取る", "楽観的+", "Da.レッスン", "休む", "特别指導", "中間試験", "次へ", "メモリー効果",
        "おでかけ", "おでかけ", "Vi.レッスン", "相談", "Vi.レッスン", "授業", "Da.レッスン", "獲得Pポイント",
        "アイスコーヒー", "特别指導", "特別指導"]
    assert labels[49:] == ["次へ", "プロデュース 終了", "TAPで次へ", "TAPで次へ", "次へ", "決定",
                           "生成", "TAP", "次へ", "次"]
    # The training oracle additionally checks effect levels, duplicate slots,
    # receipt amounts, the remaining 80 P and the sole handoff to the final.
    training_state = deepcopy(ledger[-1])
    training_state.history = [e for e in history if e["screen"] == "consult"]
    training.check_route(training_state, run.taps[27:49], battles, (reason, []))
