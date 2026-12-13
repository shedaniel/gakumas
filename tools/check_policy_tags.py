"""Compare active strategy markers with the decision policy. No game data needed."""

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r"[A-Z][A-Z0-9]*-[0-9]{2}")


def collect(paths, root, errors):
    found = {}
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for suffix in line.split("POLICY[")[1:]:
                key, close, _ = suffix.partition("]")
                location = f"{path.relative_to(root)}:{number}"
                if not close or not ID.fullmatch(key):
                    errors.append(f"{location} malformed policy marker")
                else:
                    found.setdefault(key, location)
    return found


def main(root=ROOT):
    errors = []
    docs = collect([root / "docs/decision-policy.md"], root, errors)
    files = sorted(root.glob("crates/*/src/**/*.rs")) + sorted(root.glob("server/gk/**/*.py"))
    source = collect(files, root, errors)
    for key in sorted(source.keys() - docs.keys()):
        errors.append(f"{source[key]} undocumented POLICY[{key}]")
    for key in sorted(docs.keys() - source.keys()):
        errors.append(f"{docs[key]} no source for POLICY[{key}]")
    if not source:
        errors.append("No policy markers found in Rust or Python sources")
    if errors:
        print(*errors, sep="\n", file=sys.stderr)
        return 1
    print(f"{len(source)} policy IDs match the decision policy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
