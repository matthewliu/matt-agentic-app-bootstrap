/**
 * @jest-environment jsdom
 *
 * Web page views (src/analytics/page-view.web.ts): nothing goes to Umami
 * unless the backend turns analytics on, only static labels are sent, and
 * Do Not Track and Global Privacy Control turn page views off.
 */

import { resetAnalyticsForTests, trackPageView, type PageLabel } from "@/analytics/page-view";

type Call = { url: string; init: RequestInit };
let calls: Call[];

const CONFIG = { website_id: "site-1", send_url: "https://umami.example.com/api/send" };

function respond(status: number, body?: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: async () => body,
  } as Response);
}

function mockFetch(handler: (url: string) => Promise<Response>) {
  globalThis.fetch = jest.fn((url: RequestInfo | URL, init: RequestInit = {}) => {
    calls.push({ url: String(url), init });
    return handler(String(url));
  }) as typeof fetch;
}

function setNavigator(name: "doNotTrack" | "globalPrivacyControl", value: unknown) {
  Object.defineProperty(navigator, name, { value, configurable: true });
}

beforeEach(() => {
  calls = [];
  resetAnalyticsForTests();
  setNavigator("doNotTrack", null);
  setNavigator("globalPrivacyControl", undefined);
});

it.each([
  ["an empty config", () => respond(200, {})],
  ["a 404 config", () => respond(404)],
  ["an unreachable backend", () => Promise.reject(new TypeError("offline"))],
])("sends nothing to Umami with %s", async (_name, config) => {
  mockFetch((url) => (url === "/api/analytics/config" ? config() : respond(200)));

  await trackPageView("/");

  expect(calls.map((call) => call.url)).toEqual(["/api/analytics/config"]);
  expect(calls[0]?.init.credentials).toBe("omit");
});

it.each<PageLabel>(["/", "/login", "/home"])("sends the static label %s with no cookies and no referrer", async (label) => {
  mockFetch((url) => (url === "/api/analytics/config" ? respond(200, CONFIG) : respond(200)));

  await trackPageView(label);

  const sent = calls.find((call) => call.url === CONFIG.send_url);
  expect(sent?.init.method).toBe("POST");
  expect(sent?.init.credentials).toBe("omit");
  expect(sent?.init.referrerPolicy).toBe("no-referrer");
  expect(JSON.parse(String(sent?.init.body)).payload).toEqual({
    website: CONFIG.website_id,
    hostname: window.location.hostname,
    url: label,
  });
});

it("asks the backend for the config once", async () => {
  mockFetch((url) => (url === "/api/analytics/config" ? respond(200, CONFIG) : respond(200)));

  await trackPageView("/");
  await trackPageView("/login");

  expect(calls.filter((call) => call.url === "/api/analytics/config")).toHaveLength(1);
  expect(calls.filter((call) => call.url === CONFIG.send_url)).toHaveLength(2);
});

it.each([
  ["Do Not Track", "doNotTrack", "1"],
  ["Global Privacy Control", "globalPrivacyControl", true],
] as const)("%s turns page views off before any request", async (_name, setting, value) => {
  setNavigator(setting, value);
  mockFetch(() => respond(200, CONFIG));

  await trackPageView("/");

  expect(calls).toEqual([]);
});

it("ignores a blocked tracker", async () => {
  mockFetch((url) => (url === "/api/analytics/config" ? respond(200, CONFIG) : Promise.reject(new TypeError("blocked"))));

  await expect(trackPageView("/")).resolves.toBeUndefined();
});
