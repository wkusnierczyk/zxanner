import { useEffect, type ComponentType } from "react";
import { api } from "./api/client";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ErrorNotice } from "./components/ErrorNotice";
import { useLoaded, useRoute } from "./lib/hooks";
import { JobsProvider } from "./lib/jobs";
import { ColoursView } from "./views/ColoursView";
import { DocumentsView } from "./views/DocumentsView";
import { LogView } from "./views/LogView";
import { PresetsView } from "./views/PresetsView";
import { ScanView } from "./views/ScanView";

type View = { path: string; title: string; view: ComponentType };

const VIEWS: [View, ...View[]] = [
  { path: "scan", title: "Scan", view: ScanView },
  { path: "documents", title: "Documents", view: DocumentsView },
  { path: "presets", title: "Presets", view: PresetsView },
  { path: "colours", title: "Colours", view: ColoursView },
  { path: "log", title: "Log", view: LogView },
];

export function App() {
  const [path = "scan"] = useRoute();
  const health = useLoaded("health", api.health);
  const { error, reload } = health;
  useEffect(() => {
    if (!error) return;
    const again = setTimeout(reload, 3000);
    return () => clearTimeout(again);
  }, [error, reload]);

  const current = VIEWS.find((view) => view.path === path) ?? VIEWS[0];
  const View = current.view;
  return (
    <JobsProvider>
      <header>
        <a className="brand" href="#/scan">
          <img src="/icon.svg" alt="" width="28" height="28" />
          zxanner
        </a>
        <nav aria-label="Main">
          {VIEWS.map(({ path: target, title }) => (
            <a
              key={target}
              href={`#/${target}`}
              aria-current={target === current.path ? "page" : undefined}
            >
              {title}
            </a>
          ))}
        </nav>
      </header>
      <main>
        {health.data ? (
          <ErrorBoundary key={current.path}>
            <View />
          </ErrorBoundary>
        ) : error ? (
          <ErrorNotice error={error} />
        ) : null}
      </main>
      <footer>{health.data ? `zxanner ${health.data.version}` : null}</footer>
    </JobsProvider>
  );
}
