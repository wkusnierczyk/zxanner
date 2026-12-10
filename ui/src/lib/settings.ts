/** Reads a source's declaration, and changes a request. Knows no device and no setting by name. */
import type { OptionValue, Problem, Region, Resolution, ScanRequest, Source } from "../api/types";

export function same(a: Resolution, b: Resolution): boolean {
  return a.x === b.x && a.y === b.y;
}

/** The resolutions to choose from, when the source has a list of them; `null` when it has a range. */
export function resolutionList(source: Source): Resolution[] | null {
  const found: Resolution[] = [];
  for (const { resolutions } of source.profiles) {
    if (resolutions.kind === "range") return null;
    for (const value of resolutions.values) {
      if (!found.some((other) => same(other, value))) found.push(value);
    }
  }
  return found.sort((a, b) => a.x - b.x || a.y - b.y);
}

/** The range that covers every profile's, for a source without a list. */
export function resolutionRange(source: Source): { min: number; max: number; step: number } {
  const steps = source.profiles.flatMap(({ resolutions }) =>
    resolutions.kind === "range"
      ? [resolutions.x]
      : resolutions.values.map(({ x }) => ({ minimum: x, maximum: x, step: 1 })),
  );
  return {
    min: Math.min(...steps.map((s) => s.minimum)),
    max: Math.max(...steps.map((s) => s.maximum)),
    step: Math.min(...steps.map((s) => s.step)),
  };
}

export function colors(source: Source) {
  return unique(
    source.profiles.flatMap((p) => p.colors),
    (c) => `${c.mode}:${c.bits}`,
  );
}

export function formats(source: Source) {
  return unique(
    source.profiles.flatMap((p) => p.formats),
    (f) => f.mime,
  );
}

function unique<T>(items: T[], key: (item: T) => string): T[] {
  return [...new Map(items.map((item) => [key(item), item])).values()];
}

/** Puts the nearest supported value in place of what was asked for; leaves out what has none. */
export function applyFix(request: ScanRequest, problem: Problem, value: unknown): ScanRequest {
  const [family = "", ...rest] = problem.field.split(".");
  if (family === "adjustments" || family === "extras") {
    const options: Record<string, OptionValue> = { ...request[family] };
    const name = rest.join(".");
    if (value === undefined) Reflect.deleteProperty(options, name);
    else options[name] = value as string | number | boolean;
    return { ...request, [family]: options };
  }
  const region = /^regions\[(\d+)\]$/.exec(problem.field);
  if (region) {
    const regions = [...request.regions];
    regions[Number(region[1])] = value as Region;
    return { ...request, regions };
  }
  if (problem.field === "regions") return { ...request, regions: request.regions.slice(0, 1) };
  const change = { ...request, [problem.field]: value };
  return problem.field === "color" ? { ...change, bits: null } : change;
}
