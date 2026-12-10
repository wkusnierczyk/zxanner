import { useState } from "react";
import { api, renderUrl } from "../api/client";
import type { Document, DocumentPage } from "../api/types";
import { useAction } from "../lib/hooks";
import { ErrorNotice } from "./ErrorNotice";

type Rotation = DocumentPage["rotate"];

/** A document's pages in order. Each can be moved, turned or taken out; the masters are never touched. */
export function PageStrip({
  document,
  onChange,
  selected,
  onSelect,
}: {
  document: Document;
  onChange: (document: Document) => void;
  selected?: number;
  onSelect?: (index: number) => void;
}) {
  const pages = document.pages;
  const saving = useAction();
  const [dragged, setDragged] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);

  const save = (next: DocumentPage[]) =>
    void saving.run(async () => {
      try {
        onChange(
          await api.changeDocument(document.id, { revision: document.revision, pages: next }),
        );
      } catch (error) {
        onChange(await api.document(document.id)); // what is there now, whoever changed it
        throw error;
      }
    });
  const moved = (from: number, to: number) => {
    const next = [...pages];
    const [page] = next.splice(from, 1);
    if (!page || to < 0 || to > next.length) return;
    next.splice(to, 0, page);
    save(next);
    onSelect?.(to);
  };
  const changed = (index: number, change: Partial<DocumentPage>) =>
    save(pages.map((page, i) => (i === index ? { ...page, ...change } : page)));

  return (
    <>
      {saving.error ? <ErrorNotice error={saving.error} onDismiss={saving.clear} /> : null}
      <ol className="strip" aria-label="Pages">
        {pages.map((page, index) => (
          <li
            key={`${page.page}-${index}`}
            className={over === index && dragged !== null ? "over" : undefined}
            draggable
            onDragStart={(e) => {
              e.dataTransfer.effectAllowed = "move";
              setDragged(index);
            }}
            onDragEnd={() => {
              setDragged(null);
              setOver(null);
            }}
            onDragOver={(e) => {
              if (dragged === null) return;
              e.preventDefault();
              setOver(index);
            }}
            onDrop={(e) => {
              e.preventDefault();
              if (dragged !== null && dragged !== index) moved(dragged, index);
            }}
          >
            <button
              className="thumb"
              aria-label={`Page ${index + 1}${page.blank ? ", looks blank" : ""}`}
              aria-pressed={onSelect ? index === selected : undefined}
              onClick={() => onSelect?.(index)}
            >
              <img
                src={renderUrl(page.page, { longest: 320, rotate: page.rotate })}
                alt=""
                loading="lazy"
                draggable={false}
              />
            </button>
            <div className="caption">
              <span>
                {index + 1}
                {page.blank ? (
                  <em title="Nothing was found on it. It stays until you remove it."> blank?</em>
                ) : null}
                {page.recipe ? <em title="Has a recipe of its own"> own recipe</em> : null}
              </span>
              <span className="tools">
                <Tool
                  label={`Move page ${index + 1} back`}
                  sign="←"
                  off={index === 0 || saving.busy}
                  act={() => moved(index, index - 1)}
                />
                <Tool
                  label={`Move page ${index + 1} on`}
                  sign="→"
                  off={index === pages.length - 1 || saving.busy}
                  act={() => moved(index, index + 1)}
                />
                <Tool
                  label={`Turn page ${index + 1}`}
                  sign="↻"
                  off={saving.busy}
                  act={() => changed(index, { rotate: ((page.rotate + 90) % 360) as Rotation })}
                />
                <Tool
                  label={`Remove page ${index + 1}`}
                  sign="×"
                  off={saving.busy}
                  act={() => save(pages.filter((_, i) => i !== index))}
                />
              </span>
            </div>
          </li>
        ))}
      </ol>
    </>
  );
}

function Tool({
  label,
  sign,
  off,
  act,
}: {
  label: string;
  sign: string;
  off: boolean;
  act: () => void;
}) {
  return (
    <button className="tool" aria-label={label} title={label} disabled={off} onClick={act}>
      {sign}
    </button>
  );
}
