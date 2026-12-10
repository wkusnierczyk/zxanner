import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ApiError, api, watchJob } from "./api/client";
import { FakeEventSource, fakeService, refuse } from "./test/service";

describe("the page", () => {
  it("says which version answers", async () => {
    fakeService({});
    render(<App />);
    expect(await screen.findByText("zxanner 1.2.3")).toBeTruthy();
  });

  it("says when the service is not there", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("refused")));
    render(<App />);
    expect((await screen.findByRole("alert")).textContent).toContain("service_unreachable");
  });
});

describe("the client", () => {
  it("turns the service's envelope into a typed error", async () => {
    fakeService({ "GET /devices": refuse(409, "busy", { queue_position: 2 }) });
    const error: unknown = await api.devices().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).envelope).toMatchObject({ code: "busy", queue_position: 2 });
  });

  it("stops listening when the job has ended", () => {
    FakeEventSource.install();
    const seen = vi.fn();
    watchJob("j 1", seen);
    const [source] = FakeEventSource.open;
    expect(source?.url).toBe("/api/jobs/j%201/events?owner=true");
    source?.send("state_changed", { state: "receiving", detail: "" });
    expect(source?.closed).toBe(false);
    source?.send("state_changed", { state: "jam", detail: "stuck" });
    expect(source?.closed).toBe(true);
    expect(seen).toHaveBeenCalledTimes(2);
  });
});
