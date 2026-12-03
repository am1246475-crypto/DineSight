import { CamerasPanel, CrossingMap, HourlyChart, OccupancyChart } from "../components/Charts";
import { Insights } from "../components/Insights";
import { Kpis } from "../components/Kpis";
import { PeakHours } from "../components/PeakHours";
import { Heatmap } from "../components/Widgets";
import { useDashboard } from "../app/dashboard";
import { useI18n } from "../i18n";

export default function AnalyticsPage() {
  const { t } = useI18n();
  const { occupancy, a, roomHistory, cap } = useDashboard();
  return <>
    <Kpis occ={occupancy} a={a} />
    <PeakHours samples={roomHistory.data} loading={roomHistory.isLoading} error={roomHistory.isError} />
    <div className="grid2">
      <section className="card"><h2>{t("sec.occTime")}</h2><OccupancyChart series={a.series} cap={cap} /></section>
      <section className="card"><h2>{t("sec.traffic")}</h2><HourlyChart data={a.hourly} /></section>
    </div>
    <section className="card"><h2>{t("sec.busy")}</h2><Heatmap data={a.heat} /></section>
    <div className="card grid3">
      <section><h2>{t("sec.cameras")}</h2><CamerasPanel cameras={a.cameras} /></section>
      <section><h2>{t("sec.crossing")}</h2><CrossingMap points={a.crossings} /></section>
      <section><h2>{t("sec.quality")}</h2><Insights a={a} /></section>
    </div>
  </>;
}
