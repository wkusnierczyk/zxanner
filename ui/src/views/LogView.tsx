import { useEffect } from "react";
import { api, hasEnded } from "../api/client";
import type { Job } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { RESUMABLE } from "../components/JobCard";
import { useAction, useLoaded } from "../lib/hooks";
import { useJobs } from "../lib/jobs";
import { count, plain, when } from "../lib/text";
import { summary } from "./ScanView";

/** Every job: how it ended, why, and which quirks were applied to it. */
export function LogView() {
  const { jobs, news } = useJobs();
  const stored = useLoaded("jobs", () => api.jobs(100));
  const { reload } = stored;
  useEffect(() => {
    if (news) reload();
  }, [news, reload]);
  if (stored.error) return <ErrorNotice error={stored.error} />;
  return (
    <>
      <h1>Log</h1>
      {stored.data?.length === 0 ? <p>No jobs yet.</p> : null}
      <ul className="plain stack">
        {stored.data?.map((job) => (
          <li key={job.id} className="card">
            <Entry job={job} log={jobs.find((each) => each.job.id === job.id)?.log ?? []} />
            {stored.data?.find((each) => each.document === job.document) === job &&
            RESUMABLE.includes(job.state) ? (
              <GoOn job={job.id} onDone={reload} />
            ) : null}
          </li>
        ))}
      </ul>
    </>
  );
}

/** For the last scan into a document, if it was the paper that ended it. */
function GoOn({ job, onDone }: { job: string; onDone: () => void }) {
  const { resume } = useJobs();
  const action = useAction();
  return (
    <div className="row">
      <button
        disabled={action.busy}
        onClick={() =>
          void action.run(async () => {
            await resume(job);
            onDone();
          })
        }
      >
        Go on
      </button>
      {action.error ? <ErrorNotice error={action.error} /> : null}
    </div>
  );
}

function Entry({ job, log }: { job: Job; log: { at: number; text: string; tone: string }[] }) {
  const bad = hasEnded(job.state) && !/^(completed|cancelled)/.test(job.state);
  return (
    <>
      <div className="row">
        <strong className={bad ? "bad" : ""}>{plain(job.state)}</strong>
        <code>{job.state}</code>
        <span className="soft small">
          {when(job.created ?? "")}, {plain(job.workflow)}, {count(job.pages.length, "page")}
        </span>
        {job.document ? <a href={`#/documents/${job.document}`}>Document</a> : null}
      </div>
      {job.detail ? <p>{job.detail}</p> : null}
      {job.request ? <p className="small soft">{summary(job.request)}</p> : null}
      {job.quirks.length ? <p className="small">Quirks applied: {job.quirks.join(", ")}</p> : null}
      {Object.keys(job.backend_detail ?? {}).length ? (
        <details>
          <summary>What the scanner said</summary>
          <pre className="small said">{JSON.stringify(job.backend_detail, null, 1)}</pre>
        </details>
      ) : null}
      {log.length ? (
        <details>
          <summary>{count(log.length, "event")}</summary>
          <ol className="small events">
            {log.map((entry, i) => (
              <li key={i} className={entry.tone}>
                <time>{new Date(entry.at).toLocaleTimeString()}</time> {entry.text}
              </li>
            ))}
          </ol>
        </details>
      ) : null}
    </>
  );
}
