import type { ReactNode } from "react";
import { IconPeak } from "./Icons";

/** A friendly empty state: what is missing, and what to do about it. */
export function EmptyState({ title, hint, icon }: { title: string; hint?: string; icon?: ReactNode }) {
  return (
    <div className="empty-state" role="status">
      <span className="empty-ico">{icon ?? <IconPeak />}</span>
      <b>{title}</b>
      {hint && <small>{hint}</small>}
    </div>
  );
}
