import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { Document } from "../api/types";
import { JobsProvider } from "../lib/jobs";
import { FakeEventSource, fakeService, refuse, type Routes } from "../test/service";
import { DocumentsView, asName } from "./DocumentsView";

const page = (id: string) => ({ page: id, rotate: 0, recipe: null, blank: false });
const document = {
  id: "d1",
  name: "Lease",
  pages: [page("p1"), page("p2")],
  recipe: "clean@1",
  preset: "contract",
  duplex: null,
  revision: 3,
};
const recipe = (name: string, version: number, stages: object[]) => ({
  name,
  version,
  description: "",
  stages,
});
const stage = (name: string, properties: object) => ({
  stage: name,
  group: "tone",
  version: 1,
  description: `Does ${name}`,
  parameters: { properties: { stage: {}, enabled: {}, ...properties } },
});

function open(more: Routes = {}) {
  const service = fakeService({
    "GET /jobs?limit=50": [],
    "GET /jobs?limit=500": [],
    "GET /documents": [document],
    "GET /documents/d1": document,
    "GET /recipes": [
      recipe("clean", 1, [{ stage: "gamma", gamma: 2 }]),
      recipe("sharp", 1, []),
      recipe("sharp", 2, [{ stage: "levels" }]),
    ],
    "GET /stages": [
      stage("gamma", { gamma: { type: "number", minimum: 0.1, maximum: 10, default: 1 } }),
      stage("levels", { black: { type: "number", minimum: 0, maximum: 1, default: 0 } }),
    ],
    "GET /presets": [
      {
        preset: {
          name: "contract",
          output: {
            format: "pdfa",
            ocr: ["pl"],
            compression: "auto",
            quality: 88,
            destination: "",
          },
        },
        built_in: true,
      },
    ],
    "GET /destinations": ["archive"],
    "POST /pages/p1/render": ({ body }: { body: unknown }) => ({
      image: "/api/renders/x",
      reports: (body as { recipe: { stages: { stage: string }[] } }).recipe.stages.map((s) => ({
        stage: s.stage,
        outcome: "applied",
        code: "",
        details: {},
      })),
    }),
    "PATCH /documents/d1": ({ body }: { body: unknown }) => ({
      ...document,
      ...(body as object),
      revision: 4,
    }),
    ...more,
  });
  render(
    <JobsProvider>
      <DocumentsView />
    </JobsProvider>,
  );
  return service;
}

beforeEach(() => {
  FakeEventSource.install();
  location.hash = "#/documents/d1";
});

const changed = (service: ReturnType<typeof fakeService>) =>
  service.last("PATCH", "/documents/d1")?.body as Document;

describe("a document", () => {
  it("tries a change before it is used, and then uses it everywhere", async () => {
    const service = open();
    const gamma = await screen.findByRole("spinbutton", { name: "Gamma", hidden: true });
    await userEvent.clear(gamma);
    await userEvent.type(gamma, "3");
    await waitFor(() =>
      expect(service.last("POST", "/pages/p1/render")?.body).toMatchObject({
        recipe: { stages: [{ stage: "gamma", gamma: 3 }] },
      }),
    );
    expect(service.last("PATCH", "/documents/d1")).toBeUndefined();
    await userEvent.click(screen.getByRole("button", { name: "Use for all pages" }));
    expect(changed(service)).toMatchObject({
      revision: 3,
      recipe: { stages: [{ stage: "gamma", gamma: 3 }] },
      pages: [{ recipe: null }, { recipe: null }],
    });
  });

  it("gives one page a recipe of its own, by name", async () => {
    const service = open();
    const recipes = await screen.findByRole("region", { name: "Recipe" });
    const [choice] = within(recipes).getAllByRole("combobox");
    if (!choice) throw new Error("no choice of recipes");
    await userEvent.selectOptions(choice, "Sharp, version 2");
    await userEvent.click(screen.getByRole("button", { name: "Only for page 1" }));
    const { pages, recipe: whole } = changed(service);
    expect(pages.map((p) => p.recipe)).toEqual(["sharp@2", null]);
    expect(whole).toBeUndefined();
  });

  it("turns stages off, moves them and adds more", async () => {
    const service = open();
    await userEvent.selectOptions(await screen.findByLabelText("Add a stage"), "levels");
    await userEvent.click(screen.getByRole("button", { name: "Move Levels up" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Gamma" }));
    await waitFor(() =>
      expect(service.last("POST", "/pages/p1/render")?.body).toMatchObject({
        recipe: { stages: [{ stage: "levels" }, { stage: "gamma", enabled: false }] },
      }),
    );
  });

  it("does not let a recipe be used that the service refuses", async () => {
    open({ "POST /pages/p1/render": refuse(422, "invalid_request") });
    await userEvent.selectOptions(await screen.findByLabelText("Add a stage"), "levels");
    expect((await screen.findByRole("alert")).textContent).toContain("invalid_request");
    const use = screen.getByRole<HTMLButtonElement>("button", { name: "Use for all pages" });
    expect(use.disabled).toBe(true);
  });

  it("exports as its preset says, and shows what there is to know", async () => {
    const service = open({
      "POST /documents/d1/export": {
        id: "e",
        files: [
          { name: "Lease.pdf", mime: "application/pdf", bytes: 2e6, url: "/api/exports/e/0" },
        ],
        notes: [{ code: "ocr_unavailable", detail: "Tesseract is not installed", page: null }],
        written: ["/srv/archive/Lease.pdf"],
      },
    });
    const panel = await screen.findByRole("region", { name: "Export" });
    await within(panel).findByRole("option", { name: "Archive" });
    await userEvent.selectOptions(within(panel).getByLabelText("Also leave it at"), "archive");
    await userEvent.click(within(panel).getByRole("button", { name: "Make the file" }));
    const link = await within(panel).findByRole("link", { name: /Lease\.pdf/ });
    expect(link.getAttribute("href")).toBe("/api/exports/e/0");
    expect(service.last("POST", "/documents/d1/export")?.body).toEqual({
      settings: { format: "pdfa", ocr: ["pl"], compression: "auto", quality: 88 },
      destination: "archive",
    });
    expect(panel.textContent).toContain("ocr_unavailable");
  });

  it("is deleted only after asking", async () => {
    const service = open({ "DELETE /documents/d1": undefined });
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(service.last("DELETE", "/documents/d1")).toBeUndefined();
    await userEvent.click(screen.getByRole("button", { name: "Delete it" }));
    expect(await screen.findByRole("heading", { name: "Documents" })).toBeTruthy();
  });
});

it("makes a recipe's name of what people type", () => {
  expect(asName("  My Receipts, 2026! ")).toBe("my-receipts-2026");
  expect(asName("---")).toBe("");
});
