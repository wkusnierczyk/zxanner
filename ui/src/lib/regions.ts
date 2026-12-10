/**
 * Rectangles on the glass, in mm. Everything here keeps within what the source declares, so that what is
 * drawn can be scanned.
 */
import type { Region, Source } from "../api/types";

type Limits = Pick<Source, "maximum" | "minimum">;
export type Point = { x: number; y: number };
export type Corner = "nw" | "ne" | "sw" | "se";

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);
/** Tenths of a mm: finer than a scanner's own grid, coarse enough to read. */
const tidy = (value: number) => Math.round(value * 10) / 10;
const down = (value: number) => Math.floor(value * 10 + 1e-6) / 10;
const up = (value: number) => Math.ceil(value * 10 - 1e-6) / 10;

export function full(limits: Limits): Region {
  return { x: 0, y: 0, width: limits.maximum.width, height: limits.maximum.height };
}

/** Cut to the source, grown to its minimum, and moved inside if it then sticks out. */
export function fit(region: Region, limits: Limits): Region {
  // Rounded inwards at the edges: a tenth too far is a region the scanner refuses.
  const axis = (start: number, length: number, least: number, most: number) => {
    const size = clamp(tidy(length), up(least), down(most));
    return [clamp(tidy(start), 0, down(most - size)), size] as const;
  };
  const [x, width] = axis(region.x, region.width, limits.minimum.width, limits.maximum.width);
  const [y, height] = axis(region.y, region.height, limits.minimum.height, limits.maximum.height);
  return { x, y, width, height };
}

export function between(a: Point, b: Point, limits: Limits): Region {
  const corner = { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y) };
  return fit({ ...corner, width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y) }, limits);
}

export function move(region: Region, by: Point, limits: Limits): Region {
  return fit({ ...region, x: region.x + by.x, y: region.y + by.y }, limits);
}

/** Pulls one corner; the opposite one stays. */
export function resize(region: Region, corner: Corner, by: Point, limits: Limits): Region {
  const { minimum, maximum } = limits;
  let { x, y, width, height } = region;
  if (corner.endsWith("w")) {
    const right = x + width;
    x = clamp(x + by.x, 0, right - minimum.width);
    width = right - x;
  } else {
    width = clamp(width + by.x, minimum.width, maximum.width - x);
  }
  if (corner.startsWith("n")) {
    const bottom = y + height;
    y = clamp(y + by.y, 0, bottom - minimum.height);
    height = bottom - y;
  } else {
    height = clamp(height + by.y, minimum.height, maximum.height - y);
  }
  return fit({ x, y, width, height }, limits);
}

/** From a place on the shown image to one on the glass. `box` is where the image is on the screen. */
export function toGlass(
  client: Point,
  box: { left: number; top: number; width: number; height: number },
  shown: Region,
): Point {
  return {
    x: shown.x + clamp((client.x - box.left) / box.width, 0, 1) * shown.width,
    y: shown.y + clamp((client.y - box.top) / box.height, 0, 1) * shown.height,
  };
}

/** Where a region lies on the shown image, in percent, for CSS. */
export function toScreen(region: Region, shown: Region) {
  return {
    left: `${((region.x - shown.x) / shown.width) * 100}%`,
    top: `${((region.y - shown.y) / shown.height) * 100}%`,
    width: `${(region.width / shown.width) * 100}%`,
    height: `${(region.height / shown.height) * 100}%`,
  };
}

export function describe(region: Region): string {
  return `${region.width.toFixed(0)} × ${region.height.toFixed(0)} mm`;
}
