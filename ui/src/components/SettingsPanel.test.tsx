import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Problem, ScanRequest } from "../api/types";
import { devices, requestOf, sourceOf, type TestDevice } from "../test/devices";
import { SettingsPanel } from "./SettingsPanel";

function panel(device: TestDevice, name: string, problems: Problem[] = [], change = {}) {
  const onChange = vi.fn<(request: ScanRequest) => void>();
  const request = { ...requestOf(device, name), ...change };
  const { capabilities } = device;
  const source = sourceOf(device, name);
  render(<SettingsPanel {...{ capabilities, source, request, problems, onChange }} />);
  return { onChange, request };
}

const choices = (label: string) =>
  [...screen.getByLabelText<HTMLSelectElement>(label).options].map((option) => option.text);

describe("the settings panel", () => {
  it("offers a flatbed's list of resolutions, formats and adjustments", () => {
    panel(devices["flatbed-adf"], "flatbed");
    expect(choices("Resolution")).toEqual(["75 dpi", "150 dpi", "300 dpi", "600 dpi"]);
    expect(choices("Colour")).toEqual(["Colour", "Grey", "Black and white"]);
    expect(choices("Format from the scanner")).toContain("PNG (lossless)");
    expect(screen.getByText("Adjustments by the scanner")).toBeTruthy();
    expect(screen.getByLabelText("Brightness")).toBeTruthy();
    expect(screen.getByLabelText("Detect blank pages")).toBeTruthy();
  });

  it("asks for a number where the device has a range", () => {
    panel(devices["duplex-adf"], "feeder_duplex");
    const resolution = screen.getByLabelText<HTMLInputElement>(/^Resolution/);
    expect([resolution.type, resolution.min, resolution.max, resolution.step]).toEqual([
      "number",
      "100",
      "600",
      "50",
    ]);
    expect(screen.queryByText("Advanced")).toBeNull();
    expect(choices("Format from the scanner")).not.toContain("JPEG");
  });

  it("shows nothing that the least of scanners lacks, and says what it costs", () => {
    panel(devices["flatbed-jpeg-only"], "flatbed");
    expect(choices("Colour")).toEqual(["Colour"]);
    expect(choices("Resolution")).toEqual(["75 dpi", "300 dpi"]);
    expect(screen.queryByText("Adjustments by the scanner")).toBeNull();
    expect(screen.getByText(/no format that is certain to lose nothing/)).toBeTruthy();
  });

  it("puts the nearest supported value in place at a click", async () => {
    const problem: Problem = {
      code: "resolution_unsupported",
      field: "resolution",
      detail: "flatbed does not scan at 200 dpi",
      requested: { x: 200, y: 200 },
      supported: [
        { x: 150, y: 150 },
        { x: 300, y: 300 },
      ],
    };
    const { onChange, request } = panel(devices["flatbed-adf"], "flatbed", [problem]);
    await userEvent.click(screen.getByRole("button", { name: "Use 150 dpi" }));
    expect(onChange).toHaveBeenCalledWith({ ...request, resolution: { x: 150, y: 150 } });
  });

  it("leaves out an option that has no supported value", async () => {
    const problem: Problem = {
      code: "adjustment_unsupported",
      field: "extras.escl.Gone",
      detail: "the device declares no escl.Gone",
      requested: 1,
      supported: [],
    };
    const change = { extras: { "escl.Gone": 1, "escl.Intent": "Photo" } };
    const { onChange } = panel(devices["flatbed-adf"], "flatbed", [problem], change);
    await userEvent.click(screen.getByRole("button", { name: "Leave it out" }));
    expect(onChange.mock.calls[0]?.[0].extras).toEqual({ "escl.Intent": "Photo" });
  });

  it("sends an extra only once it is set", async () => {
    const { onChange } = panel(devices["flatbed-adf"], "flatbed");
    await userEvent.selectOptions(screen.getByLabelText("Intent"), "Photo");
    expect(onChange.mock.calls[0]?.[0].extras).toEqual({ "escl.Intent": "Photo" });
    await userEvent.selectOptions(screen.getByLabelText("Detect blank pages"), "On");
    expect(onChange.mock.calls[1]?.[0].extras).toEqual({ "escl.BlankPageDetection": true });
  });
});
