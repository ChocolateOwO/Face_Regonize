// Visitors page section: per activity point, who passed, was interested and really played, plus the admin's point settings.
import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPutJson } from "../api/client";
import { Badge, Button, Card, Input, Spinner, useKeptHeight } from "./ui";

interface Setup {
  mode: "quick" | "interest";
  stay_seconds: number;
  min_face_px: number;
  pick: boolean;
  signal: boolean;
  timeout_s: number;
}

interface Point {
  zone: string;
  setup: Setup;
  passed: { total: number; now: number };
  interested: { total: number; now: number };
  played: { total: number; now: number; rounds: number | null; unnamed_rounds: number; guessed: number; seconds: number; estimate: boolean };
}

const REFRESH_MS = 10000;

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function Figure({ label, total, now, estimate }: { label: string; total: number; now: number; estimate?: boolean }) {
  return (
    <div className="min-w-0">
      <div className="text-xs text-gray-500">{label}</div>
      <div className="text-2xl font-semibold text-gray-900">{total}</div>
      <div className="text-xs text-gray-500">now {now}</div>
      {estimate && <Badge tone="warn">estimate</Badge>}
    </div>
  );
}

function SetupForm({ zone, setup, onSaved }: { zone: string; setup: Setup; onSaved: () => void }) {
  const [s, setS] = useState(setup);
  const [message, setMessage] = useState("");
  async function save() {
    try {
      await apiPutJson("/api/zones/points", { zone, ...s });
      setMessage("Saved");
      onSaved();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Could not save");
    }
  }
  const number = (key: "stay_seconds" | "min_face_px" | "timeout_s", label: string) => (
    <label className="text-sm text-gray-600">
      {label}
      <Input type="number" min={0} value={s[key]} onChange={(e) => setS({ ...s, [key]: Math.max(0, Math.floor(Number(e.target.value) || 0)) })} />
    </label>
  );
  const tick = (key: "pick" | "signal", label: string) => (
    <label className="flex items-center gap-2 text-sm text-gray-700 min-h-8">
      <input type="checkbox" checked={s[key]} onChange={(e) => setS({ ...s, [key]: e.target.checked })} />
      {label}
    </label>
  );
  return (
    <div className="mt-2 space-y-2">
      <label className="block text-sm text-gray-600">
        Who counts as interested
        <select value={s.mode} onChange={(e) => setS({ ...s, mode: e.target.value as Setup["mode"] })} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm">
          <option value="quick">Anyone the camera sees (fast events)</option>
          <option value="interest">Only those who stay and come close</option>
        </select>
      </label>
      {s.mode === "interest" && (
        <div className="grid gap-2 sm:grid-cols-2">
          {number("stay_seconds", "Stays at least (seconds)")}
          {number("min_face_px", "Face at least (pixels wide, 0 = any)")}
        </div>
      )}
      {tick("pick", "Show faces on the game screen so someone picks who is playing")}
      {tick("signal", "The game reports when a round starts and ends")}
      {s.pick && number("timeout_s", "Wait for a pick (3 to 60 seconds)")}
      <div className="flex items-center gap-3">
        <Button onClick={save}>Save point</Button>
        <span className="text-sm text-gray-500" role="status">{message}</span>
      </div>
    </div>
  );
}

export default function PointCounts({ isAdmin }: { isAdmin: boolean }) {
  const [points, setPoints] = useState<Point[] | null>(null);
  const [since, setSince] = useState(today);
  const [until, setUntil] = useState(today);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const kept = useKeptHeight("points", 300);

  const load = useCallback(() => {
    if (!since || !until) return;
    apiGet(`/api/zones/counts?since=${since}&until=${until}`)
      .then((data) => {
        setPoints(data);
        setError("");
      })
      .catch((e) => setError(e.message));
  }, [since, until]);

  useEffect(() => {
    load();
    const id = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  async function add() {
    if (!name.trim()) return;
    try {
      await apiPutJson("/api/zones/points", { zone: name.trim() });
      setName("");
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not add the point");
    }
  }

  return (
    <div ref={points ? kept.ref : undefined} style={points ? undefined : kept.style} className="mb-4 flex flex-col">
    <Card className="flex-1">
      <h2 className="text-base font-semibold text-gray-900">Points</h2>
      <p className="text-xs text-gray-500 mb-2">Different people: the big number is over the dates chosen, "now" is this moment.</p>
      <div className="flex flex-wrap gap-3 mb-3">
        <label className="text-sm text-gray-600">
          From
          <Input type="date" value={since} max={until} onChange={(e) => setSince(e.target.value)} />
        </label>
        <label className="text-sm text-gray-600">
          To
          <Input type="date" value={until} min={since} onChange={(e) => setUntil(e.target.value)} />
        </label>
      </div>
      {error && <p className="text-sm text-red-600 mb-2" role="alert">{error}{points && " (showing the last numbers received)"}</p>}
      {!points ? (
        !error && <Spinner />
      ) : points.length === 0 ? (
        <p className="text-sm text-gray-500">No point has seen anyone in these dates.</p>
      ) : (
        <ul className="divide-y divide-gray-200">
          {points.map((p) => (
            <li key={p.zone} className="py-3">
              <h3 className="font-medium text-gray-900 break-words">{p.zone}</h3>
              <div className="grid grid-cols-3 gap-3 mt-1">
                <Figure label="Passed" {...p.passed} />
                <Figure label="Interested" {...p.interested} />
                <Figure label="Played" total={p.played.total} now={p.played.now} estimate={p.played.estimate} />
              </div>
              {p.played.rounds !== null && (
                <p className="text-xs text-gray-500 mt-1">
                  {p.played.rounds} round(s), {p.played.unnamed_rounds} with no player picked, {p.played.guessed} player(s) guessed, {Math.round(p.played.seconds / 60)} min played
                </p>
              )}
              {isAdmin && (
                <details className="text-sm mt-1">
                  <summary className="cursor-pointer text-indigo-600 min-h-8">Point settings</summary>
                  <SetupForm zone={p.zone} setup={p.setup} onSaved={load} />
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
      {isAdmin && (
        <div className="flex flex-wrap items-end gap-2 mt-3">
          <label className="text-sm text-gray-600">
            Add a point (zone or camera name)
            <Input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
          </label>
          <Button onClick={add}>Add</Button>
        </div>
      )}
    </Card>
    </div>
  );
}
