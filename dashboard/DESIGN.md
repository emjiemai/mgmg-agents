# EMJIEM Hub — design system

The Hub follows Apple's Human Interface Guidelines. It is not a copy of an Apple product: no Apple logos, no SF
Symbols artwork, no SF font files (the system font is used where the device has it). What is taken is the method.

## Principles

| Principle | What it means here |
| --- | --- |
| **Clarity** | One job per screen. Text is legible at every size, icons are plain, status is always a word plus a colour, never colour alone. |
| **Deference** | The interface steps back so the platforms are the content: neutral grey grounds, translucent chrome, colour only for state and the one tint. |
| **Depth** | Layers explain where you are: a translucent sidebar and toolbar over the content, an inspector that slides over the page, a sheet on phones. |
| **Hierarchy** | Large title, then grouped sections, then rows. The thing that needs you comes first (attention before healthy). |
| **Harmony** | Concentric corners (inner radius = outer radius − padding), a 4-point grid, one type ramp. |
| **Consistency** | The same row, badge and inspector everywhere. A platform looks the same on Overview, in the catalog and on the map. |

## Tokens

All tokens are CSS custom properties in `web/src/app/globals.css`, exposed to Tailwind through `@theme`. Light values
first, dark in `@media (prefers-color-scheme: dark)` and `[data-theme="dark"]`.

### Colour — system palette

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--blue` | `#007AFF` | `#0A84FF` | Tint glyphs, focus ring, selected sidebar row |
| `--green` | `#34C759` | `#30D158` | Operational dot, switch on |
| `--orange` | `#FF9500` | `#FF9F0A` | Needs-attention dot |
| `--red` | `#FF3B30` | `#FF453A` | Offline dot, destructive |
| `--gray` | `#8E8E93` | `#8E8E93` | Planned dot, neutral glyphs |
| `--indigo` `--purple` `--teal` `--mint` `--cyan` `--pink` `--yellow` `--brown` | system values | system values | Icon tiles only |

Colour as **text** uses the HIG *increased contrast* variants so every label passes WCAG AA (4.5:1):

| Token | Light | Dark |
| --- | --- | --- |
| `--tint-text` (links) | `#0066CC` | `#2997FF` |
| `--tint-fill` (filled button, white text) | `#0071E3` | `#0071E3` |
| `--green-text` | `#1E7B34` | `#30DB5B` |
| `--orange-text` | `#C93400` | `#FFB340` |
| `--red-text` | `#D70015` | `#FF6961` |

### Colour — labels, fills, grounds

| Token | Light | Dark |
| --- | --- | --- |
| `--label` | `#000000` | `#FFFFFF` |
| `--label-2` (secondary) | `#6C6C70` | `#A2A2A8` |
| `--label-3` (tertiary, placeholders) | `rgba(60,60,67,.42)` | `rgba(235,235,245,.36)` |
| `--separator` | `rgba(60,60,67,.18)` | `rgba(84,84,88,.55)` |
| `--fill` / `--fill-2` / `--fill-3` | `rgba(120,120,128,.20/.16/.12)` | `rgba(120,120,128,.36/.32/.24)` |
| `--ground` (grouped background) | `#F2F2F7` | `#000000` |
| `--surface` (grouped cell) | `#FFFFFF` | `#1C1C1E` |
| `--surface-2` (nested cell, hover) | `#F2F2F7` | `#2C2C2E` |

Secondary label is the HIG accessible grey, a touch darker than stock iOS, so 13 px text keeps 4.5:1 on `--ground` (4.69:1). Checked with the dataviz contrast script: tint text 4.99:1, white on tint fill 4.70:1, green text 4.78:1, orange 4.73:1, red 4.83:1 on the light ground; every dark pair is above 5.6:1.

### Materials

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `.material-chrome` | `rgba(246,246,248,.72)` + `saturate(180%) blur(20px)` | `rgba(28,28,30,.72)` | Sidebar, toolbar, tab bar |
| `.material-thick` | `rgba(255,255,255,.86)` + blur 30px | `rgba(44,44,46,.86)` | Inspector, sheet, palette |

`@media (prefers-reduced-transparency: reduce)` swaps every material for its opaque colour.

### Typography

System stack: `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", system-ui, "Noto Sans", sans-serif`
(all carry Cyrillic). Figures use `font-variant-numeric: tabular-nums`.

| Style | Size / line | Weight | Tracking |
| --- | --- | --- | --- |
| Large Title | 34 / 41 | 700 | −0.4 px |
| Title 1 | 28 / 34 | 700 | −0.4 px |
| Title 2 | 22 / 28 | 700 | −0.3 px |
| Title 3 | 20 / 25 | 600 | −0.2 px |
| Headline | 15 / 20 | 600 | −0.1 px |
| Body | 15 / 20 | 400 | −0.1 px |
| Callout | 14 / 19 | 400 | — |
| Subheadline | 13 / 18 | 400 | — |
| Footnote | 12 / 16 | 400 | — |
| Caption | 11 / 13 | 500 | +0.1 px |

Body is 15 px (between macOS 13 and iOS 17) because the Hub is used on desktops and phones alike.

### Space, radius, elevation, motion

- **Grid:** 4 pt. Steps 4 · 8 · 12 · 16 · 20 · 24 · 32 · 44.
- **Radius (concentric):** control 8 · cell group 12 · card 16 · sheet 20 · icon tile 22.5 % of its size · pill full.
- **Elevation:** `--shadow-1` hairline + 1 px soft (cards); `--shadow-2` 0 12 40 / 16 % (inspector, palette).
- **Motion:** 160 ms (press, hover) · 280 ms (segment slide) · 420 ms (sheet, inspector), easing
  `cubic-bezier(.32,.72,0,1)`. `prefers-reduced-motion` keeps fades and drops every movement.
- **Targets:** rows ≥ 44 px; on `pointer: coarse` every control ≥ 44 × 44.

## Components

| Component | Anatomy | States | Accessibility |
| --- | --- | --- | --- |
| **Sidebar** (source list) | material, section headers in Footnote caps, row = icon tile 22 + label + count | default, hover (`--fill-3`), selected (`--tint-fill`, white label — 4.70:1) | `nav` landmark, `aria-current="page"` |
| **Toolbar** | material, inline title appears when the Large Title scrolls away | — | Title stays in DOM as `h1` |
| **Tab bar** (compact width) | material, 5 items, glyph over Caption | selected = tint | `nav`, `aria-current` |
| **Inset group** | rounded 12 group of rows, header (Footnote, label-2), footer note | — | `ul`/`li` or `role=list` |
| **Row** | leading icon tile, title + subtitle, trailing value/badge, chevron when it opens something | hover, pressed (scale .99), focus ring | whole row is one `button`/`a` |
| **Status badge** | 8 px dot + word | operational · attention · offline · planned · checking | text always present |
| **Segmented control** | `--fill-3` track, white selected segment with `--shadow-1`, sliding thumb | — | `role=radiogroup`, arrow keys |
| **Search field** | `--fill-3`, radius 10, magnifier, ⌘K hint | focus ring 3 px tint/40 % | `type=search`, label |
| **Inspector / sheet** | `.material-thick`, right panel 400 px (regular) or bottom sheet with grabber (compact) | open/close slide | `role=dialog`, focus trapped, Esc closes, focus returns |
| **Command palette** | Spotlight-style centred field + results list | — | `role=combobox` + `listbox`, ↑ ↓ ↵ Esc |
| **Switch** | 51 × 31 track, green on | on, off, focus | `role=switch`, `aria-checked` |
| **Buttons** | filled (`--tint-fill`), tinted (tint 12 %), plain (tint text), gray (`--fill-2`) | hover, pressed, disabled 40 % | real `button` / `a` |
| **Day bars** (`charts/DailyBars.tsx`, 12.12) | stacked columns per day, ≤ 18 px, 4 px rounded data end, square at the baseline, 2 px surface gap between parts; 3 hairline grid lines; ticks every 7 days ending «Бугун»; done `--blue`, failed `--red` (both pass the CVD check in light and dark) | hover / arrow keys pick a day, the others dim to 45 %; readout values first | `role=img` + label, ←/→/Home/End, a **table view** twin (`DayTable`) |
| **Run history** (`charts/RunHeatmap.tsx`) | rows = jobs, 16 px cells per day, row names pinned while it scrolls (phones open on today) | done green · with errors orange + white dash · did not finish / did not run red + white × · running blue + dot · waiting outline · not due `--fill-3` · no data hairline | colour is never alone (glyphs + legend + readout); arrow keys move the cell; a screen-reader table |
| **Freshness tile** | icon tile, source name, dot + word (Fresh · Late · Stopped · Never arrived · On arrival · Not set up), last delivery with age, 24-hour counts | opens the platform's panel | the word always present |
| **Line chart** (`components/me/LineChart.tsx`, 14.12) | one series, 2 px line in tint, a gradient area under it fading to clear, 3 hairline grid lines (0 · 50 · 100), gaps where a day has no value, a 4 px dot on the last value; ticks at the ends and the middle | hover or ←/→ picks a day; the readout above names value then date | `role=img` with a label, a visually hidden table of every day |
| **«Бугун муҳим» card** (personal window, and «AI маслаҳати» on Today) | inset group; each row = 8 px level dot + level word in Caption caps (Urgent red · Worth a look orange · Good green · Note gray) + the headline in Body + «AI маслаҳати:» in tint with the advice in Subhead label-2; footer says the numbers are the system's and what the AI may do | AI / rules chip | `ol`, the level word always present, task codes never broken across lines |

## Writing

- Short, plain sentences. Name the thing, then the state: «SAP push — stopped since 27.11».
- Every number carries its source and date.
- Uzbek copy in Cyrillic, polite «сиз». English and Russian are full translations, not summaries.
