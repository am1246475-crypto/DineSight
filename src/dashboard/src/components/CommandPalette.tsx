import { useEffect, useMemo, useRef, useState } from "react";
import { useI18n } from "../i18n";

export interface Command { id: string; label: string; group: string; run: () => void; keywords?: string }

/** Ctrl/⌘ + K. Type a page or an action and press Enter. Arrow keys move, Esc closes. */
export function CommandPalette({ open, onClose, commands }: { open: boolean; onClose: () => void; commands: Command[] }) {
  const { t } = useI18n();
  const [q, setQ] = useState("");
  const [i, setI] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  const list = useMemo(() => {
    const s = q.trim().toLowerCase();
    return s ? commands.filter((c) => `${c.label} ${c.group} ${c.keywords ?? ""}`.toLowerCase().includes(s)) : commands;
  }, [q, commands]);

  useEffect(() => { if (open) { setQ(""); setI(0); setTimeout(() => input.current?.focus(), 0); } }, [open]);
  useEffect(() => { setI(0); }, [q]);
  if (!open) return null;

  const run = (c?: Command) => { if (!c) return; onClose(); c.run(); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setI((v) => Math.min(list.length - 1, v + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setI((v) => Math.max(0, v - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); run(list[i]); }
    else if (e.key === "Escape") { e.preventDefault(); onClose(); }
  };

  return (
    <div className="palette-bg" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-modal="true" aria-label={t("hdr.search")} onKeyDown={onKey}>
        <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("cp.placeholder")} aria-label={t("hdr.search")}
               role="combobox" aria-expanded="true" aria-controls="cp-list" aria-activedescendant={list[i] ? `cp-${list[i].id}` : undefined} />
        <ul id="cp-list" role="listbox">
          {list.length === 0 && <li aria-disabled="true">{t("cp.none")}</li>}
          {list.map((c, n) => (
            <li key={c.id} id={`cp-${c.id}`} role="option" aria-selected={n === i} onMouseEnter={() => setI(n)} onClick={() => run(c)}>
              {c.label}<span className="grp">{c.group}</span>
            </li>
          ))}
        </ul>
        <div className="palette-foot">{t("cp.hint")}</div>
      </div>
    </div>
  );
}
