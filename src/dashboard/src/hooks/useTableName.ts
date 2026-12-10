import { useQuery } from "@tanstack/react-query";
import { getTableLayout } from "../api/client";

/** Table id -> the name from GET /tables (same cache as the table map). Undefined while unknown: show the id then. */
export function useTableName() {
  const { data } = useQuery({ queryKey: ["tables", "layout"], queryFn: getTableLayout, staleTime: 60_000 });
  return (id: string): string | undefined => data?.find((t) => t.id === id)?.name;
}
