import { useState } from "react";
import { api, type PresetBody } from "../api/client";
import type { Capabilities, PresetInfo, Recipe, Resolved, Unresolvable } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { NumberInput } from "../components/NumberInput";
import { OutputFields } from "../components/OutputFields";
import { useAction, useLoaded, useStored } from "../lib/hooks";
import { modeName, plain } from "../lib/text";
import { asName } from "./DocumentsView";
import { summary } from "./ScanView";

const START: PresetBody = {
  description: "",
  intent: {
    source: ["feeder", "flatbed"],
    duplex: "off",
    color: "grey",
    resolution: { target: 300, tolerance: [200, 400] },
    format: "lossless_preferred",
  },
  recipe: "document-clean",
  output: { format: "pdf", ocr: [], compression: "auto", quality: 88, destination: "" },
  pins: {},
};

const DUPLEX = {
  off: "One side",
  auto: "Both sides, however the scanner can",
  native: "Both sides, only if the scanner does it itself",
  manual: "Both sides, always by turning the stack",
};
const FORMATS = {
  lossless_preferred: "Lossless if the scanner can",
  lossless: "Only lossless",
  any: "Whatever the scanner prefers",
};

export function PresetsView() {
  const presets = useLoaded("presets", api.presets);
  const recipes = useLoaded("recipes", api.recipes);
  const [device] = useStored("device");
  const capabilities = useLoaded(device, () => api.capabilities(device ?? ""));
  const [chosen, setChosen] = useState<string | null>(null);
  if (presets.error) return <ErrorNotice error={presets.error} />;
  if (!presets.data || !recipes.data) return <p>Loading…</p>;
  const info = presets.data.find(({ preset }) => preset.name === chosen) ?? null;
  return (
    <>
      <h1>Presets</h1>
      <p className="soft">
        A preset says what a scan is for. The settings are worked out for the scanner at hand each
        time it is used.
      </p>
      <div className="editor">
        <div className="card stack">
          <ul className="plain">
            {presets.data.map(({ preset, built_in: builtIn }) => (
              <li key={preset.name}>
                <button
                  className="choice"
                  aria-pressed={preset.name === chosen}
                  onClick={() => setChosen(preset.name)}
                >
                  <strong>{plain(preset.name)}</strong>
                  <span className="small soft">
                    {preset.description}
                    {builtIn ? "" : " (your own)"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <button onClick={() => setChosen("")} aria-pressed={chosen === ""}>
            New preset
          </button>
        </div>
        {chosen === null ? null : (
          <PresetEditor
            key={`${chosen}@${info?.preset.version ?? 0}`}
            info={info}
            recipes={recipes.data}
            device={device}
            capabilities={capabilities.data}
            onSaved={(name) => {
              presets.reload();
              setChosen(name);
            }}
          />
        )}
      </div>
    </>
  );
}

function PresetEditor({
  info,
  recipes,
  device,
  capabilities,
  onSaved,
}: {
  info: PresetInfo | null;
  recipes: Recipe[];
  device: string | null;
  capabilities: Capabilities | null;
  onSaved: (name: string | null) => void;
}) {
  const existing = info?.preset;
  const [name, setName] = useState(existing?.name ?? "");
  const [body, setBody] = useState<PresetBody>(() => {
    if (!existing) return START;
    const { description, intent, recipe, output, pins } = existing;
    return { description, intent, recipe, output: output ?? START.output, pins };
  });
  const [pins, setPins] = useState(() => writePins(body.pins ?? {}));
  const saving = useAction();
  const { intent } = body;
  const change = (part: Partial<PresetBody["intent"]>) =>
    setBody({ ...body, intent: { ...intent, ...part } });
  const pinned = readPins(pins);
  const known = new Set([
    "flatbed",
    "feeder",
    ...intent.source,
    ...(capabilities?.sources.filter((s) => !s.duplex).map((s) => s.name) ?? []),
  ]);
  const [low, high] = intent.resolution.tolerance;
  const inOrder = low > 0 && low <= intent.resolution.target && intent.resolution.target <= high;
  return (
    <form
      className="card stack"
      aria-label="Preset"
      onSubmit={(e) => {
        e.preventDefault();
        void saving.run(async () => {
          const saved = await api.savePreset(asName(name), { ...body, pins: pinned ?? {} });
          onSaved(saved.name);
        });
      }}
    >
      <label className="field">
        Name
        <input value={name} required onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="field">
        What it is for
        <input
          value={body.description}
          onChange={(e) => setBody({ ...body, description: e.target.value })}
        />
      </label>
      <fieldset>
        <legend>Where from, the first that will do</legend>
        <ol className="plain stack tight">
          {intent.source.map((source, i) => (
            <li key={source} className="row tight">
              <span className="grow">{plain(source)}</span>
              <button
                type="button"
                className="tool"
                aria-label={`Prefer ${plain(source)}`}
                disabled={i === 0}
                onClick={() => {
                  const next = [...intent.source];
                  next.splice(i - 1, 0, ...next.splice(i, 1));
                  change({ source: next });
                }}
              >
                ↑
              </button>
              <button
                type="button"
                className="tool"
                aria-label={`Do not use ${plain(source)}`}
                disabled={intent.source.length === 1}
                onClick={() => change({ source: intent.source.filter((s) => s !== source) })}
              >
                ×
              </button>
            </li>
          ))}
        </ol>
        {[...known]
          .filter((source) => !intent.source.includes(source))
          .map((source) => (
            <button
              type="button"
              key={source}
              onClick={() => change({ source: [...intent.source, source] })}
            >
              Add {plain(source).toLowerCase()}
            </button>
          ))}
      </fieldset>
      <Select
        label="Sides"
        value={intent.duplex}
        options={DUPLEX}
        onChange={(duplex) => change({ duplex })}
      />
      <Select
        label="Colour"
        value={intent.color}
        options={{ color: modeName("color"), grey: modeName("grey"), bw: modeName("bw") }}
        onChange={(color) => change({ color })}
      />
      <fieldset className="row">
        <legend>Resolution, in dpi</legend>
        {(
          [
            ["Best", intent.resolution.target, (target: number) => ({ target })],
            ["At least", low, (v: number) => ({ tolerance: [v, high] as [number, number] })],
            ["At most", high, (v: number) => ({ tolerance: [low, v] as [number, number] })],
          ] as const
        ).map(([label, value, part]) => (
          <label className="field" key={label}>
            {label}
            <NumberInput
              min="1"
              value={value}
              onChange={(typed) => {
                const next = Math.round(typed);
                if (next > 0) change({ resolution: { ...intent.resolution, ...part(next) } });
              }}
            />
          </label>
        ))}
      </fieldset>
      {inOrder ? null : (
        <p className="small warn">The best resolution has to lie between the least and the most.</p>
      )}
      <Select
        label="Format from the scanner"
        value={intent.format}
        options={FORMATS}
        onChange={(format) => change({ format })}
      />
      <label className="field">
        Recipe
        <select
          value={typeof body.recipe === "string" ? body.recipe : ""}
          onChange={(e) => setBody({ ...body, recipe: e.target.value ? e.target.value : null })}
        >
          <option value="">
            {typeof body.recipe === "object" && body.recipe ? "Its own" : "None"}
          </option>
          {recipeNames(recipes, body.recipe).map((each) => (
            <option key={each} value={each}>
              {each}
            </option>
          ))}
        </select>
      </label>
      <OutputFields value={body.output} onChange={(output) => setBody({ ...body, output })} />
      <details>
        <summary>Exact settings for one scanner</summary>
        <label className="field options">
          One on each line: vendor/model, setting = value
          <textarea
            rows={3}
            value={pins}
            placeholder="acme/x100 sharpen = 0"
            aria-invalid={pinned === null}
            onChange={(e) => setPins(e.target.value)}
          />
        </label>
      </details>
      {saving.error ? <ErrorNotice error={saving.error} onDismiss={saving.clear} /> : null}
      <div className="row">
        <button className="main" disabled={!asName(name) || !inOrder || !pinned || saving.busy}>
          Save
        </button>
        {existing && !info.built_in ? (
          <button
            type="button"
            className="danger"
            onClick={() =>
              void saving.run(async () => {
                await api.deletePreset(existing.name);
                onSaved(null);
              })
            }
          >
            Delete
          </button>
        ) : null}
        {info?.built_in ? (
          <span className="small soft">
            It comes with zxanner. Saving makes a copy of your own that takes its place.
          </span>
        ) : null}
      </div>
      {existing && device ? <OnThisDevice preset={existing} device={device} /> : null}
    </form>
  );
}

/** What the saved preset comes to on the scanner chosen in the scan view. */
function OnThisDevice({ preset, device }: { preset: PresetInfo["preset"]; device: string }) {
  const answer = useLoaded<Resolved | Unresolvable>(
    `${preset.name}@${preset.version}:${device}`,
    () => api.resolve(preset.name, device),
  );
  if (answer.error) return <ErrorNotice error={answer.error} />;
  if (!answer.data) return null;
  const found = answer.data;
  return (
    <section className="notice" aria-label="On this scanner">
      {"request" in found ? (
        <>
          <strong>On your scanner: {summary(found.request)}</strong>
          <p className="small">{plain(found.workflow)}</p>
        </>
      ) : (
        <>
          <strong>Your scanner cannot do this.</strong> <code>{found.code}</code>
          <p className="small">The closest: {summary(found.closest)}</p>
        </>
      )}
      <ul className="small">
        {found.reasons.map((reason) => (
          <li key={reason}>{plain(reason)}</li>
        ))}
      </ul>
    </section>
  );
}

function Select<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: Record<T, string>;
  onChange: (value: T) => void;
}) {
  return (
    <label className="field">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value as T)}>
        {(Object.entries(options) as [T, string][]).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

/** A name alone means the latest version, also one that is yet to be made. */
function recipeNames(recipes: Recipe[], chosen: unknown): string[] {
  const names = new Set(recipes.map((recipe) => recipe.name));
  if (typeof chosen === "string") names.add(chosen);
  return [...names].sort();
}

type Pins = NonNullable<PresetBody["pins"]>;

export function writePins(pins: Pins): string {
  return Object.entries(pins)
    .flatMap(([device, settings]) =>
      Object.entries(settings).map(([name, value]) => `${device} ${name} = ${String(value)}`),
    )
    .join("\n");
}

/** `null` when a line cannot be understood. */
export function readPins(text: string): Pins | null {
  const pins: Pins = {};
  for (const line of text.split("\n").filter((each) => each.trim())) {
    const match = /^\s*(\S+)\s+([\w.]+)\s*=\s*(.+?)\s*$/.exec(line);
    if (!match) return null;
    const [, device = "", name = "", value = ""] = match;
    const parsed =
      value === "true" || value === "false"
        ? value === "true"
        : Number.isNaN(Number(value))
          ? value
          : Number(value);
    pins[device] = { ...pins[device], [name]: parsed };
  }
  return pins;
}
