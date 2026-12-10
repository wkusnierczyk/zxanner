import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, hasEnded } from "../api/client";
import type {
  Capabilities,
  DeviceStatus,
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
import { useAction, useKept, useLoaded, useStored } from "../lib/hooks";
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
  const failure = capabilities.error ?? workflows.error;
  const busy = running.some(({ job }) => job.device === selected);
  const { reload } = status;
  useEffect(() => {
    if (selected && !stored) setStored(selected); // the other views ask for it too
  }, [selected, stored, setStored]);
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
          status={status.error ? GONE : status.data}
          onSelect={setStored}
        />
        {devices.error ? <ErrorNotice error={devices.error} /> : null}
        {failure ? (
          <ErrorNotice error={failure}>
            <button
              onClick={() => {
                capabilities.reload();
                workflows.reload();
              }}
            >
              Try again
            </button>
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

/** What is shown of a scanner that does not answer, whatever it said last. */
const GONE: DeviceStatus = { state: "unreachable", feeder: null, active_jobs: 0, detail: "" };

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
  const [result, setResult] = useKept<Outcome | null>(`result ${device}`, null);
  const [passes, setPasses] = useState(4);
  const [deep, setDeep] = useState(false);
  const [shownJobs, setShownJobs] = useKept<string[]>(`shown ${device}`, []);
  const { recall } = jobs;
  useEffect(() => recall(shownJobs), [recall, shownJobs]);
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
  const done = tracked.length === shownJobs.length && tracked.every((t) => hasEnded(t.job.state));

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
      setResult(document ? { id: document.id, step, deep, report: null } : null);
      setShownJobs(accepted.jobs.map((job) => job.id));
    });

  const averaging = workflow === "multi_pass";
  const tooMany = averaging && (request?.regions.length ?? 0) > 1;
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
        {tooMany ? (
          <p className="notice" role="alert">
            Averaging makes one page of all the scans, so it takes one area. Remove the others.
          </p>
        ) : null}
        <label className="field">
          Name of the document
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
        </label>
        {starting.error ? <ErrorNotice error={starting.error} onDismiss={starting.clear} /> : null}
        <button
          className="main big"
          disabled={!request || busy || starting.busy || tooMany || problems.length > 0}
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
            // It takes the place of the one that it goes on from.
            onResumed={(next) =>
              setShownJobs((shown) => shown.map((id) => (id === each.job.id ? next : id)))
            }
          />
        ))}
        {result ? (
          <Result
            key={result.id}
            id={result.id}
            done={done}
            complete={done && tracked.every(({ job }) => job.state === "completed")}
            wanted={shownJobs.length}
            outcome={result}
            device={device}
            onStarted={setShownJobs}
            onReplaced={(id) => setResult({ id, step: null, deep: false, report: null })}
            onAveraged={(report) => setResult({ ...result, step: null, report })}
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
type Outcome = {
  id: string;
  step: "photos" | "average" | null;
  deep: boolean;
  /** What averaging did, once it has been done. */
  report: StageReport | null;
};

/** The document that a scan goes into, growing as pages arrive, with the steps its workflow still has. */
function Result({
  id,
  done,
  complete,
  wanted,
  outcome,
  device,
  onStarted,
  onReplaced,
  onAveraged,
}: {
  id: string;
  done: boolean;
  /** Whether every scan has come to its proper end. */
  complete: boolean;
  wanted: number;
  outcome: Outcome;
  device: string;
  onStarted: (jobs: string[]) => void;
  onReplaced: (document: string) => void;
  onAveraged: (report: StageReport | null) => void;
}) {
  const { news, jobs } = useJobs();
  const document = useLoaded(id, () => api.document(id));
  const { reload } = document;
  const [anyway, setAnyway] = useState(false);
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
  const editor = (
    <a className="button" href={`#/documents/${id}`}>
      Edit and export
    </a>
  );
  if (outcome.step === "average" && !done) {
    return <p className="soft">{count(pages.length, "scan")} so far…</p>;
  }
  if (outcome.step === "average" && !complete && !anyway) {
    return (
      <section className="card stack" aria-label="Averaging">
        <p role="status">
          {pages.length} of {wanted} scans arrived.
        </p>
        <div className="row">
          {pages.length > 1 ? (
            <button className="main" onClick={() => setAnyway(true)}>
              Average these
            </button>
          ) : null}
          {editor}
        </div>
      </section>
    );
  }
  // One page: it has been done already, in another tab or in the document.
  if (outcome.step === "average" && pages.length > 1) {
    return (
      <Averaging
        document={document.data}
        deep={outcome.deep}
        onCombined={(made, report) => {
          document.set(made);
          onAveraged(report);
        }}
      />
    );
  }
  // Several pages are areas that a person has drawn, so the photos are apart already.
  if (outcome.step === "photos" && done && pages.length === 1) {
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
        {done ? editor : null}
      </div>
      {outcome.report ? <AveragingReport report={outcome.report} /> : null}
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
        (answer) =>
          setFound({
            request,
            // Then the service makes a scan of each area, so it is no problem for anyone.
            problems: answer.problems.filter((p) => p.code !== "multiple_regions_unsupported"),
          }),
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
