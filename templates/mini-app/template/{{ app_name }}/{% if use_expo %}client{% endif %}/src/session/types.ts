/**
 * The sign-in interface every screen uses, on every platform.
 *
 * Screens call `useSession()` and never check the platform. The web adapter
 * (`provider.web.tsx`) uses the backend session cookie. The native adapter
 * (`provider.tsx`) uses a bearer credential kept in the device secure store.
 */

export type SessionStatus =
  | "loading"
  | "signed_out"
  | "signed_in"
  /** Google sign-in worked, but the email is not on the app's allowlist. */
  | "not_allowed"
  /** The backend returns 503: the operator has not set up Google sign-in. */
  | "not_configured"
  /** A network or server failure. `refresh()` tries again. */
  | "error";

export type SubjectKind = "google" | "customer";

/** The `subject_kind` of a session response, or undefined if it is missing or unknown. */
export function subjectKindOf(value: unknown): SubjectKind | undefined {
  return value === "google" || value === "customer" ? value : undefined;
}

/**
 * The 503 `detail` when the app's customer check failed for a moment. Every
 * other 503 from the session routes means sign-in is not set up.
 */
export const CUSTOMER_CHECK_UNAVAILABLE = "customer_check_unavailable";

export type Session = {
  status: SessionStatus;
  email?: string;
  /**
   * The signed-in account's stable, opaque id. It is `user_id` from GET
   * /auth/session on the web and from GET /auth/mobile/session on iOS and
   * Android, which both return the session subject (`google:<subject>` for
   * Google sign-in). Set while `status` is `signed_in`, otherwise undefined.
   * Use it to keep per-account state apart. It is not a credential.
   */
  userId?: string;
  /**
   * The kind of account: `"google"` for the app's own Google accounts,
   * `"customer"` for a customer account (`customer:<id>`). It is
   * `subject_kind` from the same session response as `userId`. Key
   * per-account state on both. A customer account never acts as the
   * operator. Set while `status` is `signed_in`, otherwise undefined.
   */
  subjectKind?: SubjectKind;
  /**
   * Start Google sign-in, then go to `next` (a same-app path). The web
   * navigates away. Native resolves after the sign-in. A cancel resolves and
   * leaves `status` at `signed_out`. A failure throws `SignInError`.
   */
  signIn: (next?: string) => Promise<void>;
  /**
   * iOS and Android: sign in with a one-time code that an app route issued,
   * for a sign-in that needs no browser, such as the system's Apple button.
   *
   * `grant` gets a new PKCE challenge. It sends the challenge with its proof
   * to the app's route, which checks the proof and calls `issue_code`
   * (`app/auth/mobile.py`). It returns that code, or null when the person
   * cancels. The verifier never leaves this provider, which exchanges the
   * code as `signIn` does. An error from `grant` passes through unchanged.
   *
   * The web has no device credential, so there it always throws `SignInError`.
   */
  signInWithGrant: (grant: SignInGrant, next?: string) => Promise<void>;
  /** Resolves true when the backend ended the session. */
  signOut: () => Promise<boolean>;
  /** Ask the backend again who is signed in. */
  refresh: () => Promise<void>;
  /** Call this app's API as the signed-in person. Throws `ApiError`. */
  apiFetch: <T = unknown>(path: string, init?: ApiRequest) => Promise<T>;
  /**
   * Call this app's API as the signed-in person and read the reply as it
   * arrives, for example a chat answer. It has the same path and credential
   * rules as `apiFetch`.
   *
   * - A reply that is not 2xx throws `ApiError`, as in `apiFetch`.
   * - A 2xx reply whose `Content-Type` is not `init.accept` throws
   *   `ApiError(status, "unexpected_content_type")` before any text.
   * - Otherwise it resolves to UTF-8 text chunks in arrival order. Chunk
   *   boundaries are arbitrary: split lines or events yourself.
   * - Leaving the `for await` loop early cancels the stream. Abort
   *   `init.signal` to stop the request or the stream at any time.
   * - On iOS and Android, the time limit covers only the wait for the reply
   *   headers, not the stream.
   */
  apiStream: (path: string, init?: ApiStreamRequest) => Promise<AsyncIterable<string>>;
};

/** Trade a proof and a PKCE challenge for a one-time code. Null means that the person cancelled. */
export type SignInGrant = (codeChallenge: string) => Promise<string | null>;

export type ApiRequest = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** Sent as JSON. */
  body?: unknown;
  signal?: AbortSignal;
};

export type ApiStreamRequest = ApiRequest & {
  /** Sent as `Accept`; the reply's media type must match. Default `text/event-stream`. */
  accept?: string;
};

export type SignInErrorCode =
  | "not_configured" // the app's API URL or scheme is missing or unsafe
  | "bad_response" // the browser did not return to this app as expected
  | "exchange_failed" // the server refused the code
  | "unreachable"; // the app server could not be reached

export class SignInError extends Error {
  readonly code: SignInErrorCode;

  constructor(code: SignInErrorCode, message: string) {
    super(message);
    this.name = "SignInError";
    this.code = code;
  }
}

export class ApiError extends Error {
  readonly status: number;
  /** The backend `detail` code, when it sends one. */
  readonly detail?: string;

  constructor(status: number, detail?: string) {
    super(`Request failed (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export const HOME_PATH = "/home";

/**
 * True for a path on this app's API, such as `/api/me` or `/api/notes?skip=20`.
 * `apiFetch` refuses anything else before it adds a credential, so a
 * bearer or CSRF token never goes to another host (`//host`, `@host`,
 * `https://...`).
 */
export function isAppPath(path: string): boolean {
  return path.length <= 2048 && /^\/(?![/\\])[^\s\\]*$/.test(path);
}

/**
 * Accept only a path inside this app. Anything else, such as `//host`,
 * `https://...`, or a backslash trick, becomes `/home`.
 */
export function safeNextPath(next: string | null | undefined): string {
  if (typeof next !== "string" || next.length > 512) return HOME_PATH;
  if (!next.startsWith("/") || next.startsWith("//")) return HOME_PATH;
  if (/[\\\u0000-\u001f\u007f]/.test(next)) return HOME_PATH;
  return next;
}
