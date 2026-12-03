import { useI18n, type StringKey, type TFn } from "../i18n";
import { useNow } from "../hooks/useNow";
import { useWaitEstimate } from "../hooks/useWaitEstimate";
import { minutesToParts } from "../lib/forecast";
import { IconAlert, IconClock } from "./Icons";
import { Skel } from "./Kpis";
import { ErrorBox } from "./States";

/** 0 -> "Less than a minute", 14 -> "14 min", 90 -> "1 h 30 min". */
export function fmtWait(minutes: number, t: TFn): string {
  if (minutes < 1) return t("t.lt1");
  const { h, m } = minutesToParts(minutes);
  return h === 0 ? t("t.min", { n: m }) : m === 0 ? t("t.h", { h }) : t("t.hm", { h, m });
}

/**
 * Dashboard card for GET /tables/wait-estimate.
 *  - a table is free            -> "Available Now"
 *  - all busy + an estimate     -> the time, plus a warning when confidence is low
 *  - all busy, no estimate      -> says so; a number is never invented here
 */
export function WaitEstimateCard() {
  const { t } = useI18n();
  const q = useWaitEstimate();
  const now = useNow(10_000);
  const d = q.data;
  const ageS = q.dataUpdatedAt ? Math.max(0, Math.round((now - q.dataUpdatedAt) / 1000)) : null;
  const age = ageS === null ? "" : ageS < 5 ? t("sys.ago.now") : ageS < 60 ? t("sys.ago.s", { n: ageS }) : t("sys.ago.m", { n: Math.floor(ageS / 60) });

  const free = !!d && !d.allBusy;
  const hasEstimate = !!d && d.allBusy && d.waitMinutes !== null;
  const tone = !d ? "none" : free ? "free" : hasEstimate ? "busy" : "none";
  const lowConf = !!d && d.allBusy && (d.confidence === "low" || d.sampleSize === 0);

  return (
    <section className={`card we t-${tone}`} aria-label={t("we.title")}>
      <span className="k-label"><IconClock />{t("we.title")}</span>
      <div className="we-body" aria-live="polite">
        {!d && q.isError ? <ErrorBox title={t("we.err")} error={q.error} onRetry={() => q.refetch()} busy={q.isFetching} />
          : !d ? <Skel big />
          : free ? <>
              <b className="we-main">{t("we.available")}</b>
              <small className="we-sub">{t("we.availableSub")}</small>
            </>
          : hasEstimate ? <>
              <b className="we-main">{d.waitMinutes! < 1 ? t("t.lt1") : t("we.est", { time: fmtWait(d.waitMinutes!, t) })}</b>
              <small className="we-sub">{t("we.estSub")}</small>
            </>
          : <>
              <b className="we-main none">{t("we.none")}</b>
              <small className="we-sub">{t("we.noneSub")}</small>
            </>}
      </div>
      {d && d.allBusy && hasEstimate && (lowConf
        ? <p className="we-warn" role="status"><IconAlert /><span><b>{t("we.low")}.</b> {d.sampleSize > 0 ? t("we.lowN", { n: d.sampleSize }) : t("we.lowZero")}</span></p>
        : d.confidence && <small className="we-conf">{t("we.conf", { c: t(`we.c.${d.confidence}` as StringKey), n: d.sampleSize })}</small>)}
      {d && q.isError && <small className="we-warn-inline" role="alert">{t("we.stale")}</small>}
      {d && age && <small className="oc-foot">{t("we.updated", { age })}</small>}
    </section>
  );
}
