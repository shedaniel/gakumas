"""The explicit opt-in binds a stopped run to fresh, matching unselected shop observations."""
import asyncio
import copy
import json
import shutil
import time
from pathlib import Path

import pytest

from gk.agent import produce as p, shop_resume as sr
from gk.config import CONFIG
from gk.agent.scene import View
from test_produce import FakeProduceRun, _el, _step1_idol_view, _view

IDOL = "葛城リーリヤ【Agitato】"


def test_exact_setup_identity_persists_and_rejects_other_versions():
    card = p.exact_idol(IDOL)
    assert card and p.exact_idol(card.id).id == card.id
    for query in ("葛城リーリヤ", "Agitato", ""):
        assert p.exact_idol(query) is None
        state = p.ProduceState("test", idol=query)
        assert not state._applied_sig_card
        for label in ("葛城リーリヤ", "[Agitato]"):
            ambiguous = _view(_el("text", "1.アイドル選択", .02, .03),
                              _el("text", label, .53, .07), _el("button", "次へ", .4, .84))
            assert p.scout_scene(ambiguous, state)["planned_tap"] is None
        if query == "Agitato":
            assert not p._step1_idol_matches(state, card)
            continue
        p.scout_scene(_step1_idol_view("[Agitato]", "葛城 リーリヤ"), state)
        restored = p.ProduceState.from_dict(state.to_dict())
        assert restored.idol == IDOL and restored._applied_sig_card == "無自覚チャーム"
        assert not restored.apply_idol(p.exact_idol("葛城リーリヤ【白線】"), override_plan=True)
        assert restored.idol == IDOL
    conflict = _step1_idol_view("[Agitato]", "葛城 リーリヤ")
    conflict.elements.append(_el("text", "[白線]", .7, .04))
    assert p._parse_step1_idol_header(conflict) is None


@pytest.fixture
def capture(tmp_path):
    original = CONFIG.data / "produce"
    if not (original / "reviews/20261212-110428-prestop.json").is_file():
        pytest.skip("local W5 archive required")
    root = tmp_path / "produce"
    ids = []
    for stamp in ("101537", "102424", "104807", "105104", "105918", "110428"):
        src = next((original / "runs").glob(f"20261212-{stamp}-*Agitato*.json"))
        ids.append(src.stem)
        (root / "runs").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, root / "runs" / src.name)
    reads = ["20261212-110428-held.json", "20261212-110428-prestop.json"]
    stats = "20261212-101537-offers/1797073504183.json"
    for name in [*reads, stats]:
        destination = root / "reviews" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original / "reviews" / name, destination)
    manifest = sr.build_receipt(root, ids, reads, stats)
    (root / "reviews/check.json").write_text(json.dumps(manifest))
    return sr.scene(root / "reviews" / reads[0]), manifest


class Fresh(FakeProduceRun):
    async def scene(self, *args, **kwargs):
        view = copy.deepcopy(await super().scene(*args, **kwargs))
        view.ts = time.time()
        return view


def _run(root, views, cls=Fresh, **updates):
    args = {"resume_shop": "check.json", "idol": IDOL, "dry_run": "0", "max_steps": "1", "deals": "4", **updates}
    run = cls(views, args=args, data_dir=root)
    summary = asyncio.run(p.produce_play(run))
    return run, summary


def test_fake_run_restores_prior_shop_before_pricing(tmp_path, capture):
    view, manifest = capture
    run, _ = _run(tmp_path, [view, view])
    assert len(run.taps) == 1 and not run.drags
    assert run.taps[0][2] in [e.centre for e in view.elements]
    path = next(f for f in (tmp_path / "produce/runs").glob("*.json") if f.stem not in manifest["runs"])
    saved = sr.read(path)
    assert saved["history"][0]["resume_shop"]["sources"] == manifest["runs"]
    assert saved["idol"] == IDOL and saved["week"] == 5
    assert saved["stats"] == {"vo": 533, "da": 260, "vi": 589}
    assert (saved["stamina"], saved["max_stamina"], saved["p_points"]) == (23, 36, 330)
    assert saved["school_weeks"] == [1, 2] and saved["challenge_triggers"]["every3"] == 2
    assert len(saved["deck"]) == 16 and saved["drinks"] == ["初星水"]
    assert saved["growth_reading"] is None
    again, _ = _run(tmp_path, [view])
    assert not again.taps


def test_shop_receipt_rejects_changed_session_before_input(tmp_path, capture):
    view, manifest = capture
    for override in ({"idol": ""}, {"idol": "葛城リーリヤ"}, {"idol": "Agitato"},
                     {"idol": "葛城リーリヤ【白線】"}, {"plan": "ロジック"},
                     {"scenario": "NIA"}, {"resume_lesson": "x"}, {"resume_shop": "../check.json"},
                     {"resume_shop": ""}):
        run, summary = _run(tmp_path, [view], **override)
        assert not run.taps and "stopped safely" in summary
    run, _ = _run(tmp_path, [view], FakeProduceRun)
    assert not run.taps
    bad = copy.deepcopy(view)
    next(el for el in bad.elements if el.text == "330").text = "310"
    for other in (bad, _view(_el("button", "プロデュース", .4, .7)), _view(_el("dialog", "交換確認", .2, .3))):
        run, _ = _run(tmp_path, [view, other])
        assert not run.taps
    assert len(list((tmp_path / "produce/runs").glob("*.json"))) == len(manifest["runs"])
    source = tmp_path / "produce/runs" / (manifest["runs"][-1] + ".json")
    source.write_text(source.read_text() + "\n")
    run, summary = _run(tmp_path, [view])
    assert "stale" in summary and not run.taps


def test_consult_price_parsing_excludes_in_tile_art_and_accepts_single_text_price():
    """Run #20 W17 layout: in-card art numbers (`40`, `15`) must not override prices,
    and a single text price below a purchased (`交換済`) tile must parse cleanly."""
    from gk.agent.scene import El

    view = View([
        El("button", (0.0444, 0.0187, 0.2222, 0.0917), "相談", "secondary"),
        El("button", (0.3889, 0.0729, 0.2222, 0.0333), "290", "dim"),
        El("button", (0.3352, 0.8187, 0.3315, 0.0583), "交換する", "primary"),
        El("button", (0.7852, 0.8167, 0.2148, 0.0625), "終了", "secondary"),
        El("tile", (0.0907, 0.376, 0.1778, 0.099), "存在感", "", False, "card"),
        El("tile", (0.3037, 0.376, 0.1778, 0.1), "ファーストステップ", "", False, "card"),
        El("tile", (0.5148, 0.376, 0.1833, 0.1), "祝福", "", False, "card"),
        El("tile", (0.7333, 0.376, 0.1778, 0.1), "コール&レスポンス", "", False, "card"),
        # In-card artwork numbers strictly inside the tile boxes (must be ignored).
        El("text", (0.5111, 0.374, 0.0833, 0.0323), "40"),
        El("text", (0.735, 0.375, 0.07, 0.03), "15"),
        # Price strip strictly below the card tiles; 祝福 has plain text `110` (no button).
        El("button", (0.0796, 0.4813, 0.1963, 0.026), "P 110", "secondary"),
        El("button", (0.2963, 0.4823, 0.1926, 0.025), "100", "secondary"),
        El("text", (0.5796, 0.4802, 0.0796, 0.025), "110"),
        El("button", (0.7259, 0.4823, 0.1926, 0.025), "150", "secondary"),
    ], 1.0)

    cards, drinks = sr._offers(view)
    assert drinks == []
    assert [(c.name, c.price) for c in cards] == [
        ("存在感", 110),
        ("ファーストステップ", 100),
        ("祝福", 110),
        ("コール＆レスポンス", 150),
    ]

    cs = p.parse_consult_screen(view)
    assert [(c.name, c.price, p._slot_key(c.point)) for c in cs.cards] == [
        ("存在感", 110, [2, 4]),
        ("ファーストステップ", 100, [4, 4]),
        ("祝福", 110, [6, 4]),
        ("コール＆レスポンス", 150, [8, 4]),
    ]


def test_shop_offers_fails_closed_on_missing_or_ambiguous_prices():
    from gk.agent.scene import El

    tile = El("tile", (0.5148, 0.376, 0.1833, 0.1), "祝福", "", False, "card")
    in_art = El("text", (0.5111, 0.374, 0.0833, 0.0323), "40")

    # Only an in-card art number and no price below the tile -> fail closed.
    with pytest.raises(ValueError, match="missing or ambiguous price"):
        sr._offers(View([tile, in_art], 1.0))

    # Two competing text prices below the tile -> fail closed.
    with pytest.raises(ValueError, match="missing or ambiguous price"):
        sr._offers(View([
            tile,
            El("text", (0.54, 0.482, 0.05, 0.025), "110"),
            El("text", (0.61, 0.482, 0.05, 0.025), "77"),
        ], 1.0))

    # Two competing button prices below the tile -> fail closed.
    with pytest.raises(ValueError, match="missing or ambiguous price"):
        sr._offers(View([
            tile,
            El("button", (0.54, 0.482, 0.05, 0.025), "110", "secondary"),
            El("button", (0.61, 0.482, 0.05, 0.025), "77", "secondary"),
        ], 1.0))

    # Non-icon button in the price strip alongside numeric text -> fail closed.
    with pytest.raises(ValueError, match="missing or ambiguous price"):
        sr._offers(View([
            tile,
            El("button", (0.53, 0.482, 0.06, 0.025), "確認", "secondary"),
            El("text", (0.60, 0.482, 0.06, 0.025), "110"),
        ], 1.0))

    # Separated P icon button + single text price -> allowed; two text prices -> fail closed.
    p_btn = El("button", (0.53, 0.482, 0.04, 0.025), "P", "secondary")
    cards, _ = sr._offers(View([tile, p_btn, El("text", (0.59, 0.482, 0.06, 0.025), "110")], 1.0))
    assert [(c.name, c.price) for c in cards] == [("祝福", 110)]
    with pytest.raises(ValueError, match="missing or ambiguous price"):
        sr._offers(View([
            tile,
            p_btn,
            El("text", (0.57, 0.482, 0.05, 0.025), "110"),
            El("text", (0.63, 0.482, 0.05, 0.025), "77"),
        ], 1.0))
