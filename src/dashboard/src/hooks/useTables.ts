import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { getTableLayout, getTableStatus } from "../api/client";
import { mergeTables } from "../lib/tables";

/**
 * GET /tables (geometry) + GET /tables/status (live state).
 * The WebSocket patches the status cache directly; the 30 s poll is only a safety net.
 * The layout is re-checked every 20 s and when the tab regains focus, and useLive refetches it as soon as a message names an unknown
 * table, so moving, adding or removing a table shows up within seconds (it used to be cached for 5 minutes).
 */
export function useTables() {
  const layout = useQuery({ queryKey: ["tables", "layout"], queryFn: getTableLayout, staleTime: 10_000, refetchInterval: 20_000, refetchOnWindowFocus: true });
  const status = useQuery({ queryKey: ["tables", "status"], queryFn: getTableStatus, refetchInterval: 30_000 });
  const tables = useMemo(() => mergeTables(layout.data ?? [], status.data), [layout.data, status.data]);
  return {
    tables,
    layoutLoaded: !!layout.data,
    isLoading: layout.isLoading || (status.isLoading && !layout.data),
    layoutError: layout.error as Error | null,
    statusError: status.isError ? (status.error as Error) : null,
    refetch: () => { layout.refetch(); status.refetch(); },
    isFetching: layout.isFetching || status.isFetching,
  };
}
