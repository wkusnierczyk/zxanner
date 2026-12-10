import type { OutputSettings } from "../api/types";

export const OUTPUTS: Record<OutputSettings["format"], string> = {
  pdf: "PDF",
  pdfa: "PDF/A, to archive",
  tiff: "TIFF",
  png: "PNG, a file for each page",
  jpeg: "JPEG, a file for each page",
};

/** What kind of file a document becomes. */
export function OutputFields<T extends OutputSettings>({
  value,
  onChange,
}: {
  value: T;
  onChange: (value: T) => void;
}) {
  const pdf = value.format === "pdf" || value.format === "pdfa";
  return (
    <>
      <label className="field">
        File
        <select
          value={value.format}
          onChange={(e) => onChange({ ...value, format: e.target.value as T["format"] })}
        >
          {Object.entries(OUTPUTS).map(([format, name]) => (
            <option key={format} value={format}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {pdf ? (
        <>
          <label className="field">
            Languages to read, so that it can be searched
            <input
              defaultValue={value.ocr.join(", ")}
              placeholder="pl, de, en; empty for none"
              onChange={(e) =>
                onChange({ ...value, ocr: e.target.value.split(/[\s,]+/).filter(Boolean) })
              }
            />
          </label>
          <label className="field">
            Images in it
            <select
              value={value.compression}
              onChange={(e) =>
                onChange({ ...value, compression: e.target.value as T["compression"] })
              }
            >
              <option value="auto">Compressed as JPEG; black and white lossless</option>
              <option value="lossless">Lossless, much larger</option>
            </select>
          </label>
        </>
      ) : null}
    </>
  );
}
