# Visitor codenames

Off by default. Turn on in the Visitors page (admin).

## Measured 2026-12-23
Setup: 421 photobooth photos (123 sessions, local only, not in git), 126 registered people,
app face detector. 827 faces found, 714 usable (width >= 80 px, detector score >= 0.65).
No ground truth: "same" pairs assume a session with one face per photo holds one person.

| Pairs | n | median | 95th | 99th | max |
|---|---|---|---|---|---|
| Two faces in one photo (different people) | 663 | 0.073 | 0.217 | 0.321 | 0.516 |
| Same single-person session (assumed same) | 148 | 0.783 | 0.959 | 1.0 | 1.0 |

Same-session pairs: 5th percentile 0.557. 97 faces scored >= 0.45 against a registered
person, all of them belonging to 5 registered people.

| match / learn / new | codenames | unsure, skipped | two people merged (same photo) | single-person sessions split |
|---|---|---|---|---|
| 0.45 / 0.55 / 0.35 (default) | 112 | 22 | 0 | 2 of 38 |
| 0.40 / 0.50 / 0.30 | 107 | 42 | 1 | 2 of 37 |
| 0.45 / 0.50 / 0.30 | 107 | 48 | 0 | 2 of 37 |
| 0.50 / 0.60 / 0.40 | 120 | 18 | 0 | 2 of 39 |
| 0.35 / 0.45 / 0.25 | 93 | 107 | 2 | 2 of 35 |

The defaults stay. Not measured: live CCTV angles and distance.
