/** iOS and Android send no page views (src/analytics/page-view.ts). */

import { trackPageView } from "@/analytics/page-view";

it("makes no request", async () => {
  globalThis.fetch = jest.fn() as typeof fetch;

  await trackPageView("/home");

  expect(globalThis.fetch).not.toHaveBeenCalled();
});
