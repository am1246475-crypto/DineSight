import { ForecastPage } from "../components/ForecastPage";
import { useDashboard } from "../app/dashboard";

export default function ForecastRoute() {
  return <ForecastPage history={useDashboard().roomHistory} />;
}
