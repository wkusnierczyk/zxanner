import { useEffect, useRef } from "react";
import { hasEnded } from "../api/client";
import { useAction } from "../lib/hooks";
import { useJobs, type Tracked } from "../lib/jobs";
import { count, plain } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";

export const RESUMABLE = ["jam", "feeder_empty", "cover_open"];
const ADVICE: Record<string, string> = {
  jam: "Clear the jam and put the sheets not yet scanned back in the feeder, then go on. The pages so far are kept.",
  feeder_empty: "Put paper in the feeder, then go on.",
  cover_open: "Close the cover, then go on.",
  unreachable: "The scanner does not answer. Is it switched on, and on the same network?",
  busy: "The scanner is busy with something else. Try again in a moment.",
  timeout: "The scanner took too long. Try again; if it happens again, switch it off and on.",
};

/** One job: how it is doing, how it ended, and what can be done about it. */
export function JobCard({
  tracked,
  onResumed,
}: {
  tracked: Tracked;
  onResumed?: (next: string) => void;
}) {
  const jobs = useJobs();
  const action = useAction();
  const { job, pages, warnings } = tracked;
  const ended = hasEnded(job.state);
  const good = job.state === "completed";
  const quiet = job.state.startsWith("cancelled");
  const advice = ADVICE[job.state];
  const card = useRef<HTMLElement>(null);
  const trouble = ended && !good && !quiet;
  useEffect(() => {
    // The button that began it may be far down the form, or on a phone above all of this.
    card.current?.scrollIntoView({ block: "nearest" });
  }, [trouble]);
  return (
    <section
      ref={card}
      className={`notice job ${trouble ? "error" : ""}`}
      aria-label={`Job ${job.workflow}`}
    >
      <div className="row" role="status">
        {ended ? null : <span className="beam" aria-hidden="true" />}
        <strong>{title(job.state)}</strong>
        <span>{count(pages, "page")}</span>
        {ended && !good ? <code>{job.state}</code> : null}
      </div>
      {ended && job.detail && !good ? <p>{job.detail}</p> : null}
      {ended && advice ? <p>{advice}</p> : null}
      {warnings.length ? (
        <ul>
          {[...new Set(warnings)].map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      ) : null}
      {job.quirks.length ? <p className="small">Quirks applied: {job.quirks.join(", ")}</p> : null}
      {action.error ? <ErrorNotice error={action.error} /> : null}
      <div className="row">
        {ended ? null : (
          <button disabled={action.busy} onClick={() => void action.run(() => jobs.cancel(job.id))}>
            {action.busy ? "Cancelling…" : "Cancel"}
          </button>
        )}
        {RESUMABLE.includes(job.state) ? (
          <button
            className="main"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                const next = await jobs.resume(job.id);
                onResumed?.(next.id);
              })
            }
          >
            Go on
          </button>
        ) : null}
      </div>
    </section>
  );
}

function title(state: string): string {
  switch (state) {
    case "requested":
      return "Waiting for its turn";
    case "validated":
    case "submitted":
      return "Scanning";
    case "receiving":
      return "Receiving pages";
    case "completed":
      return "Done";
    case "cancelled_by_client":
      return "Cancelled, because the page that started it was closed";
    default:
      return plain(state);
  }
}
