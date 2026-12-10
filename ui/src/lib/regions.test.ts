import { describe, expect, it } from "vitest";
import type { Region } from "../api/types";
import { devices, sourceOf } from "../test/devices";
import { between, fit, full, move, resize, toGlass, toScreen } from "./regions";

const glass = sourceOf(devices["flatbed-adf"], "flatbed");
const region: Region = { x: 50, y: 60, width: 100, height: 80 };

function inside({ x, y, width, height }: Region) {
  expect(x).toBeGreaterThanOrEqual(0);
  expect(y).toBeGreaterThanOrEqual(0);
  expect(x + width).toBeLessThanOrEqual(glass.maximum.width + 1e-6);
  expect(y + height).toBeLessThanOrEqual(glass.maximum.height + 1e-6);
  expect(width).toBeGreaterThanOrEqual(glass.minimum.width - 1e-6);
  expect(height).toBeGreaterThanOrEqual(glass.minimum.height - 1e-6);
}

describe("regions", () => {
  it("go from the screen to the glass and back", () => {
    const box = { left: 100, top: 50, width: 400, height: 550 };
    const shown = full(glass);
    const a = toGlass({ x: 200, y: 160 }, box, shown);
    const b = toGlass({ x: 300, y: 270 }, box, shown);
    const drawn = { x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y };
    const css = toScreen(drawn, shown);
    expect(parseFloat(css.left)).toBeCloseTo(25);
    expect(parseFloat(css.top)).toBeCloseTo(20);
    expect(parseFloat(css.width)).toBeCloseTo(25);
    expect(parseFloat(css.height)).toBeCloseTo(20);
  });

  it("stay on the glass wherever the pointer goes", () => {
    const box = { left: 0, top: 0, width: 100, height: 100 };
    expect(toGlass({ x: -50, y: 900 }, box, full(glass))).toEqual({
      x: 0,
      y: glass.maximum.height,
    });
    inside(between({ x: 1e4, y: 1e4 }, { x: -5, y: -5 }, glass));
    inside(between({ x: 215, y: 296 }, { x: 215.2, y: 296.1 }, glass));
  });

  it("keep their size when moved against an edge", () => {
    expect(move(region, { x: 500, y: -500 }, glass)).toMatchObject({
      y: 0,
      width: 100,
      height: 80,
    });
    inside(move(region, { x: 500, y: 500 }, glass));
  });

  it("keep the opposite corner when one is pulled", () => {
    const pulled = resize(region, "nw", { x: -10, y: 20 }, glass);
    expect(pulled).toEqual({ x: 40, y: 80, width: 110, height: 60 });
    for (const corner of ["nw", "ne", "sw", "se"] as const) {
      for (const by of [-1000, 1000]) inside(resize(region, corner, { x: by, y: by }, glass));
    }
  });

  it("cover the whole glass when asked to", () => {
    inside(fit(full(glass), glass));
  });
});
