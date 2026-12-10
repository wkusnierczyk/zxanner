/** Stands in for the service: answers by method and path, and remembers what it was asked. */
import { vi } from "vitest";
import type { ErrorEnvelope } from "../api/types";

type Asked = { method: string; path: string; body: unknown };
/** An answer, or a function that makes one from what was asked. */
export type Routes = Record<string, unknown>;

export class Refusal {
  constructor(
    readonly status: number,
    readonly envelope: ErrorEnvelope,
  ) {}
}

export function refuse(status: number, code: string, more: Partial<ErrorEnvelope> = {}): Refusal {
  return new Refusal(status, { kind: "device", code, detail: `It is ${code}.`, ...more });
}

export function fakeService(routes: Routes) {
  const asked: Asked[] = [];
  const all: Routes = { "GET /health": { status: "ok", version: "1.2.3" }, ...routes };
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string, init: RequestInit = {}) => {
      const method = init.method ?? "GET";
      const path = input.replace(/^\/api/, "");
      const body: unknown = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      const entry = { method, path, body };
      asked.push(entry);
      const key = `${method} ${path}`;
      if (!(key in all)) {
        return Promise.reject(new Error(`the test has no answer for ${key}`));
      }
      const route = all[key];
      const answer = typeof route === "function" ? (route as (a: Asked) => unknown)(entry) : route;
      // An answer may be a promise, for tests of what happens meanwhile.
      return Promise.resolve(answer).then((found) => {
        if (found instanceof Refusal) {
          return Response.json(found.envelope, { status: found.status });
        }
        return found === undefined ? new Response(null, { status: 204 }) : Response.json(found);
      });
    }),
  );
  return {
    asked,
    last: (method: string, path: string) =>
      asked.findLast((entry) => entry.method === method && entry.path === path),
  };
}

/** Stands in for the browser's event streams. `send` plays the service's part. */
export class FakeEventSource extends EventTarget {
  static open: FakeEventSource[] = [];
  closed = false;

  constructor(readonly url: string) {
    super();
    FakeEventSource.open.push(this);
  }

  close() {
    this.closed = true;
  }

  send(kind: string, data: object) {
    // Of the stream's first job, unless it is said.
    const job = new URL(this.url, "http://here").searchParams.get("job");
    const text = JSON.stringify({ job, ...data });
    if (!this.closed) this.dispatchEvent(new MessageEvent(kind, { data: text }));
  }

  static install() {
    FakeEventSource.open = [];
    vi.stubGlobal("EventSource", FakeEventSource);
  }
}
