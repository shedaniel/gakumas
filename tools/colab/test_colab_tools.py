"""Tests for `tools/colab/` notebooks, dataset exporters, and Rust schema parity."""
from __future__ import annotations

import ast
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

COLAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = COLAB_DIR.parents[1]
DISTILL_RS = REPO_ROOT / "crates" / "gk-exam" / "src" / "distill.rs"
TERMINAL_RS = REPO_ROOT / "crates" / "gk-produce" / "src" / "sim" / "terminal.rs"

if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

import export_exam_dataset as exam_exp  # noqa: E402
import export_produce_dataset as prod_exp  # noqa: E402


# ─────────────────────────── Notebook validation ───────────────────────────


@pytest.mark.parametrize("nb_name", ["train_q_v3.ipynb", "train_produce_value.ipynb"])
def test_notebook_valid_nbformat_and_python_syntax(nb_name: str) -> None:
    nb_path = COLAB_DIR / nb_name
    assert nb_path.exists(), f"Missing notebook: {nb_path}"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))

    assert nb.get("nbformat") == 4
    assert isinstance(nb.get("nbformat_minor"), int) and nb["nbformat_minor"] >= 0
    assert isinstance(nb.get("metadata"), dict)
    cells = nb.get("cells")
    assert isinstance(cells, list) and len(cells) >= 4

    code_cells = 0
    for idx, cell in enumerate(cells):
        ctype = cell.get("cell_type")
        assert ctype in ("markdown", "code", "raw"), f"{nb_name} cell {idx} invalid type {ctype}"
        assert isinstance(cell.get("metadata"), dict)
        src = cell.get("source")
        assert isinstance(src, list) and all(isinstance(line, str) for line in src)
        if ctype == "code":
            code_cells += 1
            assert "execution_count" in cell
            # Strip Jupyter magics / shell escapes before syntax-checking
            cleaned = "\n".join(
                line for line in "".join(src).splitlines() if not line.lstrip().startswith(("%", "!"))
            )
            ast.parse(cleaned, filename=f"{nb_name}:cell_{idx}")
    assert code_cells >= 4


def test_q_v3_notebook_references_expected_schema_and_options() -> None:
    text = (COLAB_DIR / "train_q_v3.ipynb").read_text(encoding="utf-8")
    for token in ("N_DENSE = 82", "q_v3", "ZIP_STORED", "ENABLE_QAT", "qmode", "val_top1"):
        assert token in text, f"Expected token `{token}` in train_q_v3.ipynb"


def test_produce_value_notebook_references_control_variates_and_vrf() -> None:
    text = (COLAB_DIR / "train_produce_value.ipynb").read_text(encoding="utf-8")
    for token in ("produce_value", "projected_vrf", "1.0 / (1.0 - r2_clamped)", "beta_star", "terminal.rs"):
        assert token in text, f"Expected token `{token}` in train_produce_value.ipynb"


# ─────────────────────────── Rust schema parity ───────────────────────────


def test_exam_schema_matches_distill_rs_and_learned_py() -> None:
    rs = DISTILL_RS.read_text(encoding="utf-8")

    # 1. N_DENSE == 82
    m_dense = re.search(r"pub const N_DENSE:\s*usize\s*=\s*(\d+);", rs)
    assert m_dense is not None, "Could not parse N_DENSE from distill.rs"
    rust_n_dense = int(m_dense.group(1))
    assert rust_n_dense == 82
    assert exam_exp.N_DENSE == rust_n_dense

    # 2. LEARNED_TBUFFS has 13 entries
    m_tb = re.search(r"const LEARNED_TBUFFS:\s*\[TurnBuff;\s*(\d+)\]\s*=\s*\[(.*?)\];", rs, re.S)
    assert m_tb is not None, "Could not parse LEARNED_TBUFFS from distill.rs"
    rust_tb_len = int(m_tb.group(1))
    rust_tb_items = re.findall(r"TurnBuff::(\w+)", m_tb.group(2))
    assert rust_tb_len == 13
    assert len(rust_tb_items) == 13
    assert len(exam_exp.LEARNED_TBUFFS) == 13

    # 3. Verify against server/gk/exam/learned.py
    from gk.exam import learned

    assert len(learned.TBUFFS) == 13
    assert tuple(learned.TBUFFS) == exam_exp.LEARNED_TBUFFS
    assert learned.AHEAD == exam_exp.AHEAD == 8
    assert tuple(learned.RES) == exam_exp.RES_FEATURES
    assert tuple(learned.PCTS) == exam_exp.PCT_FEATURES
    assert tuple(learned.STANCES) == exam_exp.STANCE_FEATURES

    # 4. Verify all .npz keys exist in distill.rs
    for key in exam_exp.DISTILL_NPZ_KEYS:
        assert f'"{key}.npy"' in rs, f"Key `{key}.npy` not found in distill.rs"

    # 5. Verify DistillWeightsJson fields exist in distill.rs
    m_json = re.search(r"pub struct DistillWeightsJson\s*\{(.*?)\}", rs, re.S)
    assert m_json is not None
    struct_body = m_json.group(1)
    for field in exam_exp.DISTILL_JSON_KEYS:
        assert re.search(rf"\bpub\s+{re.escape(field)}\s*:", struct_body), (
            f"Field `{field}` missing from DistillWeightsJson"
        )


def test_produce_schema_aligns_with_terminal_rs() -> None:
    rs = TERMINAL_RS.read_text(encoding="utf-8")
    m_req = re.search(r"pub struct Request\s*\{(.*?)\}", rs, re.S)
    assert m_req is not None
    req_body = m_req.group(1)
    for field in (
        "week",
        "stats",
        "growth_pct",
        "stamina",
        "max_stamina",
        "p_points",
        "deck",
        "drinks",
        "items",
        "custom_slots",
        "triggers",
        "midterm_score",
        "midterm_rank",
    ):
        assert re.search(rf"\b{re.escape(field)}\s*:", req_body), f"Field `{field}` missing from terminal.rs::Request"


# ─────────────────────────── Synthetic dry-runs ───────────────────────────


def test_exam_exporter_synthetic_dry_run(tmp_path: Path) -> None:
    out_path = tmp_path / "exam_synth.npz"
    exam_exp.main(["--synthetic", "24", "--seed0", "7", "--out", str(out_path)])
    assert out_path.exists()

    z = np.load(out_path, allow_pickle=False)
    assert z["X"].shape[1] == 82
    assert z["X"].dtype == np.float32
    assert z["zone_counts"].shape == (len(z["X"]), 3)
    assert int(z["zone_counts"].sum()) == len(z["zone_ids"])
    assert z["Y"].shape == (len(z["X"]),)
    assert z["groups"].shape == (len(z["X"]),)
    assert z["names"][0] == "?"

    # Each decision group's advantages sum to ~0
    for g in np.unique(z["groups"]):
        mask = z["groups"] == g
        assert abs(float(z["Y"][mask].sum())) < 1e-4
        assert int(z["is_best"][mask].sum()) == 1


def test_distill_model_npz_and_json_writer_roundtrip(tmp_path: Path) -> None:
    rng = np.random.default_rng(123)
    names = ["?", "アピールの基本", "ポーズの基本", "魅惑の視線+", "国民的アイドル+"]
    nv, emb_dim, h1, h2 = len(names), 16, 128, 64
    nin = exam_exp.N_DENSE + 3 * emb_dim

    kwargs = dict(
        names=names,
        emb=rng.normal(0, 0.1, (nv, emb_dim)).astype(np.float32),
        w1=rng.normal(0, 0.1, (nin, h1)).astype(np.float32),
        b1=np.zeros(h1, dtype=np.float32),
        w2=rng.normal(0, 0.1, (h1, h2)).astype(np.float32),
        b2=np.zeros(h2, dtype=np.float32),
        w3=rng.normal(0, 0.1, (h2, 1)).astype(np.float32),
        b3=np.array([0.05], dtype=np.float32),
        mu=np.zeros(exam_exp.N_DENSE, dtype=np.float32),
        sd=np.ones(exam_exp.N_DENSE, dtype=np.float32),
        ymu=0.0,
        ysd=1.0,
        qmode=True,
    )

    npz_path = exam_exp.write_distill_model_npz(tmp_path / "q_v3_test.npz", **kwargs)
    json_path = exam_exp.write_distill_model_json(tmp_path / "q_v3_test.json", **kwargs)

    # 1. Uncompressed ZIP_STORED check
    with zipfile.ZipFile(npz_path, "r") as zf:
        infos = zf.infolist()
        assert len(infos) == len(exam_exp.DISTILL_NPZ_KEYS)
        assert all(i.compress_type == zipfile.ZIP_STORED for i in infos)

    # 2. JSON schema check
    j = json.loads(json_path.read_text(encoding="utf-8"))
    assert set(j.keys()) == set(exam_exp.DISTILL_JSON_KEYS)
    assert j["emb_dim"] == emb_dim
    assert j["qmode"] is True
    assert len(j["w3"]) == h2

    # 3. Python learned.Model.load check
    from gk.exam import learned

    py_model = learned.Model.load(npz_path)
    assert len(py_model.vocab.names) == nv
    assert "qmode" in py_model.p

    # 4. Native Rust distill.rs round-trip via gk_py.PyDistillModel (if available)
    from gk.exam import _rust

    native = _rust.load()
    if native is not None and hasattr(native, "PyDistillModel"):
        m_npz = native.PyDistillModel.load(str(npz_path))
        m_json = native.PyDistillModel.load(str(json_path))
        assert m_npz is not None and m_json is not None


def test_produce_exporter_synthetic_and_sim_dump_dry_run(tmp_path: Path) -> None:
    out_path = tmp_path / "produce_synth.npz"
    prod_exp.main(["--synthetic", "8", "--seed", "11", "--out", str(out_path)])
    assert out_path.exists()

    z = np.load(out_path, allow_pickle=False)
    assert z["X"].shape[1] == prod_exp.N_PRODUCE_DENSE == 32
    assert z["X"].dtype == np.float32
    assert len(z["Y"]) == len(z["X"])
    assert len(np.unique(z["run_ids"])) == 8
    assert int(z["card_counts"].sum()) == len(z["card_ids"])
    assert int(z["drink_counts"].sum()) == len(z["drink_ids"])
    assert int(z["item_counts"].sum()) == len(z["item_ids"])

    # Also test ProduceRunResult (--sim-dump) ingestion
    sim_dump = tmp_path / "sim_dump.jsonl"
    fake_run = {
        "seed": 42,
        "idol": "葛城リーリヤ【Agitato】",
        "eval_score": 15200,
        "midterm_score": 26000,
        "midterm_rank": 1,
        "failed_week": None,
        "custom_count": 1,
        "final_deck": ["アピールの基本", "魅惑の視線+"],
        "acquisitions": [{"week": 0, "card": "アピールの基本"}, {"week": 2, "card": "魅惑の視線+"}],
        "trace": [
            {"week": 1, "action": "Voレッスン", "detail": "", "stats": [200, 150, 100], "stamina": 32, "max_stamina": 40, "p_points": 120, "deck_size": 1, "drinks": []},
            {"week": 11, "action": "授業", "detail": "", "stats": [800, 650, 420], "stamina": 28, "max_stamina": 40, "p_points": 210, "deck_size": 2, "drinks": ["センブリソーダ"]},
        ],
    }
    sim_dump.write_text(json.dumps(fake_run, ensure_ascii=False) + "\n", encoding="utf-8")
    dump_out = tmp_path / "produce_from_dump.npz"
    prod_exp.main(["--sim-dump", str(sim_dump), "--out", str(dump_out)])
    zd = np.load(dump_out, allow_pickle=False)
    assert zd["X"].shape == (2, 32)
    assert float(zd["Y"][0]) == pytest.approx(15200.0)
    # Week 11 snapshot must include midterm_score_k = 26.0 and midterm_rank = 1.0
    assert float(zd["X"][1, 30]) == pytest.approx(26.0)
    assert float(zd["X"][1, 31]) == pytest.approx(1.0)


def test_produce_value_json_writer_and_vrf_formula(tmp_path: Path) -> None:
    rng = np.random.default_rng(99)
    cd, dd, idim, h1, h2 = 16, 8, 8, 64, 32
    nin = prod_exp.N_PRODUCE_DENSE + cd + dd + idim
    r2 = 0.75
    vrf = 1.0 / (1.0 - r2)
    assert vrf == pytest.approx(4.0)

    out_json = prod_exp.write_produce_value_json(
        tmp_path / "produce_value.json",
        card_names=["?", "アピールの基本"],
        card_emb=rng.normal(0, 0.1, (2, cd)).astype(np.float32),
        drink_names=["?", "センブリソーダ"],
        drink_emb=rng.normal(0, 0.1, (2, dd)).astype(np.float32),
        item_names=["?", "はつぼしメダル（橙）"],
        item_emb=rng.normal(0, 0.1, (2, idim)).astype(np.float32),
        w1=rng.normal(0, 0.1, (nin, h1)).astype(np.float32),
        b1=np.zeros(h1, dtype=np.float32),
        w2=rng.normal(0, 0.1, (h1, h2)).astype(np.float32),
        b2=np.zeros(h2, dtype=np.float32),
        w3=rng.normal(0, 0.1, (h2,)).astype(np.float32),
        b3=0.0,
        mu=np.zeros(prod_exp.N_PRODUCE_DENSE, dtype=np.float32),
        sd=np.ones(prod_exp.N_PRODUCE_DENSE, dtype=np.float32),
        ymu=14000.0,
        ysd=1500.0,
        metrics={"val_r2": r2, "projected_vrf": vrf},
    )
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    for key in prod_exp.PRODUCE_VALUE_JSON_KEYS:
        assert key in loaded, f"Missing key `{key}` in produce_value.json"
    assert loaded["metrics"]["projected_vrf"] == pytest.approx(4.0)
