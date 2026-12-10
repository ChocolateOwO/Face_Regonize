# App patterns

## The five states, concretely

For every data region, write all five before styling the happy path.

| State | What the user sees |
|---|---|
| loading | Skeleton blocks matching the final layout, or a quiet inline spinner. Reserve the final height so nothing jumps. |
| empty | One line of what belongs here + the single action that creates the first one. Not "No data". |
| error | Plain sentence of what failed + a Retry button. Keep the last good data visible if you have it, marked stale. |
| stale / offline | Data shown, with a marker: "last seen 40s ago". Never present old data as live. |
| ready | The normal case. |

Test it by killing the backend and reloading. If the page goes blank or lies, it is not done.

## Live data

- Show **when** the data is from, not just what it is. A timestamp or "updated 2s ago"
  costs one line and prevents every "is this thing frozen?" question.
- Poll or stream, then degrade: after N failures, switch the region to stale, keep retrying
  with backoff, and say so.
- Never let an update reorder a list the user is interacting with. Sort keys must be
  stable; new items animate in at their sorted position.
- Values that change fast (positions, temperatures) get `tabular-nums` and a fixed width
  so the layout does not vibrate.

## Destructive and physical actions

Anything that moves hardware, deletes, or is hard to undo:

1. The button says exactly what happens, with the count/target: "Reset 10 joints to 90°".
2. Confirm only when the action is genuinely unrecoverable — a confirm on everything trains
   people to click through.
3. Prefer **undo** over confirm where you can implement it.
4. Show the result. A silent success is indistinguishable from a silent failure.
5. Any control that commands hardware needs a visible stop/estop that is always reachable —
   never behind a tab, never scrolled off.

## Forms

- Group by what the user is deciding, not by what the database stores.
- Sensible defaults filled in; the user should be able to submit without touching most fields.
- Validate on blur, submit on Enter, disable the submit only while in flight.
- Save state must be visible: "Saved", "Unsaved changes", "Saving…". A form that silently
  autosaves needs a persistent indicator.
- Never lose input on error. Re-render with the values the user typed.

## Navigation

- The current location is always visible and always marked.
- Every page is reachable in ≤2 clicks from the entry page.
- Back must work. If tabs change what is shown, put the tab in the URL hash.
- A page that lists things a user opens (a hub) should discover them itself and show the
  ones it cannot reach as offline rather than hiding them.

## Density

Match density to the job on the same page if needed:

- **Tool / control panel**: 12–13px text, 4–8px gaps, fixed grids, everything visible at once.
- **Hub / overview / settings**: 14–15px text, 12–16px padding, cards with air.
- **Docs / help**: 15–16px, 1.6 line height, ~70ch measure.

## Icons and emoji

Fine as a *supplement* to a text label, never as the only label for a destructive or
non-obvious action. Keep the set consistent — one source, one weight. An emoji in a page
title is fine; an emoji as a button's whole meaning is a guess the user has to make.

## Before you call it done

- Load at 360px, 768px, 1440px — no sideways scroll on `body`.
- Tab through the whole page — focus visible everywhere, order matches the layout.
- Kill the backend — every region degrades honestly.
- Zoom to 200% — nothing clipped.
- Compare side by side with the app's other pages — same accent, same radii, same heading
  style. If it looks like a different app, it is wrong even if it is prettier.
