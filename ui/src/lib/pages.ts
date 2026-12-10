import type { PageRecord } from "../api/types";

/** A page's size in mm, from its pixels: where things lie on it is given in mm. */
export function sizeOf(record: PageRecord): { width: number; height: number } {
  const { resolution, regions } = record.request;
  const [region] = regions;
  return {
    width: record.width ? (record.width / resolution.x) * 25.4 : (region?.width ?? 210),
    height: record.height ? (record.height / resolution.y) * 25.4 : (region?.height ?? 297),
  };
}
