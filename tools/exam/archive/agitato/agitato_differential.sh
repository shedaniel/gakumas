#!/usr/bin/env bash
# Print all 18 paired weekly rows or fail, including if the archive test skipped.
set -euo pipefail
cd "$(dirname "$0")/../../../.."
export GK_DATA="${GK_DATA:-$PWD/data}"
test -s "$GK_DATA/master/produce_hajime_legend.json"
nice -n 12 cargo test --locked -j 1 -p gk-produce --lib sim::campaign::differential::second_receipts \
    -- --exact --nocapture --test-threads=1 |
    awk '/^WEEK / {sub(/^WEEK /,""); print; n++} END {if (n != 18) exit 1}'
