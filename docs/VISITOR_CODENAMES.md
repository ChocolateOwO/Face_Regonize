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
| do not recognize (staff) | `visitors/declined/<participant id_first_last>/` |

Linking, unlinking, merging and a changed answer move the pictures to the matching folder.

## Consent: one question

Registration and the kiosk ask one thing: may photos showing your face be published?
That the event uses face recognition is a notice, not a question.

| Answer | Recorded as | Recognized and counted | Published or broadcast |
| --- | --- | --- | --- |
| yes | `consented` | yes | shown |
| no | `no_publish` | yes | blurred |
| staff turns recognition off | `declined` | no new visits or pictures | blurred |

A face that may belong to a blurred person is blurred too. A face that matches nobody who said
no is shown.
An earlier plain "no" (kiosk or import) counts as `no_publish`; migration 018 adds that record and
keeps the old one. In imports only words such as "do not recognize" / "ไม่ให้จำหน้า" give `declined`.

Pictures of a `declined` person are only kept: they are not used to recognise or learn anyone.
"Delete face pictures of people who said no after" (Visitors page) applies to them, in days from
the first "no"; 0, the default, never deletes. It removes the pictures only, not the visits.

## Somebody who is not registered

Tap kiosk: after 5 scans with a face but no registered person, the answer is saved under the
codename of the biggest face (`POST /api/pdpa/face-answer`, form fields `photo` and `choice`)
and the screen shows that codename. On "no" their face is blurred in photos and videos
processed from then on. When the codename is linked to a registration, the answer moves to
that person ("no" wins). Staff can lift it on the Visitors page.

The codename can already belong to a registration: codename tracking matches a little more
loosely than the kiosk does. Then only a "no" is written to that person. A "yes" is not,
so a lookalike cannot lift somebody's "no".

Limits:

- It needs codename tracking on. With tracking off the answer cannot be saved and the kiosk
  keeps scanning.
- The blur is found by the face pictures kept for that codename. If the retention purge deletes
  the visitor, their "no" is deleted with them.

## Changing the answer

Published photos are rendered again from the originals:

- No, or recognition off, from the participant page, the kiosk or an import: the face is blurred.
- Yes, recorded by staff on the participant page: the blur is removed.
- Yes from the kiosk or an import: published photos stay blurred.

The page shows how many photos were redone, are waiting (the batch is busy) or failed. Record the
answer again to retry. Copies already downloaded or uploaded to Google Drive are not changed.

## Name or codename

"Show registered names instead of codenames" (Visitors page) is a display switch.
Off shows codenames on the Visitors page, the CCTV face boxes and the zone
passes list. Recognition and attendance lists keep the registered name. Nothing is rewritten: links,
history and codenames stay as they are. A registration made later, or matched from
another camera or app, shows the earlier history under the name too.

A photo batch keeps two copies under `photo_batches/<batch id>/` with the same
file name: `ORIGINAL/` as uploaded, `MEDIA/` after the face check (faces of people
who said no blurred).

## On the CCTV page

A **Central inference** station draws a box on every face: the registered name (green),
else the codename, else "Unknown" (yellow). "Unknown" is a face that is too small, poor,
unsure, or not yet seen in enough frames. A **Local Agent** station does not record
codenames: it needs `node_agent.py` and Start Detection, and sends only registered people.

## How many people

The Visitors page shows today's total. `GET /api/visitors/counts?since=2026-12-25&until=2026-12-27`
(optional `zone`) gives it for any days: `registered` (one per registration), `codename_only`,
`total`, and `declined_approx`. A person who said no is not tracked, so that number comes
from check-ins and earlier visits, is not part of `total`, and is 0 when a zone is given
unless they were seen there before saying no. Someone who was given two codenames counts
twice until an admin merges them.

## Cameras that post to `/api/look`

A camera that is set up in a zone is treated the same: `/api/look` and `/api/look/batch` add a
`codename` to every face, record the visit and feed the point's counts and who-is-playing list.
No picture is written and `kept` is false, unless the sender adds `keep=true`: then face pictures
are kept as for `/api/visitors/identify`. A codename seen only without `keep` stores its face
numbers (not a picture). Other sources, and tracking off, record nothing.

## For games and photobooths

`POST /api/visitors/identify` (form fields `photo` JPEG up to 2 MiB, `source`
such as `game-jump`; a signed-in or machine-account bearer token) answers like
`/api/look` with a `codename` on every face, and records the visit under
`source`. Show `codename` when a face has no `name`. A null codename means
tracking is off, the picture is too poor to name somebody new, or the person
declined consent: let them play anyway.

`POST /api/visitors/{codename}/reward` with `{"reward": "..."}` answers
`allowed`, `warn` and `claims_before` under the replay policy.

## Points: who is playing, and counts

A point is a zone (or a camera name) where a game, booth or check-in happens.

- `GET /api/zones/players?zone=&seconds=10` (signed-in or machine token):
  `{"zone","picker":{"enabled","timeout_s"},"people":[{"id","codename","photo","closest","publish"}]}`.
  Empty unless an admin ticked the picker for that point. Nearest face first, at most 8, no real names.
  A person who said no arrives blurred and is picked by codename.
- `POST /api/zones/plays` `{"zone","app","play_id","event":"start"|"end","players":[id],"guessed":bool}`
  answers `{"ok":true}`. Sending it again changes nothing. Players may be named at the end.
  A round with no end after 30 minutes counts as played with no time.
- `GET /api/zones/counts?since=&until=` (signed-in): per point `passed`, `interested`, `played`,
  each with `total` (different people over the days) and `now` (last 10 seconds). Without a game
  signal or picker, `played` is a copy of `interested` marked `estimate`.
- `PUT /api/zones/points` (admin): `mode` `quick` (seen is enough) or `interest`
  (`stay_seconds`, `min_face_px`), `pick`, `signal`, `timeout_s`. Visits are stored raw, so
  changing a setting recounts the past. Visits from before migration 017 have no face size.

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
