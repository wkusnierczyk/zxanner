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
    "GET /jobs?limit=20": [],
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
    open(adf, { "GET /jobs?limit=20": [{ ...job, state: "receiving", device: adf.device.id }] });
    expect(await screen.findByRole("button", { name: "Scanning…" })).toBeTruthy();
    expect(FakeEventSource.open).toHaveLength(1);
  });
});
