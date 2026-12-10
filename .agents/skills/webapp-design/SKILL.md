---
name: webapp-design
description: >
  UX/UI design method for real web apps you own the code of — dashboards, control panels,
  editors, tools, admin pages, landing pages. Use BEFORE writing or changing any HTML/CSS
  that a person will look at: new page, new panel, new component, restyling, "make it look
  better", "make it nicer", "add a screen", "improve the layout", "it looks ugly",
  "make it usable on a phone". Covers design tokens, layout skeletons, component specs,
  the states everyone forgets (loading/empty/error/stale), density, motion, accessibility
  and responsive verification. Not for claude.ai Artifacts (use artifact-design) and not
  for charts (use dataviz).
---

# Web app design

Goal: the app looks deliberate, and every control tells the truth about what it will do.
Beauty here is a side effect of consistency + honest states, not of decoration.

## Step 0 — never redesign blind

Before writing one line of CSS, read what already exists:

- the page's current CSS (`:root` block especially) and one representative page
- any sibling pages that must keep matching it

Extract the existing token set and reuse it. A new screen that invents its own blue is
worse than a plain screen that matches. **Extend the system, don't fork it.**

If there is no system yet, create one once, in one file, and point everything at it.

## The method

### 1. Name the job of the screen, in one sentence

"Operator sees which modules are online and opens one." Everything that does not serve
that sentence is secondary and must look secondary. Write the sentence down; it decides
the visual hierarchy for you.

### 2. Tokens before pixels

Never hardcode a color, radius or gap inside a component. Everything comes from
`:root` custom properties. See `references/tokens.md` for the contract and a
dark-first default set.

### 3. Layout skeleton before content

Pick one of four skeletons and commit:

| Skeleton | Use for |
|---|---|
| **Single column, max-width** | Lists, settings, docs, hubs. `max-width` 900–1100px, centered. |
| **Viewport + side panel** | Editors, 3D tools, anything with a canvas. Fixed-width panel, flexible canvas. |
| **Card grid** | Collections of equal things. `repeat(auto-fit,minmax(min(300px,100%),1fr))`. |
| **Toolbar + body + status bar** | Control apps with persistent global actions. |

The skeleton is a flex/grid container with named regions. Content goes in after.

### 4. Components from the spec sheet

Buttons, inputs, cards, tabs, tables, sliders, toggles, chips, toasts, dialogs — each
has one canonical form. Don't invent a second kind of button. See
`references/components.md`.

### 5. States — the part everyone skips

Every region that shows data needs all five designed, not just the happy one:

1. **loading** — skeleton or a quiet spinner, never a blank hole, never a layout jump
2. **empty** — say what it is, why it's empty, and the one action that fills it
3. **error** — what failed, in plain words, plus a retry control
4. **stale/offline** — data is shown but old; mark it, don't silently lie
5. **success/ready** — the normal case

A control app that goes blank when the network drops is a broken app, however pretty.
See `references/patterns.md`.

### 6. Responsive and verify

Design at 360px first, then let it grow. Rules:

- No fixed `px` width that cannot shrink. Fixed-column grids need narrower tracks at
  each breakpoint, not overflow.
- Break at content, not at device names. Typical: `≤430`, `≤720/860`, `≤1100`,
  `≥1500/1600`.
- `@media (pointer:coarse)` — touch targets ≥36px tall. Always include this.
- The page body must never scroll sideways. Wide things (tables, timelines, code)
  scroll inside their own `overflow-x:auto` container.
- `prefers-reduced-motion: reduce` — kill transitions.

Then actually check it: load the page at 360 / 768 / 1440 and look. If the project has
a responsive test (this repo has `qc/checks/check_responsive.py`), run it.

## Rules that make it look designed

- **One accent.** One accent color carries interaction. Everything else is neutral.
  Semantic colors (ok/warn/err) only for state, never for decoration.
- **4px spacing scale.** 4 8 12 16 24 32. No 7px, no 13px.
- **Four type sizes, max.** e.g. 11/12–13/14–15/18–24. Weight and color do the rest.
- **Borders, not shadows, in dark UIs.** Shadows disappear on dark backgrounds; a 1px
  border at a slightly lighter neutral is what reads as an edge.
- **Align everything.** Labels get one shared column width. Numbers right-align or
  center in a fixed track so they never reflow while typing.
- **Density matches the job.** A control panel packed with joints wants 6px gaps and
  12px text. A hub page wants 16px padding and 15px text. Don't apply one density
  everywhere.
- **Motion: 120–180ms, `transform`/`opacity` only.** Anything slower feels broken;
  animating layout properties causes jank.
- **Hover is not a state on touch.** Every hover affordance needs a non-hover equivalent.

## Never

- A CDN `<link>`/`<script>` if the project vendors its dependencies — check first.
- Color as the only signal (colorblind users, and it fails in screenshots).
- Placeholder text used as the label.
- A disabled button with no explanation of what would enable it.
- Text under 4.5:1 contrast, or `--mut` grey used for anything the user must read.
- More than one primary button in a view.
- Layout that shifts when data arrives (reserve the space).
- Removing an element id or class that scripts/tests depend on while restyling —
  show/hide it, don't delete it.

## Accessibility floor

Real labels tied to inputs, focus rings never removed (restyle instead), keyboard reachable
in DOM order, `aria-live="polite"` on status regions that update by themselves, dialogs
trap focus and close on Escape.

## References

- `references/tokens.md` — token contract + dark-first defaults
- `references/components.md` — canonical component specs
- `references/patterns.md` — app patterns: status, live data, destructive actions, forms,
  the five states
