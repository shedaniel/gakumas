# Inventory Scrape (support cards and memories)

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Inventory scrape](../docs/architecture.md#inventory-scrape).*

A good produce needs a good loadout: the right support cards and memories for the idol's plan. The game does not hand that list to us, so the agent reads it off the screen. The **inventory scrape** walks the player's whole support-card collection and memory collection on the アイドル tab and writes them to two JSON files that the loadout simulator reads.

## What it reads

- **Support cards** (`inventory-supports`): for every owned card, which card it is (its masterdata id), rarity, type (Vo/Da/Vi/assist), plan, level and limit-break count. Tapping a card in the list only selects it and shows its name and `Lv n/cap` in the header, so one tap and one read per card is enough. The limit-break count follows from the level cap (an SSR capped at 55 has broken its limit 3 times).
- **Memories** (`inventory-memories`): for every memory, the idol card it came from and its plan, the Vo/Da/Vi stats, every ability (with its strength tier), the six skill cards it carries (with `+` upgrades and customisation counts), its P-items, and its place in the list. Each memory's page has two tabs (プロデュース and ステージ), each read at the top and again scrolled down.

Every name read off the screen is only a query: it is snapped to the closest entry of the game's master data and stored as that entry's id and name, with a confidence. The raw OCR text is kept separately for debugging, never as a name.

## Read-only by design

This runs on the player's real account, so it only browses. Every tap goes through the produce safety guard and a list of words it will never tap (強化, 上限解放, 変換, 合成, ロック, 保存, 決定, …). The support card detail page, which has the level-up and limit-break buttons, is never opened. The lists themselves always show buttons that lead to memory/support conversion; the guard would (correctly) call those screens dangerous, so the scrape hides exactly those buttons, at their fixed places, from the guard, and only when no dialog is open. Anything unexpected (a dialog, a danger word elsewhere) stops the run without tapping. At the end it returns to Home and puts the memory list's idol filter back the way it was.

## How it keeps its place in a scrolling list

Each list is a 3-column grid that scrolls. The scrape finds whole tiles on the raw frame (tiles framed by the white list background), scrolls with a slow, held drag of two rows (a fling or the wheel overshoots), measures exactly how far the picture moved, and remembers each visited tile by its position in the whole list. So overlapping screens never count a tile twice, and the last row is read once the list stops moving.

## Results (2026-12-12)

99 support cards (34 SSR, 48 SR, 13 R … see the files) and all 177 memories. A first pass missed 4 support cards and 5 memories (a tile finder that lost a column when its tiles had white art); a second support pass and a memory "fill" pass that only reads what is missing fixed that. About 1.5 s a support card and 15–17 s a memory.

## Known limits

- Memory rank badges and padlocks are small graphics over card art. Matching them against reference crops is approximate (ranks agree with a hand check 87% of the time, padlocks are unreliable), so this run's ranks and padlocks were checked by hand from contact sheets.
- Which customisation options a memory's card carries is not read yet (only how many: the number on its badge). Reading it needs a tap on each customised card.
- A few abilities whose first line OCR missed may be absent; each ability keeps its match confidence.
- Nine memories open no ステージ tab (a プロデュースゼミ badge): their stats, cards and items are empty.
