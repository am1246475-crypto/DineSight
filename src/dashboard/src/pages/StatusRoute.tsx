import { StatusPage } from "../components/StatusPage";
import { useDashboard } from "../app/dashboard";

export default function StatusRoute() {
  const d = useDashboard();
  return <StatusPage health={d.health} seen={d.seen} ws={String(d.status)} />;
}
