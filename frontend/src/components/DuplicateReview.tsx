// Look-alike records for an admin to decide: same person, different people, or undo.
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, apiPostJson, ApiError, fileUrl } from "../api/client";
import { Badge, Button, Card, Spinner } from "./ui";

export interface Face {
  id: string;
  participant_id: string;
  name: string;
  image_path: string;
  updated_at: string;
  declined: boolean;
}

interface Review {
  pairs: { a: Face; b: Face; score: number; enrollment?: boolean; reasons: ("face" | "name" | "email")[] }[];
  groups: { primary: Face; members: Face[] }[];
}

const REASONS = { face: "similar face", name: "same name", email: "same email" };

export function FaceTile({ face, children }: { face: Face; children?: React.ReactNode }) {
  return (
    <div className="flex w-full min-w-0 max-w-44 flex-col items-center gap-1 text-center">
      <img src={fileUrl(face.image_path, face.updated_at)} alt={`Photo of ${face.name}`} className="aspect-square w-full max-w-36 rounded-lg object-cover" />
      <div className="max-w-full break-words text-sm font-medium text-gray-900 sm:text-base">{face.name}</div>
      <div className="max-w-full break-words text-xs text-gray-500">ID {face.participant_id}</div>
      {face.declined && <Badge tone="bad">PDPA declined</Badge>}
      {children}
    </div>
  );
}

export default function DuplicateReview() {
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [all, setAll] = useState(false);

  const load = useCallback(() => {
    apiGet("/api/duplicates")
      .then((r: Review) => {
        setReview(r);
        setError("");
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not check for look-alike faces."));
  }, []);

  useEffect(load, [load]);

  async function send(path: string, body: object) {
    setBusy(true);
    try {
      await apiPostJson(`/api/duplicates/${path}`, body);
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const pairs = review?.pairs ?? [];
  const groups = review?.groups ?? [];
  return (
    <Card className="mb-4">
      {error && (
        <p role="alert" className="text-sm text-red-600 mb-2">
          {error} <button className="underline" onClick={load}>Retry</button>
        </p>
      )}
      {!review && !error && <Spinner label="Loading duplicate review..." />}
      {review && pairs.length === 0 && <p className="text-sm text-gray-700">No pairs awaiting review.</p>}
      {pairs.length > 0 && (
        <section>
          <h2 className="font-semibold text-amber-700">
            {pairs.length === 1 ? "1 pair" : `${pairs.length} pairs`} may be the same person
          </h2>
          <p className="text-sm text-gray-500 mb-3">
            Compare both photos and verify the guest in person before choosing the name to show.
          </p>
          <ul className="space-y-4">
            {(all ? pairs : pairs.slice(0, 3)).map(({ a, b, score, reasons, enrollment }) => (
              <li key={`${a.id}:${b.id}`} className="border border-gray-200 rounded-lg p-3">
                <div className="grid grid-cols-2 justify-items-center gap-3">
                  {[a, b].map((face) => {
                    const other = face === a ? b : a;
                    return (
                      <FaceTile key={face.id} face={face}>
                        <Button className="mt-auto" disabled={busy} onClick={() => send("same", { keep_id: face.id, other_ids: [other.id] })}>
                          Merge, keep this name
                        </Button>
                        <Link to={`/people/${face.id}`} className="text-xs text-indigo-600 underline py-1">View participant</Link>
                      </FaceTile>
                    );
                  })}
                </div>
                <div className="flex flex-wrap items-center justify-center gap-3 mt-3">
                  <span className="text-xs text-gray-500">
                    {enrollment ? "Flagged at enrollment" : reasons.map((r) => REASONS[r]).join(", ")}
                    {" · "}{Math.max(0, Math.round(score * 100))}% face similarity
                  </span>
                  <Button variant="secondary" disabled={busy} onClick={() => send("different", { keep_id: a.id, other_id: b.id })}>
                    Keep separate
                  </Button>
                </div>
              </li>
            ))}
          </ul>
          {pairs.length > 3 && (
            <button className="mt-2 text-sm text-indigo-600 underline py-2" onClick={() => setAll(!all)}>
              {all ? "Show fewer" : `Show all ${pairs.length}`}
            </button>
          )}
        </section>
      )}
      {groups.length > 0 && (
        <details className={pairs.length ? "mt-4" : ""}>
          <summary className="cursor-pointer text-sm font-medium text-gray-700">Linked as the same person ({groups.length})</summary>
          <ul className="space-y-4 mt-3">
            {groups.map(({ primary, members }) => (
              <li key={primary.id} className="grid grid-cols-2 justify-items-center gap-4 rounded-lg border border-gray-200 p-3 sm:grid-cols-3">
                <FaceTile face={primary}>
                  <Badge tone="good">Name shown on scan</Badge>
                </FaceTile>
                {members.map((face) => (
                  <FaceTile key={face.id} face={face}>
                    <Button variant="secondary" disabled={busy} onClick={() => send("same", { keep_id: face.id, other_ids: [primary.id] })}>
                      Show this name
                    </Button>
                    <Button variant="secondary" disabled={busy} onClick={() => send("separate", { person_id: face.id })}>
                      Separate
                    </Button>
                  </FaceTile>
                ))}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}
