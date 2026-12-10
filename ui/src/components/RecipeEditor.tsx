import { useId, useState } from "react";
import type { Stage, StageInfo, StageReport } from "../api/types";
import { plain } from "../lib/text";
import { NumberInput } from "./NumberInput";

/** The part of JSON Schema that stages describe their parameters with. */
type Parameter = {
  type?: string;
  enum?: unknown[];
  default?: unknown;
  description?: string;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  items?: { type?: string };
};

export function parametersOf(info: StageInfo): [string, Parameter][] {
  const properties = (info.parameters.properties ?? {}) as Record<string, Parameter>;
  return Object.entries(properties).filter(([name]) => name !== "stage" && name !== "enabled");
}

/** Edits a list of stages, with controls drawn from what each stage says of its parameters. */
export function RecipeEditor({
  catalogue,
  stages,
  reports,
  onChange,
}: {
  catalogue: StageInfo[];
  stages: Stage[];
  /** What each stage did at the last try, in the same order. */
  reports: StageReport[];
  onChange: (stages: Stage[]) => void;
}) {
  const replace = (index: number, stage: Stage) =>
    onChange(stages.map((old, i) => (i === index ? stage : old)));
  const move = (from: number, to: number) => {
    const next = [...stages];
    const [stage] = next.splice(from, 1);
    if (stage) next.splice(to, 0, stage);
    onChange(next);
  };
  return (
    <div className="stack">
      {stages.length ? null : <p className="soft">No stages: pages stay as they were scanned.</p>}
      <ol className="stages">
        {stages.map((stage, index) => {
          const info = catalogue.find((entry) => entry.stage === stage.stage);
          const name = plain(stage.stage);
          return (
            <li key={`${index}-${stage.stage}`} className={stage.enabled === false ? "off" : ""}>
              <div className="row">
                <label className="row tight grow">
                  <input
                    type="checkbox"
                    checked={stage.enabled !== false}
                    onChange={(e) => replace(index, { ...stage, enabled: e.target.checked })}
                  />
                  <strong>{name}</strong>
                </label>
                <button
                  className="tool"
                  aria-label={`Move ${name} up`}
                  disabled={index === 0}
                  onClick={() => move(index, index - 1)}
                >
                  ↑
                </button>
                <button
                  className="tool"
                  aria-label={`Move ${name} down`}
                  disabled={index === stages.length - 1}
                  onClick={() => move(index, index + 1)}
                >
                  ↓
                </button>
                <button
                  className="tool"
                  aria-label={`Remove ${name}`}
                  onClick={() => onChange(stages.filter((_, i) => i !== index))}
                >
                  ×
                </button>
              </div>
              <Report report={reports[index]} />
              {info && parametersOf(info).length ? (
                <details>
                  <summary>Settings</summary>
                  <div className="stack options">
                    {parametersOf(info).map(([key, parameter]) => (
                      <ParameterControl
                        key={key}
                        name={key}
                        parameter={parameter}
                        value={stage[key] ?? parameter.default}
                        onChange={(value) => replace(index, { ...stage, [key]: value })}
                      />
                    ))}
                  </div>
                </details>
              ) : null}
            </li>
          );
        })}
      </ol>
      <label className="field">
        Add a stage
        <select
          value=""
          onChange={(e) => {
            if (e.target.value) onChange([...stages, { stage: e.target.value }]);
          }}
        >
          <option value="">Choose one</option>
          {[...new Set(catalogue.map((entry) => entry.group))].map((group) => (
            <optgroup key={group} label={plain(group)}>
              {catalogue
                .filter((entry) => entry.group === group)
                .map((entry) => (
                  <option key={entry.stage} value={entry.stage}>
                    {plain(entry.stage)}: {entry.description}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
      </label>
    </div>
  );
}

function Report({ report }: { report: StageReport | undefined }) {
  if (!report || report.outcome === "disabled") return null;
  const details = Object.entries(report.details ?? {})
    .filter(([, value]) => typeof value !== "boolean")
    .map(([key, value]) => `${plain(key).toLowerCase()} ${String(value)}`)
    .join(", ");
  const said = {
    applied: "Applied",
    unchanged: "Nothing to do",
    passed_through: "Could not work, so the page went through as it was",
  }[report.outcome];
  return (
    <p className={`small ${report.outcome === "passed_through" ? "warn" : "soft"}`}>
      {said}
      {report.code ? <code>{report.code}</code> : null}
      {details ? ` (${details})` : ""}
    </p>
  );
}

function ParameterControl({
  name,
  parameter,
  value,
  onChange,
}: {
  name: string;
  parameter: Parameter;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const id = useId();
  return (
    <div className="option">
      <label htmlFor={id}>{plain(name)}</label>
      <ParameterInput {...{ id, parameter, value, onChange }} />
      {parameter.description ? (
        <span className="small soft wide">{parameter.description}</span>
      ) : null}
    </div>
  );
}

function ParameterInput({
  id,
  parameter,
  value,
  onChange,
}: {
  id: string;
  parameter: Parameter;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  if (parameter.enum) {
    return (
      <select
        id={id}
        value={String(value)}
        onChange={(e) => onChange(parameter.enum?.find((v) => String(v) === e.target.value))}
      >
        {parameter.enum.map((choice) => (
          <option key={String(choice)}>{String(choice)}</option>
        ))}
      </select>
    );
  }
  if (parameter.type === "boolean") {
    return (
      <input
        id={id}
        type="checkbox"
        checked={value === true}
        onChange={(e) => onChange(e.target.checked)}
      />
    );
  }
  if (parameter.type === "number" || parameter.type === "integer") {
    const low = parameter.minimum ?? parameter.exclusiveMinimum;
    const high = parameter.maximum ?? parameter.exclusiveMaximum;
    const fine = high !== undefined && low !== undefined && high - low <= 10;
    return (
      <NumberInput
        id={id}
        min={low}
        max={high}
        step={parameter.type === "integer" ? 1 : stepFor(parameter.default, fine ? 0.01 : 0.1)}
        value={typeof value === "number" ? value : 0}
        onChange={onChange}
      />
    );
  }
  if (parameter.items?.type === "string" && Array.isArray(value)) {
    // Names of pages, such as the scans that are averaged: put there by what made the recipe.
    return <output id={id}>{value.length}</output>;
  }
  return <ListInput id={id} value={value} onChange={onChange} />;
}

/** Fine enough for the value a parameter starts with: 0.003 is not to be set in steps of 0.1. */
function stepFor(start: unknown, usual: number): number {
  if (typeof start !== "number" || start === 0 || Math.abs(start) >= usual) return usual;
  return 10 ** Math.floor(Math.log10(Math.abs(start)));
}

/** Anything without a control of its own, such as a curve's points, as JSON. */
function ListInput({
  id,
  value,
  onChange,
}: {
  id: string;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const [text, setText] = useState(() => JSON.stringify(value));
  const [wrong, setWrong] = useState(false);
  return (
    <input
      id={id}
      className="wide"
      value={text}
      aria-invalid={wrong}
      onChange={(e) => {
        setText(e.target.value);
        try {
          onChange(JSON.parse(e.target.value));
          setWrong(false);
        } catch {
          setWrong(true);
        }
      }}
    />
  );
}
