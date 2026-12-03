import { Component, type ErrorInfo, type ReactNode } from "react";
import { useI18n } from "../i18n";
import { reportError } from "../lib/errorReporting";

function Crash({ error, onRetry }: { error: Error; onRetry: () => void }) {
  const { t } = useI18n();
  return (
    <section className="crash" role="alert">
      <h2>{t("crash.title")}</h2>
      <span className="muted">{t("crash.sub")}</span>
      <code>{error.message}</code>
      <div className="notif-toolbar">
        <button onClick={onRetry}>{t("crash.again")}</button>
        <button className="ghost" onClick={() => location.reload()}>{t("crash.reload")}</button>
      </div>
    </section>
  );
}

/** One broken widget must not blank the whole dashboard: the page shows a message and a retry, the shell stays alive. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error("[dashboard] page crashed", error, info.componentStack); reportError(error, "boundary"); }
  render() {
    return this.state.error ? <Crash error={this.state.error} onRetry={() => this.setState({ error: null })} /> : this.props.children;
  }
}
