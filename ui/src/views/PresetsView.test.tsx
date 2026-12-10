import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { devices, requestOf } from "../test/devices";
import { fakeService } from "../test/service";
import { PresetsView, readPins, writePins } from "./PresetsView";

const adf = devices["flatbed-adf"];
const { id } = adf.device;
const contract = {
  name: "contract",
  version: 1,
  description: "Letters",
  intent: {
    source: ["feeder", "flatbed"],
    duplex: "auto",
    color: "grey",
    resolution: { target: 300, tolerance: [200, 400] },
    format: "lossless_preferred",
  },
  recipe: "document-clean@1",
  output: { format: "pdfa", ocr: [], compression: "auto", quality: 88, destination: "" },
  pins: {},
};

function open() {
  localStorage.setItem("device", id);
  const service = fakeService({
    "GET /presets": [{ preset: contract, built_in: true }],
    "GET /recipes": [{ name: "document-clean", version: 1, description: "", stages: [] }],
    [`GET /devices/${id}/capabilities`]: adf.capabilities,
    [`POST /presets/contract/resolve?device=${id}`]: {
      preset: "contract",
      version: 1,
      request: requestOf(adf, "feeder"),
      workflow: "manual_duplex",
      reasons: ["the feeder reads one side only"],
    },
    "PUT /presets/mine": ({ body }: { body: unknown }) => ({
      ...(body as object),
      name: "mine",
      version: 1,
    }),
  });
  render(<PresetsView />);
  return service;
}

describe("presets", () => {
  it("show what they come to on the scanner at hand", async () => {
    open();
    await userEvent.click(await screen.findByRole("button", { name: /^Contract/ }));
    const here = await screen.findByRole("region", { name: "On this scanner" });
    expect(here.textContent).toContain("Feeder, colour, 300 dpi");
    expect(here.textContent).toContain("The feeder reads one side only");
  });

  it("are saved under a name of their own", async () => {
    const service = open();
    await userEvent.click(await screen.findByRole("button", { name: /^Contract/ }));
    const name = screen.getByLabelText("Name");
    await userEvent.clear(name);
    await userEvent.type(name, "Mine");
    await userEvent.click(screen.getByRole("button", { name: "Prefer Flatbed" }));
    await userEvent.type(
      screen.getByRole("textbox", { name: /vendor\/model/ }),
      "acme/x sharpen = 0",
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(service.last("PUT", "/presets/mine")?.body).toMatchObject({
      intent: { source: ["flatbed", "feeder"], duplex: "auto" },
      pins: { "acme/x": { sharpen: 0 } },
    });
  });

  it("are not saved while they contradict themselves", async () => {
    open();
    await userEvent.click(await screen.findByRole("button", { name: "New preset" }));
    await userEvent.type(screen.getByLabelText("Name"), "x");
    const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save" });
    expect(save.disabled).toBe(false);
    await userEvent.type(screen.getByLabelText("At least"), "0");
    expect(save.disabled).toBe(true);
  });
});

it("pins go to text and back", () => {
  const pins = { "acme/x": { sharpen: 0, "escl.Intent": "Photo", fast: true } };
  expect(readPins(writePins(pins))).toEqual(pins);
  expect(readPins("acme/x sharpen")).toBeNull();
});
