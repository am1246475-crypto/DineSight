import { DashboardProvider } from "./app/dashboard";
import { Shell } from "./app/Shell";
import { I18nProvider } from "./i18n";

export default function App() {
  return (
    <I18nProvider>
      <DashboardProvider>
        <Shell />
      </DashboardProvider>
    </I18nProvider>
  );
}
