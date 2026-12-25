"""Write the inline T3 chart for the Agitato validation evidence."""
import argparse
from pathlib import Path

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_validation import replay


def chart(baseline, confirmation=None):
    base = baseline["Current"]
    series = [("Baseline", base, "1")]
    if confirmation:
        series.extend([("Matched current", confirmation["Current"], "2"),
                       ("Early buy", confirmation["Cheapest"], "3")])
    legend = "".join(
        f'<span><i style="background:var(--chart-{color})"></i>{label}</span>'
        for label, _, color in series)
    parts = ['''<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Agitato campaign outcomes</title>
<style>
body{margin:0;font:13px/1.4 var(--font-sans);color:var(--foreground);font-variant-numeric:tabular-nums}
header,footer{display:flex;flex-wrap:wrap;gap:4px 16px;color:var(--muted-foreground);font-size:12px}
span{display:inline-flex;align-items:center;gap:5px}
i{display:inline-block;width:10px;height:10px;border-radius:2px}
i.mark{width:2px;height:13px;background:var(--foreground)}
section{margin:13px 0}
h3{margin:0 0 5px;display:flex;justify-content:space-between;font-size:13px;font-weight:600}
small{font:inherit;font-weight:400;color:var(--muted-foreground)}
.row{display:grid;grid-template-columns:minmax(0,1fr) 52px 63px;gap:7px;align-items:center;text-align:right;height:21px}
.track{height:10px;position:relative;background:var(--muted);border-radius:2px}
.track:after{content:"";position:absolute;left:var(--goal);top:-2px;height:14px;width:2px;background:var(--foreground)}
.fill{height:10px;border-radius:2px}
strong{font-size:13px}
footer{margin-top:5px}
</style><body>''', f'<header>{legend}<span><i class="mark"></i>Target</span></header>']
    for key, label, goal in (("pass", "Final pass", 90), ("SS+", "SS+ or higher", 60),
                             ("SSS", "SSS or higher", 30), ("medal", "Medal when equipped", 90)):
        parts.append(f'<section><h3>{label}<small>Target {goal}%</small></h3>')
        for name, result, color in series:
            row = result["medal_given_final"] if key == "medal" else result["all_starts"][key]
            value, count = row["pct"], f'{row["k"]}/{row["n"]}'
            low, high = row["wilson95"]
            parts.append(f'''<div class="row" title="{name} · 95% interval {low}–{high}%"
                aria-label="{name} {label} {count}, {value}%">
                <div class="track" style="--goal:{goal}%"><div class="fill"
                style="width:{value}%;background:var(--chart-{color})"></div></div>
                <strong>{value:.1f}%</strong><small>{count}</small></div>''')
        parts.append('</section>')
    top = " · ".join(f'{name} {result["all_starts"]["SSS+"]["k"]}/{result["starts"]}'
                     for name, result, _ in series)
    parts.append(f'<strong>SSS+ or higher</strong><footer>{top}</footer>')
    if confirmation:
        parts.append('<footer>The last two rows of each measure use the same 512 fresh starts.</footer>')
    parts.append('</body></html>')
    return "\n".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--confirmation", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).parent
    baseline = replay(root.parents[1] / "agitato_validation_baseline.jsonl")
    pair = replay(root / "agitato_validation_confirmation.jsonl") if args.confirmation else None
    with args.out.open("x") as f:
        f.write(chart(baseline, pair))
