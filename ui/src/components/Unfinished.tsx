import { useEffect } from "react";
import { api, hasEnded } from "../api/client";
import type { Document } from "../api/types";
import { useAction, useLoaded } from "../lib/hooks";
import { useJobs } from "../lib/jobs";
import { DuplexGuide } from "./DuplexGuide";
import { ErrorNotice } from "./ErrorNotice";
import { JobCard, RESUMABLE } from "./JobCard";

/** What is left to do with a document's scans, for whoever comes back to it another day. */
export function Unfinished({
  document,
  onChange,
  onNews,
}: {
  document: Document;
  onChange: (document: Document) => void;
  onNews: () => void;
}) {
  const jobs = useJobs();
  const action = useAction();
  const stored = useLoaded(`jobs of ${document.id}`, () => api.jobs(500));
  const { recall, news } = jobs;
  const last = stored.data?.find((job) => job.document === document.id);
  const id = last?.id;
  useEffect(() => {
    if (id) recall([id]);
  }, [id, recall]);
  useEffect(() => {
    if (news) onNews();
  }, [news, onNews]);
  // This page's own word is newer than what the service said when the document was opened.
  const tracked = jobs.jobs.find(({ job }) => job.document === document.id);
  const job = tracked?.job ?? last;
  if (!job?.request) return null;
  const open = tracked && (!hasEnded(job.state) || RESUMABLE.includes(job.state));
  const passes = job.workflow === "multi_pass" && document.pages.length > 1 && hasEnded(job.state);
  return (
    <>
      {open ? <JobCard tracked={tracked} /> : null}
      {document.duplex ? (
        <DuplexGuide
          document={document}
          device={job.device}
          request={job.request}
          onChange={onChange}
          onStarted={() => undefined}
        />
      ) : null}
      {passes ? (
        <section className="notice row" aria-label="Averaging">
          <span className="grow">These are scans of one thing, not averaged yet.</span>
          <button
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => onChange(await api.combine(document.id, false)))
            }
          >
            Average them
          </button>
          {action.error ? <ErrorNotice error={action.error} /> : null}
        </section>
      ) : null}
    </>
  );
}
