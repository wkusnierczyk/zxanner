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
  watchJobs,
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
  /** Stops a job, and the others of the same scan. */
  cancel: (id: string) => Promise<void>;
  /** Brings back jobs from before this page was loaded, such as one that a jam has ended. */
  recall: (ids: string[]) => void;
  /** Goes up with every page that arrives and every job that ends. */
  news: number;
};

const Context = createContext<Jobs | null>(null);

/** Follows jobs for as long as the page is open, whichever part of it is shown. */
export function JobsProvider({ children }: { children: ReactNode }) {
  const [tracked, setTracked] = useState<Record<string, Tracked>>({});
  const [news, setNews] = useState(0);
  const watched = useRef(new Map<string, () => void>());

  const follow = useCallback((jobs: Job[], owner: boolean) => {
    const fresh = jobs.filter((job) => !watched.current.has(job.id));
    if (!fresh.length) return;
    const added: Record<string, Tracked> = {};
    for (const job of fresh) added[job.id] = { job, pages: 0, log: [], warnings: [] };
    setTracked((all) => ({ ...all, ...added }));
    const stop = watchJobs(
      fresh.map((job) => job.id),
      owner,
      (event) => {
        setTracked((all) => {
          const before = all[event.job];
          return before ? { ...all, [event.job]: take(before, event) } : all;
        });
        const ended = event.kind === "state_changed" && hasEnded(event.state);
        if (ended || event.kind === "page_received") setNews((n) => n + 1);
      },
    );
    for (const job of fresh) watched.current.set(job.id, stop);
  }, []);

  const recall = useCallback(
    (ids: string[]) => {
      for (const id of ids) {
        if (watched.current.has(id)) continue;
        api.job(id).then(
          ({ job }) => {
            if (watched.current.has(id)) return;
            if (!hasEnded(job.state)) {
              follow([job], mine().includes(id));
              return;
            }
            watched.current.set(id, () => undefined);
            const seen = { job, pages: job.pages.length, log: [], warnings: [] };
            setTracked((all) => ({ ...all, [id]: seen }));
          },
          () => undefined, // it is gone, and with it whatever could be done about it
        );
      }
    },
    [follow],
  );

  useEffect(() => {
    const open = watched.current;
    // What this page started before it was reloaded goes on, if it is claimed in time. What others have
    // started is shown, and is theirs.
    api.jobs(50).then(
      (jobs) => {
        const running = jobs.filter((job) => !hasEnded(job.state));
        const own = mine();
        follow(
          running.filter((job) => own.includes(job.id)),
          true,
        );
        follow(
          running.filter((job) => !own.includes(job.id)),
          false,
        );
      },
      () => undefined, // the page says by itself that the service is not there
    );
    return () => {
      for (const stop of open.values()) stop();
      open.clear();
    };
  }, [follow]);

  const value = useMemo<Jobs>(() => {
    const jobs = Object.values(tracked).sort((a, b) => began(b.job).localeCompare(began(a.job)));
    const claim = (started: Job[]) => {
      keep(started.map((job) => job.id));
      follow(started, true);
    };
    return {
      jobs,
      running: jobs.filter(({ job }) => !hasEnded(job.state)),
      news,
      recall,
      start: async (body) => {
        const accepted = await api.scan(body);
        claim(accepted.jobs);
        return accepted;
      },
      resume: async (id) => {
        const job = await api.resume(id);
        claim([job]);
        return job;
      },
      cancel: async (id) => {
        const document = tracked[id]?.job.document;
        const others = jobs.filter(
          ({ job }) =>
            job.id !== id && document && job.document === document && !hasEnded(job.state),
        );
        // Those that wait first, or the next would begin as soon as this one has stopped.
        const all = [...others.map(({ job }) => job), ...(tracked[id] ? [tracked[id].job] : [])];
        all.sort((a, b) => Number(b.state === "requested") - Number(a.state === "requested"));
        for (const job of all) await api.cancel(job.id);
      },
    };
  }, [tracked, news, follow, recall]);
  return <Context value={value}>{children}</Context>;
}

export function useJobs(): Jobs {
  const jobs = useContext(Context);
  if (!jobs) throw new Error("useJobs needs a JobsProvider around it");
  return jobs;
}

/** For sorting by age. Ids alone do not tell within a second. */
const began = (job: Job) => `${job.created ?? ""} ${job.id}`;

/** The jobs that this tab has started, which a reload does not make it forget. */
const MINE = "jobs";
const mine = () => JSON.parse(sessionStorage.getItem(MINE) ?? "[]") as string[];
const keep = (ids: string[]) =>
  sessionStorage.setItem(MINE, JSON.stringify([...mine(), ...ids].slice(-100)));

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
        job: { ...job, pages: [...job.pages.filter((p) => p !== event.page), event.page] },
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
