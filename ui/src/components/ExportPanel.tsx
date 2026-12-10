import { useState } from "react";
import { api } from "../api/client";
import type { Document, Exported, OutputSettings } from "../api/types";
import { useAction, useLoaded } from "../lib/hooks";
import { megabytes, plain } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";
import { OutputFields } from "./OutputFields";

const PLAIN: OutputSettings = { format: "pdf", ocr: [], compression: "auto", quality: 88 };

/** Makes files of a document: to download here, and to leave at a destination if one is picked. */
export function ExportPanel({
  document,
  start,
}: {
  document: Document;
  start: OutputSettings | null;
}) {
  const [settings, setSettings] = useState(start ?? PLAIN);
  const [destination, setDestination] = useState<string | null>(null);
  const [made, setMade] = useState<Exported | null>(null);
  const destinations = useLoaded("destinations", api.destinations);
  const exporting = useAction();
  return (
    <section className="card stack" aria-label="Export">
      <h2>Export</h2>
      <OutputFields value={settings} onChange={setSettings} />
      <label className="field">
        Also leave it at
        <select
          value={destination ?? ""}
          onChange={(e) => setDestination(e.target.value ? e.target.value : null)}
        >
          <option value="">Nowhere, I will download it</option>
          {destinations.data?.map((name) => (
            <option key={name} value={name}>
              {plain(name)}
            </option>
          ))}
        </select>
      </label>
      {exporting.error ? <ErrorNotice error={exporting.error} onDismiss={exporting.clear} /> : null}
      <button
        className="main"
        disabled={exporting.busy || document.pages.length === 0}
        onClick={() =>
          void exporting.run(async () => {
            setMade(null);
            const { format, ocr, compression, quality } = settings;
            const plainSettings = { format, ocr, compression, quality };
            setMade(await api.export(document.id, plainSettings, destination));
          })
        }
      >
        {exporting.busy ? "Working…" : "Make the file"}
      </button>
      {made ? (
        <div role="status" className="stack tight">
          {made.files.map((file) => (
            <a key={file.url} href={file.url} download={file.name}>
              {file.name} <span className="soft">({megabytes(file.bytes)})</span>
            </a>
          ))}
          {made.written.map((path) => (
            <p key={path} className="small">
              Left at <code>{path}</code>
            </p>
          ))}
          {made.notes.length ? (
            <ul className="small notes">
              {made.notes.map((note, i) => (
                <li key={i}>
                  {note.page ? `Page ${note.page}: ` : ""}
                  {note.detail}
                  <code>{note.code}</code>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
