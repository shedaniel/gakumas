"""Pick a card to play: Rust-backed Monte-Carlo search (`gk_py`) over random draws.

    stats = evaluate(state, budget=2.0)              # action → (mean final score, rollouts)
    stats = evaluate(state, 2.0, target=80000)       # action → (mean, rollouts, P(final ≥ target))
    rows = evaluate_spread(state, 2.0)               # action → {mean, rollouts, p10, p50, p90, sd, se}
    proj = projection(rows, action, state.turn)       # per future turn end: score p10/p25/p50/p75/p90
    a = choose(state, budget=2.0)                     # card instance id or sim.REST
    stats.choices[a]                                  # its best answer to the play's choice points (sim.choose)
    rows = evaluate_choices(state, a, 1.0)            # every answer raced, 1 s each: [(keys, mean, n, value)]

Solvers (`SOLVERS`, `solver=`; `DEFAULT` is `"race"`):
- `"race"`: CRN racing in Rust (`gk_py.PyExam.evaluate`) with tuned heuristic or distilled `q*.npz` rollouts.
- `"beam"`: multi-turn beam search in Rust (`gk_py.PyExam.beam_evaluate`) for known-deal positions.
- `"nested2"`: true non-clairvoyant nested root 2-ply expectimax in Rust (`gk_py.PyExam.nested2_evaluate`).
Research prototypes (`"mcts"`, `"sh"`) live in `gk.exam.research`.
"""
from __future__ import annotations

import functools
import math
import os
import random
from pathlib import Path

from . import _rust
from .sim import REST, State, choice_points, legal_actions

RACE_Z = 2.5
DEFAULT = "race"
SOLVERS = ("race", "beam", "nested2")
OBJECTIVES = {"mean": None, "target": None, "upside": 0.9, "safe": 0.1, "lesson": None}
MAX_VARIANTS = 24
WORKERS: int | None = None

_RUST_WEIGHTS = frozenset(("", "センス", "センス-timed", "ロジック", "アノマリー",
                           "sense", "sense-timed", "logic", "anomaly"))
_RUST_ENDGAME_KEYS = frozenset(("endgame", "endgame_turns", "endgame_worlds", "endgame_node_limit"))
_RUST_RACE_KEYS = frozenset(("eps", "z", "zf", "min_rounds", "elim0", "depth", "expand",
                             "only", "weights", "model", "horizon", "tuned",
                             "intra_turn_expand")) | _RUST_ENDGAME_KEYS
_RUST_BEAM_KEYS = frozenset(("width", "depth", "worlds", "expand", "only", "weights",
                             "model", "rollout_depth", "mode")) | _RUST_ENDGAME_KEYS
_RUST_NESTED2_KEYS = frozenset(("worlds", "rollouts", "leaf_rollouts", "stage1",
                                "stage1_rollouts", "topk", "top_k", "stage1_z",
                                "expand", "only", "weights", "model", "rollout_depth")) | _RUST_ENDGAME_KEYS
_RUST_BEAM_MODES = frozenset(("auto", "pimc", "world", "worlds", "shared", "coupled"))


def plan_of(s: State) -> str:
    plans = [c.plan for c in s.cards if c.plan and c.plan != "フリー"]
    return max(set(plans), key=plans.count) if plans else ""


def weights_for(s: State) -> str:
    """Return the plan name used to select Rust `PlanWeights` for `s`."""
    return plan_of(s)


def _plan_arg(w: str | dict | None) -> str | None:
    if isinstance(w, str):
        return w
    return None


def value(s: State, w: str | dict | None = None) -> float:
    """Evaluate `s` with the Rust rollout heuristic (`gk_py.PyExam.heuristic_value`)."""
    exam = _rust.state_to_exam(s, seed=0)
    return float(exam.heuristic_value(_plan_arg(w)))


def greedy(s: State, rng: random.Random | None = None, eps: float = 0.0) -> int:
    """One-step greedy action on `value`, ε-random, executed in Rust."""
    r = rng or random.Random()
    exam = _rust.state_to_exam(s, seed=0)
    return int(exam.greedy_action(seed=r.getrandbits(64), eps=float(eps)))


def playout(s: State, rng: random.Random | None = None, w: str | dict | None = None,
            eps: float = 0.0, trace: list | None = None, depth: int = 1,
            policy_path: str | Path | None = None) -> int:
    """Finish the exam from `s` in Rust with the distilled policy (when available) or one-step heuristic greedy.

    Returns the final score; when `trace` is given, appends the score after each turn end.
    """
    r = rng or random.Random()
    exam = _rust.state_to_exam(s, seed=0)
    model = _rust.resolve_policy_model(
        policy_path,
        plan=plan_of(s),
        budget=None,
        prefer_heuristic=_prefer_heuristic(s, exam),
    )
    sc, tr = exam.playout(
        seed=r.getrandbits(64),
        model=model,
        eps=float(eps),
        depth=max(1, int(depth)),
        collect_trace=trace is not None,
        plan_weights=_plan_arg(w),
    )
    if trace is not None:
        trace.extend(tr)
    return int(round(sc))


def variants(s: State, a: int) -> list[tuple]:
    """The ways to answer the choice points playing `a` meets (`sim.choice_points`), each a tuple of option
    keys to force: every option of the first point, and of each later one while that keeps the count within
    MAX_VARIANTS (past it the later points are left to the rollout's uniform draw). [()] when it meets none."""
    frontier: list[tuple] = [()]
    for _ in range(4):
        nxt, grew = [], False
        for p in frontier:
            pts = choice_points(s, a, p)
            if len(pts) > len(p):
                nxt.append([p + (k,) for k in pts[len(p)][1]])
                grew = True
            else:
                nxt.append([p])
        n = sum(len(x) for x in nxt)
        if not grew or (n > MAX_VARIANTS and len(frontier) > 1):
            break
        frontier = [q for x in nxt for q in x]
    return frontier


def _stat(mean: float, n: int, hits: int, target: float | None) -> tuple:
    return (mean, n) if target is None else (mean, n, hits / n if n else 0.0)


class Stats(dict):
    """What evaluate() returns: action → tuple as documented, plus `samples`, action → the final scores of
    that action's rollouts, for `spread`. Empty when nothing was rolled."""
    samples: dict
    traces: dict   # action → per rollout, the score at each future turn end (playout's `trace`)
    objective: str          # what `value` holds (OBJECTIVES); set by evaluate
    value: dict             # action → the objective's value, what `best` ranks by
    variants: dict          # (action, forced option keys) → (mean, rollouts): each answer to its choice points
    vsamples: dict          # (action, forced option keys) → its rollouts' final scores
    choices: dict
    choice_values: dict
    util_means: dict

    def __init__(self, *a, samples: dict | None = None, traces: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.samples = samples or {}
        self.traces = traces or {}
        self.objective = "mean"
        self.value = {}
        self.variants = {}
        self.vsamples = {}
        self.choices = {}
        self.choice_values = {}
        self.util_means = {}


def _with_samples(out: dict, vals: dict, traces: dict | None = None) -> Stats:
    return Stats(out, samples={a: list(vals.get(a, ())) for a in out},
                 traces={a: list((traces or {}).get(a, ())) for a in out})


PROJ_Q = (("p10", 0.1), ("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p90", 0.9))


def _quantile(xs: list[float], q: float) -> float:
    """Linear-interpolated quantile of sorted `xs`."""
    k = (len(xs) - 1) * q
    i = int(k)
    return xs[i] + (xs[min(i + 1, len(xs) - 1)] - xs[i]) * (k - i)


def projection(stats: dict, action: int, turn: int) -> dict | None:
    """The score trajectory after playing `action` from a state on `turn` (not over): per future turn end,
    the p10/p25/p50/p75/p90 of the rollouts' scores then (`Stats.traces`), the last being the final score.
    {rollouts, turns: [{turn, p10, …, p90}]}, or None without traces. A rollout that ended early keeps its
    final score for the turns after. This is the rollout policy's play, like `spread`."""
    rows = getattr(stats, "traces", {}).get(action) or []
    if not rows:
        return None
    n = max(len(r) for r in rows)
    cols = [sorted(r[i] if i < len(r) else r[-1] for r in rows) for i in range(n)]
    return {"rollouts": len(rows),
            "turns": [{"turn": turn + i, **{k: round(_quantile(c, q), 1) for k, q in PROJ_Q}}
                      for i, c in enumerate(cols)]}


def spread(stats: dict[int, tuple]) -> dict[int, dict | None]:
    """action → {p10, p50, p90, sd, se} of its rollouts' final scores, or None without samples.

    Two different uncertainties: p10–p90 is the outcome spread (draw luck: where 80% of finals land if
    this action is played and the rest played by the rollout policy); se = sd/√n is how sure the reported
    mean itself is. The quantiles are shifted by (reported mean − sample mean), so they sit around the
    reported mean, which racing anchors on the leader's worlds for actions that dropped out."""
    out: dict[int, dict | None] = {}
    samples = getattr(stats, "samples", {})
    for a, st in stats.items():
        xs = sorted(samples.get(a) or ())
        if not xs:
            out[a] = None
            continue
        n = len(xs)
        mu = sum(xs) / n
        shift = st[0] - mu
        sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
        out[a] = {"p10": _quantile(xs, 0.1) + shift, "p50": _quantile(xs, 0.5) + shift,
                  "p90": _quantile(xs, 0.9) + shift, "sd": sd, "se": sd / math.sqrt(n)}
    return out


def _merge(parts: list[dict[int, tuple]], target: float | None) -> Stats:
    out = {}
    for a in parts[0]:
        got = [p[a] for p in parts if a in p]
        n = sum(g[1] for g in got)
        mean = sum(g[0] * g[1] for g in got) / n if n else got[0][0]
        hits = round(sum(g[2] * g[1] for g in got)) if target is not None else 0
        out[a] = _stat(mean, n, hits, target)
    samples = [getattr(p, "samples", {}) for p in parts]
    traces = [getattr(p, "traces", {}) for p in parts]
    st = Stats(out, samples={a: [v for sm in samples for v in sm.get(a, ())] for a in out},
               traces={a: [v for tr in traces for v in tr.get(a, ())] for a in out})
    for p in parts:
        for k, (m, n) in getattr(p, "variants", {}).items():
            m0, n0 = st.variants.get(k, (0.0, 0))
            st.variants[k] = ((m0 * n0 + m * n) / (n0 + n) if n0 + n else m, n0 + n)
            st.vsamples.setdefault(k, []).extend(p.vsamples.get(k, ()))
    if any(getattr(p, "util_means", None) for p in parts):
        for a in out:
            ws = [(p.util_means[a], p[a][1]) for p in parts if a in getattr(p, "util_means", {}) and a in p]
            tot = sum(w for _, w in ws)
            if tot:
                st.util_means[a] = sum(u * w for u, w in ws) / tot
    return st


def pool(parts: list[dict[int, tuple]]) -> Stats:
    """Pool the stats of several evaluate() calls on the same state (no target) as one, samples included."""
    return _score(_merge(parts, None), "mean", None)


def _parse_bool_flag(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"invalid boolean flag: {v!r}")


def _parse_kv(args: str) -> dict:
    if not args:
        return {}

    def val(v: str):
        if v in ("True", "False"):
            return v == "True"
        try:
            return float(v)
        except ValueError:
            return v

    return {k: val(v) for k, v in (x.split("=", 1) for x in args.split(","))}


def _parse_endgame_opts(kw: dict) -> dict:
    return {
        "endgame_turns": max(0, int(kw.get("endgame_turns", kw.get("endgame", 0)))),
        "endgame_worlds": max(1, int(kw.get("endgame_worlds", 32))),
        "endgame_node_limit": max(1, int(kw.get("endgame_node_limit", 50_000))),
    }


def parse_solver(name: str) -> tuple[str, dict]:
    """Parse a solver spec (`"race"`, `"race:z=1.5,model=..."`, `"beam:width=32,mode=shared"`)."""
    base, _, args = name.partition(":")
    kw = _parse_kv(args)
    if base == "race":
        unknown = set(kw) - _RUST_RACE_KEYS
        if unknown:
            raise ValueError(f"unsupported race option(s): {', '.join(sorted(unknown))}")
        plan_weights = kw.get("weights")
        if plan_weights is not None:
            plan_weights = str(plan_weights)
            if plan_weights not in _RUST_WEIGHTS:
                raise ValueError(f"unknown plan weights: {plan_weights!r}")
        model = None
        model_disabled = False
        if kw.get("model") is not None:
            raw_model = str(kw["model"]).strip()
            if not raw_model or raw_model.lower() in _rust._DISABLE_VALUES:
                model_disabled = True
            else:
                model = _rust.distill_model(raw_model)
                if model is None:
                    raise FileNotFoundError(f"distill model not found: {kw['model']}")
        only = kw.get("only")
        if "intra_turn_expand" in kw:
            intra_turn_expand = _parse_bool_flag(kw["intra_turn_expand"])
        else:
            env_ite = os.environ.get("GK_INTRA_TURN_EXPAND")
            intra_turn_expand = _parse_bool_flag(env_ite) if env_ite is not None else False
        # POLICY[BATTLE-08] Desktop race defaults also set the elimination schedule.
        return "race", {
            "eps": float(kw.get("eps", 0.0)),
            "z": float(kw.get("z", RACE_Z)),
            "zf": float(kw.get("zf", 0.0)),
            "min_rounds": int(kw.get("min_rounds", 2)),
            "elim0": int(kw.get("elim0", 8)),
            "depth": max(1, int(kw.get("depth", 1))),
            "expand": bool(kw.get("expand", True)),
            "only": None if only is None else int(only),
            "horizon": int(kw.get("horizon", 0)),
            "plan_weights": plan_weights,
            "model": model,
            "model_disabled": model_disabled,
            "intra_turn_expand": intra_turn_expand,
            **_parse_endgame_opts(kw),
        }
    if base == "beam":
        unknown = set(kw) - _RUST_BEAM_KEYS
        if unknown:
            raise ValueError(f"unsupported beam option(s): {', '.join(sorted(unknown))}")
        plan_weights = kw.get("weights")
        if plan_weights is not None:
            plan_weights = str(plan_weights)
            if plan_weights not in _RUST_WEIGHTS:
                raise ValueError(f"unknown plan weights: {plan_weights!r}")
        mode = str(kw.get("mode", "auto"))
        if mode not in _RUST_BEAM_MODES:
            raise ValueError(f"unknown beam mode: {mode!r}")
        model = None
        model_disabled = False
        if kw.get("model") is not None:
            raw_model = str(kw["model"]).strip()
            if not raw_model or raw_model.lower() in _rust._DISABLE_VALUES:
                model_disabled = True
            else:
                model = _rust.distill_model(raw_model)
                if model is None:
                    raise FileNotFoundError(f"distill model not found: {kw['model']}")
        only = kw.get("only")
        # POLICY[BATTLE-11] Desktop beam width, depth and sampled worlds.
        return "beam", {
            "width": max(1, int(kw.get("width", 48))),
            "depth": max(0, int(kw.get("depth", 10))),
            "worlds": max(0, int(kw.get("worlds", 8))),
            "expand": bool(kw.get("expand", True)),
            "only": None if only is None else int(only),
            "rollout_depth": max(1, int(kw.get("rollout_depth", 1))),
            "mode": mode,
            "plan_weights": plan_weights,
            "model": model,
            "model_disabled": model_disabled,
            **_parse_endgame_opts(kw),
        }
    if base == "nested2":
        unknown = set(kw) - _RUST_NESTED2_KEYS
        if unknown:
            raise ValueError(f"unsupported nested2 option(s): {', '.join(sorted(unknown))}")
        plan_weights = kw.get("weights")
        if plan_weights is not None:
            plan_weights = str(plan_weights)
            if plan_weights not in _RUST_WEIGHTS:
                raise ValueError(f"unknown plan weights: {plan_weights!r}")
        model = None
        model_disabled = False
        if kw.get("model") is not None:
            raw_model = str(kw["model"]).strip()
            if not raw_model or raw_model.lower() in _rust._DISABLE_VALUES:
                model_disabled = True
            else:
                model = _rust.distill_model(raw_model)
                if model is None:
                    raise FileNotFoundError(f"distill model not found: {kw['model']}")
        only = kw.get("only")
        stage1 = int(kw.get("stage1_rollouts", kw.get("stage1", 0)))
        top_k = int(kw.get("top_k", kw.get("topk", 0)))
        # POLICY[BATTLE-19] Desktop nested 2-ply expectimax world and leaf rollout budgets.
        return "nested2", {
            "worlds": max(1, int(kw.get("worlds", 16))),
            "leaf_rollouts": max(1, int(kw.get("leaf_rollouts", kw.get("rollouts", 4)))),
            "stage1_rollouts": max(0, stage1),
            "top_k": max(0, top_k),
            "stage1_z": float(kw.get("stage1_z", RACE_Z)),
            "expand": bool(kw.get("expand", True)),
            "only": None if only is None else int(only),
            "rollout_depth": max(1, int(kw.get("rollout_depth", 1))),
            "plan_weights": plan_weights,
            "model": model,
            "model_disabled": model_disabled,
            **_parse_endgame_opts(kw),
        }
    return base, kw


def _rust_stats(res: dict) -> Stats:
    """Wrap `gk_py.PyExam.evaluate()` / `beam_evaluate()` output in the Python `Stats` shape."""
    st = Stats(
        res["stats"],
        samples={a: list(xs) for a, xs in res["samples"].items()},
        traces={a: [tuple(tr) for tr in trs] for a, trs in res["traces"].items()},
    )
    st.objective = res["objective"]
    st.value = dict(res["value"])
    st.choices = dict(res["choices"])
    st.variants = dict(res["variants"])
    st.vsamples = {k: list(xs) for k, xs in res.get("vsamples", {}).items()}
    st.choice_values = dict(res["choice_values"])
    return st


def _eff_workers(workers: int | None) -> int:
    return _rust.rust_workers(WORKERS if workers is None else workers)


def _prefer_heuristic(s: State, exam=None) -> bool:
    if plan_of(s) not in ("ロジック", "センス"):
        return False
    ex = exam if exam is not None else _rust.state_to_exam(s, seed=0)
    fn = getattr(ex, "should_use_heuristic", None)
    return bool(fn()) if fn is not None else False


_BATTLE_POLICY_MODES = frozenset({"auto", "heuristic", "distilled"})


def _validate_battle_policy(battle_policy: str | None) -> str | None:
    if battle_policy is None:
        return None
    if not isinstance(battle_policy, str) or battle_policy not in _BATTLE_POLICY_MODES:
        raise ValueError(
            f"unknown battle_policy: {battle_policy!r} (expected one of {', '.join(sorted(_BATTLE_POLICY_MODES))})"
        )
    return battle_policy


def _validate_plan_weights(plan_weights):
    if plan_weights is None:
        return None
    if isinstance(plan_weights, str):
        if plan_weights not in _RUST_WEIGHTS:
            raise ValueError(f"unknown plan weights: {plan_weights!r}")
        return plan_weights
    if isinstance(plan_weights, dict):
        return dict(plan_weights)
    raise ValueError(f"plan_weights must be str, dict, or None, got {type(plan_weights).__name__}")


def _resolve_search_model(
    s: State,
    cfg: dict,
    policy_path: str | Path | None,
    budget: float,
    max_rollouts: int | None,
    exam=None,
    battle_policy: str | None = None,
):
    mode = _validate_battle_policy(battle_policy)
    if policy_path is not None:
        return _rust.resolve_policy_model(policy_path)
    if cfg.get("model") is not None:
        return cfg["model"]
    if cfg.get("model_disabled"):
        return None
    if mode == "heuristic":
        return None
    if mode == "distilled":
        model = _rust.resolve_policy_model(all_plans=True)
        if model is None:
            raise RuntimeError("battle_policy='distilled' requires a distilled policy model, but none is available")
        return model
    eff_budget = None if max_rollouts is not None else float(budget)
    return _rust.resolve_policy_model(
        plan=plan_of(s),
        budget=eff_budget,
        prefer_heuristic=_prefer_heuristic(s, exam),
    )


def evaluate(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
             target: float | None = None, solver: str | None = None, workers: int | None = None,
             objective: str | None = None, policy_path: str | Path | None = None,
             endgame_turns: int = 0, plan_weights=None, battle_policy: str | None = None) -> Stats:
    """action → (mean final score, rollouts), or (mean, rollouts, P(final ≥ target)) with a target.

    `solver` picks one of `SOLVERS` (`"race"`, `"beam"`, `"nested2"`, with `"name:key=value,…"` overrides);
    `max_rollouts` replaces the time budget; `workers` sets Rust threads (default `GK_RUST_WORKERS`, else 2).
    `objective` (`OBJECTIVES`; default `"lesson"` when `s.is_lesson`, `"target"` with a target, else `"mean"`)
    is what `best` maximises, in `stats.value`. `policy_path` overrides the auto-discovered distilled rollout
    policy (`"none"`/`"0"` forces heuristic-only). When `endgame_turns > 0` (or solver token `endgame=K`),
    dispatches to `PyExam.endgame_evaluate` whenever `exam.can_use_endgame(K)` is true and falls back to
    the base solver otherwise.
    """
    rng = rng or random.Random()
    obj = objective or ("lesson" if s.is_lesson and target is None else "target" if target is not None else "mean")
    if obj not in OBJECTIVES:
        raise ValueError(f"objective: one of {', '.join(OBJECTIVES)}")
    if obj == "target" and target is None:
        raise ValueError("objective target needs a target score")
    name = solver or DEFAULT
    if OBJECTIVES[obj] is not None and name.partition(":")[0] == "race":
        name += ("," if ":" in name else ":") + "z=1e9"
    acts = legal_actions(s)
    if len(acts) <= 1:
        return _score(Stats({a: _stat(float(s.score), 0, 0, target) for a in acts}), obj, target)

    base, cfg = parse_solver(name)
    if base in ("nested2", "beam", "race"):
        _validate_battle_policy(battle_policy)
        exam = _rust.state_to_exam(s, seed=0)
        eff_weights = _validate_plan_weights(plan_weights) if plan_weights is not None else cfg["plan_weights"]
        eff_endgame = max(0, int(endgame_turns)) or int(cfg.get("endgame_turns", 0))
        if eff_endgame > 0 and exam.can_use_endgame(eff_endgame):
            # POLICY[BATTLE-20] Exact / near-exact expectimax endgame dispatch on final turns.
            res = exam.endgame_evaluate(
                max_turns=eff_endgame,
                worlds_t2=int(cfg.get("endgame_worlds", 32)),
                node_limit=int(cfg.get("endgame_node_limit", 50_000)),
                target=None if target is None else float(target),
                objective=obj,
                workers=_eff_workers(workers),
                seed=rng.getrandbits(64),
                expand=cfg["expand"],
                only=cfg["only"],
                collect_traces=True,
                plan_weights=eff_weights,
            )
            return _rust_stats(res)
        model = _resolve_search_model(
            s, cfg, policy_path, budget, max_rollouts, exam=exam, battle_policy=battle_policy,
        )
        if base == "nested2":
            res = exam.nested2_evaluate(
                worlds=cfg["worlds"],
                leaf_rollouts=cfg["leaf_rollouts"],
                target=None if target is None else float(target),
                objective=obj,
                workers=_eff_workers(workers),
                seed=rng.getrandbits(64),
                expand=cfg["expand"],
                only=cfg["only"],
                collect_traces=True,
                rollout_depth=cfg["rollout_depth"],
                plan_weights=eff_weights,
                model=model,
                stage1_rollouts=cfg["stage1_rollouts"],
                top_k=cfg["top_k"],
                stage1_z=cfg["stage1_z"],
            )
            return _rust_stats(res)
        if base == "beam":
            res = exam.beam_evaluate(
                budget=float(budget),
                max_rollouts=max_rollouts,
                target=None if target is None else float(target),
                objective=obj,
                workers=_eff_workers(workers),
                seed=rng.getrandbits(64),
                model=model,
                width=cfg["width"],
                depth=cfg["depth"],
                worlds=cfg["worlds"],
                expand=cfg["expand"],
                only=cfg["only"],
                collect_traces=True,
                rollout_depth=cfg["rollout_depth"],
                mode=cfg["mode"],
                plan_weights=eff_weights,
            )
            return _rust_stats(res)
        res = exam.evaluate(
            budget=float(budget),
            max_rollouts=max_rollouts,
            target=None if target is None else float(target),
            objective=obj,
            workers=_eff_workers(workers),
            seed=rng.getrandbits(64),
            model=model,
            eps=cfg["eps"],
            depth=cfg["depth"],
            z=cfg["z"],
            zf=cfg["zf"],
            min_rounds=cfg["min_rounds"],
            elim0=cfg["elim0"],
            expand=cfg["expand"],
            only=cfg["only"],
            collect_traces=True,
            horizon=cfg["horizon"],
            plan_weights=eff_weights,
            intra_turn_expand=cfg["intra_turn_expand"],
        )
        return _rust_stats(res)

    from .research import SOLVERS as research_solvers
    if base in research_solvers:
        fn = functools.partial(research_solvers[base], **cfg) if cfg else research_solvers[base]
        solver_target = target if obj == "target" else None
        return _score(fn(s, budget, rng, max_rollouts, solver_target), obj, target)
    raise ValueError(f"unknown solver: {name!r} (expected one of {', '.join(SOLVERS)})")


def _score(stats: dict, obj: str, target: float | None) -> Stats:
    """Set `objective` / `value` on evaluate's stats; with a target the tuples carry P(final ≥ target)."""
    if not isinstance(stats, Stats):
        stats = Stats(stats)
    samples = stats.samples
    if target is not None:
        for a, st in list(stats.items()):
            if len(st) < 3:
                xs = samples.get(a) or ()
                stats[a] = (st[0], st[1], sum(x >= target for x in xs) / len(xs) if xs else 0.0)
    q = OBJECTIVES[obj]
    stats.objective = obj
    _pick_variants(stats, q, obj, target)
    if q is not None:
        stats.value = {a: _quantile(sorted(samples[a]), q) if samples.get(a) else -math.inf for a in stats}
    elif obj == "target":
        stats.value = {a: st[2] for a, st in stats.items()}
    elif obj == "lesson":
        stats.value = {a: stats.util_means.get(a, st[0]) for a, st in stats.items()}
    else:
        stats.value = {a: st[0] for a, st in stats.items()}
    return stats


def _variant_value(stats: Stats, k: tuple, q: float | None, obj: str, target: float | None) -> float:
    xs = stats.vsamples.get(k) or ()
    if q is not None:
        return _quantile(sorted(xs), q) if xs else -math.inf
    if obj == "target":
        return sum(x >= target for x in xs) / len(xs) if xs else -math.inf
    return stats.variants[k][0] if stats.variants[k][1] else -math.inf


def _pick_variants(stats: Stats, q: float | None, obj: str, target: float | None) -> None:
    """Per action searched with answers to its choice points (`Stats.variants`): the best answer by the
    objective goes to `stats.choices`, and its numbers and samples become the action's."""
    by: dict[int, list] = {}
    for k in stats.variants:
        by.setdefault(k[0], []).append(k)
    stats.choice_values = {k: _variant_value(stats, k, q, obj, target) for k in stats.variants}
    for a, ks in by.items():
        if a not in stats or not any(f for _, f in ks):
            continue
        top = max(ks, key=lambda k: (stats.choice_values[k], stats.variants[k][1]))
        stats.choices[a] = top[1]
        m, n = stats.variants[top]
        xs = stats.vsamples.get(top) or []
        stats[a] = (m, n) if target is None else (m, n, sum(x >= target for x in xs) / len(xs) if xs else 0.0)
        stats.samples[a] = list(xs)


def evaluate_choices(s: State, a: int, budget: float = 1.0, rng: random.Random | None = None,
                     max_rollouts: int | None = None, target: float | None = None, workers: int | None = None,
                     objective: str | None = None, policy_path: str | Path | None = None,
                     plan_weights=None, battle_policy: str | None = None) -> list[tuple]:
    """Every answer to the choice points of playing `a` (`variants`), raced against each other from `s` with
    `budget` seconds (or `max_rollouts`) per answer: [(forced option keys, mean, rollouts, objective value)],
    best first. [] when the play meets no choice with more than one answer."""
    rng = rng or random.Random()
    obj = objective or ("lesson" if s.is_lesson and target is None else "target" if target is not None else "mean")
    if obj not in OBJECTIVES:
        raise ValueError(f"objective: one of {', '.join(OBJECTIVES)}")
    if obj == "target" and target is None:
        raise ValueError("objective target needs a target score")
    eff_weights = _validate_plan_weights(plan_weights)
    exam = _rust.state_to_exam(s, seed=0)
    model = _resolve_search_model(
        s, {}, policy_path, budget, max_rollouts, exam=exam, battle_policy=battle_policy,
    )
    extra_kw = {"plan_weights": eff_weights} if eff_weights is not None else {}
    return list(exam.evaluate_choices(
        action=int(a),
        budget=float(budget),
        max_rollouts=max_rollouts,
        target=None if target is None else float(target),
        objective=obj,
        workers=_eff_workers(workers),
        seed=rng.getrandbits(64),
        model=model,
        **extra_kw,
    ))


# Predicted final (the chosen action's mean) vs the game's real final, by fraction of turns left: the
# greedy rollouts under-predict early (race −20% with ≥75% of the turns left). Factors 1 / mean(pred/final)
# per bucket from tools/exam/bench.py (2 s, 12 seeds × 16 stages), as (fraction left, factor) points
# interpolated linearly; flat past the last. Display only: decisions never use it.
CALIBRATION = {
    "race": ((0.0, 1.0), (0.125, 1.007), (0.375, 1.041), (0.625, 1.132), (0.875, 1.248)),
    "ucb": ((0.0, 1.0), (0.125, 1.061), (0.375, 1.208), (0.625, 1.533), (0.875, 2.098)),
}


def calibrated(s: State, mean: float, solver: str | None = None) -> float:
    """`mean` (a predicted final from evaluate) corrected for the rollout policy's bias at this turn."""
    pts = CALIBRATION.get((solver or DEFAULT).partition(":")[0])
    if not pts or s.max_turns <= 0:
        return mean
    f = max(0.0, (s.max_turns - s.turn + 1) / s.max_turns)
    x0, y0 = pts[0]
    for x1, y1 in pts[1:]:
        if f <= x1:
            return mean * (y0 + (y1 - y0) * (f - x0) / (x1 - x0))
        x0, y0 = x1, y1
    return mean * y0


def evaluate_spread(s: State, budget: float = 1.0, rng: random.Random | None = None,
                    max_rollouts: int | None = None, solver: str | None = None,
                    workers: int | None = None, policy_path: str | Path | None = None,
                    endgame_turns: int = 0, plan_weights=None, battle_policy: str | None = None) -> Stats:
    """evaluate() with the outcome spread: action → {mean, calibrated, rollouts, p10, p50, p90, sd, se} (see
    `spread`; `calibrated` is the mean corrected by `calibrated`, for display).
    A forced move (one legal action) is not searched by evaluate, so here it gets its own playouts in Rust."""
    rng = rng or random.Random()
    acts = legal_actions(s)
    name = solver or DEFAULT
    if len(acts) == 1:
        base, cfg = parse_solver(name)
        exam = _rust.state_to_exam(s, seed=0)
        model = _resolve_search_model(
            s, cfg if base in ("race", "beam", "nested2") else {}, policy_path, budget, max_rollouts,
            exam=exam, battle_policy=battle_policy,
        )
        eps = cfg.get("eps", 0.0) if base == "race" else 0.0
        depth = cfg.get("depth", 1) if base == "race" else cfg.get("rollout_depth", 1)
        eff_weights = (
            _validate_plan_weights(plan_weights)
            if plan_weights is not None
            else (cfg.get("plan_weights") if base in ("race", "beam", "nested2") else None)
        )
        res = exam.evaluate_spread(
            budget=float(budget),
            max_rollouts=max_rollouts,
            workers=_eff_workers(workers),
            seed=rng.getrandbits(64),
            model=model,
            eps=eps,
            depth=depth,
            collect_traces=True,
            plan_weights=eff_weights,
        )
        return Stats(
            {a: {"mean": r["mean"], "calibrated": calibrated(s, r["mean"], solver), "rollouts": r["rollouts"],
                 **{k: r[k] for k in ("p10", "p50", "p90", "sd", "se") if k in r}}
             for a, r in res["rows"].items()},
            traces={a: [tuple(tr) for tr in trs] for a, trs in res["traces"].items()},
        )
    stats = evaluate(s, budget, rng, max_rollouts, None, solver, workers,
                     policy_path=policy_path, endgame_turns=endgame_turns,
                     plan_weights=plan_weights, battle_policy=battle_policy)
    sp = spread(stats)
    return Stats({a: {"mean": st[0], "calibrated": calibrated(s, st[0], solver), "rollouts": st[1], **(sp[a] or {})}
                  for a, st in stats.items()},
                 traces=getattr(stats, "traces", {}))


# POLICY[BATTLE-09] Break objective ties by mean then sample count.
def best(stats: dict[int, tuple]) -> int:
    """The action evaluate() ranks first: the highest objective value (`stats.value`), then mean, then
    rollouts; for plain stats without one, the highest P(reach target) when given, then mean."""
    v = getattr(stats, "value", None)
    if v:
        return max(stats, key=lambda a: (v.get(a, -math.inf), stats[a][0], stats[a][1]))
    return max(stats, key=lambda a: (stats[a][2] if len(stats[a]) > 2 else 0.0, stats[a][0], stats[a][1]))


def choose(s: State, budget: float = 1.0, rng: random.Random | None = None, max_rollouts: int | None = None,
           target: float | None = None, solver: str | None = None, workers: int | None = None,
           objective: str | None = None, policy_path: str | Path | None = None,
           endgame_turns: int = 0) -> int:
    return best(evaluate(s, budget, rng, max_rollouts, target, solver, workers, objective,
                         policy_path=policy_path, endgame_turns=endgame_turns))
