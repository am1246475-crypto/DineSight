import { cleanup, render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { afterEach, beforeEach, vi } from "vitest";
import { config } from "../config";
import { I18nProvider } from "../i18n";

export interface Req { method: string; url: URL; body: Record<string, unknown> | undefined }
type Handler = (req: Req) => unknown;
export const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** Stubs fetch with path-matched answers (first match wins; anything else is a 404). `calls` records every request. */
export function mockApi(routes: [string | RegExp, Handler][]) {
  const calls: Req[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost:8000");
    const req: Req = { method: init?.method ?? "GET", url, body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined };
    calls.push(req);
    const hit = routes.find(([p]) => (typeof p === "string" ? url.pathname === p : p.test(url.pathname)));
    if (!hit) return json({ detail: "not found" }, 404);
    const out = hit[1](req);
    return out instanceof Response ? out : json(out);
  }));
  return calls;
}

export function setup() {
  const saved = config.useMock;
  beforeEach(() => { config.useMock = false; });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); config.useMock = saved; });
}

export function renderApp(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } });
  const out = render(<QueryClientProvider client={qc}><I18nProvider>{ui}</I18nProvider></QueryClientProvider>);
  return { qc, ...out };
}
