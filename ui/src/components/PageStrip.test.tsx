import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import type { Document } from "../api/types";
import { fakeService, refuse } from "../test/service";
import { PageStrip } from "./PageStrip";

const page = (id: string, blank = false) => ({ page: id, rotate: 0 as const, recipe: null, blank });
const start = {
  id: "d",
  name: "",
  pages: [page("a"), page("b", true), page("c")],
  recipe: null,
  preset: null,
  duplex: null,
  created: "2026-12-10T00:00:00Z",
  modified: "2026-12-10T00:00:00Z",
  revision: 4,
} satisfies Document;

function Strip() {
  const [document, setDocument] = useState<Document>(start);
  return <PageStrip document={document} onChange={setDocument} />;
}

/** Saves a change as the service would. */
const saving = {
  "PATCH /documents/d": ({ body }: { body: unknown }) => ({
    ...start,
    ...(body as object),
    revision: 5,
  }),
};
const order = (body: unknown) => (body as Document).pages.map((p) => p.page).join("");

describe("the page strip", () => {
  it("moves, turns and removes pages on the revision it has seen", async () => {
    const service = fakeService(saving);
    render(<Strip />);
    await userEvent.click(screen.getByRole("button", { name: "Move page 1 on" }));
    const moved = service.last("PATCH", "/documents/d")?.body;
    expect([order(moved), (moved as Document).revision]).toEqual(["bac", 4]);
    await userEvent.click(screen.getByRole("button", { name: "Turn page 3" }));
    const turned = service.last("PATCH", "/documents/d")?.body as Document;
    expect([turned.pages[2]?.rotate, turned.revision]).toEqual([90, 5]);
    await userEvent.click(screen.getByRole("button", { name: "Remove page 1" }));
    expect(order(service.last("PATCH", "/documents/d")?.body)).toBe("ac");
  });

  it("takes a page dropped on another's place", async () => {
    const service = fakeService(saving);
    render(<Strip />);
    const [first, , third] = screen.getAllByRole("listitem");
    if (!first || !third) throw new Error("three pages expected");
    const dataTransfer = { effectAllowed: "" };
    fireEvent.dragStart(first, { dataTransfer });
    fireEvent.dragOver(third, { dataTransfer });
    fireEvent.drop(third, { dataTransfer });
    await waitFor(() => expect(order(service.last("PATCH", "/documents/d")?.body)).toBe("bca"));
  });

  it("flags blank pages and removes none", () => {
    fakeService({});
    render(<Strip />);
    expect(screen.getByRole("button", { name: "Page 2, looks blank" })).toBeTruthy();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("shows what is there now when someone else was quicker", async () => {
    const theirs = { ...start, pages: [page("c")], revision: 9 };
    fakeService({
      "PATCH /documents/d": refuse(409, "document_conflict"),
      "GET /documents/d": theirs,
    });
    render(<Strip />);
    await userEvent.click(screen.getByRole("button", { name: "Turn page 1" }));
    expect((await screen.findByRole("alert")).textContent).toContain("document_conflict");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });
});
