"""Render one paired Dance study from its complete archive for T3."""
import argparse
from pathlib import Path

from agitato_dance_validation import replay

LABELS = {"Control": "Current", "Weekly": "Late activity planner", "Deck": "Deck planner",
          "Combined": "Both planners"}


def chart(result):
    control = result["Control"]
    arm, = (a for a in LABELS if a in result and a != "Control")
    alt = result[arm]
    changes = result[arm + " minus Control"]
    parts = ['''<!doctype html><html lang="en"><meta charset="utf-8">
<title>Dance lineup · Matched outcomes</title>
<style>
body{font:13px/1.45 var(--font-sans,system-ui);color:var(--foreground,#17212b);margin:4px;
font-variant-numeric:tabular-nums}
h2{font-size:16px;margin:0} header,h3,.row{display:flex;align-items:center;gap:8px}
header,h3{flex-wrap:wrap} header{margin:5px 0 12px;gap:12px}
h3{font-size:13px;justify-content:space-between;margin:11px 0 3px}
p,small,footer{color:var(--muted-foreground,#617085);font-size:12px;font-weight:400}
p{margin:3px 0} .row{margin:2px 0} .track{flex:1;background:var(--muted,#e8edf3);height:10px}
.row b{text-align:right;width:57px}.row small{width:59px;text-align:right}
i{display:inline-block;width:10px;height:10px;border-radius:2px}
.a{background:var(--chart-1,#407abb)}.b{background:var(--chart-2,#23806a)}
footer{margin-top:12px;border-top:1px solid var(--border,#ccc);padding-top:8px}
</style><body>''',
             f'<h2>Dance · {control["starts"]} matched starts</h2>',
             f'<header><span><i class="a"></i> Current</span><span><i class="b"></i> {LABELS[arm]}</span></header>']
    for key, name in (("pass", "Pass"), ("SS+", "SS+ or higher"), ("SSS", "SSS or higher"),
                      ("SSS+", "SSS+"), ("medal", "Medal · all starts"),
                      ("medal_given_final", "Medal · when equipped")):
        diff = changes[key]
        bounds = diff["approx95"]
        label = (f'{diff["delta"]:+.2f} pp ({bounds[0]:+.2f} to {bounds[1]:+.2f})' if bounds
                 else "No paired variation")
        parts.append(f'<h3>{name}<small>{label}</small></h3>')
        for data, color in ((control, "a"), (alt, "b")):
            stat = data[key] if key == "medal_given_final" else data["all_starts"][key]
            pct = stat["pct"]
            parts.append(f'<div class="row"><div class="track"><div class="{color}" '
                         f'style="width:{pct}%;height:100%"></div></div><b>{pct:.2f}%</b>'
                         f'<small>{stat["k"]}/{stat["n"]}</small></div>')
    parts.append(f'''<footer>Changes in percentage points with approximate paired 95% intervals.
<p>Mean evaluation {control["mean_evaluation"]:,.0f} → {alt["mean_evaluation"]:,.0f}.
Mean simulation time {control["mean_seconds"]:.2f} → {alt["mean_seconds"]:.2f} s per start.</p>
Offline simulation with one attempt per exam. Timing depends on host load.</footer></body></html>''')
    return "\n".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    html = chart(replay(args.archive))
    with args.output.open("x") as f:
        f.write(html)
