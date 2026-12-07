# web: the 学マス console

React + Vite + TypeScript, shadcn/ui on Radix, Tailwind v4. Built files are served by the gateway (`server/gk/gateway`) on :7000; `pnpm build` is enough to ship, a browser refresh picks it up.

## Design rules

- **Show by shape and form.** Let layout, grouping, icons and state carry meaning. Labels are short nouns ("Bitrate", "Window"), values are data. UI text never explains itself: no taglines, no marketing copy, no sentences describing what a control does. Put a one-line explanation in a tooltip only when the shape alone cannot carry it.
- **Icons** come from `lucide-react`, sized by the component (`data-icon="inline-start"` in buttons). Use one when it names a thing faster than a word does; pair it with a label in buttons and nav, use it alone only inside a tooltip trigger.
- **Every interactable answers the pointer.** Buttons, rows, nav items, toggles and canvas overlays tint on hover (`hover:bg-accent` / `hover:bg-sidebar-accent`), show a focus ring, and dim when disabled. Icon-only controls get a `Tooltip`; anything that summarises hidden detail gets a `HoverCard`.
- **Polished motion, used sparingly.** Animate state changes the eye should follow: collapsibles opening, overlays fading in on hover, badges changing state. Use `tw-animate-css` utilities and Radix `data-[state=open]` / `data-[state=closed]` hooks, 150–200 ms, ease-out. Respect `motion-reduce:`. Live video and numbers update without animation.

## Look

Finder-like: quiet grey sidebar, white content, thin rules, one blue accent, dense key/value lists. All colours are shadcn tokens in `src/index.css` (Finder palette, light and dark); extra tokens there are `stripe`, `primary-soft`, `success(-soft)`, `destructive-soft`, `stage`. Use tokens, never raw hex in components. Dark mode follows the system via the `.dark` class set in `src/main.tsx`.

## Components

- Add shadcn components with `pnpm dlx shadcn@latest add <name>`; they land in `src/components/ui/` and are ours to edit. Compose them in `src/components/` rather than hand-rolling primitives.
- Shared pieces live in `src/components/common.tsx`: `StatusBadge` (tones), `Dot`, `PropList`, `Segmented`, `SwitchRow`, `Panel` (collapsible inspector section). Reach for these before writing a new variant.
- Wire types live in `src/lib/proto.ts` (mirrors `server/gk/proto.py`); incoming messages are parsed with zod there. Change both sides together.
