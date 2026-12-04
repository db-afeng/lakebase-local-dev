/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Set by the Dockerfile to `docker`; unset for `npm run build` outside Docker. */
  readonly VITE_FRONTEND_RUNTIME?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
