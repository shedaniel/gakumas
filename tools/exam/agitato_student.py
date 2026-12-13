"""Train and audit an offline Agitato move ranker against 128-rollout search."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
ACTION = 15  # remaining columns are shared context
SCHEMA = "agitato-move-v1"


def build(out):
    from agitato_offer_check import inputs

    deps = ROOT / "target/release/deps"
    cmd = ["rustc", "--edition=2021", "-O", "-C", "codegen-units=1", "-L", f"dependency={deps}"]
    for lib in ("gk_produce", "gk_exam", "serde_json"):
        path, = deps.glob(f"lib{lib}-*.rlib")
        cmd.extend(["--extern", f"{lib}={path}"])
    subprocess.run([*cmd, Path(__file__).with_suffix(".rs"), "-o", out / "student"], check=True)
    with (out / "spec").open("x") as f:
        json.dump(inputs(), f, ensure_ascii=False)


def simulate(out, split, seed, count, filename, *extra):
    with (out / "spec").open() as spec, (out / filename).open("x") as dest:
        subprocess.run([out / "student", str(seed), str(count), split, *extra],
                       cwd=ROOT, stdin=spec, stdout=dest, check=True)


def read(path):
    return list(map(json.loads, path.read_text().splitlines()))


def check(runs, split):
    ids = (0, 1, 3) if split == "train" else (2, 4)
    seeds = [r["seed"] for r in runs]
    if not runs or len(set(seeds)) != len(seeds):
        raise ValueError("empty split or duplicate deal")
    for i, r in enumerate(runs):
        if r["deck"] != ids[i % len(ids)] or not r["rows"]:
            raise ValueError("unexpected deck or empty final")
        for row in r["rows"]:
            n = len(row["names"])
            x = np.asarray(row["x"])
            if (n < 2 or not 0 <= row["y"] < n or x.shape != (n, 23)
                    or not np.isfinite(x).all() or not (x[:, ACTION:] == x[0, ACTION:]).all()):
                raise ValueError("invalid move features or label")
    return set(seeds)


def softmax(z, start, group):
    exp = np.exp(z - np.maximum.reduceat(z, start)[group])
    return exp / np.add.reduceat(exp, start)[group]


def fit(runs):
    seeds = check(runs, "train")
    rows = [row for run in runs for row in run["rows"]]
    sizes = np.array([len(row["x"]) for row in rows])
    start = sizes.cumsum() - sizes
    group = np.repeat(np.arange(len(rows)), sizes)
    y = np.zeros(len(group))
    y[start + [row["y"] for row in rows]] = 1
    names = [name for row in rows for name in row["names"]]
    vocab = sorted(set(names))
    x = np.concatenate([row["x"] for row in rows])
    q = x[:, 0]
    # Positive inverse temperature changes confidence only. Fit on training choices.
    lo, hi = 0., 100.
    for _ in range(50):
        mid = (lo + hi) / 2
        if (softmax(mid*q, start, group) - y) @ q > 0:
            hi = mid
        else:
            lo = mid

    # A context-dependent coefficient for each action feature and action name.
    a = x[:, :ACTION]
    scale = a.std(axis=0).clip(min=.1)
    hot = np.eye(len(vocab))[[vocab.index(n) for n in names]]
    action = np.column_stack([a / scale, hot])
    ctx = x[:, ACTION:]
    mu, sd = ctx.mean(axis=0), ctx.std(axis=0).clip(min=.25)
    context = np.column_stack([np.ones(len(q)), (ctx - mu) / sd])
    design = (action[:, :, None] * context[:, None, :]).reshape(len(q), -1)
    # Regularized conditional logistic regression, fixed Adam schedule.
    w = np.zeros(design.shape[1])
    m, v = np.zeros_like(w), np.zeros_like(w)
    for t in range(1, 301):
        p = softmax(design @ w, start, group)
        g = design.T @ (p-y) + 10*w
        m = .9*m + .1*g
        v = .999*v + .001*g*g
        w -= .035 * (m / (1-.9**t)) / (np.sqrt(v / (1-.999**t)) + 1e-8)

    # Fold both standardizations for portable inference.
    weights = w.reshape(action.shape[1], -1).copy()
    weights[:ACTION] /= scale[:, None]
    weights[:, 1:] /= sd
    weights[:, 0] -= weights[:, 1:] @ mu
    np.testing.assert_allclose((design @ w), logits(rows, vocab, weights), atol=1e-9)
    return dict(schema=SCHEMA, train_seeds=sorted(seeds), temperature_inverse=mid,
                names=vocab, weights=weights.tolist())


def logits(rows, vocab, weights):
    scores = []
    lookup = dict(zip(vocab, weights[ACTION:], strict=True))
    for row in rows:
        x = np.asarray(row["x"])
        context = np.r_[1., x[0, ACTION:]]
        values = x[:, :ACTION] @ (weights[:ACTION] @ context)
        for i, name in enumerate(row["names"]):
            if name in lookup:
                values[i] += lookup[name] @ context
        scores.extend(values)
    return np.asarray(scores)


def calibration(probs, rows):
    top, reciprocal, confidence, loss, brier = [], [], [], [], []
    for p, row in zip(probs, rows, strict=True):
        y = row["y"]
        rank = np.argsort(-p, kind="stable").tolist().index(y) + 1
        top.append(rank == 1)
        reciprocal.append(1/rank)
        confidence.append(max(p))
        loss.append(-np.log(max(p[y], 1e-300)))
        brier.append(p @ p - 2*p[y] + 1)
    print("moves", len(top), "top1 MRR confidence NLL Brier",
          np.round([np.mean(x) for x in (top, reciprocal, confidence, loss, brier)], 4))
    bins = np.minimum(4, (np.array(confidence)*5).astype(int))
    for i in sorted(set(bins)):
        mask = bins == i
        print(f"  {i/5:.1f}–{(i+1)/5:.1f}", mask.sum(),
              "predicted / observed", round(np.mean(np.array(confidence)[mask]), 3),
              round(np.mean(np.array(top)[mask]), 3))
    return np.asarray(top, dtype=float)


def interval(deltas):
    d = np.asarray(deltas)
    avg = np.mean(d)
    radius = 1.96 * d.std(ddof=1) / np.sqrt(len(d))
    return np.round([avg, avg-radius, avg+radius], 2)


def holdout(out, model):
    if model["schema"] != SCHEMA:
        raise ValueError("wrong feature schema")
    test = read(out / "test")
    if check(test, "test") & set(model["train_seeds"]):
        raise ValueError("test deals overlap training")
    if len(test) < 2:
        raise ValueError("need at least two test runs")
    return test


def report(out, model):
    test = holdout(out, model)
    rows = [row for run in test for row in run["rows"]]
    scores = logits(rows, model["names"], np.array(model["weights"]))
    sizes = np.array([len(row["x"]) for row in rows])
    start = sizes.cumsum() - sizes
    group = np.repeat(np.arange(len(rows)), sizes)
    q = np.concatenate([row["x"] for row in rows])[:, 0]
    hits = []
    for label, z in [("q_v2", q * model["temperature_inverse"]), ("student", scores)]:
        print(label)
        hits.append(calibration(np.split(softmax(z, start, group), start[1:]), rows))
    diffs = np.split(hits[1]-hits[0], np.cumsum([len(r["rows"]) for r in test])[:-1])
    print("paired top1 pp, equal weight per final", interval([100*d.mean() for d in diffs]))
    print("mean search us/decision", round(np.mean([r["teacher_ns"] for r in rows])/1000, 2))

    # Verify every held-out Rust logit without passing any labels to the executable.
    payload = "".join(json.dumps([r["names"], r["x"]])+"\n" for r in rows)
    raw = subprocess.check_output([out / "student", "verify", out / "model.json"],
                                  input=payload, text=True)
    np.testing.assert_allclose(np.concatenate(list(map(json.loads, raw.splitlines()))),
                               scores, rtol=1e-10, atol=1e-9)
    played = read(out / "played")
    for expected, got in zip(test, played, strict=True):
        if any(expected[key] != got[key] for key in ("seed", "deck")):
            raise ValueError("unmatched replay")
    play_stats(played, test)


def play_stats(played, test=None):
    t = np.array([r["score"] for r in test]) if test else None
    fast = np.array([r["fast"] for r in played])
    q, student = [np.array([r[key]["score"] for r in played]) for key in ("q", "student")]
    print("mean official q_v2 us/final", round(np.mean([r["fast_ns"] for r in played])/1000, 2))
    for key in ("q", "student"):
        us = np.concatenate([r[key]["ns"] for r in played])/1000
        print(key, "mean/median/p95 us/decision", np.round([us.mean(), *np.percentile(us, [50, 95])], 2))
    decks = np.array([r["deck"] for r in played])
    for deck in [None, *sorted(set(decks))]:
        mask = decks == deck if deck else np.ones_like(decks, dtype=bool)
        labels = "official / hidden q / student" + (" / teacher" if test else "")
        print("deck", deck, "n", mask.sum(), labels, "means",
              [round(x[mask].mean()) for x in (fast, q, student, t) if x is not None])
        if mask.sum() > 1:
            for label, baseline in [("official", fast), ("hidden q", q), ("teacher", t)]:
                if baseline is None:
                    continue
                print("  vs", label, "mean and paired 95% interval", interval((student-baseline)[mask]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["build", "generate", "fit", "evaluate", "report", "confirm"])
    p.add_argument("out", type=Path)
    p.add_argument("--train", type=int, default=192)
    p.add_argument("--test", type=int, default=64)
    p.add_argument("--seed", type=int, default=56100000)
    args = p.parse_args()
    out = args.out.resolve()
    if not 0 <= args.seed < 2**64 - 1000000:
        p.error("invalid seed")
    if args.mode == "build":
        build(out)
    elif args.mode == "generate":
        if not (3 <= args.train <= 100000 and 2 <= args.test <= 100000):
            p.error("invalid seed or sample counts")
        simulate(out, "train", args.seed, args.train, "train")
        simulate(out, "test", args.seed+100000, args.test, "test")
    elif args.mode == "fit":
        runs = read(out / "train")
        model = fit(runs)
        print(len(runs), "training finals", sum(len(r["rows"]) for r in runs), "moves")
        with (out / "model.json").open("x") as f:
            json.dump(model, f, ensure_ascii=False, allow_nan=False)
    else:
        model = json.loads((out / "model.json").read_text())
        if args.mode == "confirm":
            test = holdout(out, model) if (out / "test").exists() else []
            start = args.seed + 300000
            used = set(model["train_seeds"]) | {r["seed"] for r in test}
            if used.intersection(range(start, start+256)):
                raise ValueError("confirmation overlaps earlier deals")
            simulate(out, "test", start, 256, "confirm", out / "model.json")
            return play_stats(read(out / "confirm"))
        if args.mode == "evaluate":
            test = holdout(out, model)
            simulate(out, "test", test[0]["seed"], len(test), "played", out / "model.json")
        report(out, model)


if __name__ == "__main__":
    main()
