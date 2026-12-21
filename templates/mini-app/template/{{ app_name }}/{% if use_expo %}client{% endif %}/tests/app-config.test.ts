/**
 * The generated app IDs pass the client's own sign-in checks. The check also
 * accepts a later part that starts with a digit (`com.example.123-notes`).
 */

import { readClientConfig, SCHEME_PATTERN } from "@/session/native-flow";

const appJson = require("../app.json") as { expo: { scheme: string; ios: { bundleIdentifier: string } } };

it("accepts this app's scheme and builds its callback", () => {
  const { scheme } = appJson.expo;
  expect(scheme).toBe(appJson.expo.ios.bundleIdentifier);
  expect(readClientConfig("https://app.example.com", scheme, false).redirectUri).toBe(`${scheme}://oauth/callback`);
});

it.each(["com.example.123-notes", "com.example.demo-app", "com.example.a1"])("accepts the scheme %s", (scheme) => {
  expect(SCHEME_PATTERN.test(scheme)).toBe(true);
});

it.each(["123.example.app", "com.example", "com..app", "com.example.-app", "Com.example.app"])(
  "refuses the scheme %s",
  (scheme) => {
    expect(SCHEME_PATTERN.test(scheme)).toBe(false);
  },
);
