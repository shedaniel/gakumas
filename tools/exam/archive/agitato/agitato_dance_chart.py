"""Render one or more complete Dance comparisons side by side for T3."""
import argparse
from pathlib import Path

from agitato_dance_validation import replay

LABELS = {"Control": "Current", "Weekly": "Late activity planner", "Deck": "Card planner",
          "Combined": "Both planners"}

HEAD = '''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dance lineup · Matched outcomes</title>
<style>
body{font:13px/1.45 var(--font-sans,system-ui);color:var(--foreground,#17212b);margin:0;
font-variant-numeric:tabular-nums}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,318px),1fr));gap:24px}
h2{font-size:15px;margin:0} header,.row{display:flex;align-items:center;gap:8px}
header{margin-bottom:10px;gap:14px;flex-wrap:wrap}
h3{font-size:13px;margin:10px 0 2px}
p,small,footer{color:var(--muted-foreground,#617085);font-size:12px;font-weight:400}
p{margin:3px 0} .row{margin:2px 0} .track{flex:1;background:var(--muted,#e8edf3);height:9px}
.row b{text-align:right;width:56px}.row small{width:56px;text-align:right}
i{display:inline-block;width:10px;height:10px;border-radius:2px}
.a{background:var(--chart-1,#407abb)}.b{background:var(--chart-2,#23806a)}
footer,aside{margin-top:12px;border-top:1px solid var(--border,#ccc);padding-top:8px}
aside b{font-weight:600}
</style><body>
<header><span><i class="a"></i> Current</span><span><i class="b"></i> Planner</span>
<small>Dance lineup · One attempt per exam</small></header><main>'''


def change(entry, unit):
    bounds = entry["approx95"]
    if not bounds:
        return "No paired variation"
    return f'{entry["delta"]:+,.2f} {unit} ({bounds[0]:+,.2f} to {bounds[1]:+,.2f})'


def panel(result):
    control = result["Control"]
    arm, = (a for a in LABELS if a in result and a != "Control")
    alt = result[arm]
    changes = result[arm + " minus Control"]
    parts = [f'<section><h2>{LABELS[arm]}</h2><small>{control["starts"]} matched starts</small>']
    for key, name in (("pass", "Pass"), ("SS+", "SS+ or higher"), ("SSS", "SSS or higher"),
                      ("SSS+", "SSS+"), ("medal", "Medal · all starts"),
                      ("medal_given_final", "Medal · when equipped")):
        if key not in changes:
            continue
        parts.append(f'<h3>{name}</h3>')
        for data, color in ((control, "a"), (alt, "b")):
            stat = data[key] if key == "medal_given_final" else data["all_starts"][key]
            pct = stat["pct"]
            parts.append(f'<div class="row"><div class="track"><div class="{color}" '
                         f'style="width:{pct}%;height:100%"></div></div><b>{pct:.2f}%</b>'
                         f'<small>{stat["k"]}/{stat["n"]}</small></div>')
        parts.append(f'<small>{change(changes[key], "pp")}</small>')
    parts.append(f'''<aside><b>Mean evaluation {control["mean_evaluation"]:,.0f} → {alt["mean_evaluation"]:,.0f}</b>
<p>{change(changes["evaluation"], "points")}</p>
<b>Seconds per start {control["mean_seconds"]:.3f} → {alt["mean_seconds"]:.3f}</b>
<p>{change(changes["seconds"], "s")}</p></aside></section>''')
    return "\n".join(parts)


def chart(*results):
    return HEAD + "".join(panel(result) for result in results) + '''</main>
<footer>Each planner uses its own matched control. Changes show approximate paired 95% intervals.
Rate changes are in percentage points (pp). Timing depends on host load.</footer></body></html>'''


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="+")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    html = chart(*(replay(path) for path in args.archive))
    with args.output.open("x") as f:
        f.write(html)
