/** iOS and Android send no page views. See `page-view.web.ts`. */

export type PageLabel = "/" | "/login" | "/home";

export function resetAnalyticsForTests() {}

export async function trackPageView(_page: PageLabel): Promise<void> {}

export function usePageView(_page: PageLabel) {}
