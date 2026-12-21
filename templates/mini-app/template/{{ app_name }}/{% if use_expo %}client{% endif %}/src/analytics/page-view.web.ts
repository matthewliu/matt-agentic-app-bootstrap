/**
 * Web page views for self-hosted Umami. iOS and Android send none.
 *
 * - The backend says whether analytics is on (`/api/analytics/config`).
 *   When it returns nothing, no request goes to Umami.
 * - Do Not Track and Global Privacy Control turn page views off.
 * - Labels are static. Never send a path with an item ID or user data.
 * - Requests send no cookies and no referrer. A blocked tracker never
 *   affects the app.
 */

import { useEffect, useRef } from "react";

export type PageLabel = "/" | "/login" | "/home";

type AnalyticsConfig = { website_id: string; send_url: string };

let configRequest: Promise<AnalyticsConfig | null> | undefined;

/** Tests reset the cached config between cases. */
export function resetAnalyticsForTests() {
  configRequest = undefined;
}

function optedOut(): boolean {
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean };
  return nav.doNotTrack === "1" || nav.globalPrivacyControl === true;
}

export async function trackPageView(page: PageLabel): Promise<void> {
  if (optedOut()) return;

  configRequest ??= fetch("/api/analytics/config", { credentials: "omit", referrerPolicy: "no-referrer" })
    .then((response) => (response.ok ? response.json() : null))
    .catch(() => null);

  const config = await configRequest;
  if (!config?.website_id || !config.send_url) return;

  await fetch(config.send_url, {
    method: "POST",
    credentials: "omit",
    referrerPolicy: "no-referrer",
    redirect: "error",
    keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      type: "event",
      payload: { website: config.website_id, hostname: window.location.hostname, url: page },
    }),
  }).catch(() => {
    // A blocked tracker must not affect the app.
  });
}

export function usePageView(page: PageLabel) {
  const tracked = useRef(false);
  useEffect(() => {
    if (tracked.current) return;
    tracked.current = true;
    void trackPageView(page);
  }, [page]);
}
