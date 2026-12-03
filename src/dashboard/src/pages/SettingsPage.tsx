import { useEffect, useMemo, useRef, useState } from "react";
import { config } from "../config";
import { useI18n, type Lang } from "../i18n";
import { DEFAULT_RULES, type Rules } from "../lib/notifications";
import { buildInfo } from "../lib/buildInfo";
import { useDashboard } from "../app/dashboard";

const DEFAULTS = { cap: 50, longMin: 60, sound: false };
const RULE_KEYS: (keyof Rules)[] = ["long", "capacity", "camera", "connection", "gap"];
const LIMITS = { cap: [1, 10000], longMin: [5, 600] } as const;

/** a whole number inside [min, max], or null */
const whole = (text: string, [min, max]: readonly [number, number]) => {
  const n = Number(text.trim());
  return text.trim() !== "" && Number.isInteger(n) && n >= min && n <= max ? n : null;
};

export default function SettingsPage() {
  const { t, lang, setLang, locale } = useI18n();
  const d = useDashboard();
  const saved = useMemo(() => ({ cap: String(d.cap), longMin: String(d.longMin), sound: d.sound, theme: d.theme, lang, rules: d.hub.rules }),
    [d.cap, d.longMin, d.sound, d.theme, lang, d.hub.rules]);
  const [draft, setDraft] = useState(saved);
  const [justSaved, setJustSaved] = useState(false);
  // something changed outside this form (e.g. the theme button in the header): follow it, unless the person is already editing
  const prevSaved = useRef(saved);
  useEffect(() => {
    setDraft((cur) => (JSON.stringify(cur) === JSON.stringify(prevSaved.current) ? saved : cur));
    prevSaved.current = saved;
  }, [saved]);

  const capOk = whole(draft.cap, LIMITS.cap) !== null;
  const longOk = whole(draft.longMin, LIMITS.longMin) !== null;
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);

  useEffect(() => { if (!justSaved) return; const id = setTimeout(() => setJustSaved(false), 3000); return () => clearTimeout(id); }, [justSaved]);

  const save = () => {
    const cap = whole(draft.cap, LIMITS.cap), longMin = whole(draft.longMin, LIMITS.longMin);
    if (cap === null || longMin === null) return;
    d.setCap(cap); d.setLongMin(longMin); d.setSound(draft.sound); d.setTheme(draft.theme);
    d.hub.setRules(draft.rules);
    if (draft.lang !== lang) setLang(draft.lang);
    setJustSaved(true);
  };
  const resetToDefaults = () => setDraft({ ...draft, cap: String(DEFAULTS.cap), longMin: String(DEFAULTS.longMin), sound: DEFAULTS.sound, rules: { ...DEFAULT_RULES } });
  const when = buildInfo.time ? new Date(buildInfo.time).toLocaleString(locale) : "–";

  return (
    <div className="settings">
      <p className="muted">{t("set.sub")}</p>

      <section className="card">
        <h2>{t("set.venue")}</h2>
        <div className="set-row">
          <label htmlFor="set-cap">{t("set.capacity")}</label>
          <input id="set-cap" type="number" inputMode="numeric" min={LIMITS.cap[0]} max={LIMITS.cap[1]} value={draft.cap}
            aria-invalid={!capOk} aria-describedby="set-cap-h" onChange={(e) => setDraft({ ...draft, cap: e.target.value })} />
          <small id="set-cap-h" className={capOk ? "muted" : "field-err"}>{t("set.capacityHint")}</small>
        </div>
        <div className="set-row">
          <label htmlFor="set-long">{t("set.longStay")}</label>
          <input id="set-long" type="number" inputMode="numeric" min={LIMITS.longMin[0]} max={LIMITS.longMin[1]} value={draft.longMin}
            aria-invalid={!longOk} aria-describedby="set-long-h" onChange={(e) => setDraft({ ...draft, longMin: e.target.value })} />
          <small id="set-long-h" className={longOk ? "muted" : "field-err"}>{t("set.longHint")}</small>
        </div>
      </section>

      <section className="card">
        <h2>{t("set.alerts")}</h2>
        <div className="set-checks">
          {RULE_KEYS.map((k) => (
            <label key={k} className="set-check">
              <input type="checkbox" checked={draft.rules[k]} onChange={(e) => setDraft({ ...draft, rules: { ...draft.rules, [k]: e.target.checked } })} />
              <span>{t(`nt.r.${k}` as const)}</span>
            </label>
          ))}
          <label className="set-check">
            <input type="checkbox" checked={draft.sound} onChange={(e) => setDraft({ ...draft, sound: e.target.checked })} />
            <span>{t("set.sound")}</span>
          </label>
        </div>
      </section>

      <section className="card">
        <h2>{t("set.display")}</h2>
        <div className="set-row">
          <label htmlFor="set-theme">{t("set.theme")}</label>
          <select id="set-theme" value={draft.theme} onChange={(e) => setDraft({ ...draft, theme: e.target.value as "dark" | "light" })}>
            <option value="dark">{t("set.dark")}</option><option value="light">{t("set.light")}</option>
          </select>
        </div>
        <div className="set-row">
          <label htmlFor="set-lang">{t("set.language")}</label>
          <select id="set-lang" value={draft.lang} onChange={(e) => setDraft({ ...draft, lang: e.target.value as Lang })}>
            <option value="en">English</option><option value="ar">العربية</option>
          </select>
        </div>
      </section>

      <section className="card">
        <h2>{t("set.about")}</h2>
        <dl className="about">
          <dt>{t("set.version")}</dt><dd>{buildInfo.version}</dd>
          <dt>{t("set.build")}</dt><dd>{when}</dd>
          <dt>{t("set.commit")}</dt><dd><code>{buildInfo.commit}</code></dd>
          <dt>{t("set.backend")}</dt><dd><code>{config.useMock ? "–" : config.apiUrl}</code></dd>
          <dt>{t("set.mode")}</dt><dd>{config.useMock ? t("set.demo") : t("set.live")}</dd>
        </dl>
        <p className="muted">{t("set.note")}</p>
      </section>

      <div className="set-actions" role="group">
        <button onClick={save} disabled={!dirty || !capOk || !longOk}>{t("set.save")}</button>
        <button className="ghost" onClick={() => setDraft(saved)} disabled={!dirty}>{t("set.cancel")}</button>
        <button className="ghost" onClick={resetToDefaults}>{t("set.reset")}</button>
        <span className="muted" role="status">
          {justSaved && !dirty ? t("set.saved") : dirty && (!capOk || !longOk) ? t("set.invalid") : dirty ? t("set.unsaved") : ""}
        </span>
      </div>
    </div>
  );
}
