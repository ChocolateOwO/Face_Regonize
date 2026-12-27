// Keeps a face box on its face while the video moves on. A scan answers for a
// picture that is already old, so each box remembers how its face looked in that
// picture and is moved to where the same pixels are now. Pure arithmetic on small
// grey pictures: no DOM here.

export interface Gray { data: Uint8Array; w: number; h: number }
export interface Patch { x: Int16Array; y: Int16Array; v: Int16Array } // sample points and their brightness

export const FOLLOW_WIDTH = 320; // the grey picture is this wide
const SAMPLES = 20; // per side
const REACH = 24; // grey pixels searched around the last place, each way
const WORST = 30; // mean brightness difference above this is not the same face
const FLAT = 0.6; // nor is a match this close to what a blank wall would score

export function toGray(rgba: Uint8ClampedArray, w: number, h: number): Gray {
  const data = new Uint8Array(w * h);
  for (let i = 0; i < data.length; i++) data[i] = (rgba[4 * i] * 77 + rgba[4 * i + 1] * 150 + rgba[4 * i + 2] * 29) >> 8;
  return { data, w, h };
}

/** The look of the box [x1, y1, x2, y2] (grey-picture pixels), without its edges, which are mostly background. */
export function makePatch(g: Gray, [x1, y1, x2, y2]: number[]): Patch {
  const x: number[] = [], y: number[] = [], v: number[] = [];
  for (let j = 0; j < SAMPLES; j++) {
    for (let i = 0; i < SAMPLES; i++) {
      const px = Math.round(x1 + (x2 - x1) * (0.1 + 0.8 * (i + 0.5) / SAMPLES));
      const py = Math.round(y1 + (y2 - y1) * (0.1 + 0.8 * (j + 0.5) / SAMPLES));
      if (px < 0 || py < 0 || px >= g.w || py >= g.h) continue;
      x.push(px); y.push(py); v.push(g.data[py * g.w + px]);
    }
  }
  const mean = v.reduce((a, b) => a + b, 0) / (v.length || 1);
  return { x: Int16Array.from(x), y: Int16Array.from(y), v: Int16Array.from(v, (n) => n - mean) };
}

// Mean difference at one offset, blind to the picture getting lighter or darker.
// Points outside the picture count as a blank wall: leaving them out made places half
// over the edge the easiest match, and boxes jumped up there while a person walked by.
function miss(g: Gray, p: Patch, dx: number, dy: number, seen: Int16Array): number {
  let n = 0, sum = 0;
  for (let k = 0; k < p.v.length; k++) {
    const px = p.x[k] + dx, py = p.y[k] + dy;
    if (px < 0 || py < 0 || px >= g.w || py >= g.h) { seen[k] = -1; continue; }
    seen[k] = g.data[py * g.w + px];
    sum += seen[k]; n++;
  }
  if (n < p.v.length / 2) return Infinity;
  const mean = sum / n;
  let total = 0;
  for (let k = 0; k < p.v.length; k++) total += Math.abs(seen[k] < 0 ? p.v[k] : seen[k] - mean - p.v[k]);
  return total / p.v.length;
}

/** Where the patch is now, as an offset from where it was taken, or null when it is nowhere near the last one. */
export function follow(g: Gray, p: Patch, last: [number, number]): [number, number] | null {
  const seen = new Int16Array(p.v.length);
  const wall = p.v.reduce((a, n) => a + Math.abs(n), 0) / (p.v.length || 1);
  let best: [number, number] = last, score = miss(g, p, last[0], last[1], seen);
  const search = (reach: number, step: number) => {
    const [cx, cy] = best;
    for (let dy = cy - reach; dy <= cy + reach; dy += step) {
      for (let dx = cx - reach; dx <= cx + reach; dx += step) {
        const s = miss(g, p, dx, dy, seen);
        if (s < score) { score = s; best = [dx, dy]; }
      }
    }
  };
  search(REACH, 2); // a face far away is under 20 grey pixels wide: bigger steps jump over it
  search(3, 1);
  return score <= Math.min(WORST, FLAT * wall) ? best : null;
}

/** A face box on the station's picture. */
export interface Box {
  bbox: number[];
  label: string;
  known: boolean;
  seen: number; // last scan that found this face
  named: number; // last scan that itself said the registered name
  patch?: Patch; // how the face looked in that scan's picture
  off?: [number, number]; // how far it has moved since, in grey-picture pixels
  lost?: number; // since when its face is not found near the box any more
}

const LOST_MS = 200; // a blurred picture or two must not make a box blink

/** Moves the box to its face in this picture. False: the face has been gone from
 * there too long, so the box must not be drawn over the empty place. */
export function track(g: Gray, box: Box, now: number): boolean {
  if (!box.patch) return true;
  const at = follow(g, box.patch, box.off ?? [0, 0]);
  if (at) { box.off = at; box.lost = undefined; return true; }
  box.lost ??= now;
  return now - box.lost < LOST_MS;
}

const LONGEST_NAME = 40; // letters; the picture is 40 em wide and no letter is much over 1 em

export function shortName(label: string): string {
  const letters = Array.from(label);
  return letters.length > LONGEST_NAME ? letters.slice(0, LONGEST_NAME - 1).join("") + "…" : label;
}

/** Where a name starts so that all of it stays in a picture `w` wide: over its box, or
 * pushed in from the edge. `wide` is the drawn width of the name. */
export function namePlace(left: number, top: number, wide: number, w: number): { x: number; y: number } {
  const size = w / 40;
  return { x: Math.max(0, Math.min(left, w - wide)), y: Math.max(top - w / 160, size) };
}

export interface ScanFace {
  bbox: number[];
  status: string;
  name?: string;
  codename?: string | null;
  linked_name?: string;
  hide_name?: boolean;
  name_taken?: boolean; // looks like someone whose name a stronger face in the picture has
}

const BOX_HOLD_MS = 700; // a face the detector misses keeps its box this long
const NAME_HOLD_MS = 4000; // a name outlasts frames that cannot tell who it is

function overlap([x1, y1, x2, y2]: number[], [a1, b1, a2, b2]: number[]): number {
  const inter = Math.max(0, Math.min(x2, a2) - Math.max(x1, a1)) * Math.max(0, Math.min(y2, b2) - Math.max(y1, b1));
  return inter / ((x2 - x1) * (y2 - y1) + (a2 - a1) * (b2 - b1) - inter);
}

// The boxes of the last scans joined with this one, so that nothing blinks.
// `sent` is the grey copy of the scanned picture, `scale` its pixels per grey pixel:
// an old box counts where its face is in that picture, not where it was first found,
// and one whose face is not there any more is dropped: it must not stay over the
// background, nor give its name to somebody else who stands in that place now.
// `offs` are the offsets the boxes had when that picture was taken; they move on meanwhile.
export function holdBoxes(before: Box[], found: ScanFace[], now: number, sent: Gray | null, scale: number, offs = before.map((b) => b.off)): Box[] {
  // `moved`: how far a box already went on after that picture, so its new place starts from there.
  const free = before.flatMap((b, i) => {
    const near = offs[i] ?? [0, 0];
    const at = sent && b.patch ? follow(sent, b.patch, near) : near;
    if (!at) return [];
    const [dx, dy] = at;
    const bbox = [b.bbox[0] + dx * scale, b.bbox[1] + dy * scale, b.bbox[2] + dx * scale, b.bbox[3] + dy * scale];
    return [{ ...b, bbox, was: b, moved: [(b.off?.[0] ?? dx) - dx, (b.off?.[1] ?? dy) - dy] as [number, number] }];
  });
  const given = (f: ScanFace) => (f.hide_name ? undefined : f.status === "matched" ? f.name : f.linked_name);
  // A name this scan gives to one face is not held on another one: one picture, one face per name.
  const taken = new Set(found.map((f) => given(f) || f.codename));
  const after = found.map((f) => {
    let at = -1;
    free.forEach((b, i) => { if (overlap(f.bbox, b.bbox) > (at < 0 ? 0.2 : overlap(f.bbox, free[at].bbox))) at = i; });
    const old = at < 0 ? undefined : free.splice(at, 1)[0];
    const off = old?.moved;
    const name = given(f), keep = old && !f.name_taken && !taken.has(old.label);
    if (name) return { bbox: f.bbox, label: name, known: true, seen: now, named: now, off };
    if (keep && old.known && now - old.named < NAME_HOLD_MS) return { ...old.was, bbox: f.bbox, seen: now, off };
    // A box-only scan has no codename: keep the one of the same face.
    const label = f.codename || (keep && !old.known ? old.label : "Unknown");
    return { bbox: f.bbox, label, known: false, seen: now, named: 0, off };
  });
  return [...after, ...free.filter((b) => now - b.seen < BOX_HOLD_MS)
    .map((b) => (taken.has(b.label) ? { ...b.was, label: "Unknown", known: false, named: 0 } : b.was))];
}
