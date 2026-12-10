# Design tokens

## The contract

Every visual value a component uses comes from a custom property in `:root`. A component
that hardcodes `#4da3ff` is a bug — when the accent changes, that one spot stays wrong.

Minimum viable token set (dark-first, which is what control apps and tools want):

```css
:root{
  /* surface — three depths is enough */
  --bg:#10141a;      /* page */
  --card:#1a212b;    /* raised panel, header, sidebar */
  --sunk:#0d1117;    /* inset: inputs, list rows, chips inside a card */
  --line:#2a3442;    /* every border */

  /* text */
  --txt:#dce3ec;     /* body */
  --mut:#8b98a9;     /* labels, hints, secondary — never for critical text */

  /* one accent + semantics */
  --acc:#4da3ff;
  --on-acc:#06121f;  /* text ON the accent — always define this, never assume white */
  --ok:#3ecf8e;
  --warn:#ffb454;
  --err:#ff6b6b;

  /* shape + rhythm */
  --r-sm:7px; --r-md:10px; --r-lg:12px;
  --sp-1:4px; --sp-2:8px; --sp-3:12px; --sp-4:16px; --sp-6:24px;

  /* type */
  --f-ui:system-ui,Segoe UI,Roboto,sans-serif;
  --f-mono:ui-monospace,Consolas,monospace;
}
```

## Rules

- **Three surface depths, no more.** page → card → sunk. A fourth depth stops reading as
  depth and starts reading as noise.
- **`--on-acc` is mandatory.** The text color on top of the accent is a token, not a guess.
  Check it against the accent at 4.5:1.
- **Semantic colors are state only.** `--ok` means a thing is healthy. It does not mean
  "this button is nice".
- **Radius pairs with size.** Small controls `--r-sm`, cards `--r-md`, page-level panels
  `--r-lg`. Mixing radii inside one component looks accidental.
- **`--mut` is a demotion, not a style.** If the user must read it to operate the app, it
  is `--txt`.

## Adding a token

Only when the value appears in **three or more** places, or when it must change together
across places. One-off values stay inline; a token per value is its own kind of mess.

## Light mode

Only add it if someone asked. If the project has declared dark as the permanent default,
adding a light theme is scope you were not given. When you do add it, flip the surface
tokens and re-check `--on-acc` — the accent that works on `#10141a` usually needs a darker
variant on white.

## Contrast checking

Body text on its background ≥ 4.5:1. Large text (≥18px bold or ≥24px) ≥ 3:1. Borders and
disabled text are exempt but should still be visible. If a color fails, change the color —
do not add a text-shadow.
