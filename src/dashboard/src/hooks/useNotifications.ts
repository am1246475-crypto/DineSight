import { useCallback, useEffect, useRef, useState } from "react";
import { addNotifs, buildConditions, DEFAULT_RULES, diffConditions, type Input, type Notification, type Rules } from "../lib/notifications";

const KEY_LIST = "dinesight.notifs", KEY_RULES = "dinesight.notifRules";

function read<T>(key: string, fallback: T): T {
  try { const raw = localStorage.getItem(key); return raw === null ? fallback : (JSON.parse(raw) as T); } catch { return fallback; }
}
function write(key: string, v: unknown) { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* storage unavailable */ } }

/**
 * Turns "a situation became true" into a saved notification (once per situation, kept in the browser, newest first).
 * A situation is a long stay, high/full capacity, a silent hall camera, a lost live connection or (optional) a count gap.
 */
export function useNotifications(input: Input) {
  const [list, setList] = useState<Notification[]>(() => read(KEY_LIST, []));
  const [rules, setRulesState] = useState<Rules>(() => ({ ...DEFAULT_RULES, ...read<Partial<Rules>>(KEY_RULES, {}) }));
  const active = useRef<Set<string>>(new Set());
  const seq = useRef(0);

  const sig = JSON.stringify([input.tables.map((t) => [t.id, t.status, t.since]), input.longMin, input.inside, input.capacity, input.status, input.mock,
    input.hallAt ? input.now - input.hallAt > 90_000 : null, input.entrance, input.hall, rules]);
  useEffect(() => {
    // wait for real data: before the first tables / count arrive there is nothing to judge
    if (!input.tables.length && input.inside === undefined && input.status !== "offline") return;
    const { fresh, active: next } = diffConditions(active.current, buildConditions(input, rules));
    active.current = next;
    if (!fresh.length) return;
    const t = Date.now();
    const made: Notification[] = fresh.map((c) => ({ ...c, id: `${t}-${++seq.current}`, t, read: false }));
    setList((prev) => { const out = addNotifs(prev, made); write(KEY_LIST, out); return out; });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);

  const markAllRead = useCallback(() => setList((p) => { const out = p.map((n) => (n.read ? n : { ...n, read: true })); write(KEY_LIST, out); return out; }), []);
  const clear = useCallback(() => { setList([]); write(KEY_LIST, []); }, []);
  const setRules = useCallback((r: Rules) => { setRulesState(r); write(KEY_RULES, r); }, []);
  return { list, unread: list.filter((n) => !n.read).length, markAllRead, clear, rules, setRules };
}
