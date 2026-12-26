// Keeps a face box on its face while the video moves on. A scan answers for a
// picture that is already old, so each box remembers how its face looked in that
// picture and is moved to where the same pixels are now. Pure arithmetic on small
// grey pictures: no DOM here.

export interface Gray { data: Uint8Array; w: number; h: number }
export interface Patch { x: Int16Array; y: Int16Array; v: Int16Array } // sample points and their brightness

export const FOLLOW_WIDTH = 320; // the grey picture is this wide
const SAMPLES = 20; // per side
const REACH = 32; // grey pixels searched around the last place, each way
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
  for (let k = 0; k < p.v.length; k++) if (seen[k] >= 0) total += Math.abs(seen[k] - mean - p.v[k]);
  return total / n;
}

/** Where the patch is now, as an offset from where it was taken. The last offset stays if it is nowhere near. */
export function follow(g: Gray, p: Patch, last: [number, number]): [number, number] {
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
  search(REACH, 4);
  search(3, 1);
  return score <= Math.min(WORST, FLAT * wall) ? best : last;
}
