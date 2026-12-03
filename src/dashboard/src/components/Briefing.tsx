import { useMemo } from "react";
import { useForecast } from "../hooks/useForecast";
import { useWaitEstimate } from "../hooks/useWaitEstimate";
import { useNow } from "../hooks/useNow";
import { useI18n } from "../i18n";
import { forecastSummary } from "../lib/forecast";
import { buildBriefing } from "../lib/briefing";
import { sinceMs } from "../lib/tables";
import type { TableView } from "../types";

interface Props { tables: TableView[]; inside?: number; capacity: number; longMin: number }

/** The overview opens with a sentence, not a row of numbers: how full the room is, what is slow, what is coming. */
export function Briefing({ tables, inside, capacity, longMin }: Props) {
  const { t, locale } = useI18n();
  const now = useNow(15_000);
  const wait = useWaitEstimate();
  const fc = useForecast(6);

  const b = useMemo(() => {
    const busy = tables.filter((x) => x.status === "occupied");
    const long = busy
      .map((x) => ({ name: x.name, ms: sinceMs(x.since, now) ?? 0 }))
      .filter((x) => x.ms >= longMin * 60_000)
      .sort((a, c) => c.ms - a.ms);
    const sum = fc.data ? forecastSummary(fc.data.points) : null;
    return {
      ...buildBriefing({
        inside, capacity, tablesTotal: tables.length, tablesBusy: busy.length, longMin, longCount: long.length, longestName: long[0]?.name,
        allBusy: wait.data?.allBusy, waitMinutes: wait.data?.waitMinutes,
        peak: sum ? { t: sum.peak.t, people: sum.peak.predicted, synthetic: !!fc.data?.synthetic } : null,
      }),
      peakTime: sum ? new Date(sum.peak.t).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }) : "",
    };
  }, [tables, inside, capacity, longMin, now, wait.data, fc.data, locale]);

  if (!tables.length && inside === undefined) return null;
  return (
    <section className="brief" aria-label={t("nav.overview")} aria-live="polite">
      <p className="brief-main">{t(b.headline.key, b.headline.vars)}</p>
      <ul className="brief-notes">
        {b.notes.map((n) => <li key={n.key}>{t(n.key, n.key.startsWith("br.peak") ? { ...n.vars, time: b.peakTime } : n.vars)}</li>)}
      </ul>
    </section>
  );
}
