import { useId } from "react";
import type { Capabilities, Option, OptionValue, Problem, ScanRequest, Source } from "../api/types";
import { describe as describeRegion } from "../lib/regions";
import { applyFix, colors, formats, resolutionList, resolutionRange, same } from "../lib/settings";
import { dpi, formatName, modeName, plain } from "../lib/text";
import { NumberInput } from "./NumberInput";
import { OptionControl } from "./OptionControl";

/** Every setting the chosen source declares, and nothing else. */
export function SettingsPanel({
  capabilities,
  source,
  request,
  problems,
  onChange,
}: {
  capabilities: Capabilities;
  source: Source;
  request: ScanRequest;
  problems: Problem[];
  onChange: (request: ScanRequest) => void;
}) {
  const id = useId();
  const list = resolutionList(source);
  const range = resolutionRange(source);
  const offered = colors(source);
  // A request may leave the depth open; the service then takes the usual one, 8 bits or the closest below.
  const fitting = offered.filter(
    (c) => c.mode === request.color && (request.bits == null || c.bits === request.bits),
  );
  const color = fitting.find((c) => c.bits <= 8) ?? fitting[0];
  const format = formats(source).find((f) => f.mime === request.format);
  const set = (family: "adjustments" | "extras", name: string, value: OptionValue | undefined) => {
    const options: Record<string, OptionValue> = { ...request[family] };
    if (value === undefined) Reflect.deleteProperty(options, name);
    else options[name] = value;
    onChange({ ...request, [family]: options });
  };
  return (
    <div className="stack">
      <div className="fields">
        <label className="field">
          Colour
          <select
            value={colorKey(color ?? { mode: request.color, bits: request.bits })}
            onChange={(e) => {
              const picked = offered.find((c) => colorKey(c) === e.target.value);
              if (picked) onChange({ ...request, color: picked.mode, bits: picked.bits });
            }}
          >
            {offered.map((c) => (
              <option key={colorKey(c)} value={colorKey(c)}>
                {modeName(c.mode)}
                {c.bits > 8 ? `, ${c.bits} bits` : ""}
              </option>
            ))}
            {color ? null : (
              <option value={colorKey({ mode: request.color, bits: request.bits })}>
                {modeName(request.color)}
              </option>
            )}
          </select>
        </label>
        <label className="field">
          Resolution
          {list ? (
            <select
              value={`${request.resolution.x}x${request.resolution.y}`}
              onChange={(e) => {
                const [x = 0, y = 0] = e.target.value.split("x").map(Number);
                onChange({ ...request, resolution: { x, y } });
              }}
            >
              {list.map((r) => (
                <option key={`${r.x}x${r.y}`} value={`${r.x}x${r.y}`}>
                  {dpi(r)}
                </option>
              ))}
              {list.some((r) => same(r, request.resolution)) ? null : (
                <option value={`${request.resolution.x}x${request.resolution.y}`}>
                  {dpi(request.resolution)}
                </option>
              )}
            </select>
          ) : (
            <NumberInput
              min={range.min}
              max={range.max}
              step={range.step}
              value={request.resolution.x}
              onChange={(value) => {
                const each = Math.round(value);
                if (each > 0) onChange({ ...request, resolution: { x: each, y: each } });
              }}
              aria-describedby={`${id}-range`}
            />
          )}
          {list ? null : (
            <span id={`${id}-range`} className="small">
              {range.min} to {range.max} dpi
            </span>
          )}
        </label>
        <label className="field">
          Format from the scanner
          <select
            value={request.format}
            onChange={(e) => onChange({ ...request, format: e.target.value })}
          >
            {formats(source).map((f) => (
              <option key={f.mime} value={f.mime}>
                {formatName(f.mime)}
                {f.lossless ? " (lossless)" : ""}
              </option>
            ))}
            {format ? null : <option value={request.format}>{formatName(request.format)}</option>}
          </select>
        </label>
      </div>
      {source.profiles.some((p) => p.formats.some((f) => f.lossless)) ? null : (
        <p className="small soft">
          This scanner offers no format that is certain to lose nothing here, so some detail may be
          gone before a page arrives.
        </p>
      )}
      <Problems problems={problems} onFix={(p, value) => onChange(applyFix(request, p, value))} />
      <Options
        title="Adjustments by the scanner"
        options={source.adjustments}
        values={request.adjustments ?? {}}
        onSet={(name, value) => set("adjustments", name, value)}
      />
      <Options
        title="Advanced"
        options={capabilities.extras}
        values={request.extras ?? {}}
        onSet={(name, value) => set("extras", name, value)}
      />
    </div>
  );
}

function colorKey(color: { mode: string; bits?: number | null }): string {
  return `${color.mode}:${color.bits ?? ""}`;
}

function Options({
  title,
  options,
  values,
  onSet,
}: {
  title: string;
  options: Option[];
  values: Record<string, OptionValue>;
  onSet: (name: string, value: OptionValue | undefined) => void;
}) {
  if (options.length === 0) return null;
  const used = options.filter((option) => option.name in values).length;
  return (
    <details>
      <summary>
        {title}
        {used ? ` (${used} set)` : ""}
      </summary>
      <div className="stack options">
        {options.map((option) => (
          <OptionControl
            key={option.name}
            option={option}
            value={values[option.name]}
            onChange={(value) => onSet(option.name, value)}
          />
        ))}
      </div>
    </details>
  );
}

/** What the device cannot do of a request, each with what it can. */
export function Problems({
  problems,
  onFix,
}: {
  problems: Problem[];
  onFix: (problem: Problem, value: unknown) => void;
}) {
  return problems.map((problem) => (
    <div className="notice" role="alert" key={problem.field + problem.code}>
      <div>
        {problem.detail}
        <code>{problem.code}</code>
      </div>
      <div className="row">
        {problem.supported.length ? (
          problem.supported.slice(0, 3).map((value) => (
            <button key={JSON.stringify(value)} onClick={() => onFix(problem, value)}>
              Use {showValue(value)}
            </button>
          ))
        ) : (
          <button onClick={() => onFix(problem, undefined)}>Leave it out</button>
        )}
      </div>
    </div>
  ));
}

function showValue(value: unknown): string {
  if (typeof value === "object" && value !== null) {
    if ("width" in value) return describeRegion(value as Parameters<typeof describeRegion>[0]);
    if ("x" in value) return dpi(value as { x: number; y: number });
  }
  if (typeof value !== "string") return String(value);
  if (value.includes("/")) return formatName(value);
  return plain(modeName(value)).toLowerCase();
}
