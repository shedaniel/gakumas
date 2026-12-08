# web: the 学マス console

React + Vite + TypeScript, shadcn/ui on Radix, Tailwind v4. Built files are served by the gateway (`server/gk/gateway`) on :7000; `pnpm build` is enough to ship, a browser refresh picks it up.

## Design rules

- **Show by shape and form.** Let layout, grouping, icons and state carry meaning. Labels are short nouns ("Bitrate", "Window"), values are data. UI text never explains itself: no taglines, no marketing copy, no sentences describing what a control does. Put a one-line explanation in a tooltip only when the shape alone cannot carry it.
- **Icons** come from `lucide-react`, sized by the component (`data-icon="inline-start"` in buttons). Use one when it names a thing faster than a word does; pair it with a label in buttons and nav, use it alone only inside a tooltip trigger.
- **Every interactable answers the pointer.** Buttons, rows, nav items, toggles and canvas overlays tint on hover (`hover:bg-accent` / `hover:bg-sidebar-accent`), show a focus ring, and dim when disabled. Icon-only controls get a `Tooltip`; anything that summarises hidden detail gets a `HoverCard`.
- **Polished motion, used sparingly.** Animate state changes the eye should follow: collapsibles opening, overlays fading in on hover, badges changing state. Use `tw-animate-css` utilities and Radix `data-[state=open]` / `data-[state=closed]` hooks, 150–200 ms, ease-out. Respect `motion-reduce:`. Live video and numbers update without animation.

## Look

Finder-like: quiet grey sidebar, white content, thin rules, one blue accent, dense key/value lists. All colours are shadcn tokens in `src/index.css` (Finder palette, light and dark); extra tokens there are `stripe`, `primary-soft`, `success(-soft)`, `warning`, `destructive-soft`, `stage`, the `rarity-*` edges, `vo`/`da`/`vi` and the exam status dots `st-*`. Game statuses are Finder-style tags (the game's status icon, or a dot when it has none, and the word: `StatusChip` in `components/RuleView.tsx`), not tinted pills; every status chip explains itself on hover or tap (`StatusHover`, `components/StatusInfo.tsx`), so render statuses through `StatusChip` rather than plain text. Costs read as deductions (体力 −4, 集中 −2). Use tokens, never raw hex in components. Dark mode follows the system via the `.dark` class set in `src/main.tsx`.

## Layout

- **No header bar.** `App.tsx` is the sidebar (`components/Sidebar.tsx`) plus the current view. Connection state is the sidebar's foot dot and a "Reconnecting" pill over the content.
- **Views** are top-level pages, listed in `src/views/index.ts` as `{id, label, icon, component, status?}`. To add one, write `src/views/<Name>.tsx` that exports a component taking `{gw}`, then add an entry. The sidebar, hash routing (`#/<id>`) and status dot come with the entry. A view fills the content area and lays out its own panels.
- **Panels** inside a view are `ResizablePanelGroup`/`ResizablePanel`/`ResizableHandle` from `components/ui/resizable.tsx`. Give every group an `id` and spread `useStoredLayout(id)` on it. Give side panels pixel sizes (`defaultSize={280}`, `minSize`, `maxSize`), `groupResizeBehavior="preserve-pixel-size"`, and `collapsible`. Put `disableDoubleClick` on the handle with an `onDoubleClick` that toggles the panel through its `panelRef`. A panel that collapses to a strip, such as the tab strip, sets `collapsedSize` to the strip height. Narrow layouts use a separate layout id.
- A `ScrollArea` in a narrow panel that should stay at the panel's width needs `[&_[data-slot=scroll-area-viewport]>div]:!block`. Radix wraps its content in a `display: table` div that grows to the widest child.
- Panel headers are 36 px (`h-9`) strips with a bottom rule. Inspector sections are 40 px. List rows are 28–32 px. Empty lists use `Empty` with an icon and a short noun.

## Components

- Add shadcn components with `pnpm dlx shadcn@latest add <name>`; they land in `src/components/ui/` and are ours to edit. Compose them in `src/components/` rather than hand-rolling primitives.
- Shared pieces live in `src/components/common.tsx`: `StatusBadge` (tones), `Dot`, `Empty` (icon + noun for empty lists), `PropList`, `Segmented`, `SwitchRow`, `Panel` (collapsible inspector section). Reach for these before writing a new variant.
- `src/lib/storage.ts` holds per-browser state: `useStored(key, initial)` for small values and `useStoredLayout(id)` for panel sizes. Both use `gk.*` keys and never throw when storage is blocked. Don't call `localStorage` directly.
- Wire types live in `src/lib/proto.ts` (mirrors `server/gk/proto.py`); incoming messages are parsed with zod there. Change both sides together.
