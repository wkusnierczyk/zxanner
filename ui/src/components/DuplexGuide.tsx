import { useEffect, useRef, useState } from "react";
import { ApiError, api, hasEnded } from "../api/client";
import type { Document, ScanRequest } from "../api/types";
import { useAction } from "../lib/hooks";
import { useJobs } from "../lib/jobs";
import { count } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";

/**
 * Leads through both sides of a stack in a feeder that reads one: the fronts have been scanned, the stack
 * is turned, the backs are scanned, and the two are put together. When the counts differ the person
 * decides; nothing is padded or dropped.
 */
export function DuplexGuide({
  document,
  device,
  request,
  onChange,
  onStarted,
}: {
  document: Document;
  device: string;
  request: ScanRequest;
  onChange: (document: Document) => void;
  onStarted: (jobs: string[]) => void;
}) {
  const jobs = useJobs();
  const action = useAction();
  const [mismatch, setMismatch] = useState<ApiError | null>(null);
  const { duplex } = document;

  // The last scan into this document, which after a jam is the one that went on.
  const latest = jobs.jobs.find(({ job }) => job.document === document.id)?.job;
  const ended = latest?.state;
  const finished = useRef<string | null>(null);
  const finish = (order: "interleave" | "as_scanned") =>
    void action.run(async () => {
      try {
        onChange(await api.finishDuplex(document.id, order));
        setMismatch(null);
      } catch (error) {
        if (!(error instanceof ApiError) || error.envelope.code !== "duplex_count_mismatch") {
          throw error;
        }
        setMismatch(error);
      }
    });
  useEffect(() => {
    if (!latest || latest.state !== "completed" || finished.current === latest.id) return;
    finished.current = latest.id;
    if (duplex?.side === "backs") finish("interleave");
    // Once for each scan that has come to its end.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.id, latest?.state]);

  if (!duplex) return null;
  const busy = jobs.running.some(({ job }) => job.device === device);
  const scanBacks = () =>
    void action.run(async () => {
      setMismatch(null);
      onChange(await api.turnOver(document.id));
      const accepted = await jobs.start({
        device,
        request,
        workflow: "manual_duplex",
        document: document.id,
      });
      const ids = accepted.jobs.map((job) => job.id);
      onStarted(ids);
    });
  const again = duplex.side === "backs" && (ended === undefined || hasEnded(ended));
  return (
    <section className="card stack" aria-label="Both sides">
      <h2>Both sides</h2>
      <ol className="steps">
        <li className={duplex.fronts.length ? "done" : ""}>
          Fronts: {count(duplex.fronts.length, "page")}
        </li>
        <li className={duplex.backs.length ? "done" : ""}>
          Backs: {count(duplex.backs.length, "page")}
        </li>
      </ol>
      {mismatch ? (
        <div className="notice" role="alert">
          <strong>
            {count(mismatch.envelope.fronts ?? 0, "front")} but{" "}
            {count(mismatch.envelope.backs ?? 0, "back")}.
          </strong>
          <code>{mismatch.envelope.code}</code>
          <p>A sheet was missed, or two went through together. Nothing has been thrown away.</p>
          <div className="row">
            <button className="main" disabled={busy || action.busy} onClick={scanBacks}>
              Scan the backs again
            </button>
            <button disabled={busy || action.busy} onClick={() => finish("as_scanned")}>
              Keep them as scanned, fronts first
            </button>
          </div>
        </div>
      ) : busy || (duplex.side === "backs" && !again) ? null : (
        <>
          <p>
            Take the stack as it lies in the tray, turn it over without reordering it, and put it
            back in the feeder.
          </p>
          <div className="row">
            <button
              className="main"
              disabled={action.busy || duplex.fronts.length === 0}
              onClick={scanBacks}
            >
              {again ? "Scan the backs again" : "It is turned, scan the backs"}
            </button>
            {again && duplex.backs.length ? (
              <button disabled={action.busy} onClick={() => finish("interleave")}>
                Put the two sides together
              </button>
            ) : null}
          </div>
        </>
      )}
      {action.error ? <ErrorNotice error={action.error} onDismiss={action.clear} /> : null}
    </section>
  );
}
