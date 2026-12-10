/** The only way the UI reaches the service: its public API, the same as any other client's. */
import type {
  Capabilities,
  Corners,
  Device,
  DeviceList,
  DeviceStatus,
  Document,
  DocumentPage,
  ErrorEnvelope,
  Exported,
  Job,
  JobState,
  OutputSettings,
  PageRecord,
  Photo,
  Preset,
  PresetInfo,
  ProfileReport,
  Recipe,
  Resolved,
  ScanRequest,
  Stage,
  StageInfo,
  StageReport,
  Unresolvable,
  Workflow,
} from "./types";
import type { components } from "./schema";

/** A typed failure. `envelope.code` says what happened; `message` is for people. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly envelope: ErrorEnvelope,
  ) {
    super(envelope.detail);
    this.name = "ApiError";
  }
}

export function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  const detail = error instanceof Error ? error.message : String(error);
  return new ApiError(0, { kind: "internal", code: "client_error", detail });
}

async function call<T>(
  method: string,
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  let answer: Response;
  try {
    answer = await fetch(`/api${path}`, {
      method,
      ...(body === undefined
        ? {}
        : { body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }),
      ...(signal ? { signal } : {}),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    const detail = "The zxanner service does not answer. Is it running?";
    throw new ApiError(0, { kind: "internal", code: "service_unreachable", detail });
  }
  if (!answer.ok) {
    let envelope: ErrorEnvelope;
    try {
      envelope = (await answer.json()) as ErrorEnvelope;
    } catch {
      const detail = `The service answered ${answer.status} without saying why.`;
      envelope = { kind: "internal", code: "unknown_answer", detail };
    }
    throw new ApiError(answer.status, envelope);
  }
  return (answer.status === 204 ? undefined : await answer.json()) as T;
}

const at = encodeURIComponent;

export type ScanBody = Partial<components["schemas"]["Scan"]> & { device: string };
export type Accepted = components["schemas"]["Accepted"];
export type DocumentChange = {
  revision: number;
  name?: string;
  pages?: DocumentPage[];
  recipe?: Recipe | string | null;
};
export type Draft = { stages: Stage[]; description?: string };
export type PresetBody = Omit<Preset, "name" | "version" | "output"> & {
  output: NonNullable<Preset["output"]>;
};
export type Validation = components["schemas"]["Validation"];
export type Wishes = Partial<components["schemas"]["Wishes"]>;

export const api = {
  health: () => call<{ status: string; version: string }>("GET", "/health"),

  devices: () => call<DeviceList>("GET", "/devices"),
  discover: (timeout = 3) => call<DeviceList>("POST", "/devices/discover", { timeout }),
  connect: (address: string) => call<Device>("POST", "/devices/connect", { address }),
  capabilities: (id: string) => call<Capabilities>("GET", `/devices/${at(id)}/capabilities`),
  status: (id: string) => call<DeviceStatus>("GET", `/devices/${at(id)}/status`),
  workflows: (id: string) => call<Workflow[]>("GET", `/devices/${at(id)}/workflows`),
  suggest: (id: string, wishes: Wishes) =>
    call<ScanRequest>("POST", `/devices/${at(id)}/suggest`, wishes),
  previewRequest: (id: string) => call<ScanRequest | null>("GET", `/devices/${at(id)}/preview`),
  validate: (id: string, request: ScanRequest, signal?: AbortSignal) =>
    call<Validation>("POST", `/devices/${at(id)}/validate`, request, signal),

  scan: (body: ScanBody) => call<Accepted>("POST", "/scans", body),
  jobs: (limit = 50) => call<Job[]>("GET", `/jobs?limit=${limit}`),
  job: (id: string) => call<{ job: Job; resumable: boolean }>("GET", `/jobs/${at(id)}`),
  cancel: (id: string) => call<Job>("DELETE", `/jobs/${at(id)}`),
  resume: (id: string) => call<Job>("POST", `/jobs/${at(id)}/resume`),

  page: (id: string) => call<PageRecord>("GET", `/pages/${at(id)}`),
  tryRecipe: (
    page: string,
    body: { recipe: Draft | string | null; rotate?: number; longest?: number },
    signal?: AbortSignal,
  ) =>
    call<{ image: string; reports: StageReport[] }>(
      "POST",
      `/pages/${at(page)}/render`,
      body,
      signal,
    ),
  photos: (page: string) => call<Photo[]>("GET", `/pages/${at(page)}/photos`),
  split: (page: string, name: string, photos: Photo[]) =>
    call<Document>("POST", `/pages/${at(page)}/split`, { name, photos }),

  findTarget: (page: string, reference: string, corners: Corners | null) =>
    call<{ corners: Corners; likeness: number }>("POST", `/pages/${at(page)}/target`, {
      reference,
      corners,
    }),
  makeProfile: (page: string, reference: string, corners: Corners) =>
    call<ProfileReport>("POST", `/pages/${at(page)}/profile`, { reference, corners }),
  profiles: (device: string) => call<ProfileReport[]>("GET", `/devices/${at(device)}/profiles`),
  deleteProfile: (device: string, source: string) =>
    call<undefined>("DELETE", `/devices/${at(device)}/profiles/${at(source)}`),

  documents: () => call<Document[]>("GET", "/documents"),
  document: (id: string) => call<Document>("GET", `/documents/${at(id)}`),
  changeDocument: (id: string, change: DocumentChange) =>
    call<Document>("PATCH", `/documents/${at(id)}`, change),
  deleteDocument: (id: string) => call<undefined>("DELETE", `/documents/${at(id)}`),
  turnOver: (id: string) => call<Document>("POST", `/documents/${at(id)}/turn-over`),
  finishDuplex: (id: string, order: "interleave" | "as_scanned") =>
    call<Document>("POST", `/documents/${at(id)}/finish-duplex`, { order }),
  combine: (id: string, deep: boolean) =>
    call<Document>("POST", `/documents/${at(id)}/combine`, { deep }),
  export: (id: string, settings: Partial<OutputSettings>, destination: string | null) =>
    call<Exported>("POST", `/documents/${at(id)}/export`, { settings, destination }),
  destinations: () => call<string[]>("GET", "/destinations"),

  presets: () => call<PresetInfo[]>("GET", "/presets"),
  savePreset: (name: string, preset: PresetBody) =>
    call<Preset>("PUT", `/presets/${at(name)}`, preset),
  deletePreset: (name: string) => call<undefined>("DELETE", `/presets/${at(name)}`),
  resolve: (name: string, device: string) =>
    call<Resolved | Unresolvable>("POST", `/presets/${at(name)}/resolve?device=${at(device)}`),

  recipes: () => call<Recipe[]>("GET", "/recipes"),
  saveRecipe: (name: string, draft: Draft) => call<Recipe>("PUT", `/recipes/${at(name)}`, draft),
  stages: () => call<StageInfo[]>("GET", "/stages"),
};

/** Where a page's image is, for an `<img>`. */
export function renderUrl(
  page: string,
  options: { recipe?: string | null; rotate?: number; longest?: number } = {},
): string {
  const query = new URLSearchParams();
  if (options.recipe) query.set("recipe", options.recipe);
  if (options.rotate) query.set("rotate", String(options.rotate));
  if (options.longest) query.set("longest", String(options.longest));
  const text = query.toString();
  return `/api/pages/${at(page)}/render${text ? `?${text}` : ""}`;
}

const RUNNING: readonly JobState[] = ["requested", "validated", "submitted", "receiving"];

export function hasEnded(state: JobState): boolean {
  return !RUNNING.includes(state);
}

export type JobEvent = { job: string } & (
  | { kind: "state_changed"; state: JobState; detail: string }
  | {
      kind: "page_received";
      page: string;
      number: number;
      blank: boolean;
      document: string | null;
    }
  | { kind: "delivery_warning"; page: string; warning: { code: string; detail: string } }
  | { kind: "rejected"; problems: { code: string; detail: string }[] }
);

const KINDS = ["state_changed", "page_received", "delivery_warning", "rejected"] as const;

/**
 * Listens to jobs until all have ended, in one stream, since a browser opens few. As their `owner`: when
 * this page is closed and not opened again at once, the service cancels them. A broken connection is
 * picked up where it stopped. Returns a function that stops listening.
 */
export function watchJobs(
  ids: string[],
  owner: boolean,
  onEvent: (event: JobEvent) => void,
): () => void {
  const query = new URLSearchParams(ids.map((id) => ["job", id]));
  if (owner) query.set("owner", "true");
  const source = new EventSource(`/api/events?${query.toString()}`);
  const going = new Set(ids);
  for (const kind of KINDS) {
    source.addEventListener(kind, (message: MessageEvent<string>) => {
      const event = { kind, ...(JSON.parse(message.data) as object) } as JobEvent;
      if (event.kind === "state_changed" && hasEnded(event.state)) going.delete(event.job);
      // Closed here, or the browser would take the end of the stream for a broken connection.
      if (!going.size) source.close();
      onEvent(event);
    });
  }
  return () => source.close();
}
