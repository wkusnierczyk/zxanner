import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Region } from "../api/types";
import { devices, sourceOf } from "../test/devices";
import { PreviewCanvas } from "./PreviewCanvas";

const source = sourceOf(devices["flatbed-adf"], "flatbed");
let regions: Region[] = [];

function Canvas({ start = [] as Region[] }) {
  const [now, setNow] = useState(start);
  regions = now;
  const rest = { source, page: "p", busy: false, onPreview: () => undefined };
  return <PreviewCanvas {...rest} regions={now} onChange={setNow} />;
}

beforeEach(() => {
  // Two pixels to the millimetre, which a browser would work out and jsdom does not.
  const { width, height } = source.maximum;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, width * 2, height * 2),
  );
  Element.prototype.setPointerCapture = () => undefined;
});

function drag(target: Element, from: [number, number], to: [number, number]) {
  const at = ([clientX, clientY]: [number, number]) => ({
    clientX,
    clientY,
    button: 0,
    pointerId: 1,
  });
  fireEvent.pointerDown(target, at(from));
  fireEvent.pointerMove(screen.getByTestId("glass"), at(to));
  fireEvent.pointerUp(screen.getByTestId("glass"), at(to));
}

describe("the preview canvas", () => {
  it("draws a region, moves it and pulls its corner", () => {
    const { container } = render(<Canvas />);
    drag(screen.getByTestId("glass"), [40, 60], [240, 260]);
    expect(regions).toEqual([{ x: 20, y: 30, width: 100, height: 100 }]);
    drag(screen.getByRole("button", { name: /^Region 1/ }), [100, 100], [120, 80]);
    expect(regions).toEqual([{ x: 30, y: 20, width: 100, height: 100 }]);
    const corner = container.querySelector("i.se");
    if (!corner) throw new Error("no corner to pull");
    drag(corner, [260, 240], [300, 220]);
    expect(regions).toEqual([{ x: 30, y: 20, width: 120, height: 90 }]);
  });

  it("does not take a click for a region", () => {
    render(<Canvas />);
    drag(screen.getByTestId("glass"), [40, 60], [42, 61]);
    expect(regions).toEqual([]);
  });

  it("works from the keyboard", async () => {
    render(<Canvas start={[{ x: 20, y: 30, width: 50, height: 50 }]} />);
    screen.getByRole("button", { name: /^Region 1/ }).focus();
    await userEvent.keyboard("{ArrowRight}{ArrowDown}{Shift>}{ArrowRight}{/Shift}");
    expect(regions).toEqual([{ x: 21, y: 31, width: 51, height: 50 }]);
    await userEvent.keyboard("{Delete}");
    expect(regions).toEqual([]);
  });

  it("keeps typed numbers on the glass", () => {
    render(<Canvas start={[{ x: 20, y: 30, width: 50, height: 50 }]} />);
    fireEvent.change(screen.getByLabelText("Width"), { target: { value: "9999" } });
    const [region] = regions;
    expect((region?.x ?? 0) + (region?.width ?? 0)).toBeLessThanOrEqual(source.maximum.width);
  });
});
