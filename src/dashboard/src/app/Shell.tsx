import { HeatmapModes } from "../components/HeatmapModes";
import { StaffVisits } from "../components/StaffVisits";
import { CameraHealth } from "../components/CameraHealth";
import { ReservationsPage } from "../components/ReservationsPage";
import { AlertsPage } from "../components/AlertsPage";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { CommandPalette, type Command } from "../components/CommandPalette";
import { ConnectionBadge, OfflineBanner } from "../components/ConnectionBadge";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { IconAlert, IconChevron, IconDownload, IconSearch, Logo } from "../components/Icons";
import { NotificationCenter } from "../components/NotificationCenter";
import { SourceBar } from "../components/SourceBar";
import { SkeletonBox } from "../components/States";
import { TableToasts } from "../components/Toasts";
import { camLabel } from "../cameras";
import { config, setDemo } from "../config";
import { useI18n } from "../i18n";
import { useNow } from "../hooks/useNow";
import { usePersisted } from "../hooks/usePersisted";
import { usePresentation } from "../hooks/usePresentation";
import { useShortcuts } from "../hooks/useShortcuts";
import { toCsv } from "../lib/analytics";
import { downloadText, today } from "../lib/download";
import { buildReportHtml, printReport } from "../lib/report";
import type { Page } from "../lib/route";
import { useDashboard } from "./dashboard";
import { FILTERED, GROUPS, PAGES, PRESETS, pageTitleKey } from "./pages";

import OverviewPage from "../pages/OverviewPage";

// every other page is its own chunk: it is downloaded the first time someone opens it
const CameraPage = lazy(() => import("../pages/CameraPage"));
const TablesPage = lazy(() => import("../pages/TablesPage"));
const AnalyticsPage = lazy(() => import("../pages/AnalyticsPage"));
const ForecastRoute = lazy(() => import("../pages/ForecastRoute"));
const HeatmapRoute = lazy(() => import("../pages/HeatmapRoute"));
const EventsPage = lazy(() => import("../pages/EventsPage"));
const StatusRoute = lazy(() => import("../pages/StatusRoute"));
const SettingsPage = lazy(() => import("../pages/SettingsPage"));

function PageView({ page }: { page: Page }) {
  switch (page) {
    case "camera": return <><CameraPage /><CameraHealth /></>;
    case "tables": return <TablesPage />;
    case "analytics": return <AnalyticsPage />;
    case "forecast": return <ForecastRoute />;
    case "heatmap": return <HeatmapModes image={<HeatmapRoute />} />;
    case "events": return <EventsPage />;
    case "alerts": return <><AlertsPage /><StaffVisits /></>;
    case "reservations": return <ReservationsPage />;
    case "status": return <StatusRoute />;
    case "settings": return <SettingsPage />;
    default: return <OverviewPage />;
  }
}

/** Large clock for the wall screen. */
function PresentClock({ hint }: { hint: string }) {
  const { locale } = useI18n();
  const now = useNow(1000);
  return <span className="present-clock"><b>{new Date(now).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}</b><small>{hint}</small></span>;
}

export function Shell() {
  const { t, lang, dir, locale, toggle: toggleLang } = useI18n();
  const d = useDashboard();
  const { route, go } = d;
  const [collapsed, setCollapsed] = usePersisted("dinesight.sideCollapsed", false);
  const { theme, setTheme } = d;
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const { present, toggle: togglePresent } = usePresentation(() => go({ page: "overview" }));
  const moreRef = useRef<HTMLDetailsElement>(null);

  // if the first answer is very slow, stop showing the splash and let the page show its own loading / error states
  const [waited, setWaited] = useState(false);
  useEffect(() => { const id = setTimeout(() => setWaited(true), 8000); return () => clearTimeout(id); }, []);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);

  const exportCsv = () => downloadText(toCsv(d.list), `dinesight-report-${today()}.csv`);
  const exportPdf = () => {
    const cam = config.cameras.find((c) => c.id === route.cam);
    const html = buildReportHtml({
      t, lang, dir, locale, cap: d.cap, from: d.filter.from,
      rangeLabel: t(PRESETS.find((p) => p[0] === route.range)![1]),
      cameraLabel: cam ? camLabel(cam, lang) : t("cam.all"),
      occupancy: d.occupancy, inside: d.occInside?.current, samples: d.roomHistory.data ?? [], events: d.list,
    });
    printReport(html, `dinesight-shift-report-${today()}`);
  };
  const canPdf = !!d.list.length || !!d.occupancy || !!d.roomHistory.data?.length;

  // keyboard: 1-8 open a camera, G = grid, F = fullscreen, P = presentation (works from any page)
  useShortcuts({
    camera: (i) => { const c = config.cameras[i]; if (c) go({ page: "camera", focus: c.id }); },
    grid: () => go({ page: "camera", focus: null }),
    present: togglePresent,
    fullscreen: () => {
      if (route.page === "camera" && d.camApi.current) d.camApi.current.fullscreen();
      else { d.pendingFullscreen.current = true; go({ page: "camera" }); }
    },
  });

  // Ctrl/Cmd + K opens the command palette (physical key, so it also works on an Arabic layout)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.code === "KeyK") { e.preventDefault(); setPaletteOpen((v) => !v); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => { // the "More" menu closes when you click anywhere else
    const close = (e: MouseEvent) => { if (moreRef.current?.open && !moreRef.current.contains(e.target as Node)) moreRef.current.open = false; };
    document.addEventListener("click", close);
    return () => document.removeEventListener("click", close);
  }, []);

  const GO = t("cp.g.pages"), ACT = t("cp.g.actions");
  const commands: Command[] = [
    ...PAGES.map(([k, l]): Command => ({ id: `go-${k}`, label: t("cp.go", { page: t(l) }), group: GO, keywords: `${t(l)} ${k}`, run: () => go({ page: k }) })),
    { id: "notif", label: t("cp.notif"), group: ACT, keywords: "alerts bell", run: () => setNotifOpen(true) },
    { id: "theme", label: t("cp.theme"), group: ACT, keywords: "dark light", run: () => setTheme(theme === "dark" ? "light" : "dark") },
    { id: "lang", label: t("cp.lang"), group: ACT, keywords: "arabic english", run: toggleLang },
    { id: "present", label: present ? t("hdr.presentExit") : t("hdr.present"), group: ACT, run: togglePresent },
    { id: "sound", label: d.sound ? t("hdr.soundOn") : t("hdr.soundOff"), group: ACT, run: () => d.setSound(!d.sound) },
    { id: "csv", label: t("hdr.csv"), group: ACT, run: () => { if (d.list.length) exportCsv(); } },
    { id: "pdf", label: t("hdr.pdf"), group: ACT, run: () => { if (canPdf) exportPdf(); } },
  ];

  if (!d.occupancy && !d.error && !config.useMock && !waited) return <div className="splash"><Logo /><b>DineSight</b></div>;

  return (
    <div className={`shell ${collapsed ? "collapsed" : ""}`}>
      <aside className="side">
        <div className="brand"><Logo /><div><h1>DineSight</h1></div></div>
        <nav aria-label={t("nav.overview")}>
          {GROUPS.map(([g, keys]) => (
            <div className="nav-group" key={g}>
              <p className="nav-title">{t(g)}</p>
              {keys.map((k) => {
                const [, l, Ico] = PAGES.find((p) => p[0] === k)!;
                return (
                  <button key={k} className={`nav ${route.page === k ? "on" : ""}`} onClick={() => go({ page: k })} title={t(l)} aria-current={route.page === k ? "page" : undefined}>
                    <Ico /><span className="nav-label">{t(l)}</span>
                    {k === "status" && d.health.level !== "ok" && <i className={`nav-dot ${d.health.level}`} aria-hidden="true" />}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
        <div className="side-foot">
          <button className="ghost collapse-btn" onClick={() => setCollapsed(!collapsed)} aria-label={collapsed ? t("nav.expand") : t("nav.collapse")} title={collapsed ? t("nav.expand") : t("nav.collapse")}><IconChevron /></button>
        </div>
      </aside>
      <main>
        <header>
          <div className="head-l"><h1 className="page-title">{t(pageTitleKey(route.page))}</h1></div>
          {FILTERED.includes(route.page) && (
            <div className="hdr-filters" role="group" aria-label={t("hdr.filters")}>
              <div className="chips" role="group" aria-label={t("range.label")}>
                {PRESETS.map(([k, l]) => <button key={k} className={`chip ${route.range === k ? "on" : ""}`} aria-pressed={route.range === k} onClick={() => go({ range: k }, true)}>{t(l)}</button>)}
              </div>
              <select value={route.cam} onChange={(e) => go({ cam: e.target.value }, true)} aria-label={t("cam.label")}>
                <option value="">{t("cam.all")}</option>
                {config.cameras.map((c, i) => <option key={c.id} value={c.id}>{i + 1}. {camLabel(c, lang)}</option>)}
              </select>
            </div>
          )}
          <div className="head-r">
            <ConnectionBadge status={d.status} retry={d.retry} />
            <button className="ghost search-btn" onClick={() => setPaletteOpen(true)} aria-label={t("hdr.search")} title={t("hdr.search")}><IconSearch /><span className="kbd">Ctrl K</span></button>
            <NotificationCenter hub={d.hub} open={notifOpen} onOpen={(o) => { setNotifOpen(o); if (!o) d.hub.markAllRead(); }} />
            {present && <PresentClock hint={t("hdr.presentHint")} />}
            <button className="ghost keep" onClick={togglePresent}>{present ? t("hdr.presentExit") : t("hdr.present")}</button>
            <button className="ghost" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? t("hdr.light") : t("hdr.dark")}</button>
            <button className="ghost" onClick={toggleLang} lang={lang === "ar" ? "en" : "ar"} title={t("hdr.langTitle")}>{t("hdr.lang")}</button>
            <details className="more" ref={moreRef}>
              <summary aria-label={t("hdr.more")}>{t("hdr.more")}</summary>
              <div className="more-pop">
                <button className="ghost" onClick={() => d.setSound(!d.sound)} aria-pressed={d.sound}>{d.sound ? t("hdr.soundOn") : t("hdr.soundOff")}</button>
                <button className="ghost btn-ico" onClick={exportCsv} disabled={!d.list.length}><IconDownload /> {t("hdr.csv")}</button>
                <button className="ghost btn-ico" onClick={exportPdf} disabled={!canPdf}><IconDownload /> {t("hdr.pdf")}</button>
                {/* the demo switch is for internal use: customers do not see it unless VITE_SHOW_DEMO=true (or the demo is already running, so it can be stopped) */}
                {(config.showDemoControl || config.useMock) && (
                  <button className={`ghost ${config.useMock ? "demo-on" : ""}`} onClick={() => setDemo(!config.useMock)} aria-pressed={config.useMock} title={t("hdr.demoTitle")}>{config.useMock ? t("hdr.demoStop") : t("hdr.demo")}</button>
                )}
              </div>
            </details>
          </div>
        </header>

        {d.error && <p className="alert" role="alert">{t("err.occupancy", { url: config.apiUrl })}</p>}
        <OfflineBanner status={d.status} retry={d.retry} onRetry={d.reconnect} />
        <SourceBar status={d.status} events={d.recentList} />

        {d.capInfo.level !== "ok" && (
          <p className={`cap-alert ${d.capInfo.level}`} role="alert"><IconAlert /> {d.capInfo.level === "full" ? t("cap.full") : t("cap.high")} ({t("cap.pct", { pct: d.capInfo.pct })})</p>
        )}

        <ErrorBoundary key={route.page}>
          <div className="page">
            <Suspense fallback={<SkeletonBox height={320} label={t("loading")} />}>
              <PageView page={route.page} />
            </Suspense>
          </div>
        </ErrorBoundary>
      </main>
      <TableToasts tables={d.tables.tables} />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={commands} />
    </div>
  );
}
