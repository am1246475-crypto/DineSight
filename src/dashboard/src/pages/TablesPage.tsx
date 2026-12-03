import { TableAnalyticsPage } from "../components/TableAnalyticsPage";
import { useDashboard } from "../app/dashboard";

export default function TablesPage() {
  const d = useDashboard();
  return <TableAnalyticsPage snaps={d.replay.snaps} tables={d.tables.tables} />;
}
