/**
 * WCAG 2.2 AA checks on the exported web build, at 1440 px and 390 px.
 *
 * axe finds the rules a machine can check (contrast, names, landmarks). The
 * other tests check what axe cannot: page titles after direct loads and after
 * client navigation, the skip link, and keyboard focus.
 *
 * The backend is not running. Each test answers `/auth/session` and
 * `/api/me` in the browser, so the signed-in page renders with fixed data.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { rgbChannels } from "../src/design/names";
import { tokens } from "../src/design/tokens";

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function signedIn(page: Page) {
  await page.route("**/auth/session", (route) =>
    route.fulfill({ json: { user_id: "google:1", email: "person@example.com", csrf_token: "t" } }),
  );
  await page.route("**/api/me", (route) =>
    route.fulfill({
      json: { user_id: "google:1", timezone: "UTC", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" },
    }),
  );
}

async function signedOut(page: Page) {
  await page.route("**/auth/session", (route) => route.fulfill({ status: 401, json: { detail: "x" } }));
}

async function expectNoViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} appearance`, () => {
    test.use({ colorScheme: scheme });

    test("landing page", async ({ page }) => {
      await signedOut(page);
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      // "System" follows the browser: the page uses this scheme's canvas token.
      const canvas = `rgb(${rgbChannels(tokens[scheme].canvas).split(" ").join(", ")})`;
      await expect(page.locator("#main").locator("xpath=ancestor::*[contains(@class,'bg-canvas')][1]"))
        .toHaveCSS("background-color", canvas);
      await expectNoViolations(page);
    });

    test("sign-in page", async ({ page }) => {
      await signedOut(page);
      await page.goto("/login");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expectNoViolations(page);
    });

    test("signed-in home", async ({ page }) => {
      await signedIn(page);
      await page.goto("/home");
      await expect(page.getByText("Signed in as person@example.com")).toBeVisible();
      await expectNoViolations(page);
    });

    test("signed-in page when the server cannot be reached", async ({ page }) => {
      await page.route("**/auth/session", (route) => route.fulfill({ status: 502, body: "" }));
      await page.goto("/home");
      await expect(page.getByRole("alert")).toBeVisible();
      await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
      await expectNoViolations(page);
    });

    test("not-found page", async ({ page }) => {
      await signedOut(page);
      const response = await page.goto("/no-such-page");
      expect(response?.status()).toBe(404);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expectNoViolations(page);
    });
  });
}

test.describe("page titles", () => {
  test("every page has its own title on a direct load", async ({ page }) => {
    await signedIn(page);
    const titles = new Set<string>();
    for (const path of ["/", "/home", "/no-such-page"]) {
      await page.goto(path);
      await expect(page).toHaveTitle(/\S/);
      titles.add(await page.title());
    }
    expect(titles.size).toBe(3);
  });

  test("the title changes on client navigation", async ({ page }) => {
    await signedIn(page);
    await page.goto("/");
    const landing = await page.title();
    await page.getByRole("link", { name: "Open the app" }).click();
    await expect(page).toHaveURL(/\/home$/);
    await expect(page.getByText("Signed in as person@example.com")).toBeVisible();
    await expect(page).toHaveTitle(/^Home · /);
    expect(await page.title()).not.toBe(landing);
  });

  test("the exported signed-in page is noindex and shows no user data", async ({ request }) => {
    const html = await (await request.get("/home")).text();
    expect(html).toMatch(/<meta name="robots" content="noindex/);
    expect(html).not.toContain("@example.com");
  });
});

test.describe("timezone sync", () => {
  test.use({ timezoneId: "Europe/Paris" });

  test("the signed-in home sends the browser timezone to GET /api/me", async ({ page }) => {
    await page.route("**/auth/session", (route) =>
      route.fulfill({ json: { user_id: "google:1", email: "person@example.com", csrf_token: "t" } }),
    );
    const sent: { method: string; timezone: string | null }[] = [];
    // Register the route before the page loads, so the first request cannot miss it.
    await page.route("**/api/me", (route) => {
      sent.push({ method: route.request().method(), timezone: route.request().headers()["x-timezone"] ?? null });
      return route.fulfill({
        json: { user_id: "google:1", timezone: "UTC", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" },
      });
    });
    await page.goto("/home");
    await page.waitForLoadState("networkidle");
    // One GET on load, with the browser timezone.
    expect(sent).toEqual([{ method: "GET", timezone: "Europe/Paris" }]);
  });
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("transitions are off when the system asks for reduced motion", async ({ page }) => {
    await signedOut(page);
    await page.goto("/");
    const button = page.getByRole("link", { name: "Open the app" });
    const duration = await button.evaluate((node) => getComputedStyle(node).transitionDuration);
    expect(Number.parseFloat(duration)).toBeLessThan(0.001);
  });
});

test.describe("keyboard", () => {
  test("the first Tab reaches the skip link, which moves focus to main", async ({ page, browserName }) => {
    test.skip(browserName !== "chromium", "Tab order differs in WebKit by default");
    await signedOut(page);
    await page.goto("/");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: /skip to main content/i });
    await expect(skip).toBeFocused();
    await expect(skip).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(page.locator("#main")).toBeFocused();
  });

  test("the appearance choice works from the keyboard", async ({ page }) => {
    await signedOut(page);
    await page.goto("/");
    const group = page.getByRole("group", { name: "Appearance" });
    await expect(group.getByRole("radio")).toHaveCount(3);
    // Tab until focus is inside the group.
    for (let step = 0; step < 6; step += 1) {
      await page.keyboard.press("Tab");
      if (await group.evaluate((node) => node.contains(document.activeElement))) break;
    }
    const system = group.getByRole("radio", { name: "System" });
    await expect(system).toBeFocused();
    await expect(system).toBeChecked();
    // The radio pattern: each arrow key moves focus and selects.
    await page.keyboard.press("ArrowRight");
    await expect(group.getByRole("radio", { name: "Light" })).toBeChecked();
    await page.keyboard.press("ArrowRight");
    const dark = group.getByRole("radio", { name: "Dark" });
    await expect(dark).toBeFocused();
    await expect(dark).toBeChecked();
    await expect(page.locator("html")).toHaveClass(/dark/);
    // The choice is kept after a reload.
    await page.reload();
    await expect(page.getByRole("radio", { name: "Dark" })).toBeChecked();
    await expect(page.locator("html")).toHaveClass(/dark/);
  });

  test("signed-in controls are reachable and show a focus ring", async ({ page }) => {
    await signedIn(page);
    await page.goto("/home");
    await expect(page.getByText("Signed in as person@example.com")).toBeVisible();
    await expectFocusChange(page, page.getByRole("button", { name: "Sign out" }));
  });

  test("the exported 404 page has a title without JavaScript", async ({ request }) => {
    const html = await (await request.get("/no-such-page")).text();
    expect(html).toContain("<title>Page not found</title>");
  });

  test("links and the sign-in button show a focus change from the keyboard", async ({ page }) => {
    await signedOut(page);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    for (const control of [
      page.getByRole("banner").getByRole("link"),
      page.getByRole("main").getByRole("link"),
    ]) {
      await expectFocusChange(page, control);
    }

    await page.goto("/login");
    await expectFocusChange(page, page.getByRole("button", { name: "Sign in with Google" }));

    await page.goto("/no-such-page");
    await expectFocusChange(page, page.getByRole("main").getByRole("link"));
  });
});

/** Outline and box shadow: the two ways a focus indicator shows. */
function focusStyle(control: ReturnType<Page["locator"]>): Promise<string> {
  return control.evaluate((node) => {
    const computed = getComputedStyle(node);
    return `${computed.outlineStyle} ${computed.outlineWidth} ${computed.outlineColor} | ${computed.boxShadow}`;
  });
}

/** Press Tab until `control` has focus, then check that its look changed. */
async function expectFocusChange(page: Page, control: ReturnType<Page["locator"]>) {
  const before = await focusStyle(control);
  for (let presses = 0; presses < 12; presses += 1) {
    await page.keyboard.press("Tab");
    if (await control.evaluate((node) => node === document.activeElement)) {
      expect(await focusStyle(control)).not.toBe(before);
      return;
    }
  }
  throw new Error("Tab did not reach the control.");
}
