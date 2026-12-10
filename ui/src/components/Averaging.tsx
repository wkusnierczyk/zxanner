import { useEffect, useRef } from "react";
import { api } from "../api/client";
import type { Document, Stage, StageReport } from "../api/types";
import { useAction } from "../lib/hooks";
import { count } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";

/** Makes one page of several scans of the same thing, once they have all arrived, and says what it brought. */
export function Averaging({
  document,
  deep,
  onCombined,
}: {
  document: Document;
  deep: boolean;
  onCombined: (document: Document, report: StageReport | null) => void;
}) {
  const action = useAction();
  const begun = useRef(false);
  const combine = () =>
    void action.run(async () => {
      const made = await api.combine(document.id, deep);
      onCombined(made, await reportOf(made));
    });
  useEffect(() => {
    if (begun.current) return;
    begun.current = true;
    combine();
    // Once: the scans are all there when this is first shown.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <section className="card stack" aria-label="Averaging">
      {action.error ? (
        <ErrorNotice error={action.error}>
          <button onClick={combine}>Try again</button>
        </ErrorNotice>
      ) : (
        <p role="status">Averaging {count(document.pages.length, "scan")}…</p>
      )}
    </section>
  );
}

/** What averaging did, from running that stage alone. */
async function reportOf(document: Document): Promise<StageReport | null> {
  const [page] = document.pages;
  const recipe = page?.recipe;
  if (!page || !recipe || typeof recipe === "string") return null;
  const stages = recipe.stages.slice(0, 1) as Stage[];
  const { reports } = await api.tryRecipe(page.page, { recipe: { stages }, longest: 400 });
  return reports[0] ?? null;
}

export function AveragingReport({ report }: { report: StageReport }) {
  const { scans, left_out, noise_before, noise_after } = (report.details ?? {}) as Record<
    string,
    number | undefined
  >;
  if (report.outcome !== "applied") {
    return (
      <div className="notice" role="status">
        The scans do not lie alike enough to be averaged, so the page is the first of them.
        <code>{report.code}</code>
      </div>
    );
  }
  return (
    <div className="notice" role="status">
      <strong>{count(scans ?? 0, "scan")} averaged.</strong> The noise went from {noise_before} to{" "}
      {noise_after} levels of 255.
      {left_out ? ` ${count(left_out, "scan")} did not lie right and stayed out.` : ""}
    </div>
  );
}
