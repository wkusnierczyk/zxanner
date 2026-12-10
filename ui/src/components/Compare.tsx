import { useId, useState } from "react";

type Size = { width: number; height: number };

/** A page before and after its recipe: one over the other with a line to drag, or side by side. */
export function Compare({ before, after }: { before: string; after: string | null }) {
  const id = useId();
  const [split, setSplit] = useState(50);
  const [beside, setBeside] = useState(false);
  const [close, setClose] = useState(false);
  const [sizes, setSizes] = useState<{ before?: Size; after?: Size }>({});
  const measure = (which: "before" | "after") => (e: React.SyntheticEvent<HTMLImageElement>) => {
    const { naturalWidth: width, naturalHeight: height } = e.currentTarget;
    setSizes((old) => ({ ...old, [which]: { width, height } }));
  };
  // A page that was cropped or turned no longer lies over the other.
  const alike =
    !sizes.before ||
    !sizes.after ||
    Math.abs(
      sizes.before.width / sizes.before.height / (sizes.after.width / sizes.after.height) - 1,
    ) < 0.01;
  const sliding = alike && !beside;
  return (
    <div className="stack">
      <div className="row small">
        {sliding ? (
          <label className="row tight grow" htmlFor={id}>
            Before
            <input
              id={id}
              className="grow"
              type="range"
              min="0"
              max="100"
              value={split}
              aria-label="How much of the page before the recipe is shown"
              onChange={(e) => setSplit(e.target.valueAsNumber)}
            />
            After
          </label>
        ) : null}
        <label className="row tight">
          <input
            type="checkbox"
            checked={!sliding}
            disabled={!alike}
            onChange={(e) => setBeside(e.target.checked)}
          />
          Side by side
        </label>
        <label className="row tight">
          <input type="checkbox" checked={close} onChange={(e) => setClose(e.target.checked)} />
          Larger
        </label>
      </div>
      <div className={`compare ${sliding ? "over" : "beside"} ${close ? "close" : ""}`}>
        <figure>
          <img src={before} alt="The page as it was scanned" onLoad={measure("before")} />
          {sliding ? null : <figcaption>Before</figcaption>}
        </figure>
        <figure style={sliding ? { clipPath: `inset(0 0 0 ${split}%)` } : undefined}>
          <img
            src={after ?? before}
            alt="The page after the recipe"
            onLoad={measure("after")}
            className={after ? "" : "waiting"}
          />
          {sliding ? null : <figcaption>After</figcaption>}
        </figure>
      </div>
    </div>
  );
}
