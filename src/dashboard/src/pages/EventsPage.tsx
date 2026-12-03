import { EventsPanel } from "../components/EventsPanel";
import { useDashboard } from "../app/dashboard";
import { useI18n } from "../i18n";

export default function EventsPage() {
  const { t } = useI18n();
  const { list, paused, setPaused, events } = useDashboard();
  return (
    <section className="card"><h2>{t("sec.events")}</h2>
      <EventsPanel events={list} paused={paused} onPause={setPaused} error={events.isError} />
    </section>
  );
}
