"""Count PipeWire scheduling errors on the Linux game audio path. Read-only by default."""

import argparse
import re
import signal
import subprocess
import sys
import time


def command(*args: str) -> str:
    return subprocess.check_output(args, text=True)


def counters(output: str) -> dict[tuple[str, str], list[tuple[int, int]]]:
    """Group (quantum, cumulative ERR) by running node. Ignore pw-top's initial zero snapshot."""
    samples = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[0] != "R" or fields[-1] not in {"gk-game", "gakumas.exe", "gk-gamehost"}:
            continue
        samples.setdefault((fields[-1], fields[1]), []).append((int(fields[2]), int(fields[8])))
    return samples


def report(count: int) -> None:
    samples = counters(command("pw-top", "-b", "-n", str(count)))
    if not any(name == "gk-game" for name, _ in samples):
        raise SystemExit("No running gk-game sink. Check that the Linux game is playing sound.")
    for (name, node), rows in samples.items():
        errors = [e for _, e in rows]
        delta = f"+{errors[-1] - errors[0]}" if len(rows) > 1 and errors == sorted(errors) else "inconclusive"
        # Followers report their own requests. The sink shows the effective graph quantum.
        quantum = f" QUANT={sorted({q for q, _ in rows})}" if name == "gk-game" else ""
        print(f"  {name} id={node}{quantum} ERR={delta} ({len(rows)} samples)", flush=True)


METADATA = ("pw-metadata", "-n", "settings", "0", "clock.force-quantum")


def compare(count: int) -> None:
    match = re.search(r"key:'clock\.force-quantum' value:'(\d+)'", command(*METADATA))
    if not match:
        raise SystemExit("Cannot read clock.force-quantum. Leaving the session untouched.")
    previous = match.group(1)
    try:
        for size in ("256", "512", "1024"):
            print(f"Requesting {size} frames for this user session", flush=True)
            command(*METADATA, size)
            time.sleep(1)
            report(count)
    finally:
        command(*METADATA, previous)
        print(f"Restored clock.force-quantum={previous}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", type=int, default=8, help="pw-top snapshots per run (default 8)")
    parser.add_argument("--compare", action="store_true",
                        help="temporarily change the WHOLE user session's quantum to 256, 512 and 1024")
    args = parser.parse_args()
    if args.n < 3:
        parser.error("need at least 3 snapshots, including the initial empty one")
    if args.compare:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        compare(args.n)
    else:
        report(args.n)


if __name__ == "__main__":
    main()
