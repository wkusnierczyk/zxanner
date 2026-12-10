import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ApiError, api, watchJobs } from "./api/client";
import { FakeEventSource, fakeService, refuse } from "./test/service";

describe("the page", () => {
  it("says which version answers", async () => {
    fakeService({ "GET /devices": { devices: [], problems: {} }, "GET /jobs?limit=50": [] });
    render(<App />);
    expect(await screen.findByText("zxanner 1.2.3")).toBeTruthy();
  });

  it("says when the service is not there, and goes on when it is back", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("refused")));
    render(<App />);
    expect((await screen.findByRole("alert")).textContent).toContain("service_unreachable");
    fakeService({ "GET /devices": { devices: [], problems: {} }, "GET /jobs?limit=50": [] });
    await vi.advanceTimersByTimeAsync(3500);
    expect(await screen.findByText("No scanner is known yet.")).toBeTruthy();
  });
});

describe("the client", () => {
  it("turns the service's envelope into a typed error", async () => {
    fakeService({ "GET /devices": refuse(409, "busy", { queue_position: 2 }) });
    const error: unknown = await api.devices().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).envelope).toMatchObject({ code: "busy", queue_position: 2 });
  });

  it("stops listening when every job has ended", () => {
    FakeEventSource.install();
    const seen = vi.fn();
    watchJobs(["j 1", "j2"], true, seen);
    const [source] = FakeEventSource.open;
    expect(source?.url).toBe("/api/events?job=j+1&job=j2&owner=true");
    source?.send("state_changed", { state: "receiving", detail: "" });
    source?.send("state_changed", { state: "jam", detail: "stuck" });
    expect(source?.closed).toBe(false);
    source?.send("state_changed", { job: "j2", state: "completed", detail: "" });
    expect(source?.closed).toBe(true);
    expect(seen).toHaveBeenCalledTimes(3);
  });
});
