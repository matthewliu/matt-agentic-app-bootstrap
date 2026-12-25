/**
 * Native (iOS and Android) session: a bearer credential from the backend's
 * native sign-in, kept only in the device secure store.
 *
 * - Sign-in opens the backend Google flow in the system browser with PKCE.
 *   See `native-flow.ts`.
 * - The credential works only on API routes that admit the native app. The
 *   backend checks the allowlist on every request.
 * - The session lasts 30 days after the last use, and at most 90 days after
 *   sign-in. When the app opens or comes back to the front, it asks
 *   `GET /auth/mobile/session`, so a session that another request extended
 *   stays signed in, and an ended session signs out.
 */

import Constants from "expo-constants";
import * as Crypto from "expo-crypto";
import { fetch as expoFetch } from "expo/fetch";
import { router } from "expo-router";
import * as WebBrowser from "expo-web-browser";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { AppState } from "react-native";

import { SessionContext } from "./context";
import { base64Url, readClientConfig, readTokenResponse, runGrant, runSignIn, type ClientConfig } from "./native-flow";
import { clearStoredSession, readStoredSession, writeStoredSession } from "./native-store";
import { DEFAULT_STREAM_ACCEPT, streamText } from "./stream";
import {
  ApiError,
  CUSTOMER_CHECK_UNAVAILABLE,
  isAppPath,
  safeNextPath,
  SignInError,
  subjectKindOf,
  type ApiRequest,
  type ApiStreamRequest,
  type Session,
  type SessionStatus,
  type SignInGrant,
  type SubjectKind,
} from "./types";

const REQUEST_TIMEOUT_MS = 15_000;

function loadConfig(): { config: ClientConfig | null; error: SignInError | null } {
  try {
    const config = readClientConfig(
      process.env.EXPO_PUBLIC_API_URL,
      Constants.expoConfig?.scheme,
      __DEV__ && process.env.EXPO_PUBLIC_ALLOW_LOCAL_HTTP === "1",
    );
    return { config, error: null };
  } catch (error) {
    return {
      config: null,
      error: error instanceof SignInError ? error : new SignInError("not_configured", "Check the app configuration."),
    };
  }
}

async function randomSecret(): Promise<string> {
  const bytes = await Crypto.getRandomBytesAsync(32);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await Crypto.digestStringAsync(Crypto.CryptoDigestAlgorithm.SHA256, verifier, {
    encoding: Crypto.CryptoEncoding.BASE64,
  });
  return base64Url(digest);
}

async function detailOf(response: Response): Promise<string | undefined> {
  try {
    const body = await response.json();
    return typeof body?.detail === "string" ? body.detail : undefined;
  } catch {
    return undefined;
  }
}

/**
 * fetch with a timeout and no cookies.
 *
 * React Native's fetch ignores `redirect: "error"` and follows a redirect.
 * The app calls only its own origin, so a redirect can come only from that
 * server. A reply that ended on another origin is refused here, so its body
 * is never used.
 */
async function send(url: string, init: RequestInit, signal?: AbortSignal): Promise<Response> {
  const controller = new AbortController();
  const stop = () => controller.abort();
  if (signal?.aborted) stop();
  else signal?.addEventListener("abort", stop, { once: true });
  const timer = setTimeout(stop, REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, { ...init, redirect: "error", credentials: "omit", signal: controller.signal });
    if (response.url && new URL(response.url).origin !== new URL(url).origin) {
      throw new TypeError("The reply came from another origin.");
    }
    return response;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", stop);
  }
}

/**
 * Like `send`, for a streamed reply. React Native's fetch cannot stream a
 * body, so this uses `expo/fetch`. The time limit stops at the reply
 * headers. The caller's signal stays linked, so it also stops the stream.
 */
async function sendStream(url: string, init: RequestInit, signal?: AbortSignal): Promise<Response> {
  const controller = new AbortController();
  const stop = () => controller.abort();
  if (signal?.aborted) stop();
  else signal?.addEventListener("abort", stop, { once: true });
  const timer = setTimeout(stop, REQUEST_TIMEOUT_MS);
  try {
    const response = (await expoFetch(url, {
      method: init.method,
      headers: init.headers as Record<string, string>,
      body: init.body as string | undefined,
      redirect: "error",
      credentials: "omit",
      signal: controller.signal,
    })) as unknown as Response;
    if (response.url && new URL(response.url).origin !== new URL(url).origin) {
      void response.body?.cancel().catch(() => {});
      throw new TypeError("The reply came from another origin.");
    }
    return response;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Ask the server, without a credential, whether native sign-in is set up.
 * The session route checks the settings first (503), then the credential
 * (401). Offline counts as signed out: Sign in then reports the problem.
 */
async function signInReadiness(origin: string): Promise<SessionStatus> {
  try {
    const response = await send(`${origin}/auth/mobile/session`, { headers: { Accept: "application/json" } });
    return response.status === 503 ? "not_configured" : "signed_out";
  } catch {
    return "signed_out";
  }
}

/** End a credential on the server, ignoring failures. Used for a credential the app will not keep. */
function revokeQuietly(origin: string, token: string) {
  void send(`${origin}/auth/mobile/logout`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  }).catch(() => {});
}

type NativeState = {
  status: SessionStatus;
  email?: string;
  userId?: string;
  subjectKind?: SubjectKind;
};

export function SessionProvider({ children }: { children: ReactNode }) {
  const { config, error: configError } = useMemo(() => loadConfig(), []);
  const [state, setState] = useState<NativeState>({ status: config ? "loading" : "not_configured" });
  const tokenRef = useRef<string | null>(null);
  // Each sign-in and sign-out starts a new epoch. A reply that started in an
  // older epoch, or for another credential, is dropped: a slow session check
  // cannot undo a sign-out or end a newer session.
  const epochRef = useRef(0);
  // Counts sign-outs only. A sign-out while a sign-in waits for the browser
  // or the code exchange wins: that sign-in drops its new credential.
  const signOutsRef = useRef(0);
  // Secure-store writes and deletes run one after another, so an older
  // delete can never remove a newer credential. While a delete is pending,
  // refresh does not read the store: the session there is already ended.
  const storeQueueRef = useRef<Promise<void>>(Promise.resolve());
  const pendingClearsRef = useRef(0);

  const queueStore = useCallback((operation: () => Promise<void>) => {
    const next = storeQueueRef.current.then(operation, operation);
    storeQueueRef.current = next.catch(() => {});
    return next;
  }, []);

  const clearDevice = useCallback(async () => {
    pendingClearsRef.current += 1;
    try {
      await queueStore(clearStoredSession);
    } finally {
      pendingClearsRef.current -= 1;
    }
  }, [queueStore]);

  const isCurrent = useCallback(
    (epoch: number, token: string | null) => epoch === epochRef.current && tokenRef.current === token,
    [],
  );

  /** End the session that used `token`, unless a newer one replaced it. */
  const endIfCurrent = useCallback(
    async (epoch: number, token: string, status: SessionStatus) => {
      if (!isCurrent(epoch, token)) return;
      epochRef.current += 1;
      tokenRef.current = null;
      setState({ status });
      await clearDevice();
    },
    [isCurrent, clearDevice],
  );

  const refresh = useCallback(async () => {
    if (!config) return;
    const epoch = epochRef.current;
    let token = tokenRef.current;
    if (!token) {
      if (pendingClearsRef.current > 0) {
        setState({ status: "signed_out" });
        return;
      }
      const stored = await readStoredSession(config.origin).catch(() => null);
      if (epoch !== epochRef.current || tokenRef.current !== null || pendingClearsRef.current > 0) return;
      if (!stored) {
        // Nothing stored: show "not configured" before the person taps Sign in.
        const status = await signInReadiness(config.origin);
        if (epoch !== epochRef.current || tokenRef.current !== null || pendingClearsRef.current > 0) return;
        setState({ status });
        return;
      }
      token = stored.accessToken;
      tokenRef.current = token;
    }
    try {
      const response = await send(`${config.origin}/auth/mobile/session`, {
        headers: { Accept: "application/json", Authorization: `Bearer ${token}` },
      });
      if (response.status === 200) {
        const body = await response.json();
        if (!isCurrent(epoch, token)) return;
        setState({
          status: "signed_in",
          email: typeof body?.email === "string" ? body.email : undefined,
          userId: typeof body?.user_id === "string" ? body.user_id : undefined,
          subjectKind: subjectKindOf(body?.subject_kind),
        });
      } else if (response.status === 401) {
        await endIfCurrent(epoch, token, "signed_out");
      } else if (response.status === 403 && (await detailOf(response)) === "not_allowed") {
        await endIfCurrent(epoch, token, "not_allowed");
      } else {
        // A 503 is missing setup, except a failed customer check: that one is
        // temporary, so keep the credential and offer Try again.
        const notConfigured =
          response.status === 503 && (await detailOf(response)) !== CUSTOMER_CHECK_UNAVAILABLE;
        if (isCurrent(epoch, token)) setState({ status: notConfigured ? "not_configured" : "error" });
      }
    } catch {
      // Offline: keep the credential and try again when the app comes back.
      if (isCurrent(epoch, token)) setState({ status: "error" });
    }
  }, [config, endIfCurrent, isCurrent]);

  useEffect(() => {
    void refresh();
    const subscription = AppState.addEventListener("change", (next) => {
      if (next === "active") void refresh();
    });
    return () => subscription.remove();
  }, [refresh]);

  /** Exchange a one-time code for the credential. */
  const exchangeCode = useCallback(async (origin: string, code: string, verifier: string): Promise<string> => {
    let response: Response;
    try {
      response = await send(`${origin}/auth/mobile/token`, {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ code, code_verifier: verifier }),
      });
    } catch {
      throw new SignInError("unreachable", "Could not reach the app server.");
    }
    if (response.status === 503) {
      if ((await detailOf(response)) === CUSTOMER_CHECK_UNAVAILABLE) {
        // Temporary. The code is used up, so the person signs in again.
        throw new SignInError("unreachable", "The app server could not check this account.");
      }
      setState({ status: "not_configured" });
      throw new SignInError("not_configured", "Sign-in is not set up on the app server.");
    }
    if (!response.ok) throw new SignInError("exchange_failed", "The server refused this sign-in.");
    return readTokenResponse(await response.json().catch(() => null));
  }, []);

  /** Run one sign-in, keep its credential, and go to `next`. Every sign-in uses this. */
  const completeSignIn = useCallback(
    async (obtain: (config: ClientConfig) => Promise<string | null>, next?: string) => {
      if (!config) throw configError ?? new SignInError("not_configured", "Check the app configuration.");
      const signOutsAtStart = signOutsRef.current;
      const signedOutSinceStart = () => signOutsRef.current !== signOutsAtStart;
      const accessToken = await obtain(config);
      if (!accessToken) return; // The person cancelled.
      if (signedOutSinceStart()) {
        revokeQuietly(config.origin, accessToken);
        return;
      }
      // Save first: a credential the device could not keep is never used.
      try {
        await queueStore(() => writeStoredSession({ accessToken, origin: config.origin }));
      } catch {
        revokeQuietly(config.origin, accessToken);
        throw new SignInError("exchange_failed", "Could not save the sign-in on this device.");
      }
      if (signedOutSinceStart()) {
        // The sign-out queued its delete after this write, so the store is clear.
        revokeQuietly(config.origin, accessToken);
        return;
      }
      epochRef.current += 1;
      tokenRef.current = accessToken;
      await refresh();
      router.replace(safeNextPath(next) as never);
    },
    [config, configError, refresh, queueStore],
  );

  const signIn = useCallback(
    (next?: string) =>
      completeSignIn(
        (current) =>
          runSignIn({
            config: current,
            secret: randomSecret,
            challenge: pkceChallenge,
            openBrowser: (url, redirectUri) => WebBrowser.openAuthSessionAsync(url, redirectUri),
            exchange: (code, verifier) => exchangeCode(current.origin, code, verifier),
          }),
        next,
      ),
    [completeSignIn, exchangeCode],
  );

  const signInWithGrant = useCallback(
    (grant: SignInGrant, next?: string) =>
      completeSignIn(
        (current) =>
          runGrant(
            {
              secret: randomSecret,
              challenge: pkceChallenge,
              exchange: (code, verifier) => exchangeCode(current.origin, code, verifier),
            },
            grant,
          ),
        next,
      ),
    [completeSignIn, exchangeCode],
  );

  const signOut = useCallback(async (): Promise<boolean> => {
    const token = tokenRef.current;
    // End the session on the device first, even when the server is down.
    signOutsRef.current += 1;
    epochRef.current += 1;
    tokenRef.current = null;
    setState({ status: "signed_out" });
    // A failed delete must not stop the server sign-out. If the old value
    // stays readable, the next session check gets 401 and deletes it again.
    await clearDevice().catch(() => {});
    if (!config || !token) return false;
    try {
      const response = await send(`${config.origin}/auth/mobile/logout`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
      return response.status === 204;
    } catch {
      return false;
    }
  }, [config, clearDevice]);

  const apiFetch = useCallback(
    async <T,>(path: string, init: ApiRequest = {}): Promise<T> => {
      if (!isAppPath(path)) throw new ApiError(400, "not_an_app_path");
      const epoch = epochRef.current;
      const token = tokenRef.current;
      if (!config || !token) throw new ApiError(401);
      const url = `${config.origin}${path}`;
      // Defense in depth: the credential goes only to the configured origin.
      if (new URL(url).origin !== config.origin) throw new ApiError(400, "not_an_app_path");
      const headers: Record<string, string> = {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        "X-Timezone": Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      if (init.body !== undefined) headers["Content-Type"] = "application/json";
      const response = await send(
        url,
        {
          method: init.method ?? "GET",
          headers,
          body: init.body === undefined ? undefined : JSON.stringify(init.body),
        },
        init.signal,
      );
      if (!response.ok) {
        const detail = await detailOf(response);
        if (response.status === 401) await endIfCurrent(epoch, token, "signed_out");
        else if (response.status === 403 && detail === "not_allowed") await endIfCurrent(epoch, token, "not_allowed");
        throw new ApiError(response.status, detail);
      }
      if (response.status === 204) return undefined as T;
      return (await response.json()) as T;
    },
    [config, endIfCurrent],
  );

  const apiStream = useCallback(
    async (path: string, init: ApiStreamRequest = {}): Promise<AsyncIterable<string>> => {
      if (!isAppPath(path)) throw new ApiError(400, "not_an_app_path");
      const epoch = epochRef.current;
      const token = tokenRef.current;
      if (!config || !token) throw new ApiError(401);
      const url = `${config.origin}${path}`;
      // Defense in depth: the credential goes only to the configured origin.
      if (new URL(url).origin !== config.origin) throw new ApiError(400, "not_an_app_path");
      const accept = init.accept ?? DEFAULT_STREAM_ACCEPT;
      const headers: Record<string, string> = {
        Accept: accept,
        Authorization: `Bearer ${token}`,
        "X-Timezone": Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      if (init.body !== undefined) headers["Content-Type"] = "application/json";
      const response = await sendStream(
        url,
        {
          method: init.method ?? "GET",
          headers,
          body: init.body === undefined ? undefined : JSON.stringify(init.body),
        },
        init.signal,
      );
      if (!response.ok) {
        const detail = await detailOf(response);
        if (response.status === 401) await endIfCurrent(epoch, token, "signed_out");
        else if (response.status === 403 && detail === "not_allowed") await endIfCurrent(epoch, token, "not_allowed");
        throw new ApiError(response.status, detail);
      }
      return streamText(response, accept);
    },
    [config, endIfCurrent],
  );

  const value = useMemo<Session>(
    () => ({
      status: state.status,
      email: state.email,
      userId: state.userId,
      subjectKind: state.subjectKind,
      signIn,
      signInWithGrant,
      signOut,
      refresh,
      apiFetch,
      apiStream,
    }),
    [state.status, state.email, state.userId, state.subjectKind, signIn, signInWithGrant, signOut, refresh, apiFetch, apiStream],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
