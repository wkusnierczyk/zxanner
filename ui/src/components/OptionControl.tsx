import { useId } from "react";
import type { Option, OptionValue } from "../api/types";
import { plain } from "../lib/text";

/**
 * A control for an option a device declares, drawn from its type and range alone. An option is sent only
 * when someone sets it: until then the scanner does as it pleases.
 */
export function OptionControl({
  option,
  value,
  onChange,
}: {
  option: Option;
  value: OptionValue | undefined;
  onChange: (value: OptionValue | undefined) => void;
}) {
  const id = useId();
  const name = option.title ? option.title : plain(option.name.split(".").pop() ?? option.name);
  return (
    <div className="option">
      <label htmlFor={id}>{name}</label>
      <Control id={id} option={option} value={value} onChange={onChange} />
      {value === undefined ? null : (
        <button className="quiet" onClick={() => onChange(undefined)} aria-label={`Reset ${name}`}>
          Reset
        </button>
      )}
    </div>
  );
}

function Control({
  id,
  option,
  value,
  onChange,
}: {
  id: string;
  option: Option;
  value: OptionValue | undefined;
  onChange: (value: OptionValue | undefined) => void;
}) {
  if (option.type === "number") {
    const usual = option.default ?? Math.min(Math.max(0, option.minimum), option.maximum);
    const shown = typeof value === "number" ? value : usual;
    return (
      <span className="row tight">
        <input
          id={id}
          type="range"
          min={option.minimum}
          max={option.maximum}
          step={option.step ?? "any"}
          value={shown}
          onChange={(e) => onChange(e.target.valueAsNumber)}
        />
        <output htmlFor={id}>{value === undefined ? "not set" : shown}</output>
      </span>
    );
  }
  const choices = option.type === "bool" ? ["true", "false"] : option.choices;
  return (
    <select
      id={id}
      value={value === undefined ? "" : String(value)}
      onChange={(e) => {
        const text = e.target.value;
        if (text === "") onChange(undefined);
        else onChange(option.type === "bool" ? text === "true" : text);
      }}
    >
      <option value="">Not set</option>
      {choices.map((choice) => (
        <option key={choice} value={choice}>
          {option.type === "bool" ? (choice === "true" ? "On" : "Off") : plain(choice)}
        </option>
      ))}
    </select>
  );
}
