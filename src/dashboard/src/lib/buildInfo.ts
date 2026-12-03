/** What is installed: shown on the Settings and System status pages, and sent with every error report. */
export const buildInfo = {
  version: typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "dev",
  time: typeof __BUILD_TIME__ === "string" ? __BUILD_TIME__ : "",
  commit: typeof __GIT_SHA__ === "string" ? __GIT_SHA__ : "dev",
};
