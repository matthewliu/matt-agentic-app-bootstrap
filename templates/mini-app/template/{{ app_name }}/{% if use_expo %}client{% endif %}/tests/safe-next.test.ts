import { HOME_PATH, isAppPath, safeNextPath } from "@/session/types";

describe("isAppPath", () => {
  it.each(["/api/items", "/api/items/abc?skip=20", "/auth/mobile/session"])("accepts %s", (path) => {
    expect(isAppPath(path)).toBe(true);
  });

  it.each([
    "",
    "api/items",
    "@evil.example/api",
    "//evil.example/api",
    "/\\evil.example",
    "https://evil.example/api",
    "/api/items x",
    "/api/items\n",
    `/${"a".repeat(2048)}`,
  ])("refuses %p", (path) => {
    expect(isAppPath(path)).toBe(false);
  });
});

describe("safeNextPath", () => {
  it.each(["/home", "/items/42?tab=notes", "/a/b#section"])("keeps the same-app path %s", (path) => {
    expect(safeNextPath(path)).toBe(path);
  });

  it.each([
    undefined,
    null,
    "",
    "home",
    "//evil.example",
    "/\\evil.example",
    "https://evil.example/home",
    "javascript:alert(1)",
    "/home\nSet-Cookie: x=1",
    "/home\u0000",
    `/${"a".repeat(600)}`,
  ])("falls back to /home for %p", (path) => {
    expect(safeNextPath(path)).toBe(HOME_PATH);
  });
});
