import { useQuery } from "@tanstack/react-query";
import { getForecast } from "../api/client";

/** GET /forecast/occupancy?hours=N. A WebSocket "forecast" message patches or invalidates this cache (see useLive). */
export const useForecast = (hours: number) =>
  useQuery({ queryKey: ["forecast", "occupancy", hours], queryFn: () => getForecast(hours), refetchInterval: 5 * 60_000 });
