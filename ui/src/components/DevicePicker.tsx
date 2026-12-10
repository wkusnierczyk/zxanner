import { useState } from "react";
import { api } from "../api/client";
import type { DeviceList, DeviceStatus } from "../api/types";
import { useAction, type Loaded } from "../lib/hooks";
import { plain } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";

export function DevicePicker({
  devices,
  selected,
  status,
  onSelect,
}: {
  devices: Loaded<DeviceList>;
  selected: string | null;
  status: DeviceStatus | null;
  onSelect: (id: string) => void;
}) {
  const [address, setAddress] = useState("");
  const finding = useAction();
  const list = devices.data?.devices ?? [];
  const problems = Object.entries(devices.data?.problems ?? {});
  return (
    <section className="card stack" aria-label="Scanner">
      {list.length ? (
        <label className="field">
          Scanner
          <select value={selected ?? ""} onChange={(e) => onSelect(e.target.value)}>
            {selected ? null : <option value="">Choose one</option>}
            {list.map(({ device }) => (
              <option key={device.id} value={device.id}>
                {device.name ? device.name : `${device.make} ${device.model}`}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>{devices.loading ? "Looking…" : "No scanner is known yet."}</p>
      )}
      {status ? (
        <p className="small">
          <span className={`dot ${status.state}`} /> {plain(status.state)}
          {status.feeder ? `, feeder ${plain(status.feeder).toLowerCase()}` : ""}
        </p>
      ) : null}
      {finding.error ? <ErrorNotice error={finding.error} onDismiss={finding.clear} /> : null}
      <details open={list.length === 0 && !devices.loading}>
        <summary>Find scanners</summary>
        <div className="stack options">
          <button
            disabled={finding.busy}
            onClick={() =>
              void finding.run(async () => {
                const found = await api.discover();
                devices.set(found);
                const [only] = found.devices;
                if (!selected && only && found.devices.length === 1) onSelect(only.device.id);
              })
            }
          >
            {finding.busy ? "Looking…" : "Look on the network"}
          </button>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              void finding.run(async () => {
                const device = await api.connect(address.trim());
                devices.reload();
                setAddress("");
                onSelect(device.id);
              });
            }}
          >
            <label className="field grow">
              Or by its address
              <input
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="192.168.1.20"
              />
            </label>
            <button disabled={finding.busy || !address.trim()}>Connect</button>
          </form>
          {problems.map(([name, detail]) => (
            <p className="small soft" key={name}>
              {name}: {detail}
            </p>
          ))}
        </div>
      </details>
    </section>
  );
}
