import { useCallback, useEffect, useState } from "react";
import { apiDelete, apiGet, apiPostJson, apiPutJson } from "../api/client";
import { Button, Card, Input } from "./ui";

type Kind = "passage" | "entrance" | "activity" | "other";
interface Link {
  type: "app" | "hardware";
  name: string;
  url: string;
}
interface Setup {
  name: string;
  kind: Kind;
  zone: string;
  links: Link[];
}
interface Pass {
  zone: string;
  camera: string;
  name: string;
  codename: string;
  at: string;
}

const KINDS: Record<Kind, string> = {
  passage: "Walkway (people pass)",
  entrance: "Entrance",
  activity: "Activity or booth",
  other: "Other",
};
const EMPTY: Setup = { name: "", kind: "passage", zone: "", links: [] };
const REFRESH_MS = 5000;
const FIELD = "w-full px-3 py-2 border border-gray-300 rounded-lg text-sm bg-white";

const message = (e: unknown) => (e instanceof Error ? e.message : "Could not reach the server");

function CameraForm({ id, label, saved, onSaved }: { id: string; label: string; saved?: Setup; onSaved: () => void }) {
  const [form, setForm] = useState<Setup>(saved ?? EMPTY);
  const [note, setNote] = useState("");
  const set = (change: Partial<Setup>) => {
    setForm((f) => ({ ...f, ...change }));
    setNote("");
  };
  const setLink = (i: number, change: Partial<Link>) =>
    set({ links: form.links.map((l, n) => (n === i ? { ...l, ...change } : l)) });

  async function save() {
    try {
      await apiPutJson(`/api/zones/cameras/${encodeURIComponent(id)}`, form);
      setNote("Saved");
      onSaved();
    } catch (e) {
      setNote(message(e));
    }
  }

  async function test(url: string) {
    setNote("Sending a test message…");
    try {
      const r = await apiPostJson("/api/zones/test-link", { url });
      setNote(r.ok ? `It works: ${r.detail}` : `No answer: ${r.detail}`);
    } catch (e) {
      setNote(message(e));
    }
  }

  async function clear() {
    try {
      await apiDelete(`/api/zones/cameras/${encodeURIComponent(id)}`);
      setForm(EMPTY);
      setNote("Removed. This camera records no passes now.");
      onSaved();
    } catch (e) {
      setNote(message(e));
    }
  }

  return (
    <details className="border border-gray-200 rounded-lg" data-testid="camera-setup-row">
      <summary className="cursor-pointer px-3 py-2 text-sm">
        <span className="font-medium text-gray-900">{saved?.name || label}</span>{" "}
        <span className="text-gray-500">
          {saved ? `${saved.zone || "no place named"} · ${KINDS[saved.kind]} · ${saved.links.length} linked` : "not set up"}
        </span>
      </summary>
      <div className="px-3 pb-3 flex flex-col gap-3">
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="text-sm text-gray-600">
            Camera name
            <Input value={form.name} placeholder={label} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label className="text-sm text-gray-600">
            Place in the event
            <Input value={form.zone} placeholder="e.g. Central hall walkway" onChange={(e) => set({ zone: e.target.value })} />
          </label>
          <label className="text-sm text-gray-600">
            Kind of place
            <select className={FIELD} value={form.kind} onChange={(e) => set({ kind: e.target.value as Kind })}>
              {Object.entries(KINDS).map(([value, text]) => (
                <option key={value} value={value}>{text}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="text-sm text-gray-600">
          When somebody arrives, tell these
          {form.links.map((link, i) => (
            <div key={i} className="flex flex-wrap gap-2 mt-2">
              <select className="px-2 py-2 border border-gray-300 rounded-lg text-sm bg-white" value={link.type}
                aria-label="Link type" onChange={(e) => setLink(i, { type: e.target.value as Link["type"] })}>
                <option value="app">App</option>
                <option value="hardware">Hardware</option>
              </select>
              <div className="w-40"><Input value={link.name} placeholder="Name" aria-label="Link name" onChange={(e) => setLink(i, { name: e.target.value })} /></div>
              <div className="flex-1 min-w-48"><Input value={link.url} placeholder="http://192.168.1.50/arrived" aria-label="Link address" onChange={(e) => setLink(i, { url: e.target.value })} /></div>
              <Button variant="secondary" disabled={!link.url} onClick={() => test(link.url)}>Test</Button>
              <Button variant="secondary" onClick={() => set({ links: form.links.filter((_, n) => n !== i) })}>Remove link</Button>
            </div>
          ))}
          <div className="mt-2">
            <Button variant="secondary" disabled={form.links.length >= 8}
              onClick={() => set({ links: [...form.links, { type: "app", name: "", url: "" }] })}>
              Add app or hardware
            </Button>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={save}>Save</Button>
          {saved && <Button variant="secondary" onClick={clear}>Remove setup</Button>}
          <span className="text-sm text-gray-600" role="status">{note}</span>
        </div>
      </div>
    </details>
  );
}

/** What each camera is for, and who passed which place. */
export default function CameraSetup({ cameras }: { cameras: { id: string; label: string }[] }) {
  const [setups, setSetups] = useState<Record<string, Setup> | null>(null);
  const [passes, setPasses] = useState<Pass[]>([]);
  const [zone, setZone] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(() => {
    apiGet("/api/zones/cameras").then(setSetups).catch((e) => setError(message(e)));
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    let gone = false;
    const read = () =>
      apiGet(`/api/zones/passes?limit=50${zone ? `&zone=${encodeURIComponent(zone)}` : ""}`)
        .then((rows) => {
          if (gone) return;
          setPasses(rows);
          setError("");
        })
        .catch((e) => !gone && setError(message(e)));
    read();
    const timer = window.setInterval(read, REFRESH_MS);
    return () => {
      gone = true;
      window.clearInterval(timer);
    };
  }, [zone]);

  const zones = [...new Set(Object.values(setups ?? {}).map((s) => s.zone).filter(Boolean))];

  return (
    <Card className="mt-4">
      <h2 className="text-sm font-semibold text-gray-900">Camera setup</h2>
      <p className="text-sm text-gray-500 mb-3">
        Say where each camera is and what to tell when somebody arrives. A camera that is not set up records no passes.
      </p>
      {error && <p className="text-sm text-red-600 mb-2">{error}</p>}
      <div className="flex flex-col gap-2">
        {cameras.length === 0 && <p className="text-sm text-gray-400">Tick a camera to set it up.</p>}
        {setups && cameras.map((c) => <CameraForm key={c.id} id={c.id} label={c.label} saved={setups[c.id]} onSaved={load} />)}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 mt-5 mb-2">
        <h2 className="text-sm font-semibold text-gray-900">Who passed</h2>
        <select className="px-2 py-1.5 border border-gray-300 rounded-lg text-sm bg-white" value={zone}
          aria-label="Show one place" onChange={(e) => setZone(e.target.value)}>
          <option value="">All places</option>
          {zones.map((z) => <option key={z} value={z}>{z}</option>)}
        </select>
      </div>
      {passes.length === 0 ? (
        <p className="text-sm text-gray-400">Nobody has passed a set-up camera yet.</p>
      ) : (
        <ul className="max-h-72 overflow-y-auto divide-y divide-gray-100">
          {passes.map((p, i) => (
            <li key={`${p.at}-${i}`} className="flex flex-wrap justify-between gap-x-4 py-1.5 text-sm">
              <span className="font-medium text-gray-900 break-words">{p.name || p.codename || "Deleted person"}</span>
              <span className="text-gray-500">{p.zone} · {new Date(p.at).toLocaleTimeString()}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
