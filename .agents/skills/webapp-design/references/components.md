# Component specs

One canonical form per component. If a screen needs a variant, it is a modifier class on
the same base, never a second component.

## Button

Three kinds only: **primary** (one per view, the thing you came to do), **default**
(everything else), **quiet** (icon/text-only, for row-level actions).

```css
button{background:#243040;border:1px solid var(--line);color:var(--txt);
  border-radius:var(--r-sm);padding:6px 10px;font-size:13px;cursor:pointer}
button:hover{border-color:var(--acc)}
button:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
button.primary{background:var(--acc);border-color:var(--acc);color:var(--on-acc);font-weight:600}
button.danger{border-color:var(--err);color:var(--err)}
button:disabled{opacity:.45;cursor:not-allowed}
```

- Label states the action with a verb: "Send pose", not "OK".
- Destructive buttons are outlined `--err`, never filled — a filled red button invites
  the click you are trying to slow down.
- A disabled button needs adjacent text saying what would enable it.
- Async buttons: keep the width, swap the label to "Sending…", disable while in flight.

## Input / select

```css
input,select{background:var(--sunk);border:1px solid var(--line);color:var(--txt);
  border-radius:var(--r-sm);padding:6px 8px;font-size:13px}
input:focus,select:focus{border-color:var(--acc);outline:none}
input[type=range]{padding:0;flex:1;accent-color:var(--acc)}
```

- Label above or in a fixed-width left column. Never a placeholder-as-label.
- Numeric inputs: fixed track width, `text-align:center`, `min-width:0` so grids don't
  overflow.
- Validation message sits under the field, `--err`, and appears on blur — not on every
  keystroke.
- A slider paired with a number box: both edit the same value, both update live.

## Card

```css
.card{background:var(--card);border:1px solid var(--line);
  border-radius:var(--r-md);padding:var(--sp-4)}
```

Section heading inside a card: small, uppercase, `--acc`, letter-spaced. That one heading
style is what makes dense tool panels scannable.

```css
h2{font-size:13px;color:var(--acc);text-transform:uppercase;
  letter-spacing:.06em;margin-bottom:8px}
```

## Tabs

Show/hide by `data-tab`; **do not move elements in the DOM** — ids that scripts and tests
depend on must stay put.

```css
.tab{background:var(--card);border:1px solid var(--line);color:inherit;
  padding:8px 16px;border-radius:9px;cursor:pointer;font:inherit}
.tab.on{border-color:var(--acc);color:var(--acc);font-weight:600}
```

Selected tab is unmistakable — border + color + weight, not color alone.

## List row (a device, a file, a job)

Flex row: identity → status chip → detail → actions. On narrow screens the row wraps and
the name takes the full first line, actions stretch to full width. Never let the identity
column compress to three characters.

## Status chip

```css
.chip{display:inline-block;border-radius:10px;padding:1px 10px;
  font-size:12px;font-weight:600;color:var(--on-acc);background:var(--ok)}
```

Chip carries **text**, not just color: `online`, `busy`, `offline`. Color reinforces.

## Table

Sticky header, right-aligned numbers, `tabular-nums`, zebra only if rows exceed ~8. Wrap
in `overflow-x:auto` so the page never scrolls sideways. On phones, a wide table becomes
stacked label/value pairs — not a squeezed table.

## Toast

Bottom-right (desktop) / bottom full-width (phone), auto-dismiss 4s for success, **never**
auto-dismiss for errors. `aria-live="polite"`. Max one at a time; a new one replaces the
old. A toast may never be the only place an error is reported.

## Dialog

Use `<dialog>`. Backdrop dims, focus traps, Escape closes, focus returns to the trigger.
Title states the consequence; the confirm button repeats the verb ("Delete 3 sequences"),
not "Yes".

## Slider row (control apps)

```css
.jrow{display:grid;grid-template-columns:96px 1fr 64px;gap:6px;align-items:center}
```

Name column | slider | number box. Fixed name and number tracks so nothing jitters while
dragging. Selected row: name goes `--acc` + bold. Narrower tracks per breakpoint, never
overflow.
