/** The synthetic devices as the service describes them; written by `tools/ui_devices.py`. */
import type { Capabilities, Device, ScanRequest, Source, Workflow } from "../api/types";
import data from "./devices.json";

export type TestDevice = {
  device: Device;
  capabilities: Capabilities;
  workflows: Workflow[];
  requests: Record<string, ScanRequest>;
};

export const devices = data as unknown as Record<
  "flatbed-adf" | "duplex-adf" | "flatbed-jpeg-only",
  TestDevice
>;

export function sourceOf(device: TestDevice, name: string): Source {
  const found = device.capabilities.sources.find((source) => source.name === name);
  if (!found) throw new Error(`no source ${name}`);
  return found;
}

export function requestOf(device: TestDevice, source: string): ScanRequest {
  const found = device.requests[source];
  if (!found) throw new Error(`no request for ${source}`);
  return found;
}
