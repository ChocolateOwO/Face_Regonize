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

## When a codename gets a name

A face that is already known answers on the first frame. An unknown face gets a
codename only after `new_frames` (3) clear frames that match each other within
15 seconds, so one blurred or turned frame does not become a second person. A new
codename then keeps learning until it has 5 different pictures. The registered
name waits:

(A photobooth or other single-photo caller sends `still=true` to `identify`, so
one clear photo is enough.)

- A frame counts for a person only if it scores at least `match_threshold` (0.45)
  and beats the second-best registration by `link_margin` (0.10).
- `link_frames` (5) clear frames are needed, and 70% of recent frames must agree.
- One codename links to at most one registration. Close scores stay unlinked and
  the Visitors page offers the two nearest names for staff to pick.
- Staff link or unlink is final; nothing relinks it automatically.

Checked by the owner on 2026-12-23: the pairs at 0.45 and above were correct;
0.35 was a wrong person, 0.39 a right one, and one photobooth face scored
0.36 / 0.37 against two different registrations (both rejected by the margin;
those two registrations score only 0.30 against each other).

Replayed on the same photobooth sets with these rules: 114 codenames, 4 named
automatically (all inside the owner-checked set), 4 left for staff with a
candidate. Margin 0.05 to 0.15 and 3 or 5 frames gave the same counts.
`observe` took 7 ms median, 10 ms at the 95th percentile, per face, on top of
detection (126 registrations, this PC). Live camera delay is not measured.
One pair of registrations scores 0.75: possibly the same person registered twice.

## Turned heads and duplicate codenames

A side view gives an embedding that matches nobody, not even its owner (measured on one
person, 2026-12-24: side against front 0.04 to 0.16, front against front 0.70 to 1.0).
So a face that does not look at the camera (judged from the 5 landmarks) never starts a
codename, is never kept as a picture and never votes for a name. It keeps the codename
that was in the same place on the same camera within 3 seconds, else it is "Unknown".
A clear front view of a stranger is never given a codename by place alone.

If one person still holds two codenames, an admin picks "Same person as..." on the
Visitors page. Pictures, visits and reward claims move across and the other codename is
deleted (this cannot be undone). It is refused when the two are linked to different
participants. Nothing is ever merged automatically.

## One name per person, and learning more views

- A codename linked to a registered participant is shown by that name on the
  CCTV page. Two codenames linked to the same participant are folded into the
  older one.
- A clear, front enough face that matches a codename well is kept as a new
  sample when it looks different from the ones held (up to `max_samples`; the
  most repeated one goes first). It is not learned when another codename scores
  close, or when it is far from the registration photo. An admin can use
  "Forget learned pictures" on the Visitors page.
- CCTV page: "Face boxes: Light" skips the quick box scans to save GPU.

## Where the pictures are kept

By consent group, under the storage folder:

| Who | Folder |
| --- | --- |
| linked to a registration | `visitors/registered/<participant id_first_last>/` |
| no registration data | `visitors/codename/<codename>/` |
| declined consent | none: nothing is kept |

Linking, unlinking and merging move the pictures to the matching folder.

A photo batch keeps two copies under `photo_batches/<batch id>/` with the same
file name: `ORIGINAL/` as uploaded, `MEDIA/` after the face check (declined faces
blurred).

## On the CCTV page

A **Central inference** station draws a box on every face: the registered name (green),
else the codename, else "Unknown" (yellow). "Unknown" is a face that is too small, poor,
unsure, or not yet seen in enough frames. A **Local Agent** station does not record
codenames: it needs `node_agent.py` and Start Detection, and sends only registered people.

## For games and photobooths

`POST /api/visitors/identify` (form fields `photo` JPEG up to 2 MiB, `source`
such as `game-jump`; a signed-in or machine-account bearer token) answers like
`/api/look` with a `codename` on every face, and records the visit under
`source`. Show `codename` when a face has no `name`. A null codename means
tracking is off, the picture is too poor to name somebody new, or the person
declined consent: let them play anyway.

`POST /api/visitors/{codename}/reward` with `{"reward": "..."}` answers
`allowed`, `warn` and `claims_before` under the replay policy.

## Photobooth photos

The photobooth apps are not changed. `backend/tools/tag_photos.py` reads the folder
where the booth keeps its shots (`<data>/storage/captures/`), gives every face a
codename, records the visit under `photobooth`, and writes `photo_tags.csv`
(file, booth session, codenames). Turn tracking on first.

    set FACES_PASSWORD=...
    python backend/tools/tag_photos.py <booth data>/storage/captures --user admin --watch 10

## Speed (measured 2026-12-24, RTX 5070 Ti Laptop, throwaway data)

Matching one face against every kept picture (5 per visitor, 126 registrations):

| Codenames held | Before p50 | After p50 | After p95 |
| --- | --- | --- | --- |
| 100 | 10 ms | 9 ms | 12 ms |
| 500 | 26 ms | 10 ms | 15 ms |
| 2,000 | 104 ms | 30 ms | 40 ms |
| 5,000 | 234 ms | 69 ms | 103 ms |

`POST /api/visitors/identify`, real photos, 1,000 codenames held:

| Clients at once | Photos/s | p50 | p95 | Refused (429) |
| --- | --- | --- | --- | --- |
| 1 | 10 | 93 ms | 150 ms | 0 of 30 |
| 4 | 42 | 91 ms | 136 ms | 0 of 120 |
| 8 | 46 | 173 ms | 208 ms | 3 of 240 |
| 16 | 48 | 362 ms | 399 ms | 47 of 480 |

GPU peak 71 %, 10.8 GB of 12 GB in use. A 429 is the server's normal "busy, retry" answer.
