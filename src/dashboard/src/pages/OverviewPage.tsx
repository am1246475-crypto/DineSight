import { lazy, Suspense } from "react";
import { Attention } from "../components/Attention";
import { Briefing } from "../components/Briefing";
import { KpiStrip } from "../components/KpiStrip";
import { OccupancyCards } from "../components/OccupancyCards";
import { RecentFeed } from "../components/RecentFeed";
import { SkeletonBox } from "../components/States";
import { TablesSection } from "../components/TablesPanel";
import { WaitEstimateCard } from "../components/WaitEstimateCard";
import { useDashboard } from "../app/dashboard";
import { useI18n } from "../i18n";

// the chart library is the heaviest part of the app: load it after the first paint
const RoomCountChart = lazy(() => import("../components/RoomCountChart").then((m) => ({ default: m.RoomCountChart })));

export default function OverviewPage() {
  const { t } = useI18n();
  const d = useDashboard();
  return <>
    <Briefing tables={d.tables.tables} inside={d.inside} capacity={d.cap} longMin={d.longMin} />
    <KpiStrip inside={d.inside} capacity={d.cap} tables={d.tables.tables} history={d.roomHistory.data} a={d.a} />
    <div className="stage">
      <TablesSection data={d.tables} replay={d.replay} longMin={d.longMin} onLongMin={d.setLongMin} />
      <aside className="rail">
        <OccupancyCards occ={d.occupancy} room={d.hallPoint} status={d.status} />
        <WaitEstimateCard />
      </aside>
    </div>
    <Attention tables={d.tables.tables} longMin={d.longMin} entrance={d.occupancy?.current} hall={d.hallPoint?.count} hallAt={d.hallPoint?.t} />
    <div className="grid2">
      <Suspense fallback={<section className="card"><SkeletonBox height={260} label={t("loading")} /></section>}>
        <RoomCountChart query={d.roomHistory} />
      </Suspense>
      <RecentFeed events={d.recentList} />
    </div>
  </>;
}
