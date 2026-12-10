import { useCallback, useEffect, useMemo, useState } from "react";
import { api, asApiError, renderUrl, type ApiError } from "../api/client";
import type { Document, OutputSettings, Recipe, Stage, StageInfo, StageReport } from "../api/types";
import { Compare } from "../components/Compare";
import { ErrorNotice } from "../components/ErrorNotice";
import { ExportPanel } from "../components/ExportPanel";
import { PageStrip } from "../components/PageStrip";
import { RecipeEditor } from "../components/RecipeEditor";
import { Unfinished } from "../components/Unfinished";
import { useAction, useLoaded, useRoute } from "../lib/hooks";
import { useJobs } from "../lib/jobs";
import { count, plain, when } from "../lib/text";

export function DocumentsView() {
  const [, id] = useRoute();
  return id ? <DocumentEditor key={id} id={id} /> : <DocumentList />;
}

function DocumentList() {
  const documents = useLoaded("documents", api.documents);
  const { news } = useJobs();
  const { reload } = documents;
  useEffect(() => {
    if (news) reload();
  }, [news, reload]);
  if (documents.error) return <ErrorNotice error={documents.error} />;
  return (
    <>
      <h1>Documents</h1>
      {documents.data?.length === 0 ? <p>Nothing has been scanned yet.</p> : null}
      <ul className="documents">
        {documents.data?.map((document) => (
          <li key={document.id}>
            <a className="card" href={`#/documents/${document.id}`}>
              {document.pages[0] ? (
                <img
                  src={renderUrl(document.pages[0].page, {
                    longest: 320,
                    rotate: document.pages[0].rotate,
                  })}
                  alt=""
                  loading="lazy"
                />
              ) : (
                <span className="empty" />
              )}
              <strong>{document.name ? document.name : "No name"}</strong>
              <span className="small soft">
                {document.duplex ? "Waiting for its backs" : count(document.pages.length, "page")},{" "}
                {when(document.modified ?? "")}
              </span>
            </a>
          </li>
        ))}
      </ul>
    </>
  );
}

function DocumentEditor({ id }: { id: string }) {
  const document = useLoaded(id, () => api.document(id));
  const recipes = useLoaded("recipes", api.recipes);
  const stages = useLoaded("stages", api.stages);
  const presets = useLoaded("presets", api.presets);
  if (document.error) return <ErrorNotice error={document.error} />;
  if (!document.data || !recipes.data || !stages.data || !presets.data) return <p>Loading…</p>;
  const { preset } = document.data;
  const output = presets.data.find((p) => p.preset.name === preset)?.preset.output ?? null;
  return (
    <div className="stack">
      <Unfinished document={document.data} onChange={document.set} onNews={document.reload} />
      <Editor
        document={document.data}
        onChange={document.set}
        recipes={recipes.data}
        onSaved={recipes.reload}
        catalogue={stages.data}
        output={output}
      />
    </div>
  );
}

/** The latest version of each recipe. */
function latest(recipes: Recipe[]): Recipe[] {
  const found = new Map<string, Recipe>();
  for (const recipe of recipes) {
    const known = found.get(recipe.name);
    if (!known || known.version < recipe.version) found.set(recipe.name, recipe);
  }
  return [...found.values()];
}

const reference = (recipe: Recipe) => `${recipe.name}@${recipe.version}`;

function stagesOf(choice: Document["recipe"], recipes: Recipe[]): Stage[] {
  if (!choice) return [];
  if (typeof choice !== "string") return choice.stages;
  const named = recipes.find((r) => reference(r) === choice);
  return (named ?? latest(recipes).find((r) => r.name === choice))?.stages ?? [];
}

function Editor({
  document,
  onChange,
  recipes,
  onSaved,
  catalogue,
  output,
}: {
  document: Document;
  onChange: (document: Document) => void;
  recipes: Recipe[];
  onSaved: () => void;
  catalogue: StageInfo[];
  output: OutputSettings | null;
}) {
  const [index, setIndex] = useState(0);
  const at = Math.min(index, Math.max(document.pages.length - 1, 0));
  const page = document.pages[at];
  const own = page?.recipe ?? null;
  const inForce = own ?? document.recipe ?? null;
  // The recipe being edited: what is in force until something is changed.
  const key = JSON.stringify([page?.page, at, inForce]);
  const [draft, setDraft] = useState<{ key: string; stages: Stage[]; from: string | null } | null>(
    null,
  );
  const current = draft?.key === key ? draft : null;
  const saved = useMemo(() => stagesOf(inForce, recipes), [inForce, recipes]);
  const stages = current?.stages ?? saved;
  const changed = current !== null && JSON.stringify(current.stages) !== JSON.stringify(saved);

  const trial = useTrial(page?.page ?? null, page?.rotate ?? 0, stages);
  const saving = useAction();
  const naming = useAction();
  const [name, setName] = useState("");
  const apply = (everywhere: boolean) =>
    void saving.run(async () => {
      const recipe = current?.from ?? { name: "unnamed", version: 1, description: "", stages };
      const change = everywhere
        ? { recipe, pages: document.pages.map((p) => ({ ...p, recipe: null })) }
        : { pages: document.pages.map((p, i) => (i === at ? { ...p, recipe } : p)) };
      onChange(await api.changeDocument(document.id, { revision: document.revision, ...change }));
    });
  const edit = useCallback(
    (next: Stage[], from: string | null = null) => setDraft({ key, stages: next, from }),
    [key],
  );

  return (
    <div className="stack">
      <h1 className="hidden">{document.name ? document.name : "Document without a name"}</h1>
      <div className="row">
        <a href="#/documents">All documents</a>
        <label className="grow">
          <span className="hidden">Name</span>
          <input
            className="title"
            key={document.revision}
            defaultValue={document.name}
            placeholder="No name"
            maxLength={200}
            onBlur={(e) => {
              const wanted = e.target.value.trim();
              if (wanted === document.name) return;
              void saving.run(async () =>
                onChange(
                  await api.changeDocument(document.id, {
                    revision: document.revision,
                    name: wanted,
                  }),
                ),
              );
            }}
          />
        </label>
        <Remove id={document.id} />
      </div>
      {saving.error ? <ErrorNotice error={saving.error} onDismiss={saving.clear} /> : null}
      <PageStrip document={document} onChange={onChange} selected={at} onSelect={setIndex} />
      {page ? (
        <div className="editor">
          <div className="stack">
            <section className="card stack" aria-label="Recipe">
              <h2>What is done to {own ? `page ${at + 1}` : "the pages"}</h2>
              <label className="field">
                Recipe
                <select
                  value={
                    current ? (current.from ?? "") : typeof inForce === "string" ? inForce : ""
                  }
                  onChange={(e) => {
                    const picked = recipes.find((r) => reference(r) === e.target.value);
                    if (picked) edit(picked.stages, reference(picked));
                  }}
                >
                  <option value="">{inForce || changed ? "Its own" : "None"}</option>
                  {recipeChoices(recipes, inForce).map((recipe) => (
                    <option key={reference(recipe)} value={reference(recipe)}>
                      {plain(recipe.name)}
                      {recipe.version > 1 ? `, version ${recipe.version}` : ""}
                    </option>
                  ))}
                </select>
              </label>
              <RecipeEditor
                catalogue={catalogue}
                stages={stages}
                reports={trial.reports}
                onChange={(next) => edit(next)}
              />
              <div className="row">
                <button
                  className="main"
                  disabled={!changed || saving.busy || trial.error !== null}
                  onClick={() => apply(true)}
                >
                  Use for all pages
                </button>
                <button
                  disabled={!changed || saving.busy || trial.error !== null}
                  onClick={() => apply(false)}
                >
                  Only for page {at + 1}
                </button>
                {changed ? (
                  <button className="quiet" onClick={() => setDraft(null)}>
                    Undo
                  </button>
                ) : null}
              </div>
              <details>
                <summary>Keep this recipe for other documents</summary>
                <form
                  className="row options"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void naming.run(async () => {
                      const kept = await api.saveRecipe(asName(name), { stages });
                      onSaved();
                      setName("");
                      edit(stages, reference(kept));
                    });
                  }}
                >
                  <label className="field grow">
                    Name
                    <input value={name} onChange={(e) => setName(e.target.value)} />
                  </label>
                  <button disabled={!asName(name) || naming.busy}>Save</button>
                </form>
                {naming.error ? <ErrorNotice error={naming.error} /> : null}
              </details>
            </section>
            <ExportPanel key={document.id} document={document} start={output} />
          </div>
          <section className="card stack" aria-label={`Page ${at + 1}`}>
            {trial.error ? <ErrorNotice error={trial.error} /> : null}
            <Compare
              before={renderUrl(page.page, { longest: PROXY, rotate: page.rotate })}
              after={trial.image}
            />
            <a className="small" href={`#/colours/${page.page}`}>
              Use as a colour target
            </a>
          </section>
        </div>
      ) : (
        <p>{document.duplex ? "This document waits for its backs." : "This document is empty."}</p>
      )}
    </div>
  );
}

/** Every name once, at its latest version, and the one in force even if it is an older one. */
function recipeChoices(recipes: Recipe[], inForce: Document["recipe"]): Recipe[] {
  const choices = latest(recipes);
  const used = recipes.find((r) => reference(r) === inForce);
  return used && !choices.includes(used) ? [...choices, used] : choices;
}

export function asName(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

/** Enough to judge a page by on the screen; the exported file is made from every pixel. */
const PROXY = 1400;

/** Tries a recipe on a page, a moment after the last change. The last image stays until the next one. */
function useTrial(page: string | null, rotate: number, stages: Stage[]) {
  const [state, setState] = useState<{
    image: string | null;
    reports: StageReport[];
    error: ApiError | null;
  }>({ image: null, reports: [], error: null });
  const wanted = JSON.stringify(stages);
  useEffect(() => {
    if (!page) return;
    const stop = new AbortController();
    const timer = setTimeout(() => {
      const recipe = { stages: JSON.parse(wanted) as Stage[] };
      api.tryRecipe(page, { recipe, rotate, longest: PROXY }, stop.signal).then(
        ({ image, reports }) => setState({ image, reports, error: null }),
        (error: unknown) => {
          if (!stop.signal.aborted) setState((old) => ({ ...old, error: asApiError(error) }));
        },
      );
    }, 250);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
  }, [page, rotate, wanted]);
  return state;
}

function Remove({ id }: { id: string }) {
  const [sure, setSure] = useState(false);
  const removing = useAction();
  if (!sure) {
    return (
      <button className="danger" onClick={() => setSure(true)}>
        Delete
      </button>
    );
  }
  return (
    <span className="row" role="alert">
      Delete this document? Its pages stay on the disk.
      <button
        className="danger"
        disabled={removing.busy}
        onClick={() =>
          void removing.run(async () => {
            await api.deleteDocument(id);
            location.hash = "#/documents";
          })
        }
      >
        Delete it
      </button>
      <button onClick={() => setSure(false)}>Keep it</button>
    </span>
  );
}
