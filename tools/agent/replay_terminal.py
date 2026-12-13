"""Read-only comparison of saving and the observed W8 deletion before its debit."""
import json
from gk.agent import terminal
from gk.agent.produce import ProduceState
from gk.exam import master


def main():
    path, = (master.master_dir().parent / "produce/runs").glob("20261213-114945-*.json")
    row = json.loads(path.read_text())
    state = ProduceState.from_dict(row)
    screen = next(h for h in row["history"] if h["week"] == 8 and h["screen"] == "consult")
    assert all(screen[k] == row[k] for k in ("week", "p_points", "stats", "stamina", "max_stamina"))
    delete, = [o for o in screen["recommendation"]["options"] if o["kind"] == "delete"]
    assert state.deck.count(delete["target"]) == 1
    report = terminal.evaluate(state, [
        {"kind": "save"}, {"kind": "delete", "price": delete["price"], "index": state.deck.index(delete["target"])}
    ], 32)
    assert len(report["ranked"]) == 2 and all(len(r["grades"]) == 32 for r in report["ranked"])
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
