import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  api,
  hasEnded,
  watchJob,
  type Accepted,
  type JobEvent,
  type ScanBody,
} from "../api/client";
import type { Job } from "../api/types";

export type Entry = { at: number; text: string; tone: "plain" | "warn" | "bad" };
export type Tracked = { job: Job; pages: number; log: Entry[]; warnings: string[] };

type Jobs = {
  /** The latest first. */
  jobs: Tracked[];
  running: Tracked[];
  start: (body: ScanBody) => Promise<Accepted>;
  resume: (id: string) => Promise<Job>;
  cancel: (id: string) => Promise<void>;
  /** Goes up with every page that arrives and every job that ends. */
  news: number;
};

const Context = createContext<Jobs | null>(null);

/** Follows jobs for as long as the page is open, whichever part of it is shown. */
export function JobsProvider({ children }: { children: ReactNode }) {
  const [tracked, setTracked] = useState<Record<string, Tracked>>({});
  const [news, setNews] = useState(0);
  const watched = useRef(new Map<string, () => void>());

  const follow = useCallback((job: Job) => {
    if (watched.current.has(job.id)) return;
    setTracked((all) => ({ ...all, [job.id]: { job, pages: 0, log: [], warnings: [] } }));
    const stop = watchJob(job.id, (event) => {
      setTracked((all) => {
        const before = all[job.id];
        return before ? { ...all, [job.id]: take(before, event) } : all;
      });
      const ended = event.kind === "state_changed" && hasEnded(event.state);
      if (ended || event.kind === "page_received") setNews((n) => n + 1);
    });
    watched.current.set(job.id, stop);
  }, []);

  useEffect(() => {
    const open = watched.current;
    // A job that this page started before it was reloaded goes on, if someone claims it in time.
    api.jobs(20).then(
      (jobs) => jobs.filter((job) => !hasEnded(job.state)).forEach(follow),
      () => undefined, // the page says by itself that the service is not there
    );
    return () => {
      for (const stop of open.values()) stop();
      open.clear();
    };
  }, [follow]);

  const value = useMemo<Jobs>(() => {
    const jobs = Object.values(tracked).sort((a, b) => b.job.id.localeCompare(a.job.id));
    return {
      jobs,
      running: jobs.filter(({ job }) => !hasEnded(job.state)),
      news,
      start: async (body) => {
        const accepted = await api.scan(body);
        accepted.jobs.forEach(follow);
        return accepted;
      },
      resume: async (id) => {
        const job = await api.resume(id);
        follow(job);
        return job;
      },
      cancel: async (id) => {
        await api.cancel(id);
      },
    };
  }, [tracked, news, follow]);
  return <Context value={value}>{children}</Context>;
}

export function useJobs(): Jobs {
  const jobs = useContext(Context);
  if (!jobs) throw new Error("useJobs needs a JobsProvider around it");
  return jobs;
}

function take(tracked: Tracked, event: JobEvent): Tracked {
  const { job, log } = tracked;
  const add = (text: string, tone: Entry["tone"] = "plain") => [
    ...log,
    { at: Date.now(), text, tone },
  ];
  switch (event.kind) {
    case "state_changed": {
      const { state, detail } = event;
      const bad = hasEnded(state) && state !== "completed" && !state.startsWith("cancelled");
      const text = detail ? `${state}: ${detail}` : state;
      return { ...tracked, job: { ...job, state, detail }, log: add(text, bad ? "bad" : "plain") };
    }
    case "page_received":
      return {
        ...tracked,
        job: { ...job, pages: [...job.pages, event.page] },
        pages: tracked.pages + 1,
        log: add(event.blank ? `page ${event.number}, looks blank` : `page ${event.number}`),
      };
    case "delivery_warning": {
      const text = `${event.warning.code}: ${event.warning.detail}`;
      return { ...tracked, warnings: [...tracked.warnings, text], log: add(text, "warn") };
    }
    case "rejected":
      return { ...tracked, log: add(event.problems.map((p) => p.detail).join("; "), "bad") };
  }
}
