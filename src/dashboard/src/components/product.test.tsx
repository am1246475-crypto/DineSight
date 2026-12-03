import { renderToString } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { I18nProvider } from "../i18n";
import { strings } from "../i18n/strings";
import { CommandPalette } from "./CommandPalette";
import { EmptyState } from "./EmptyState";
import { KpiStrip } from "./KpiStrip";
import { TableAnalyticsPage } from "./TableAnalyticsPage";
import { analyze } from "../lib/analytics";
import type { TableView } from "../types";

const wrap = (el: JSX.Element) => renderToString(<QueryClientProvider client={new QueryClient()}><I18nProvider>{el}</I18nProvider></QueryClientProvider>);
const tb = (id: string, status: "free" | "occupied"): TableView => ({ id, name: `Table ${id}`, polygon: [[0, 0], [1, 0], [1, 1]], status, people: status === "occupied" ? 2 : 0, since: status === "occupied" ? new Date().toISOString() : null });

describe("new product components", () => {
  it("empty state shows the title and the hint", () => {
    const html = wrap(<EmptyState title="Nothing here" hint="Do this" />);
    expect(html).toContain("Nothing here");
    expect(html).toContain("Do this");
  });
  it("KPI strip shows tables taken and capacity percentage", () => {
    const html = wrap(<KpiStrip inside={20} capacity={50} tables={[tb("1", "occupied"), tb("2", "free"), tb("3", "free")]} history={[]} a={analyze([], 0)} />);
    expect(html).toContain(strings.en["ks.tables"]);
    expect(html).toContain("<small>40<!-- -->%</small>"); // 20 of 50 = 40%
    expect(html).toContain("of 3");
  });
  it("KPI strip is safe before any data arrives", () => {
    const html = wrap(<KpiStrip capacity={50} tables={[]} history={undefined} a={analyze([], 0)} />);
    expect(html).toContain(strings.en["ks.inside"]);
  });
  it("table analytics explains itself while there is no history", () => {
    const html = wrap(<TableAnalyticsPage snaps={[]} tables={[tb("1", "free")]} />);
    expect(html).toContain(strings.en["ta.empty"]);
  });
  it("command palette is closed by default and lists commands when open", () => {
    const cmds = [{ id: "a", label: "Go to Overview", group: "Pages", run: () => {} }];
    expect(wrap(<CommandPalette open={false} onClose={() => {}} commands={cmds} />)).toBe("");
    expect(wrap(<CommandPalette open onClose={() => {}} commands={cmds} />)).toContain("Go to Overview");
  });
  it("every new key exists in both languages", () => {
    for (const k of Object.keys(strings.en)) expect(strings.ar[k as keyof typeof strings.en]).toBeTruthy();
  });
});
