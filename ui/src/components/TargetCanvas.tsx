import { useRef, type KeyboardEvent, type PointerEvent } from "react";
import { renderUrl } from "../api/client";
import type { Corners } from "../api/types";

type Point = [number, number];
const NAMES = ["A1", "A22", "L22", "L1"];

/** The scan of a colour target with the outline of its patches, whose corners can be put right by hand. */
export function TargetCanvas({
  page,
  size,
  corners,
  onChange,
}: {
  page: string;
  /** Of the page, in mm. */
  size: { width: number; height: number };
  corners: Corners;
  onChange: (corners: Corners) => void;
}) {
  const board = useRef<HTMLDivElement>(null);
  const held = useRef<number | null>(null);
  const put = (index: number, [x, y]: Point) => {
    const inside: Point = [
      Math.min(Math.max(Math.round(x * 10) / 10, 0), size.width),
      Math.min(Math.max(Math.round(y * 10) / 10, 0), size.height),
    ];
    const points = corners.points.map((old, i) => (i === index ? inside : old));
    onChange({ points: points as Corners["points"] });
  };
  const move = (e: PointerEvent) => {
    const box = board.current?.getBoundingClientRect();
    if (held.current === null || !box) return;
    put(held.current, [
      ((e.clientX - box.left) / box.width) * size.width,
      ((e.clientY - box.top) / box.height) * size.height,
    ]);
  };
  const nudge = (e: KeyboardEvent, index: number) => {
    const by: Record<string, Point> = {
      ArrowLeft: [-0.5, 0],
      ArrowRight: [0.5, 0],
      ArrowUp: [0, -0.5],
      ArrowDown: [0, 0.5],
    };
    const step = by[e.key];
    const at = corners.points[index];
    if (!step || !at) return;
    e.preventDefault();
    put(index, [at[0] + step[0], at[1] + step[1]]);
  };
  const letGo = () => {
    held.current = null;
  };
  return (
    <div
      ref={board}
      className="photos target"
      style={{ aspectRatio: `${size.width} / ${size.height}` }}
      onPointerMove={move}
      onPointerUp={letGo}
      onPointerCancel={letGo}
    >
      <img
        src={renderUrl(page, { longest: 1200 })}
        alt="The scan of the target"
        draggable={false}
      />
      <svg viewBox={`0 0 ${size.width} ${size.height}`} aria-hidden="true">
        <polygon points={corners.points.map((p) => p.join(",")).join(" ")} />
      </svg>
      {corners.points.map(([x, y], index) => (
        <button
          key={NAMES[index]}
          className="corner"
          aria-label={`Corner at ${NAMES[index] ?? ""}`}
          style={{ left: `${(x / size.width) * 100}%`, top: `${(y / size.height) * 100}%` }}
          onPointerDown={(e) => {
            held.current = index;
            board.current?.setPointerCapture(e.pointerId);
          }}
          onKeyDown={(e) => nudge(e, index)}
        >
          {NAMES[index]}
        </button>
      ))}
    </div>
  );
}
