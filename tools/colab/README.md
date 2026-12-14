# Colab GPU Training Pipelines (`tools/colab/`)

Offline dataset exporters and self-contained Google Colab GPU notebooks (A100 / L4 / T4) for training:

1. **`q_v3` Distilled Battle Policy** (`export_exam_dataset.py` + `train_q_v3.ipynb`) — paired-Q advantage MLP directly loadable by `crates/gk-exam/src/distill.rs`.
2. **Produce-Level Value Network** (`export_produce_dataset.py` + `train_produce_value.ipynb`) — compact MLP predicting final Produce `評価値` for **unbiased control-variate variance reduction** in `crates/gk-produce/src/sim/terminal.rs`.

> **Scope:** Colab is used strictly for offline neural-network GPU training. Do not use Colab for parameter sweeps or live-game offloading.

---

## Pipeline 1 — `q_v3` Distilled Battle Policy

### 1. Export Search-Labeled Battle Dataset Locally

From the repository root (with `GK_DATA=/media/gakumas/data`):

```bash
cd server
GK_DATA=/media/gakumas/data \
  UV_PROJECT_ENVIRONMENT=$PWD/.venv \
  PYTHONPATH="$PWD" \
  uv run --offline --no-sync python ../tools/colab/export_exam_dataset.py \
    --out /tmp/exam_q_v3_data.npz \
    --games 2000 \
    --worlds 16 \
    --sample 0.25 \
    --rollout /media/gakumas/data/models/q_v2.npz
```

To convert an existing `tools/exam/distill.py --save-data` JSON dump instead:

```bash
python tools/colab/export_exam_dataset.py \
  --from-distill-json /path/to/raw_dec.json \
  --out /tmp/exam_q_v3_data.npz
```

To generate a tiny synthetic dataset for a quick smoke test:

```bash
python tools/colab/export_exam_dataset.py --synthetic 64 --out /tmp/exam_q_v3_synth.npz
```

**Schema alignment (`crates/gk-exam/src/distill.rs`):**
- `N_DENSE = 82` dense features (`AHEAD = 8`, `15` resources, `3` interactions, `13` turn buffs in `LEARNED_TBUFFS`, `10 × 2` pct buffs, `5` stance one-hot slots).
- `3` card zones summed per zone: `(deck, hand, discard + held)`.

### 2. Train on Google Colab GPU

1. Upload `tools/colab/train_q_v3.ipynb` to Google Colab and select a GPU runtime (**L4**, **A100**, or **T4**).
2. Upload `/tmp/exam_q_v3_data.npz` to `/content/exam_q_v3_data.npz` (or mount Google Drive and update `DATA_PATH`).
3. Configure hyperparameters in cell 3:
   - `H1 = 128, H2 = 64` (default; hits `distill.rs`'s AVX2+FMA `fast_128_64` kernel) or `H1 = 64, H2 = 32` for a smaller model.
   - `EMB_DIM = 32` (or `16`).
   - `RANK_LOSS_WEIGHT = 0.25` combines group-centered MSE with listwise softmax cross-entropy on sibling actions.
   - `ENABLE_QAT = True` optionally enables Quantization-Aware Training and exports an `int8` weight sidecar (`q_v3_int8.npz`) alongside the `distill.rs`-compatible `f32` model.
4. Run all cells. The notebook logs per-epoch validation MSE, $R^2$, **top-1 action agreement**, and **mean Q-regret**, then runs a pure-NumPy parity check mirroring `distill.rs`'s folded inference.

### 3. Deploy Exported Model Locally

Download `q_v3.npz` (and optionally `q_v3.json`) from `/content/out_q_v3/` and place them under `/media/gakumas/data/models/`:

```bash
cp ~/Downloads/q_v3.npz /media/gakumas/data/models/q_v3.npz
```

> **Important:** `distill.rs::from_npz_bytes` requires an **uncompressed** `.npz` archive (`np.savez`, `ZIP_STORED`). Both `train_q_v3.ipynb` and `export_exam_dataset.py::write_distill_model_npz` enforce and verify `ZIP_STORED`.

Verify locally with `produce_sim` before promoting:

```bash
./target/release/produce_sim --model /media/gakumas/data/models/q_v3.npz --runs 32
```

---

## Pipeline 2 — Produce Value Network (`produce_value.json`)

### 1. Generate & Export Produce Trajectories Locally

First, generate full-horizon Produce trajectories with `produce_sim --dump`:

```bash
./target/release/produce_sim \
  --model /media/gakumas/data/models/q_v2.npz \
  --runs 500 \
  --dump /tmp/produce_runs.jsonl
```

Then pack weekly snapshots `(week, stats, growth_pct, stamina, max_stamina, p_points, deck, drinks, items, custom_slots, triggers, midterm_result) -> final_evaluation` into a compact `.npz`:

```bash
python tools/colab/export_produce_dataset.py \
  --sim-dump /tmp/produce_runs.jsonl \
  --out /tmp/produce_trajectories.npz
```

You can also include completed live runs (`--live-runs-dir /media/gakumas/data/produce/runs`) or pre-formatted trajectory JSONL (`--trajectory-jsonl ...`).

### 2. Train on Google Colab GPU

1. Upload `tools/colab/train_produce_value.ipynb` and `/tmp/produce_trajectories.npz` to Google Colab.
2. Run all cells. The notebook:
   - Splits train/val strictly by `run_id` (zero temporal leakage across weeks of the same run).
   - Trains a compact MLP over the 32 dense features + sum-pooled `deck` / `drinks` / `items` embeddings.
   - Reports overall and per-week-bucket held-out $R^2$, RMSE, optimal control-variate coefficient $\beta^*$, and projected **unbiased control-variate variance-reduction factor** $\text{VRF} = 1 / (1 - R^2)$.
   - Verifies pure-NumPy parity and exports `/content/out_produce_value/produce_value.json`.

### 3. Deploy & `terminal.rs` Schema

Place `produce_value.json` under `/media/gakumas/data/models/`:

```bash
cp ~/Downloads/produce_value.json /media/gakumas/data/models/produce_value.json
```

**`produce_value.json` schema for `crates/gk-produce/src/sim/terminal.rs`:**
- `schema_version`: `1`, `model_kind`: `"produce_value_mlp"`
- `n_dense`: `32`, `feature_names`: exact 32-element list matching `export_produce_dataset.py::PRODUCE_DENSE_FEATURES`
- Entity embeddings (row 0 = `"?"` unknown):
  - `card_names`, `card_emb_dim`, `card_emb` (flattened row-major `[n_cards * card_emb_dim]`)
  - `drink_names`, `drink_emb_dim`, `drink_emb`
  - `item_names`, `item_emb_dim`, `item_emb`
- MLP weights (row-major `f32`): `h1`, `h2`, `w1` (`[(32 + d_c + d_d + d_i) * h1]`), `b1`, `w2` (`[h1 * h2]`), `b2`, `w3` (`[h2]`), `b3` (scalar)
- Standardization: `mu` (`[32]`), `sd` (`[32]`), `ymu` (scalar), `ysd` (scalar)
- `metrics`: held-out `val_r2`, `val_rmse`, `beta_star`, `projected_vrf`, and per-week breakdown.

---

## Verification Tests

Run the local test suite from `server/`:

```bash
cd server
GK_DATA=/media/gakumas/data \
  GK_PY_SO=../target/release/libgk_py.so \
  UV_PROJECT_ENVIRONMENT=$PWD/.venv \
  PYTHONPATH="$PWD" \
  uv run --offline --no-sync --with pytest --with httpx -- \
  python -m pytest -q ../tools/colab/test_colab_tools.py
```
