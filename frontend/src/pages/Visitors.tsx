import { useCallback, useEffect, useState } from "react";
import { apiDelete, apiGet, apiPostJson, apiPutJson } from "../api/client";
import { Badge, Button, Card, EmptyState, Input, PageHeader, Spinner, Tabs, useKeptHeight } from "../components/ui";
import PointCounts from "../components/PointCounts";

interface Visit {
  zone: string;
  cameras: string[];
  from: string;
  to: string;
}

interface Visitor {
  codename: string;
  name: string | null;
  person_id: string | null;
  declined: boolean;
  no_publish?: boolean; // unregistered, asked for their picture not to be published
  candidates: { person_id: string; name: string; score: number }[];
  present: boolean;
  last_seen_at: string;
  visits: Visit[];
}

interface Settings {
  enabled: boolean;
  snapshot_seconds: number;
  rejoin_seconds: number;
  retention_days: number;
  declined_retention_days: number;
  show_names: boolean;
  zones: Record<string, string>;
  reward_policy: "allow" | "warn" | "block";
  reward_limit: number;
}

const REFRESH_MS = 10000;

function time(iso: string) {
  return new Date(iso).toLocaleString();
}

function Face({ codename }: { codename: string }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null;
    let gone = false;
    apiGet(`/api/visitors/${encodeURIComponent(codename)}/photo`)
      .then((blob) => {
        if (gone) return;
        url = URL.createObjectURL(blob as Blob);
        setSrc(url);
      })
      .catch(() => {});
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [codename]);
  if (!src) return <div className="w-16 h-16 shrink-0 rounded-lg bg-gray-100" />;
  return <img src={src} alt={codename} className="w-16 h-16 shrink-0 rounded-lg object-cover" />;
}

function SettingsCard({ onSaved }: { onSaved: () => void }) {
  const [s, setS] = useState<Settings | null>(null);
  const [zones, setZones] = useState("");
  const [message, setMessage] = useState("");
  const kept = useKeptHeight("visitor-settings", window.innerWidth < 640 ? 740 : 470);

  const show = useCallback((data: Settings) => {
    setS(data);
    setZones(Object.entries(data.zones).map(([camera, zone]) => `${camera} = ${zone}`).join("\n"));
  }, []);

  useEffect(() => {
    apiGet("/api/visitors/settings").then(show).catch((e) => setMessage(e.message));
  }, [show]);

  if (!s) return <div className="mb-4 flex flex-col" style={kept.style}><Card className="flex-1">{message || <Spinner />}</Card></div>;

  async function save() {
    if (!s) return;
    const map: Record<string, string> = {};
    for (const line of zones.split("\n")) {
      const [camera, ...rest] = line.split("=");
      if (camera.trim() && rest.join("=").trim()) map[camera.trim()] = rest.join("=").trim();
    }
    try {
      show(
        await apiPutJson("/api/visitors/settings", {
          enabled: s.enabled,
          snapshot_seconds: s.snapshot_seconds,
          rejoin_seconds: s.rejoin_seconds,
          retention_days: s.retention_days,
          declined_retention_days: s.declined_retention_days,
          show_names: s.show_names,
          zones: map,
          reward_policy: s.reward_policy,
          reward_limit: s.reward_limit,
        })
      );
      setMessage("Saved");
      onSaved();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Could not save");
    }
  }

  const number = (key: "snapshot_seconds" | "rejoin_seconds" | "retention_days" | "declined_retention_days" | "reward_limit", label: string) => (
    <label className="text-sm text-gray-600">
      {label}
      <Input type="number" min={0} value={s[key]} onChange={(e) => setS({ ...s, [key]: Math.max(0, Math.floor(Number(e.target.value) || 0)) })} />
    </label>
  );

  return (
    <div ref={kept.ref} className="mb-4">
    <Card>
      <label className="flex items-center gap-2 text-sm font-medium text-gray-900 mb-3">
        <input type="checkbox" checked={s.enabled} onChange={(e) => setS({ ...s, enabled: e.target.checked })} />
        Track faces seen by live cameras under a codename
      </label>
      <label className="flex items-center gap-2 text-sm text-gray-700 mb-3">
        <input type="checkbox" checked={s.show_names} onChange={(e) => setS({ ...s, show_names: e.target.checked })} />
        Show registered names instead of codenames
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        {number("snapshot_seconds", "Take a new picture after (seconds)")}
        {number("rejoin_seconds", "Same visit if back within (seconds)")}
        {number("retention_days", "Delete unregistered faces after (days, 0 = never)")}
        {number("declined_retention_days", "Delete face pictures of people who said no after (days, 0 = never)")}
        {number("reward_limit", "Reward limit per person (rounds)")}
        <label className="text-sm text-gray-600">
          Past the limit
          <select
            value={s.reward_policy}
            onChange={(e) => setS({ ...s, reward_policy: e.target.value as Settings["reward_policy"] })}
            className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm"
          >
            <option value="allow">Allow</option>
            <option value="warn">Allow and warn</option>
            <option value="block">Refuse</option>
          </select>
        </label>
        <label className="text-sm text-gray-600">
          Camera zones (one per line: camera id = zone name)
          <textarea value={zones} onChange={(e) => setZones(e.target.value)} rows={3} className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm font-mono" />
        </label>
      </div>
      <div className="flex items-center gap-3 mt-3">
        <Button onClick={save}>Save</Button>
        <span className="text-sm text-gray-500" role="status">{message}</span>
      </div>
    </Card>
    </div>
  );
}

export default function Visitors() {
  // Last answer first, so the settings card does not appear late and push the page down.
  const [isAdmin, setIsAdmin] = useState(() => localStorage.getItem("visitors.admin") !== "0");
  const [visitors, setVisitors] = useState<Visitor[] | null>(null);
  const [error, setError] = useState("");
  const [zone, setZone] = useState("");
  const [showNames, setShowNames] = useState(true);
  const [counts, setCounts] = useState<{
    registered: number; codename_only: number; total: number; declined_approx: number;
  } | null>(null);

  const load = useCallback(() => {
    apiGet("/api/visitors/settings").then((s) => setShowNames(s.show_names)).catch(() => {});
    apiGet("/api/visitors/counts").then(setCounts).catch(() => setCounts(null));
    apiGet("/api/visitors?limit=500")
      .then((data) => {
        setVisitors(data);
        setError("");
      })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    apiGet("/api/auth/me").then((u) => {
      setIsAdmin(u.role === "admin");
      localStorage.setItem("visitors.admin", u.role === "admin" ? "1" : "0");
    }).catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const id = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  const zones = [...new Set((visitors || []).flatMap((v) => v.visits.map((x) => x.zone)))].sort();
  const shown = (visitors || []).filter((v) => !zone || v.visits.some((x) => x.zone === zone));

  async function unlink(codename: string) {
    if (!confirm(`Remove the registered name from ${codename}? The codename and its history stay.`)) return;
    try {
      await apiPostJson(`/api/visitors/${encodeURIComponent(codename)}/unlink`, {});
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not unlink");
    }
  }

  async function link(codename: string, personId: string, name: string) {
    if (!confirm(`Is ${codename} really ${name}?`)) return;
    try {
      await apiPostJson(`/api/visitors/${encodeURIComponent(codename)}/link`, { person_id: personId });
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not link");
    }
  }

  async function forget(codename: string) {
    if (!confirm(`Delete the face pictures learned for ${codename}, keeping the first one?`)) return;
    try {
      await apiDelete(`/api/visitors/${encodeURIComponent(codename)}/samples`);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete the pictures");
    }
  }

  async function allowPublish(codename: string) {
    if (!confirm(`Did ${codename} agree to be published? Their face will no longer be blurred.`)) return;
    try {
      await apiPostJson("/api/pdpa/record", { codenames: [codename], choice: "consented", source: "admin" });
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save the answer");
    }
  }

  async function merge(codename: string, into: string) {
    if (!confirm(`Are ${codename} and ${into} the same person? ${codename} will be folded into ${into}. This cannot be undone.`)) return;
    try {
      await apiPostJson(`/api/visitors/${encodeURIComponent(codename)}/merge`, { into });
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not merge");
    }
  }

  return (
    <div>
      <PageHeader title="Visitors" subtitle="Faces seen by the live cameras, by codename and zone" />
      {isAdmin && <SettingsCard onSaved={load} />}
      <PointCounts isAdmin={isAdmin} />
      <div className="min-h-10 sm:min-h-5 mb-3">
      {counts && (
        <p className="text-sm text-gray-700">
          <b>People today: {counts.total}</b> (registered {counts.registered}, codename only {counts.codename_only}).
          {counts.declined_approx > 0 && ` Said no, not in the total: about ${counts.declined_approx}.`}
        </p>
      )}
      </div>
      {error && (
        <p className="text-sm text-red-600 mb-3" role="alert">
          {error}
          {visitors && " (showing the last list received)"}
        </p>
      )}
      <Tabs
        active={zone}
        onChange={setZone}
        tabs={[{ key: "", label: "All zones", count: visitors?.length }, ...zones.map((z) => ({ key: z, label: z }))]}
      />
      {!visitors ? (
        !error && <Spinner />
      ) : shown.length === 0 ? (
        <EmptyState>No visitors recorded yet. Tracking must be switched on and a live camera running.</EmptyState>
      ) : (
        <div className="grid gap-3 mt-4 lg:grid-cols-2">
          {shown.map((v) => (
            <Card key={v.codename} className="min-w-0 [overflow-wrap:anywhere]">
              <div className="flex gap-3">
                <Face codename={v.codename} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-gray-900 break-words">{(showNames && v.name) || v.codename}</span>
                    {v.present && <Badge tone="good">Here now</Badge>}
                    {!v.person_id && <Badge>Not registered</Badge>}
                    {v.declined && <Badge>No consent</Badge>}
                    {v.no_publish && <Badge>No publish · blurred</Badge>}
                  </div>
                  {showNames && v.name && <div className="text-xs text-gray-500">{v.codename}</div>}
                  <div className="text-xs text-gray-500">Last seen {time(v.last_seen_at)}</div>
                  <details className="text-sm mt-1">
                    <summary className="cursor-pointer text-indigo-600">{v.visits.length} visit(s)</summary>
                    <ul className="mt-1 space-y-1 text-gray-600">
                      {v.visits.map((x, i) => (
                        <li key={i} className="break-words">
                          <b>{x.zone}</b> · {time(x.from)} – {time(x.to)} · {x.cameras.join(", ")}
                        </li>
                      ))}
                    </ul>
                  </details>
                  {isAdmin && v.candidates.length > 0 && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-gray-600">
                      Not sure who. Staff can pick:
                      {v.candidates.map((c) => (
                        <button
                          key={c.person_id}
                          onClick={() => link(v.codename, c.person_id, c.name)}
                          className="min-h-8 max-w-full rounded-lg border border-gray-300 px-2 hover:bg-gray-50"
                        >
                          {c.name} ({c.score.toFixed(2)})
                        </button>
                      ))}
                    </div>
                  )}
                  {isAdmin && (visitors?.length ?? 0) > 1 && (
                    <select
                      value=""
                      onChange={(e) => e.target.value && merge(v.codename, e.target.value)}
                      aria-label={`Merge ${v.codename} into another codename`}
                      className="mt-2 block min-h-8 max-w-full rounded-lg border border-gray-300 px-2 text-xs text-gray-600"
                    >
                      <option value="">Same person as…</option>
                      {(visitors || [])
                        .filter((o) => o.codename !== v.codename)
                        .map((o) => (
                          <option key={o.codename} value={o.codename}>
                            {o.name ? `${o.name} (${o.codename})` : o.codename}
                          </option>
                        ))}
                    </select>
                  )}
                  {isAdmin && v.no_publish && (
                    <button onClick={() => allowPublish(v.codename)} className="block min-h-8 text-xs text-indigo-600 hover:underline">
                      Stop blurring (they agreed)
                    </button>
                  )}
                  {isAdmin && v.person_id && (
                    <button onClick={() => unlink(v.codename)} className="text-xs text-gray-500 hover:underline mt-1">
                      Wrong person? Unlink
                    </button>
                  )}
                  {isAdmin && (
                    <button onClick={() => forget(v.codename)} className="block text-xs text-gray-500 hover:underline mt-1">
                      Forget learned pictures
                    </button>
                  )}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
