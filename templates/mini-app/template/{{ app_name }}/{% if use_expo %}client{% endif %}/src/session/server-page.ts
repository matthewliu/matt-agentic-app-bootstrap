/**
 * A path the backend serves, not a screen of this app. The router cannot open
 * it, so the web loads it as a full page. Example: `/auth/mobile/authorize`,
 * where a browser that signed in confirms sign-in for the phone app.
 */
export function isServerPath(path: string): boolean {
  return path.startsWith("/auth/");
}

/** Web only: load a server path as a full page, in place of this one. */
export function openServerPage(path: string): void {
  window.location.replace(path);
}
