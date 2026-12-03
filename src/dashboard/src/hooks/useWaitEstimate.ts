import { useQuery } from "@tanstack/react-query";
import { getWaitEstimate } from "../api/client";

/**
 * GET /tables/wait-estimate. Same refresh mechanism as the table map: a WebSocket "table" message invalidates it
 * (useLive), and the 30 s poll is only the safety net.
 */
export const useWaitEstimate = () =>
  useQuery({ queryKey: ["tables", "wait-estimate"], queryFn: getWaitEstimate, refetchInterval: 30_000 });
