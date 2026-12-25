/**
 * Web session: the backend Google flow and its HttpOnly session cookie.
 *
 * This adapter only asks `GET /auth/session` who is signed in. It never sees
 * a Google token. It writes nothing to `localStorage` or `sessionStorage`.
 * The CSRF token lives in memory and goes only on writes. No Authorization
 * header is ever sent from the browser: bearer credentials are for agents
 * and the native app.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { SessionContext } from "./context";
import { DEFAULT_STREAM_ACCEPT, streamText } from "./stream";
import {
  ApiError,
  isAppPath,
  safeNextPath,
  SignInError,
  subjectKindOf,
  type ApiRequest,
  type ApiStreamRequest,
  type Session,
  type SessionStatus,
  type SubjectKind,
} from "./types";

type WebState = {
  status: SessionStatus;
  email?: string;
  userId?: string;
  subjectKind?: SubjectKind;
  csrfToken?: string;
};

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

async function detailOf(response: Response): Promise<string | undefined> {
  try {
    const body = await response.json();
    return typeof body?.detail === "string" ? body.detail : undefined;
  } catch {
    return undefined;
  }
}

export async function fetchWebSession(): Promise<WebState> {
  try {
    const response = await fetch("/auth/session", { credentials: "same-origin" });
    if (response.status === 200) {
      const body = await response.json();
      return {
        status: "signed_in",
        email: body.email,
        userId: typeof body.user_id === "string" ? body.user_id : undefined,
        subjectKind: subjectKindOf(body.subject_kind),
        csrfToken: body.csrf_token,
      };
    }
    if (response.status === 401) return { status: "signed_out" };
    if (response.status === 403) {
      return { status: (await detailOf(response)) === "not_allowed" ? "not_allowed" : "signed_out" };
    }
    if (response.status === 503) return { status: "not_configured" };
    return { status: "error" };
  } catch {
    return { status: "error" };
  }
}

/** The backend login URL. The backend checks `next` again before it redirects. */
export function loginUrl(next?: string): string {
  return `/auth/login?next=${encodeURIComponent(safeNextPath(next))}`;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<WebState>({ status: "loading" });
  // Each sign-out starts a new epoch. A reply that started in an older epoch
  // is dropped, so a slow session check cannot undo a sign-out.
  const epochRef = useRef(0);

  const refresh = useCallback(async () => {
    const epoch = epochRef.current;
    const next = await fetchWebSession();
    if (epoch === epochRef.current) setState(next);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const signIn = useCallback(async (next?: string) => {
    window.location.assign(loginUrl(next));
  }, []);

  const signInWithGrant = useCallback(async () => {
    throw new SignInError("not_configured", "This sign-in works only in the iOS and Android app.");
  }, []);

  const signOut = useCallback(async (): Promise<boolean> => {
    epochRef.current += 1;
    try {
      const response = await fetch("/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: state.csrfToken ? { "X-CSRF-Token": state.csrfToken } : {},
      });
      if (response.status === 204) {
        epochRef.current += 1;
        setState({ status: "signed_out" });
        return true;
      }
    } catch {
      // Network failure: ask the backend again below.
    }
    await refresh();
    return false;
  }, [state.csrfToken, refresh]);

  const apiFetch = useCallback(
    async <T,>(path: string, init: ApiRequest = {}): Promise<T> => {
      if (!isAppPath(path)) throw new ApiError(400, "not_an_app_path");
      const epoch = epochRef.current;
      const method = init.method ?? "GET";
      const headers: Record<string, string> = {
        Accept: "application/json",
        "X-Timezone": Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      if (init.body !== undefined) headers["Content-Type"] = "application/json";
      if (!SAFE_METHODS.has(method) && state.csrfToken) headers["X-CSRF-Token"] = state.csrfToken;

      const response = await fetch(path, {
        method,
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        credentials: "same-origin",
        signal: init.signal,
      });
      if (!response.ok) {
        const detail = await detailOf(response);
        if (epoch === epochRef.current) {
          if (response.status === 401) setState({ status: "signed_out" });
          else if (response.status === 403 && detail === "not_allowed") setState({ status: "not_allowed" });
        }
        throw new ApiError(response.status, detail);
      }
      if (response.status === 204) return undefined as T;
      return (await response.json()) as T;
    },
    [state.csrfToken],
  );

  const apiStream = useCallback(
    async (path: string, init: ApiStreamRequest = {}): Promise<AsyncIterable<string>> => {
      if (!isAppPath(path)) throw new ApiError(400, "not_an_app_path");
      const epoch = epochRef.current;
      const method = init.method ?? "GET";
      const accept = init.accept ?? DEFAULT_STREAM_ACCEPT;
      const headers: Record<string, string> = {
        Accept: accept,
        "X-Timezone": Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      if (init.body !== undefined) headers["Content-Type"] = "application/json";
      if (!SAFE_METHODS.has(method) && state.csrfToken) headers["X-CSRF-Token"] = state.csrfToken;

      // The browser's fetch streams `response.body`, and the signal also stops the stream.
      const response = await fetch(path, {
        method,
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        credentials: "same-origin",
        signal: init.signal,
      });
      if (!response.ok) {
        const detail = await detailOf(response);
        if (epoch === epochRef.current) {
          if (response.status === 401) setState({ status: "signed_out" });
          else if (response.status === 403 && detail === "not_allowed") setState({ status: "not_allowed" });
        }
        throw new ApiError(response.status, detail);
      }
      return streamText(response, accept);
    },
    [state.csrfToken],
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
