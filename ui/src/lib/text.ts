/** Small helpers for showing the service's words to people. */

/** `feeder_duplex` as `Feeder duplex`. */
export function plain(name: string): string {
  const text = name.replace(/[_-]+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function dpi(resolution: { x: number; y: number }): string {
  return resolution.x === resolution.y
    ? `${resolution.x} dpi`
    : `${resolution.x} × ${resolution.y} dpi`;
}

const FORMATS: Record<string, string> = {
  "image/jpeg": "JPEG",
  "image/png": "PNG",
  "image/tiff": "TIFF",
  "image/bmp": "BMP",
  "application/pdf": "PDF",
  "application/octet-stream": "Raw pixels",
};

export function formatName(mime: string): string {
  return FORMATS[mime] ?? mime;
}

const MODES: Record<string, string> = { bw: "Black and white", grey: "Grey", color: "Colour" };

export function modeName(mode: string): string {
  return MODES[mode] ?? plain(mode);
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function megabytes(bytes: number): string {
  return bytes < 1e6
    ? `${Math.max(Math.round(bytes / 1e3), 1)} kB`
    : `${(bytes / 1e6).toFixed(1)} MB`;
}
