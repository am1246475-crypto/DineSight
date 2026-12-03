import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { capStatus } from "../components/Kpis";
import type { CameraWallApi } from "../components/VideoPanel";
import { useEvents } from "../hooks/useEvents";
import { useLive } from "../hooks/useLive";
import { useNotifications } from "../hooks/useNotifications";
import { usePersisted } from "../hooks/usePersisted";
import { useRoomHistory } from "../hooks/useRoomHistory";
import { useRoute } from "../hooks/useRoute";
import { useTableReplay } from "../hooks/useTableReplay";
import { useTables } from "../hooks/useTables";
import { useMark, useMarkAt, useSystemHealth } from "../hooks/useSystemHealth";
import { useNow } from "../hooks/useNow";
import { config } from "../config";
import { beep } from "../lib/audio";
import { analyze } from "../lib/analytics";
import type { EventsQuery } from "../types";
import { rangeFor } from "./pages";

/**
 * Everything the pages share, computed once. It lives above the pages (not inside them) so that the table
 * memory, the notifications and the live counters keep running while you move between pages.
 */
function useDashboardData() {
  const qc = useQueryClient();
  const [route, go] = useRoute();
  const live = useLive();
  const { occupancy, room, status } = live;
  const roomHistory = useRoomHistory();
  const [paused, setPaused] = useState(false);
  const [cap, setCap] = usePersisted("dinesight.capacity", 50);
  const [longMin, setLongMin] = usePersisted("dinesight.longStayMin", 60);
  const [sound, setSound] = usePersisted("dinesight.sound", false);
  const [theme, setTheme] = usePersisted<"dark" | "light">("dinesight.theme", "dark");
  const tables = useTables();
  const replay = useTableReplay(tables.tables);
  const clock = useNow(5_000);
  const camApi = useRef<CameraWallApi | null>(null);
  const pendingFullscreen = useRef(false);
  const seen = useRef<Record<string, number>>({}); // when each kind of data last arrived, for the status page

  const filter = useMemo<EventsQuery>(() => ({ ...rangeFor(route.range), cameraId: route.cam || undefined }), [route.range, route.cam]);
  const events = useEvents(filter, paused);
  const list = useMemo(() => events.data ?? [], [events.data]);
  // overview + source bar always look at the latest events, whatever range the Analytics page has selected
  // (with the default filter this is the same query as above, so it is fetched only once)
  const recent = useEvents({}, paused);
  const recentList = useMemo(() => recent.data ?? [], [recent.data]);
  const current = occupancy?.current ?? 0;
  const a = useMemo(() => analyze(list, current), [list, current]);
  useMark(seen, "occupancy", occupancy);
  useMark(seen, "room", room);
  useMark(seen, "tables", tables.tables);
  useMarkAt(seen, "events", events.dataUpdatedAt);
  useMarkAt(seen, "history", roomHistory.dataUpdatedAt);
  const health = useSystemHealth({ ws: String(status), active: route.page === "status" });

  // a new live message means a new event: refresh the lists, but at most once every 3 s so a busy door does not hammer /events
  const lastInvalidate = useRef(0);
  useEffect(() => {
    if (paused || !occupancy) return;
    const run = () => { lastInvalidate.current = Date.now(); qc.invalidateQueries({ queryKey: ["events"] }); };
    const wait = 3000 - (Date.now() - lastInvalidate.current);
    if (wait <= 0) { run(); return; }
    const id = setTimeout(run, wait);
    return () => clearTimeout(id);
  }, [occupancy?.entered, occupancy?.exited, paused, qc]); // eslint-disable-line react-hooks/exhaustive-deps

  // "inside" = what the hall camera really sees; falls back to the entrance count until the first room_count arrives
  const lastSample = roomHistory.data?.[roomHistory.data.length - 1];
  const hallPoint = room ?? lastSample;
  const inside = hallPoint?.count ?? occupancy?.current;
  const occInside = useMemo(() => (occupancy ? { ...occupancy, current: inside ?? occupancy.current } : undefined), [occupancy, inside]);
  const capInfo = capStatus(inside ?? 0, cap);
  const lastLevel = useRef(capInfo.level);
  useEffect(() => {
    if (sound && lastLevel.current !== capInfo.level && capInfo.level !== "ok") beep(capInfo.level === "full" ? 440 : 660);
    lastLevel.current = capInfo.level;
  }, [capInfo.level, sound]);
  const hub = useNotifications({
    tables: tables.tables, now: clock, longMin, inside, capacity: cap, hallAt: hallPoint?.t, entrance: occupancy?.current, hall: hallPoint?.count,
    status, mock: config.useMock,
  });

  return {
    route, go, ...live, roomHistory, paused, setPaused, cap, setCap, longMin, setLongMin, sound, setSound, theme, setTheme, tables, replay,
    camApi, pendingFullscreen, seen, filter, events, list, recentList, a, health, hallPoint, inside, occInside, capInfo, hub,
  };
}

export type Dashboard = ReturnType<typeof useDashboardData>;
const Ctx = createContext<Dashboard | null>(null);

export function DashboardProvider({ children }: { children: ReactNode }) {
  const value = useDashboardData();
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useDashboard(): Dashboard {
  const v = useContext(Ctx);
  if (!v) throw new Error("useDashboard must be used inside <DashboardProvider>");
  return v;
}
