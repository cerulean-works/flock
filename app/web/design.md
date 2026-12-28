# Cerulean: Flock dashboard style reference

> Open skies, a clean white page, and one grotesque doing all the talking

**Foundation:** `@cerulean-works/ui`. Colours, type, radius, focus, motion and the shared parts (sidebar, page header, palette, tables, pickers, dialogs) come from the library, and its `docs/design.md` is the rule book: Linear is the benchmark, restraint first, and the visual check before anything ships. This file holds only what is Flock's own.

**Theme:** light, dark or the system's, chosen on the account page and kept in the `flock-theme` cookie (ui's `Appearance`).

Cerulean should feel like a small group of people doing serious work in a very large world. The sky image on the signed-out pages carries the distance and the atmosphere; everything else is a quiet, precise instrument. Surfaces are flat, type is one sans-serif family, and colour is reserved for information: links, focus, run states and chart series.

## Tokens

Every role derives from one accent, Cerulean's reading blue `#145a9a`, set as `--theme-accent` in `src/routes/layout.css`; ui computes the rest for light and dark. Flock declares only what ui has no token for: the code-highlighting palette and a stronger dark current row in the sidebar. Components use the tokens (`bg-card`, `text-muted-foreground`, `border-divider`, `bg-state-*`), never hex values. Chart series take ui's `SERIES_HEX`.

### Type

Host Grotesk for everything (ui's `font-sans`), the system monospace for run IDs, commands, config keys and logs. Hierarchy comes from size and space, not weight jumps. The scale is ui's:

| Token          | Size | Line | Use                                                   |
| -------------- | ---- | ---- | ----------------------------------------------------- |
| `text-micro`   | 11px | 16px | Key caps, avatar initials                             |
| `text-small`   | 12px | 16px | Captions, dates, axis ticks                           |
| `text-body`    | 13px | 20px | Rows, table cells, menus, most text                   |
| `text-large`   | 15px | 22px | Section headings, dialog titles                       |
| `text-title`   | 20px | 28px | Big figures on Home's tiles, the sign-in card's title |
| `text-display` | 28px | 34px | Home's welcome, a full-screen chart's title           |

Weights: 400 for text, 500 for the current navigation item, table headers and compact emphasis. `tabular-nums` wherever numbers line up or update in place. Sentence case; no tiny all-caps labels.

## Components

### Mark and wordmark

The supplied gradient disc (`LogoMark`) followed by "Flock" in Host Grotesk 500. Keep the disc round and its colours intact; never redraw it, recolour it, or replace it with a CSS gradient.

### Sky (signed-out pages)

`AuthShell` fills the page with the sky and centres the form on a 360px card above it, the mark and the title centred at its head (no subtitles): a daytime sky in light mode, the night sky in dark. Text always sits on the card, never on the sky itself.

### Page header

ui's `PageHeader`: one 44px row with the trail (org / project / ...), the page's title as its last step, then the page's marks and quiet actions on the right. Under it, ui's `ViewBar` for view tabs, filters and display. No pulse in the header: a live dot is still.

### Sidebar

ui's `Sidebar`, on the base plane. The org switcher at the top; the project in view opens in place in the Projects list (its runs, groups, datasets and models one step in), and the sidebar never changes shape under the pointer. `[` hides it fully and at once; ui keeps its shown state and width in its cookie, which the server reads for the first paint.

### Keyboard

The one keyboard model of ui's `docs/design.md`: ⌘K for the palette, arrows first (J and K are aliases), Enter or Right opens, Esc or Left goes back, X ticks, "g" then a letter goes somewhere, "?" lists every key. Every action on ticked runs has a key and a ⌘K row; hints and menus show the key.

### Motion

Only where it confirms or orients, about 120 to 200 ms and ease-out (ui's default for a bare `transition-*`). Menus, pickers and popovers open instantly; the palette and dialogs keep a short fade. Pages render complete: no arrival or stagger. Home's chart carousels rotate every 6 s with one quick fade.

### Loading

Links read their page ahead on hover (`data-sveltekit-preload-data`), and the palette reads its resting row's page. The progress bar and loading marks show only past 400 ms; a fast page shows no loading state at all.

### State marks

One per run: a still dot in the state colour and the plain word. Finished is muted, so the eye lands on what's running or failed. On a phone, tables show the dot alone.

### Actions

One filled button for a form's primary action; everything else is outline, ghost, or quiet in a view bar. Destructive actions sit in row menus, or last on a settings page under a rule, never beside everyday controls.

## Don'ts

- No cream, beige or warm tints, paper grain, textures, serif display type or brown accents.
- No left-border callouts, decorative rules, boxes inside boxes or drop shadows on in-page content.
- No helper paragraphs that restate a title: a hint on the title or a docs link instead.
- No text on the sky, and no CSS stand-in for the logo.
