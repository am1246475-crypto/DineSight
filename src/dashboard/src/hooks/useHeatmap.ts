import { useQuery } from "@tanstack/react-query";
import { getHeatmap } from "../api/client";
import type { HeatmapQuery } from "../types";

/**
 * GET /heatmap for one camera and period. New 60 s windows keep arriving, so it refreshes every minute.
 * While the slider moves, the previous picture of the SAME camera stays on screen (dimmed) until the new one arrives.
 */
export const useHeatmap = (q: HeatmapQuery) =>
  useQuery({
    queryKey: ["heatmap", q.cameraId, q.from, q.to],
    queryFn: () => getHeatmap(q),
    refetchInterval: 60_000,
    enabled: !!q.cameraId,
    placeholderData: (prev, prevQuery) => (prevQuery?.queryKey[1] === q.cameraId ? prev : undefined),
  });
