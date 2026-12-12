"""Extract only the pinned 初 grade scale for the read-only Produce charts."""
import json
import os
from pathlib import Path

root = Path(__file__).resolve().parents[2]
master = Path(os.environ.get("GK_DATA", root / "data")) / "master"
data = json.loads((master / "produce_hajime_legend.json").read_text())
pin = json.loads((root / "server/gk/exam/master_pin.json").read_text())
if data["commit"] != pin["commit"] or data["scenario"]["group_id"] != "produce_group-001":
    raise SystemExit("Expected pinned 初 master data")
grades = data["scenario"]["rank_thresholds"]
(root / "web/src/lib/produceGrades.json").write_text(
    "[\n  " + ",\n  ".join(map(json.dumps, grades)) + "\n]\n"
)
