import type { RoomCountPoint } from "../types";

/** The sample closest to `at`, if one lies within `tol` ms of it. */
export function sampleNear(samples: RoomCountPoint[], at: number, tol = 20 * 60_000): RoomCountPoint | undefined {
  let best: RoomCountPoint | undefined, bd = Infinity;
  for (const s of samples) {
    const d = Math.abs(s.t - at);
    if (d < bd) { bd = d; best = s; }
  }
  return best && bd <= tol ? best : undefined;
}

/** `current` minus what the hall held `offsetMs` ago (null when there is no sample from that time, never a guess). */
export function deltaVs(samples: RoomCountPoint[] | undefined, now: number, current: number | undefined, offsetMs: number): number | null {
  if (!samples?.length || current === undefined) return null;
  const then = sampleNear(samples, now - offsetMs);
  return then ? current - then.count : null;
}

/** `n` evenly spaced averages over the last `spanMs`, for a sparkline. Empty buckets repeat the previous value. */
export function sparkValues(samples: RoomCountPoint[] | undefined, now: number, spanMs = 3 * 3600_000, n = 24): number[] {
  if (!samples?.length) return [];
  const from = now - spanMs, w = spanMs / n;
  const sum = new Array<number>(n).fill(0), cnt = new Array<number>(n).fill(0);
  for (const s of samples) {
    if (s.t < from || s.t > now) continue;
    const i = Math.min(n - 1, Math.floor((s.t - from) / w));
    sum[i] += s.count; cnt[i]++;
  }
  const out: number[] = [];
  let last: number | undefined;
  for (let i = 0; i < n; i++) {
    if (cnt[i]) last = sum[i] / cnt[i];
    if (last !== undefined) out.push(+last.toFixed(2));
  }
  return out.length >= 2 ? out : [];
}

/** Highest hall count since `since` (null without samples). */
export function peakSince(samples: RoomCountPoint[] | undefined, since: number): number | null {
  const v = (samples ?? []).filter((s) => s.t >= since).map((s) => s.count);
  return v.length ? Math.max(...v) : null;
}

export function startOfToday(now: number): number { const d = new Date(now); d.setHours(0, 0, 0, 0); return d.getTime(); }
