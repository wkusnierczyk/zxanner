import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, hasEnded } from "../api/client";
import type {
  Capabilities,
  PresetInfo,
  Problem,
  Resolved,
  ScanRequest,
  StageReport,
  Unresolvable,
  Workflow,
} from "../api/types";
import { DevicePicker } from "../components/DevicePicker";
import { DuplexGuide } from "../components/DuplexGuide";
import { ErrorNotice } from "../components/ErrorNotice";
import { Averaging, AveragingReport } from "../components/Averaging";
import { JobCard } from "../components/JobCard";
import { NumberInput } from "../components/NumberInput";
import { PageStrip } from "../components/PageStrip";
import { PhotoReview } from "../components/PhotoReview";
import { PreviewCanvas } from "../components/PreviewCanvas";
import { SettingsPanel } from "../components/SettingsPanel";
import { useAction, useLoaded, useStored } from "../lib/hooks";
import { useJobs } from "../lib/jobs";
import { count, dpi, formatName, modeName, plain } from "../lib/text";

export function ScanView() {
  const devices = useLoaded("devices", api.devices);
  const [stored, setStored] = useStored("device");
  const list = devices.data?.devices ?? [];
  // The one used last, or the only one there is.
  const selected =
    list.find(({ device }) => device.id === stored)?.device.id ??
    (list.length === 1 ? list[0]?.device.id : undefined) ??
    null;

  const { running, news } = useJobs();
  const capabilities = useLoaded(selected, () => api.capabilities(selected ?? ""));
  const workflows = useLoaded(selected, () => api.workflows(selected ?? ""));
  const status = useLoaded(selected, () => api.status(selected ?? ""));
  const busy = running.some(({ job }) => job.device === selected);
  const { reload } = status;
  useEffect(() => {
    if (selected === null) return;
    // Scanners fall asleep between questions, so a hidden page asks none.
    const timer = setInterval(() => document.hidden || reload(), busy ? 2000 : 10000);
    return () => clearInterval(timer);
  }, [selected, busy, reload]);
  useEffect(() => {
    if (news) reload(); // a job that has just ended may have left a jam
  }, [news, reload]);

  return (
    <div className="scan">
      <h1 className="hidden">Scan</h1>
      <div className="stack">
        <DevicePicker
          devices={devices}
          selected={selected}
          status={status.data}
          onSelect={setStored}
        />
        {devices.error ? <ErrorNotice error={devices.error} /> : null}
        {capabilities.error ? (
          <ErrorNotice error={capabilities.error}>
            <button onClick={capabilities.reload}>Try again</button>
          </ErrorNotice>
        ) : null}
      </div>
      {selected && capabilities.data && workflows.data ? (
        <ScanForm
          key={selected}
          device={selected}
          capabilities={capabilities.data}
          workflows={workflows.data}
        />
      ) : null}
    </div>
  );
}

function ScanForm({
  device,
  capabilities,
  workflows,
}: {
  device: string;
  capabilities: Capabilities;
  workflows: Workflow[];
}) {
  const jobs = useJobs();
  const presets = useLoaded("presets", api.presets);
  const offered = workflows.filter((w) => w.available && w.name !== "preview");
  const [workflow, setWorkflow] = useState(offered[0]?.name ?? "scan");
  const [sourceName, setSourceName] = useState(offered[0]?.sources[0] ?? "");
  const [request, setRequest] = useState<ScanRequest | null>(null);
  const [preset, setPreset] = useState<string | null>(null);
  const [answer, setAnswer] = useState<Resolved | Unresolvable | null>(null);
  const [name, setName] = useState("");
  const [preview, setPreview] = useState<{ job: string; page: string | null } | null>(null);
  /** The document of the last scan, and what is still to be done with it. */
  const [result, setResult] = useState<Outcome | null>(null);
  const [passes, setPasses] = useState(4);
  const [deep, setDeep] = useState(false);
  const [shownJobs, setShownJobs] = useState<string[]>([]);
  const choosing = useAction();
  // Answers can overtake each other. Only the one to the last choice counts.
  const choice = useRef(0);
  const starting = useAction();
  const source = capabilities.sources.find((s) => s.name === sourceName);
  const busy = jobs.running.some(({ job }) => job.device === device);

  const choose = useCallback(
    (next: string, from: string) => {
      setWorkflow(next);
      setSourceName(from);
      setPreset(null);
      setAnswer(null);
      setRequest(null);
      const mine = ++choice.current;
      void choosing.run(async () => {
        const found = await api.suggest(device, { source: from });
        if (mine === choice.current) setRequest(found);
      });
    },
    // `choosing.run` never changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [device],
  );
  useEffect(() => {
    if (offered[0]) choose(offered[0].name, offered[0].sources[0] ?? "");
    // Once, when a device has been chosen: the form is made anew for each.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pickPreset = (wanted: string | null) => {
    setPreset(wanted);
    setAnswer(null);
    const mine = ++choice.current;
    if (wanted === null) {
      // What the preset chose stays, to be changed; before it had, there is nothing yet.
      if (!request) choose(workflow, sourceName);
      return;
    }
    // Scanning waits for the preset, rather than going ahead with what was there before it.
    setRequest(null);
    void choosing.run(async () => {
      const found = await api.resolve(wanted, device);
      if (mine !== choice.current) return;
      setAnswer(found);
      if ("request" in found) {
        setWorkflow(found.workflow);
        setSourceName(found.request.source);
        setRequest(found.request);
      }
    });
  };

  const problems = useProblems(device, request);
  const tracked = jobs.jobs.filter(({ job }) => shownJobs.includes(job.id));

  // The preview's page, once it has arrived.
  const previewJob = jobs.jobs.find(({ job }) => job.id === preview?.job);
  const previewPage = previewJob?.job.pages[0] ?? preview?.page ?? null;

  const lookFirst = () =>
    void starting.run(async () => {
      const wanted = await api.previewRequest(device);
      if (!wanted) return;
      const accepted = await jobs.start({ device, request: wanted, workflow: "preview" });
      const [job] = accepted.jobs;
      if (job) setPreview({ job: job.id, page: previewPage });
    });
  const scan = () =>
    void starting.run(async () => {
      if (!request) return;
      const accepted = await jobs.start({
        device,
        request,
        workflow: workflow as "scan",
        name,
        ...(preset ? { preset } : {}),
        ...(averaging ? { passes } : {}),
      });
      const { document } = accepted;
      const step = averaging ? "average" : workflow === "photo_split" ? "photos" : null;
      setResult(document ? { id: document.id, step, deep } : null);
      setShownJobs(accepted.jobs.map((job) => job.id));
    });

  const averaging = workflow === "multi_pass";
  const unresolved = answer && "closest" in answer ? answer : null;
  return (
    <>
      <section className="card stack" aria-label="What to scan">
        <label className="field">
          For
          <select value={preset ?? ""} onChange={(e) => pickPreset(e.target.value || null)}>
            <option value="">My own settings</option>
            {presets.data?.map(({ preset: each }: PresetInfo) => (
              <option key={each.name} value={each.name}>
                {plain(each.name)}
              </option>
            ))}
          </select>
        </label>
        {preset && answer && !unresolved ? <Reasons answer={answer} /> : null}
        {unresolved ? (
          <div className="notice" role="alert">
            <div>
              This scanner cannot do {plain(unresolved.preset).toLowerCase()}.
              <code>{unresolved.code}</code>
            </div>
            <ul>
              {unresolved.reasons.map((reason) => (
                <li key={reason}>{plain(reason)}</li>
              ))}
            </ul>
            <button
              onClick={() => {
                const { closest } = unresolved;
                const fitting = offered.find((w) => w.sources.includes(closest.source));
                setWorkflow(fitting?.name ?? "scan");
                setSourceName(closest.source);
                setRequest(closest);
                setPreset(null);
                setAnswer(null);
              }}
            >
              Use the closest: {summary(unresolved.closest)}
            </button>
          </div>
        ) : null}
        <fieldset className="stack tight">
          <legend>How</legend>
          {offered.map((each) =>
            each.sources.map((from) => (
              <label className="row tight" key={`${each.name}-${from}`}>
                <input
                  type="radio"
                  name="workflow"
                  checked={workflow === each.name && sourceName === from}
                  onChange={() => choose(each.name, from)}
                />
                {each.title}
              </label>
            )),
          )}
        </fieldset>
        {choosing.error ? <ErrorNotice error={choosing.error} onDismiss={choosing.clear} /> : null}
        {source && request ? (
          <SettingsPanel
            capabilities={capabilities}
            source={source}
            request={request}
            problems={problems}
            onChange={setRequest}
          />
        ) : null}
        {averaging ? (
          <div className="stack tight">
            <label className="field">
              How many scans
              <NumberInput
                min="2"
                max="16"
                value={passes}
                onChange={(n) => setPasses(Math.min(Math.max(Math.round(n), 2), 16))}
              />
            </label>
            <label className="row tight small">
              <input type="checkbox" checked={deep} onChange={(e) => setDeep(e.target.checked)} />
              Keep the finer levels, in 16 bits
            </label>
            <p className="small soft">
              Four scans halve the noise, sixteen quarter it. Nothing may move on the glass
              meanwhile.
            </p>
          </div>
        ) : null}
        <label className="field">
          Name of the document
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
        </label>
        {starting.error ? <ErrorNotice error={starting.error} onDismiss={starting.clear} /> : null}
        <button
          className="main big"
          disabled={!request || busy || starting.busy || problems.length > 0}
          onClick={scan}
        >
          {busy ? "Scanning…" : "Scan"}
        </button>
      </section>
      <div className="stack results">
        {tracked.map((each) => (
          <JobCard
            key={each.job.id}
            tracked={each}
            onResumed={() =>
              setShownJobs(
                jobs.jobs
                  .filter(({ job }) => job.document === each.job.document)
                  .map(({ job }) => job.id),
              )
            }
          />
        ))}
        {result ? (
          <Result
            key={result.id}
            id={result.id}
            done={tracked.every(({ job }) => hasEnded(job.state))}
            outcome={result}
            device={device}
            onStarted={setShownJobs}
            onReplaced={(id) => setResult({ id, step: null, deep: false })}
          />
        ) : null}
        {source && request && !source.multi_page ? (
          <PreviewCanvas
            source={source}
            page={previewPage}
            regions={request.regions}
            busy={busy || starting.busy}
            onPreview={lookFirst}
            onChange={(regions) => setRequest({ ...request, regions })}
          />
        ) : null}
        {previewJob && previewJob.job.state !== "completed" ? (
          <JobCard tracked={previewJob} />
        ) : null}
      </div>
    </>
  );
}

/** `step` is what is left to do with the scans once they are there. */
type Outcome = { id: string; step: "photos" | "average" | null; deep: boolean };

/** Stands for a report that could not be had, when the scans have been averaged all the same. */
const UNKNOWN: StageReport = { stage: "average", outcome: "applied", code: "", details: {} };

/** The document that a scan goes into, growing as pages arrive, with the steps its workflow still has. */
function Result({
  id,
  done,
  outcome,
  device,
  onStarted,
  onReplaced,
}: {
  id: string;
  done: boolean;
  outcome: Outcome;
  device: string;
  onStarted: (jobs: string[]) => void;
  onReplaced: (document: string) => void;
}) {
  const { news, jobs } = useJobs();
  const document = useLoaded(id, () => api.document(id));
  const { reload } = document;
  const [report, setReport] = useState<StageReport | null>(null);
  useEffect(() => {
    if (news) reload();
  }, [news, reload]);
  if (!document.data) return null;
  const { name, pages, duplex } = document.data;
  // The backs are scanned as the fronts were, whatever the form says by now.
  const request = jobs.findLast(({ job }) => job.document === id)?.job.request;
  const [first] = pages;
  if (duplex && request) {
    return (
      <DuplexGuide
        document={document.data}
        device={device}
        request={request}
        onChange={document.set}
        onStarted={onStarted}
      />
    );
  }
  if (!first) return null;
  const allArrived = jobs.filter(({ job }) => job.document === id);
  if (outcome.step === "average" && !report) {
    if (!done || !allArrived.every(({ job }) => job.state === "completed")) {
      return <p className="soft">{count(pages.length, "scan")} so far…</p>;
    }
    return (
      <Averaging
        document={document.data}
        deep={outcome.deep}
        onCombined={(made, found) => {
          document.set(made);
          setReport(found ?? UNKNOWN);
        }}
      />
    );
  }
  if (outcome.step === "photos" && done) {
    return (
      <PhotoReview
        page={first.page}
        name={name}
        onSplit={(made) => {
          onReplaced(made);
          // The whole scan was only a step on the way; its page is kept by the new document.
          void api.deleteDocument(id).catch(() => undefined);
        }}
      />
    );
  }
  return (
    <section className="card stack" aria-label="Scanned pages">
      <div className="row">
        <h2>{name ? name : "Scanned pages"}</h2>
        <span className="soft">{count(pages.length, "page")}</span>
        {done ? (
          <a className="button" href={`#/documents/${id}`}>
            Edit and export
          </a>
        ) : null}
      </div>
      {report && report !== UNKNOWN ? <AveragingReport report={report} /> : null}
      <PageStrip document={document.data} onChange={document.set} />
    </section>
  );
}

function Reasons({ answer }: { answer: Resolved | Unresolvable }) {
  return (
    <details className="small">
      <summary>Why these settings</summary>
      <ul>
        {answer.reasons.map((reason) => (
          <li key={reason}>{plain(reason)}</li>
        ))}
      </ul>
    </details>
  );
}

/** What the device has to say about a request, asked a moment after the last change. */
function useProblems(device: string, request: ScanRequest | null): Problem[] {
  const [found, setFound] = useState<{ request: ScanRequest | null; problems: Problem[] }>({
    request: null,
    problems: [],
  });
  useEffect(() => {
    if (!request) return;
    const stop = new AbortController();
    const timer = setTimeout(() => {
      api.validate(device, request, stop.signal).then(
        (answer) => setFound({ request, problems: answer.problems }),
        () => undefined, // scanning will say what is wrong
      );
    }, 200);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
  }, [device, request]);
  return useMemo(() => (request ? found.problems : []), [request, found]);
}

export function summary(request: ScanRequest): string {
  return [
    plain(request.source),
    modeName(request.color).toLowerCase(),
    dpi(request.resolution),
    formatName(request.format),
  ].join(", ");
}
