import { useState } from "react";
import { api, renderUrl } from "../api/client";
import type { PageRecord, Photo } from "../api/types";
import { useAction, useLoaded } from "../lib/hooks";
import { count } from "../lib/text";
import { ErrorNotice } from "./ErrorNotice";

/** The photos found on a page, for a person to check before each becomes a page of its own. */
export function PhotoReview({
  page,
  name,
  onSplit,
}: {
  page: string;
  name: string;
  onSplit: (document: string) => void;
}) {
  const record = useLoaded(`page:${page}`, () => api.page(page));
  const photos = useLoaded(`photos:${page}`, () => api.photos(page));
  const [left, setLeft] = useState<number[]>([]);
  const splitting = useAction();
  const error = photos.error ?? record.error;
  if (error) return <ErrorNotice error={error} />;
  if (!photos.data || !record.data) return <p role="status">Looking for photos…</p>;
  const size = sizeOf(record.data);
  const kept = photos.data.filter((_, index) => !left.includes(index));
  return (
    <section className="card stack" aria-label="Photos found">
      <h2>
        {photos.data.length ? `${count(photos.data.length, "photo")} found` : "No photos found"}
      </h2>
      <p className="small soft">
        {photos.data.length
          ? "Click one to leave it out. Nothing is cut for good: the whole scan is kept."
          : "Nothing stands out from the background. Photos with white edges are hard to find on a white lid."}
      </p>
      <div className="photos" style={{ aspectRatio: `${size.width} / ${size.height}` }}>
        <img src={renderUrl(page, { longest: 1200 })} alt="The whole scan" />
        {photos.data.map((photo, index) => (
          <button
            key={index}
            className="photo"
            aria-label={`Photo ${index + 1}`}
            aria-pressed={!left.includes(index)}
            style={outline(photo, size)}
            onClick={() =>
              setLeft(left.includes(index) ? left.filter((i) => i !== index) : [...left, index])
            }
          >
            {index + 1}
          </button>
        ))}
      </div>
      {splitting.error ? <ErrorNotice error={splitting.error} onDismiss={splitting.clear} /> : null}
      <button
        className="main"
        disabled={kept.length === 0 || splitting.busy}
        onClick={() =>
          void splitting.run(async () => {
            const made = await api.split(page, name, kept);
            onSplit(made.id);
          })
        }
      >
        Make {count(kept.length, "page")} of {kept.length === 1 ? "it" : "them"}
      </button>
    </section>
  );
}

type Size = { width: number; height: number };

/** The page's size in mm, from its pixels: photos are measured in mm. */
function sizeOf(record: PageRecord): Size {
  const { resolution, regions } = record.request;
  const [region] = regions;
  return {
    width: record.width ? (record.width / resolution.x) * 25.4 : (region?.width ?? 210),
    height: record.height ? (record.height / resolution.y) * 25.4 : (region?.height ?? 297),
  };
}

export function outline(photo: Photo, size: Size) {
  return {
    left: `${((photo.x - photo.width / 2) / size.width) * 100}%`,
    top: `${((photo.y - photo.height / 2) / size.height) * 100}%`,
    width: `${(photo.width / size.width) * 100}%`,
    height: `${(photo.height / size.height) * 100}%`,
    transform: `rotate(${photo.angle}deg)`,
  };
}
