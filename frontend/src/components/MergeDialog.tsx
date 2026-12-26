// Confirm a hand-picked merge: see every photo, choose the name scans will show.
import { useState } from "react";
import { apiPostJson, ApiError, fileUrl } from "../api/client";
import { Button } from "./ui";

interface Picked {
  id: string;
  participant_id: string;
  first_name: string;
  last_name: string;
  image_path: string;
  updated_at: string;
}

export default function MergeDialog({ people, onClose, onDone }: { people: Picked[]; onClose: () => void; onDone: () => void }) {
  const [keep, setKeep] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function merge() {
    setBusy(true);
    setError("");
    try {
      await apiPostJson("/api/duplicates/same", { keep_id: keep, other_ids: people.filter((p) => p.id !== keep).map((p) => p.id) });
      onDone();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not save. Try again.");
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <div role="dialog" aria-modal="true" aria-label="Merge as same person" className="bg-white rounded-xl p-5 w-full max-w-lg max-h-full overflow-y-auto">
        <h2 className="font-semibold text-gray-900">Are these all the same person?</h2>
        <p className="text-sm text-gray-500 mb-3">
          Choose the name that scans will show. Nothing is deleted, and you can separate them again.
        </p>
        <div className="flex flex-wrap justify-center gap-3">
          {people.map((p, i) => (
            <label key={p.id} className={`w-32 flex flex-col items-center text-center gap-1 rounded-lg border p-2 cursor-pointer ${keep === p.id ? "border-indigo-600 bg-indigo-50" : "border-gray-200"}`}>
              <img src={fileUrl(p.image_path, p.updated_at)} alt="" className="w-20 h-20 rounded-lg object-cover" />
              <span className="font-medium text-sm break-words max-w-full">{p.first_name} {p.last_name}</span>
              <span className="text-xs text-gray-500">ID {p.participant_id}</span>
              <input type="radio" name="keep" autoFocus={i === 0} checked={keep === p.id} onChange={() => setKeep(p.id)} />
            </label>
          ))}
        </div>
        {error && <p role="alert" className="text-sm text-red-600 mt-3">{error}</p>}
        <div className="flex justify-end gap-2 mt-4">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button onClick={merge} disabled={!keep || busy}>{busy ? "Merging..." : "Merge"}</Button>
        </div>
      </div>
    </div>
  );
}
