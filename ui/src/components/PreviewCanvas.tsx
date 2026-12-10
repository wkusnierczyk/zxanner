import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { renderUrl } from "../api/client";
import type { Region, Source } from "../api/types";
import {
  between,
  describe,
  fit,
  full,
  move,
  resize,
  toGlass,
  toScreen,
  type Corner,
  type Point,
} from "../lib/regions";

const CORNERS: Corner[] = ["nw", "ne", "sw", "se"];

type Drag =
  | { kind: "draw"; from: Point }
  | { kind: "move"; index: number; from: Point; region: Region }
  | { kind: "resize"; index: number; corner: Corner; from: Point; region: Region };

/** The glass, with what the last preview showed on it, and the regions to scan drawn over it. */
export function PreviewCanvas({
  source,
  page,
  regions,
  busy,
  onPreview,
  onChange,
}: {
  source: Source;
  /** The preview's page, if there has been one. */
  page: string | null;
  regions: Region[];
  busy: boolean;
  onPreview: () => void;
  onChange: (regions: Region[]) => void;
}) {
  const glass = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const [draft, setDraft] = useState<Region | null>(null);
  const [chosen, setChosen] = useState(0);
  const [close, setClose] = useState(false);
  const shown = full(source);

  const place = (e: PointerEvent): Point =>
    toGlass(
      { x: e.clientX, y: e.clientY },
      glass.current?.getBoundingClientRect() ?? { left: 0, top: 0, width: 1, height: 1 },
      shown,
    );
  const replace = (index: number, region: Region) =>
    onChange(regions.map((old, i) => (i === index ? region : old)));

  const begin = (e: PointerEvent, next: Drag) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    glass.current?.setPointerCapture(e.pointerId);
    drag.current = next;
    if (next.kind !== "draw") setChosen(next.index);
  };
  const onMove = (e: PointerEvent) => {
    const now = drag.current;
    if (!now) return;
    const at = place(e);
    if (now.kind === "draw") {
      setDraft(between(now.from, at, source));
      return;
    }
    const by = { x: at.x - now.from.x, y: at.y - now.from.y };
    const next =
      now.kind === "move"
        ? move(now.region, by, source)
        : resize(now.region, now.corner, by, source);
    replace(now.index, next);
  };
  const onEnd = (e: PointerEvent) => {
    const now = drag.current;
    drag.current = null;
    setDraft(null);
    if (now?.kind !== "draw") return;
    const at = place(e);
    // A click is no region.
    if (Math.abs(at.x - now.from.x) < 3 || Math.abs(at.y - now.from.y) < 3) return;
    onChange([...regions, between(now.from, at, source)]);
    setChosen(regions.length);
  };
  const onKey = (e: KeyboardEvent, index: number) => {
    const region = regions[index];
    const steps: Record<string, Point> = {
      ArrowLeft: { x: -1, y: 0 },
      ArrowRight: { x: 1, y: 0 },
      ArrowUp: { x: 0, y: -1 },
      ArrowDown: { x: 0, y: 1 },
    };
    if (!region) return;
    const step = steps[e.key];
    if (step) {
      e.preventDefault();
      replace(index, e.shiftKey ? resize(region, "se", step, source) : move(region, step, source));
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      onChange(regions.filter((_, i) => i !== index));
    }
  };

  const region = regions[chosen];
  return (
    <section className="card stack" aria-label="Preview">
      <div className="row">
        <button onClick={onPreview} disabled={busy}>
          {page ? "Preview again" : "Preview"}
        </button>
        {page ? (
          <label className="row tight small">
            <input type="checkbox" checked={close} onChange={(e) => setClose(e.target.checked)} />
            Real pixels
          </label>
        ) : null}
        {regions.length ? (
          <button className="quiet" onClick={() => onChange([])}>
            Scan the whole glass
          </button>
        ) : null}
        <span className="small soft">
          {regions.length
            ? "Arrow keys move the chosen region, with Shift they resize it."
            : page
              ? "Draw around what to scan, or scan the whole glass."
              : "A quick look at what lies on the glass, to pick regions from."}
        </span>
      </div>
      <div className={close ? "glass-frame close" : "glass-frame"}>
        <div
          ref={glass}
          className="glass"
          data-testid="glass"
          style={{ aspectRatio: `${shown.width} / ${shown.height}` }}
          onPointerDown={(e) => begin(e, { kind: "draw", from: place(e) })}
          onPointerMove={onMove}
          onPointerUp={onEnd}
          onPointerCancel={() => {
            drag.current = null;
            setDraft(null);
          }}
        >
          {page ? (
            <img src={renderUrl(page)} alt="What lies on the glass" draggable={false} />
          ) : (
            <p className="soft">No preview yet</p>
          )}
          {regions.map((each, index) => (
            <div
              key={index}
              role="button"
              tabIndex={0}
              aria-label={`Region ${index + 1}, ${describe(each)}`}
              aria-pressed={index === chosen}
              className="region"
              style={toScreen(each, shown)}
              onFocus={() => setChosen(index)}
              onKeyDown={(e) => onKey(e, index)}
              onPointerDown={(e) => begin(e, { kind: "move", index, from: place(e), region: each })}
            >
              <span>{index + 1}</span>
              {index === chosen
                ? CORNERS.map((corner) => (
                    <i
                      key={corner}
                      className={corner}
                      onPointerDown={(e) =>
                        begin(e, { kind: "resize", index, corner, from: place(e), region: each })
                      }
                    />
                  ))
                : null}
            </div>
          ))}
          {draft ? <div className="region draft" style={toScreen(draft, shown)} /> : null}
        </div>
      </div>
      {region ? (
        <fieldset className="row">
          <legend>Region {chosen + 1}, in mm</legend>
          {(["x", "y", "width", "height"] as const).map((side) => (
            <label className="field" key={side}>
              {{ x: "From left", y: "From top", width: "Width", height: "Height" }[side]}
              <input
                type="number"
                step="0.1"
                min="0"
                value={region[side]}
                onChange={(e) => {
                  const value = e.target.valueAsNumber;
                  if (value >= 0) replace(chosen, fit({ ...region, [side]: value }, source));
                }}
              />
            </label>
          ))}
          <button
            className="danger"
            onClick={() => {
              onChange(regions.filter((_, i) => i !== chosen));
              setChosen(0);
            }}
          >
            Remove
          </button>
        </fieldset>
      ) : null}
    </section>
  );
}
