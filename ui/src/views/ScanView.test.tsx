import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { JobsProvider } from "../lib/jobs";
import { devices, requestOf, type TestDevice } from "../test/devices";
import { FakeEventSource, fakeService, refuse, type Routes } from "../test/service";
import { ScanView } from "./ScanView";

const adf = devices["flatbed-adf"];
const job = {
  id: "j1",
  workflow: "batch",
  state: "requested",
  pages: [],
  quirks: [],
  document: "d1",
};
const page = (id: string) => ({ page: id, rotate: 0, recipe: null, blank: false });
const document = { id: "d1", name: "Stack", pages: [] as unknown[], revision: 1 };

function open(device: TestDevice, more: Routes = {}) {
  const { id } = device.device;
  const service = fakeService({
    "GET /devices": { devices: [{ device: device.device, connected: true }], problems: {} },
    "GET /jobs?limit=50": [],
    "GET /presets": [{ preset: { name: "contract" }, built_in: true }],
    [`GET /devices/${id}/capabilities`]: device.capabilities,
    [`GET /devices/${id}/workflows`]: device.workflows,
    [`GET /devices/${id}/status`]: { state: "idle", feeder: "loaded", active_jobs: 0, detail: "" },
    [`POST /devices/${id}/suggest`]: ({ body }: { body: unknown }) =>
      requestOf(device, (body as { source: string }).source),
    [`POST /devices/${id}/validate`]: ({ body }: { body: unknown }) => ({
      request: body,
      problems: [],
    }),
    ...more,
  });
  render(
    <JobsProvider>
      <ScanView />
    </JobsProvider>,
  );
  return service;
}

beforeEach(() => FakeEventSource.install());

describe("scanning", () => {
  it("offers what the device can do and nothing else", async () => {
    open(devices["duplex-adf"]);
    expect(await screen.findByRole("radio", { name: "Both sides" })).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "Single page" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  });

  it("shows pages as they arrive, a jam, and goes on", async () => {
    let pages: unknown[] = [];
    const service = open(adf, {
      "POST /scans": { jobs: [job], document, queue_position: 0 },
      "GET /documents/d1": () => ({ ...document, pages }),
      "POST /jobs/j1/resume": { ...job, id: "j2" },
    });
    await userEvent.click(await screen.findByRole("radio", { name: "Batch from the feeder" }));
    const button = screen.getByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await userEvent.click(button);
    expect(service.last("POST", "/scans")?.body).toMatchObject({
      workflow: "batch",
      request: { source: "feeder" },
    });
    const [events] = FakeEventSource.open;
    pages = [page("p1")];
    act(() => {
      events?.send("state_changed", { state: "receiving", detail: "" });
      events?.send("page_received", { page: "p1", number: 1, blank: false, document: "d1" });
    });
    expect(await screen.findByRole("button", { name: "Page 1" })).toBeTruthy();
    act(() => events?.send("state_changed", { state: "jam", detail: "paper is jammed" }));
    expect(screen.getByText(/Clear the jam/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Go on" }));
    expect(service.last("POST", "/jobs/j1/resume")).toBeTruthy();
    await waitFor(() => expect(FakeEventSource.open).toHaveLength(2));
    // The job that goes on takes the place of the one that jammed.
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(screen.queryByText(/Clear the jam/)).toBeNull();
  });

  it("still knows of a jam after the page has been left and reloaded", async () => {
    const { id } = adf.device;
    sessionStorage.setItem(`result ${id}`, JSON.stringify({ id: "d1", step: null, deep: false }));
    sessionStorage.setItem(`shown ${id}`, JSON.stringify(["j1"]));
    open(adf, {
      "GET /jobs/j1": { job: { ...job, state: "jam", detail: "stuck" }, resumable: true },
      "GET /documents/d1": { ...document, pages: [page("p1")] },
    });
    expect(await screen.findByRole("button", { name: "Go on" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Page 1" })).toBeTruthy();
  });

  it("claims only the jobs that it has started itself", async () => {
    sessionStorage.setItem("jobs", JSON.stringify(["j1"]));
    const running = { ...job, state: "receiving", device: adf.device.id };
    open(adf, { "GET /jobs?limit=50": [{ ...running, id: "j9" }, running] });
    await waitFor(() => expect(FakeEventSource.open).toHaveLength(2));
    expect(FakeEventSource.open.map((source) => source.url)).toEqual([
      "/api/events?job=j1&owner=true",
      "/api/events?job=j9",
    ]);
  });

  it("averages the scans that arrived, if the person says so", async () => {
    const jobs = ["j1", "j2", "j3"].map((id) => ({ ...job, id, workflow: "multi_pass" }));
    const pages = [page("p1"), page("p2")];
    const service = open(adf, {
      "POST /scans": { jobs, document, queue_position: 0 },
      "GET /documents/d1": { ...document, pages },
      "POST /documents/d1/combine": { ...document, pages: [page("p1")] },
    });
    await userEvent.click(await screen.findByRole("radio", { name: /averaged/ }));
    const button = screen.getByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await userEvent.click(button);
    expect(FakeEventSource.open).toHaveLength(1);
    const send = (id: string, state: string) =>
      act(() => FakeEventSource.open[0]?.send("state_changed", { job: id, state, detail: "" }));
    send("j1", "completed");
    send("j2", "completed");
    send("j3", "timeout");
    expect(await screen.findByText("2 of 3 scans arrived.")).toBeTruthy();
    expect(service.last("POST", "/documents/d1/combine")).toBeUndefined();
    await userEvent.click(screen.getByRole("button", { name: "Average these" }));
    await waitFor(() => expect(service.last("POST", "/documents/d1/combine")).toBeTruthy());
  });

  it("says why there is no form, and asks for everything again", async () => {
    let well = false;
    const path = `GET /devices/${adf.device.id}/workflows`;
    open(adf, { [path]: () => (well ? adf.workflows : refuse(502, "protocol_error")) });
    expect((await screen.findByRole("alert")).textContent).toContain("protocol_error");
    well = true;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Scan" })).toBeTruthy();
  });

  it("says that the scanner is busy, with the place in the queue", async () => {
    open(adf, { "POST /scans": refuse(409, "busy", { queue_position: 2 }) });
    const button = await screen.findByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await userEvent.click(button);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("number 2 in the queue");
  });

  it("offers the closest when a preset cannot be done", async () => {
    const closest = requestOf(adf, "flatbed");
    const { id } = adf.device;
    open(adf, {
      [`POST /presets/contract/resolve?device=${id}`]: {
        preset: "contract",
        version: 1,
        code: "preset_unresolvable",
        reasons: ["no feeder"],
        closest,
        problems: [],
      },
    });
    await screen.findByRole("option", { name: "Contract" });
    await userEvent.selectOptions(screen.getByLabelText("For"), "Contract");
    expect(await screen.findByText("No feeder")).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: /^Use the closest: Flatbed, colour/ }),
    );
    expect(screen.getByLabelText<HTMLSelectElement>("For").value).toBe("");
  });

  it("finds a job again that was running when the page was reloaded", async () => {
    open(adf, { "GET /jobs?limit=50": [{ ...job, state: "receiving", device: adf.device.id }] });
    expect(await screen.findByRole("button", { name: "Scanning…" })).toBeTruthy();
    expect(FakeEventSource.open).toHaveLength(1);
  });

  it("leads through both sides and lets the person settle a mismatch", async () => {
    const sides = { side: "fronts", fronts: [page("f1"), page("f2")], backs: [] as unknown[] };
    let now: object = { ...document, duplex: sides };
    const fronts = { ...job, workflow: "manual_duplex", request: requestOf(adf, "feeder") };
    const backs = { ...fronts, id: "j2" };
    let scans = 0;
    const service = open(adf, {
      "POST /scans": () => ({
        jobs: [scans++ ? backs : fronts],
        document: now,
        queue_position: 0,
      }),
      "GET /documents/d1": () => now,
      "POST /documents/d1/turn-over": () =>
        (now = { ...document, duplex: { ...sides, side: "backs" } }),
      "POST /documents/d1/finish-duplex": ({ body }: { body: unknown }) =>
        (body as { order: string }).order === "as_scanned"
          ? (now = { ...document, duplex: null, pages: [page("f1"), page("f2"), page("b1")] })
          : refuse(409, "duplex_count_mismatch", { fronts: 2, backs: 1 }),
    });
    await userEvent.click(await screen.findByRole("radio", { name: /turning the stack/ }));
    const button = screen.getByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await userEvent.click(button);
    act(() => FakeEventSource.open[0]?.send("state_changed", { state: "completed", detail: "" }));
    await userEvent.click(await screen.findByRole("button", { name: /^It is turned/ }));
    expect(service.last("POST", "/scans")?.body).toMatchObject({
      document: "d1",
      workflow: "manual_duplex",
      request: { source: "feeder" },
    });
    await waitFor(() => expect(FakeEventSource.open).toHaveLength(2));
    act(() => FakeEventSource.open[1]?.send("state_changed", { state: "completed", detail: "" }));
    expect(await screen.findByText("2 fronts but 1 back.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^Keep them as scanned/ }));
    expect(await screen.findByRole("button", { name: "Page 3" })).toBeTruthy();
  });

  it("shows the photos it found and makes pages of those picked", async () => {
    const found = [50, 150].map((y) => ({ x: 100, y, width: 80, height: 60, angle: 2 }));
    const whole = { ...document, pages: [page("p1")] };
    const service = open(adf, {
      "POST /scans": { jobs: [job], document: whole, queue_position: 0 },
      "GET /documents/d1": whole,
      "GET /documents/d2": { ...document, id: "d2", pages: [page("p1")] },
      "DELETE /documents/d1": undefined,
      "GET /pages/p1": { width: 620, height: 877, request: requestOf(adf, "flatbed") },
      "GET /pages/p1/photos": found,
      "POST /pages/p1/split": { ...document, id: "d2" },
    });
    await userEvent.click(await screen.findByRole("radio", { name: "Several photos at once" }));
    const button = screen.getByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await userEvent.click(button);
    act(() => FakeEventSource.open[0]?.send("state_changed", { state: "completed", detail: "" }));
    expect(await screen.findByText("2 photos found")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Photo 1" }));
    await userEvent.click(screen.getByRole("button", { name: "Make 1 page of it" }));
    expect(service.last("POST", "/pages/p1/split")?.body).toMatchObject({ photos: [found[1]] });
    await waitFor(() => expect(service.last("GET", "/documents/d2")).toBeTruthy());
  });

  it("keeps the way chosen last when an earlier answer comes late", async () => {
    const { id } = adf.device;
    let late: (request: unknown) => void = () => undefined;
    const service = open(adf, {
      [`POST /devices/${id}/suggest`]: ({ body }: { body: unknown }) => {
        const { source } = body as { source: string };
        if (source !== "flatbed") return requestOf(adf, source);
        return new Promise((resolve) => (late = resolve));
      },
      "POST /scans": { jobs: [job], document, queue_position: 0 },
      "GET /documents/d1": document,
    });
    await userEvent.click(await screen.findByRole("radio", { name: "Batch from the feeder" }));
    const button = screen.getByRole("button", { name: "Scan" });
    await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
    await act(async () => {
      late(requestOf(adf, "flatbed"));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    await userEvent.click(button);
    expect(service.last("POST", "/scans")?.body).toMatchObject({
      workflow: "batch",
      request: { source: "feeder" },
    });
  });
});
