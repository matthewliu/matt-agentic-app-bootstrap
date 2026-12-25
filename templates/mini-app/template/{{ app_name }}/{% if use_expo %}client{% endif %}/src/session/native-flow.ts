/**
 * Native sign-in steps that hold no device state, so tests can run them.
 *
 * The flow (RFC 8252 with PKCE):
 * 1. Open `<origin>/auth/mobile/authorize` in the system browser with a PKCE
 *    challenge and a random `state`.
 * 2. The person signs in with Google and confirms on the app's page.
 * 3. The backend redirects to `<scheme>://oauth/callback?code=...&state=...`.
 * 4. The app checks the return URL and the `state`, then sends the code and
 *    the PKCE verifier to `POST /auth/mobile/token` for a bearer credential.
 */

import { SignInError, type SignInGrant } from "./types";

export type ClientConfig = { origin: string; redirectUri: string };

/** The app's reverse-domain URL scheme. `app/auth/mobile.py` uses the same rule. */
export const SCHEME_PATTERN = /^[a-z][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*){2,}$/;

/** The longest native session the backend issues (30 days), in seconds. */
export const MAX_SESSION_SECONDS = 30 * 24 * 60 * 60;

export function readClientConfig(
  apiUrl: string | undefined,
  scheme: string | string[] | undefined,
  allowLocalHttp: boolean,
): ClientConfig {
  // Accept only a root origin: no path, query, fragment, or user info.
  if (!apiUrl || !/^https?:\/\/[^\s@/?#\\\x00-\x1f\x7f]+\/?$/.test(apiUrl)) {
    throw new SignInError("not_configured", "Set EXPO_PUBLIC_API_URL to the app's API origin.");
  }
  const url = new URL(apiUrl);
  const loopback = ["localhost", "127.0.0.1"].includes(url.hostname);
  if (url.protocol !== "https:" && !(allowLocalHttp && loopback)) {
    throw new SignInError("not_configured", "Use an HTTPS API URL. HTTP works only for local development.");
  }
  // The first part starts with a letter (a URI scheme rule). Later parts may
  // start with a digit, as in `com.example.123-notes`. New app names start with
  // a letter, but an app ID edited by hand may not.
  if (typeof scheme !== "string" || !SCHEME_PATTERN.test(scheme)) {
    throw new SignInError("not_configured", "Set a reverse-domain scheme with three or more parts in app.json, such as com.acme.notes.");
  }
  return { origin: url.origin, redirectUri: `${scheme}://oauth/callback` };
}

export function isMobileToken(value: unknown): value is string {
  return typeof value === "string" && /^mbl1\.[A-Za-z0-9_-]{43}$/.test(value);
}

/** A one-time code from the backend: 32 random bytes in base64url. */
export function isSignInCode(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{43}$/.test(value);
}

type BrowserResult = { type: string; url?: string };

export type SignInSteps = {
  config: ClientConfig;
  /** A new random URL-safe secret for each call. */
  secret: () => Promise<string>;
  /** The S256 PKCE challenge for a verifier. */
  challenge: (verifier: string) => Promise<string>;
  openBrowser: (url: string, redirectUri: string) => Promise<BrowserResult>;
  /** Exchange the code; resolves to the bearer credential. */
  exchange: (code: string, verifier: string) => Promise<string>;
};

/** Resolves to the credential, or to null when the person cancels. */
export async function runSignIn(steps: SignInSteps): Promise<string | null> {
  const verifier = await steps.secret();
  const state = await steps.secret();
  const params = new URLSearchParams({ code_challenge: await steps.challenge(verifier), state });
  const returnPrefix = `${steps.config.redirectUri}?`;
  const result = await steps.openBrowser(
    `${steps.config.origin}/auth/mobile/authorize?${params}`,
    steps.config.redirectUri,
  );

  if (result.type === "cancel" || result.type === "dismiss") return null;
  if (result.type !== "success" || !result.url?.startsWith(returnPrefix) || result.url.includes("#")) {
    throw new SignInError("bad_response", "The browser did not return to this app.");
  }
  const response = new URLSearchParams(result.url.slice(returnPrefix.length));
  const states = response.getAll("state");
  const codes = response.getAll("code");
  const code = codes[0];
  if (states.length !== 1 || states[0] !== state || codes.length !== 1 ||
      !isSignInCode(code)) {
    throw new SignInError("bad_response", "The sign-in response did not match this attempt.");
  }
  return steps.exchange(code, verifier);
}

/**
 * Sign in with a code from `grant` instead of the browser. Resolves to the
 * credential, or to null when the person cancels. PKCE still applies: the code
 * works only with the verifier that this call made.
 */
export async function runGrant(
  steps: Pick<SignInSteps, "secret" | "challenge" | "exchange">,
  grant: SignInGrant,
): Promise<string | null> {
  const verifier = await steps.secret();
  const code = await grant(await steps.challenge(verifier));
  if (code === null) return null;
  if (!isSignInCode(code)) throw new SignInError("bad_response", "The server did not issue a sign-in code.");
  return steps.exchange(code, verifier);
}

/** Check the `POST /auth/mobile/token` body and return the credential. */
export function readTokenResponse(value: unknown): string {
  const body = value as { access_token?: unknown; token_type?: unknown; expires_in?: unknown } | null;
  if (!body || body.token_type !== "bearer" || !isMobileToken(body.access_token) ||
      typeof body.expires_in !== "number" || !Number.isSafeInteger(body.expires_in) ||
      body.expires_in < 1 || body.expires_in > MAX_SESSION_SECONDS) {
    throw new SignInError("exchange_failed", "The server did not issue a valid sign-in.");
  }
  return body.access_token;
}

/** Base64url without padding, as PKCE needs. */
export function base64Url(base64: string): string {
  return base64.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
