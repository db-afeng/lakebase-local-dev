import { Database } from 'lucide-react';
import type { Runtime, RuntimeLocation } from '@/lib/api';

/** Where this frontend bundle was built and run. Vite dev is `local`; the Docker image sets VITE_FRONTEND_RUNTIME. */
export const frontendRuntime: RuntimeLocation = import.meta.env.DEV
  ? 'local'
  : import.meta.env.VITE_FRONTEND_RUNTIME === 'docker'
    ? 'docker'
    : 'production';

const LOCATION_LABEL: Record<RuntimeLocation, string> = {
  docker: 'Docker',
  local: 'Local',
  production: 'Production',
};

export function databaseLabel(runtime: Runtime['database']): string {
  switch (runtime.location) {
    case 'lakebase':
      return `Lakebase · ${runtime.project ?? '?'}/${runtime.branch ?? '?'}`;
    case 'local-pglite':
      return 'Local PGlite';
    default:
      return 'Local Docker';
  }
}

export function RuntimeChips({ runtime }: { runtime: Runtime | null }) {
  const frontendValue = LOCATION_LABEL[frontendRuntime];
  const backendValue = runtime ? LOCATION_LABEL[runtime.backend] ?? runtime.backend : 'Unavailable';
  const databaseValue = runtime ? databaseLabel(runtime.database) : 'Unavailable';
  const lakebase = runtime?.database.location === 'lakebase';

  return (
    <div className="hidden lg:flex items-center gap-1.5 text-xs" aria-label="Runtime locations">
      <span className="rounded-full border px-2 py-0.5 text-muted-foreground" title={`Frontend: ${frontendValue}`}>
        Frontend <strong className="font-semibold text-foreground">{frontendValue}</strong>
      </span>
      <span className="rounded-full border px-2 py-0.5 text-muted-foreground" title={`Backend: ${backendValue}`}>
        Backend <strong className="font-semibold text-foreground">{backendValue}</strong>
      </span>
      <span
        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 ${
          lakebase ? 'border-primary text-primary' : 'border-amber-500 text-amber-700 dark:text-amber-300'
        }`}
        title={`Database: ${databaseValue}`}
        aria-label={`Database: ${databaseValue}`}
      >
        <Database className="h-3 w-3" />
        <strong className="font-semibold">{databaseValue}</strong>
      </span>
    </div>
  );
}
