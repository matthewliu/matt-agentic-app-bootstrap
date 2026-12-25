/**
 * Native session (the iOS project runs it; Android uses the same file).
 * The credential lives only in the secure store, goes only to the app
 * origin, and a late reply never undoes a sign-out or ends a newer session.
 */

import { act, render, waitFor } from "@testing-library/react-native";

import { useSession, type Session } from "@/session";
import { SessionProvider } from "@/session/provider";

const ORIGIN = "https://demo.example.com";
const SCHEME = "com.example.123-notes";
const TOKEN_A = `mbl1.${"a".repeat(43)}`;
const TOKEN_B = `mbl1.${"b".repeat(43)}`;
const CODE = "c".repeat(43);

const mockStore = new Map<string, string>();
jest.mock("expo-secure-store", () => ({
  WHEN_UNLOCKED_THIS_DEVICE_ONLY: 1,
  getItemAsync: jest.fn(async (key: string) => mockStore.get(key) ?? null),
  setItemAsync: jest.fn(async (key: string, value: string) => {
    mockStore.set(key, value);
  }),
  deleteItemAsync: jest.fn(async (key: string) => {
    mockStore.delete(key);
  }),
}));
jest.mock("expo-constants", () => ({
  __esModule: true,
  default: { expoConfig: { scheme: "com.example.123-notes" } },
}));
let mockRandom = 0;
jest.mock("expo-crypto", () => ({
  CryptoDigestAlgorithm: { SHA256: "SHA-256" },
  CryptoEncoding: { BASE64: "base64" },
  getRandomBytesAsync: jest.fn(async (size: number) => new Uint8Array(size).fill(++mockRandom)),
  digestStringAsync: jest.fn(async () => "Y2hhbGxlbmdl+/=="),
}));
const mockOpenAuthSession = jest.fn();
jest.mock("expo-web-browser", () => ({
  openAuthSessionAsync: (...args: unknown[]) => mockOpenAuthSession(...args),
}));
jest.mock("expo-router", () => ({ router: { replace: jest.fn() } }));
const mockExpoFetch = jest.fn();
jest.mock("expo/fetch", () => ({ fetch: (...args: unknown[]) => mockExpoFetch(...args) }));

type Call = { url: string; init: RequestInit };
let calls: Call[];

function respond(status: number, body?: unknown): Promise<Response> {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: async () => {
      if (body === undefined) throw new SyntaxError("no body");
      return body;
    },
  } as Response);
}

function deferred() {
  let resolve: (value: Response) => void = () => {};
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function mockFetch(handler: (url: string, init: RequestInit) => Promise<Response>) {
  globalThis.fetch = jest.fn((url: RequestInfo | URL, init: RequestInit = {}) => {
    calls.push({ url: String(url), init });
    return handler(String(url), init);
  }) as typeof fetch;
}

function bearerOf(call: Call): string | undefined {
  return (call.init.headers as Record<string, string> | undefined)?.Authorization;
}

function storedToken(): string | null {
  const raw = mockStore.get("session");
  return raw ? (JSON.parse(raw) as { accessToken: string }).accessToken : null;
}

function storeToken(token: string) {
  mockStore.set("session", JSON.stringify({ accessToken: token, origin: ORIGIN }));
}

let session: Session;
function Probe() {
  session = useSession();
  return null;
}

async function mount() {
  await render(
    <SessionProvider>
      <Probe />
    </SessionProvider>,
  );
}

beforeAll(() => {
  process.env.EXPO_PUBLIC_API_URL = ORIGIN;
});

beforeEach(() => {
  calls = [];
  mockStore.clear();
  mockOpenAuthSession.mockReset();
});

it("signs in from the secure store after the server confirms the session", async () => {
  storeToken(TOKEN_A);
  mockFetch(() =>
    respond(200, {
      user_id: "google:pat-sub",
      email: "pat@example.com",
      expires_at: "2027-01-18T00:00:00Z",
      subject_kind: "google",
    }),
  );
  await mount();

  await waitFor(() => expect(session.status).toBe("signed_in"));
  expect(session.email).toBe("pat@example.com");
  expect(session.userId).toBe("google:pat-sub");
  expect(session.subjectKind).toBe("google");
  expect(calls[0]?.url).toBe(`${ORIGIN}/auth/mobile/session`);
  expect(bearerOf(calls[0]!)).toBe(`Bearer ${TOKEN_A}`);
  expect(calls[0]?.init.credentials).toBe("omit");
});

it("clears the store when the server says the session ended", async () => {
  storeToken(TOKEN_A);
  mockFetch(() => respond(401, { detail: "invalid_mobile_session" }));
  await mount();

  await waitFor(() => expect(session.status).toBe("signed_out"));
  expect(storedToken()).toBeNull();
  expect(session.userId).toBeUndefined();
  expect(session.subjectKind).toBeUndefined();
});

it("reports a customer session's kind, and no kind for an unknown value", async () => {
  storeToken(TOKEN_A);
  const kinds = ["customer", "admin"];
  mockFetch(() =>
    respond(200, {
      user_id: "customer:3f2a",
      email: "c@example.com",
      expires_at: "2027-01-18T00:00:00Z",
      subject_kind: kinds.shift(),
    }),
  );
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));
  expect(session.userId).toBe("customer:3f2a");
  expect(session.subjectKind).toBe("customer");

  await act(async () => {
    await session.refresh();
  });
  expect(session.status).toBe("signed_in");
  expect(session.subjectKind).toBeUndefined();
});

it("does not let a session check that started before sign-out restore the session", async () => {
  storeToken(TOKEN_A);
  const late = deferred();
  mockFetch((url) => (url.endsWith("/auth/mobile/logout") ? respond(204) : late.promise));
  await mount();
  await waitFor(() => expect(calls).toHaveLength(1));

  let ended = false;
  await act(async () => {
    ended = await session.signOut();
  });
  await act(async () => {
    late.resolve(await respond(200, { email: "pat@example.com" }));
  });

  expect(ended).toBe(true);
  expect(session.status).toBe("signed_out");
  expect(storedToken()).toBeNull();
});

it("does not let a late 401 for an old credential end a newer session", async () => {
  storeToken(TOKEN_A);
  const late = deferred();
  mockOpenAuthSession.mockImplementation(async (url: string, redirect: string) => {
    const state = new URL(url).searchParams.get("state");
    return { type: "success", url: `${redirect}?code=${CODE}&state=${state}` };
  });
  mockFetch((url, init) => {
    if (url.endsWith("/auth/mobile/token")) {
      return respond(200, { access_token: TOKEN_B, token_type: "bearer", expires_in: 2592000 });
    }
    if (bearerOf({ url, init }) === `Bearer ${TOKEN_A}`) return late.promise;
    return respond(200, { email: "pat@example.com" });
  });
  await mount();
  await waitFor(() => expect(calls).toHaveLength(1));

  await act(async () => {
    await session.signIn("/home");
  });
  expect(mockOpenAuthSession.mock.calls[0]?.[1]).toBe(`${SCHEME}://oauth/callback`);
  await act(async () => {
    late.resolve(await respond(401, { detail: "invalid_mobile_session" }));
  });

  expect(session.status).toBe("signed_in");
  expect(storedToken()).toBe(TOKEN_B);
});

it("clears the device even when the server cannot confirm sign-out", async () => {
  storeToken(TOKEN_A);
  mockFetch((url) =>
    url.endsWith("/auth/mobile/logout") ? Promise.reject(new TypeError("offline")) : respond(200, {}),
  );
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));

  let ended = true;
  await act(async () => {
    ended = await session.signOut();
  });

  expect(ended).toBe(false);
  expect(session.status).toBe("signed_out");
  expect(storedToken()).toBeNull();
});

it.each(["@evil.example/api", "//evil.example/api", "https://evil.example/api", "api/items"])(
  "refuses %p before any request, so the credential stays on this origin",
  async (path) => {
    storeToken(TOKEN_A);
    mockFetch(() => respond(200, {}));
    await mount();
    await waitFor(() => expect(session.status).toBe("signed_in"));
    calls = [];

    await act(async () => {
      await expect(session.apiFetch(path)).rejects.toMatchObject({ status: 400, detail: "not_an_app_path" });
    });
    expect(calls).toEqual([]);
  },
);

it("sends app paths to the configured origin with the bearer and no cookies", async () => {
  storeToken(TOKEN_A);
  mockFetch(() => respond(200, []));
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));

  await act(async () => {
    await session.apiFetch("/api/me", { method: "PATCH", body: { timezone: "Europe/Paris" } });
  });
  const write = calls.at(-1)!;
  expect(write.url).toBe(`${ORIGIN}/api/me`);
  expect(bearerOf(write)).toBe(`Bearer ${TOKEN_A}`);
  expect(write.init.credentials).toBe("omit");
  expect(write.init.redirect).toBe("error");
});

describe("apiStream", () => {
  const streamCalls: Call[] = [];
  let streamHandler: (init: RequestInit) => Promise<Response> = () => respond(200);

  beforeEach(() => {
    streamCalls.length = 0;
    mockExpoFetch.mockImplementation((url: string, init: RequestInit = {}) => {
      streamCalls.push({ url, init });
      return streamHandler(init);
    });
  });

  function streamReply(status: number, contentType: string, chunks: string[], body?: unknown): Promise<Response> {
    const queue = chunks.map((chunk) => new TextEncoder().encode(chunk));
    return Promise.resolve({
      status,
      ok: status >= 200 && status < 300,
      url: `${ORIGIN}/api/ai/chat`,
      headers: { get: (name: string) => (name.toLowerCase() === "content-type" ? contentType : null) },
      json: async () => {
        if (body === undefined) throw new SyntaxError("no body");
        return body;
      },
      body: {
        cancel: async () => {},
        getReader: () => ({
          read: async () => {
            const value = queue.shift();
            return value === undefined ? { done: true, value: undefined } : { done: false, value };
          },
          cancel: async () => {},
          releaseLock: () => {},
        }),
      },
    } as unknown as Response);
  }

  async function signedIn() {
    storeToken(TOKEN_A);
    mockFetch(() => respond(200, {}));
    await mount();
    await waitFor(() => expect(session.status).toBe("signed_in"));
  }

  it("streams through expo/fetch with the bearer, no cookies, and no redirects", async () => {
    streamHandler = () => streamReply(200, "application/x-ndjson; charset=utf-8", ['{"a":', "1}\n"]);
    await signedIn();
    const before = calls.length;

    let text = "";
    await act(async () => {
      const chunks = await session.apiStream("/api/ai/chat", {
        method: "POST",
        body: { message: "hi" },
        accept: "application/x-ndjson",
      });
      for await (const chunk of chunks) text += chunk;
    });

    expect(text).toBe('{"a":1}\n');
    // The stream never goes through React Native's fetch, which cannot stream.
    expect(calls.length).toBe(before);
    const call = streamCalls.at(0)!;
    expect(call.url).toBe(`${ORIGIN}/api/ai/chat`);
    expect(bearerOf(call)).toBe(`Bearer ${TOKEN_A}`);
    expect((call.init.headers as Record<string, string>).Accept).toBe("application/x-ndjson");
    expect(call.init.credentials).toBe("omit");
    expect(call.init.redirect).toBe("error");
  });

  it.each([
    [401, { detail: "x" }, "signed_out"],
    [403, { detail: "not_allowed" }, "not_allowed"],
  ])("throws ApiError on %s and ends the session, as apiFetch does", async (status, body, after) => {
    streamHandler = () => streamReply(status, "application/json", [], body);
    await signedIn();

    await act(async () => {
      await expect(session.apiStream("/api/ai/chat", { method: "POST" })).rejects.toMatchObject({ status });
    });
    expect(session.status).toBe(after);
    expect(storedToken()).toBeNull();
  });

  it("refuses a reply of another media type before any text", async () => {
    streamHandler = () => streamReply(200, "text/html", ["<html>"]);
    await signedIn();

    await act(async () => {
      await expect(session.apiStream("/api/ai/chat", { accept: "application/x-ndjson" })).rejects.toMatchObject({
        status: 200,
        detail: "unexpected_content_type",
      });
    });
    expect(session.status).toBe("signed_in");
  });

  it("refuses a reply that ended on another origin", async () => {
    streamHandler = async () => ({ ...(await streamReply(200, "text/event-stream", [])), url: "https://evil.example/x" }) as Response;
    await signedIn();

    await act(async () => {
      await expect(session.apiStream("/api/ai/chat")).rejects.toThrow("another origin");
    });
  });

  it("keeps the caller's abort linked after the headers, and stops the time limit there", async () => {
    let sent: AbortSignal | undefined;
    streamHandler = (init) => {
      sent = init.signal ?? undefined;
      return streamReply(200, "text/event-stream", ["data: x\n\n"]);
    };
    await signedIn();
    const controller = new AbortController();

    jest.useFakeTimers();
    try {
      await act(async () => {
        await session.apiStream("/api/ai/chat", { signal: controller.signal });
      });
      // A long answer outlives the 15 s limit for the headers.
      jest.advanceTimersByTime(60_000);
      expect(sent?.aborted).toBe(false);
      controller.abort();
      expect(sent?.aborted).toBe(true);
    } finally {
      jest.useRealTimers();
    }
  });

  it("rejects when the caller aborts before the reply", async () => {
    streamHandler = (init) =>
      new Promise<Response>((_, reject) => {
        init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      });
    await signedIn();
    const controller = new AbortController();

    await act(async () => {
      const pending = session.apiStream("/api/ai/chat", { signal: controller.signal });
      controller.abort();
      await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    });
  });

  it.each(["//evil.example/api", "https://evil.example/api"])("refuses %p before any request", async (path) => {
    await signedIn();

    await act(async () => {
      await expect(session.apiStream(path)).rejects.toMatchObject({ status: 400, detail: "not_an_app_path" });
    });
    expect(streamCalls).toEqual([]);
  });
});

function grantCode() {
  mockOpenAuthSession.mockImplementation(async (url: string, redirect: string) => {
    const state = new URL(url).searchParams.get("state");
    return { type: "success", url: `${redirect}?code=${CODE}&state=${state}` };
  });
}

it.each([
  [503, "not_configured"],
  [401, "signed_out"],
] as const)("with nothing stored, a %i from the session check means %s", async (status, expected) => {
  mockFetch(() => respond(status, { detail: "x" }));
  await mount();

  await waitFor(() => expect(session.status).toBe(expected));
  expect(calls).toHaveLength(1);
  expect(calls[0]?.url).toBe(`${ORIGIN}/auth/mobile/session`);
  expect(bearerOf(calls[0]!)).toBeUndefined();
});

it("ends the server session even when the device cannot delete the credential", async () => {
  storeToken(TOKEN_A);
  mockFetch((url) => (url.endsWith("/auth/mobile/logout") ? respond(204) : respond(200, {})));
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));
  const store = jest.requireMock("expo-secure-store");
  store.deleteItemAsync.mockRejectedValueOnce(new Error("keychain"));
  store.setItemAsync.mockRejectedValueOnce(new Error("keychain"));

  let ended = false;
  await act(async () => {
    ended = await session.signOut();
  });

  expect(ended).toBe(true);
  expect(session.status).toBe("signed_out");
  const logout = calls.find((call) => call.url.endsWith("/auth/mobile/logout"));
  expect(bearerOf(logout!)).toBe(`Bearer ${TOKEN_A}`);
});

it("drops a sign-in that finishes after a sign-out, and ends it on the server", async () => {
  grantCode();
  const exchange = deferred();
  mockFetch((url) => {
    if (url.endsWith("/auth/mobile/token")) return exchange.promise;
    if (url.endsWith("/auth/mobile/logout")) return respond(204);
    return respond(401, { detail: "invalid_native_session" });
  });
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_out"));

  let signingIn: Promise<void> = Promise.resolve();
  await act(async () => {
    signingIn = session.signIn("/home");
  });
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/auth/mobile/token"))).toBe(true));
  await act(async () => {
    await session.signOut();
  });
  await act(async () => {
    exchange.resolve(await respond(200, { access_token: TOKEN_B, token_type: "bearer", expires_in: 2592000 }));
    await signingIn;
  });

  expect(session.status).toBe("signed_out");
  expect(storedToken()).toBeNull();
  await waitFor(() =>
    expect(calls.some((call) => call.url.endsWith("/auth/mobile/logout") && bearerOf(call) === `Bearer ${TOKEN_B}`)).toBe(
      true,
    ),
  );
});

it("does not use a credential that the device could not save", async () => {
  grantCode();
  mockFetch((url) => {
    if (url.endsWith("/auth/mobile/token")) {
      return respond(200, { access_token: TOKEN_B, token_type: "bearer", expires_in: 2592000 });
    }
    if (url.endsWith("/auth/mobile/logout")) return respond(204);
    return respond(401, { detail: "invalid_native_session" });
  });
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_out"));
  jest.requireMock("expo-secure-store").setItemAsync.mockRejectedValueOnce(new Error("keychain"));

  await act(async () => {
    await expect(session.signIn("/home")).rejects.toMatchObject({ code: "exchange_failed" });
  });
  await act(async () => {
    await session.refresh();
  });

  expect(session.status).toBe("signed_out");
  expect(calls.filter((call) => bearerOf(call) === `Bearer ${TOKEN_B}`).map((call) => call.url)).toEqual([
    `${ORIGIN}/auth/mobile/logout`,
  ]);
});

it("shows not configured when the code exchange returns 503", async () => {
  grantCode();
  mockFetch((url) => (url.endsWith("/auth/mobile/token") ? respond(503, {}) : respond(401, {})));
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_out"));

  await act(async () => {
    await expect(session.signIn("/home")).rejects.toMatchObject({ code: "not_configured" });
  });
  expect(session.status).toBe("not_configured");
});

// The app's customer check failed for a moment. That is not missing setup.
it("keeps the credential and offers a retry when the customer check is unavailable", async () => {
  storeToken(TOKEN_A);
  let down = true;
  mockFetch(() =>
    down
      ? respond(503, { detail: "customer_check_unavailable" })
      : respond(200, { user_id: "customer:3f2a", email: "shopper@example.net", subject_kind: "customer" }),
  );
  await mount();

  await waitFor(() => expect(session.status).toBe("error"));
  expect(storedToken()).toBe(TOKEN_A);

  down = false;
  await act(async () => {
    await session.refresh();
  });
  expect(session.status).toBe("signed_in");
  expect(session.subjectKind).toBe("customer");
});

it("lets sign-in run again when the customer check fails during the code exchange", async () => {
  grantCode();
  mockFetch((url) =>
    url.endsWith("/auth/mobile/token") ? respond(503, { detail: "customer_check_unavailable" }) : respond(401, {}),
  );
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_out"));

  await act(async () => {
    await expect(session.signIn("/home")).rejects.toMatchObject({ code: "unreachable" });
  });
  expect(session.status).toBe("signed_out");
  expect(storedToken()).toBeNull();
});

it("refuses a reply that ended on another origin", async () => {
  storeToken(TOKEN_A);
  mockFetch(() =>
    Promise.resolve({
      status: 200,
      ok: true,
      url: "https://evil.example/auth/mobile/session",
      json: async () => ({ email: "pat@example.com" }),
    } as Response),
  );
  await mount();

  await waitFor(() => expect(session.status).toBe("error"));
  expect(storedToken()).toBe(TOKEN_A);
});

/** Hold the next secure-store delete until the test releases it. */
function holdNextDelete(): () => void {
  let release = () => {};
  jest.requireMock("expo-secure-store").deleteItemAsync.mockImplementationOnce(
    (key: string) =>
      new Promise<void>((resolve) => {
        release = () => {
          mockStore.delete(key);
          resolve();
        };
      }),
  );
  return () => release();
}

it("stays signed out when refresh overlaps deletion from the secure store", async () => {
  storeToken(TOKEN_A);
  mockFetch((url) => (url.endsWith("/auth/mobile/logout") ? respond(204) : respond(200, {})));
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));

  const finishDeletion = holdNextDelete();
  let signingOut: Promise<boolean> = Promise.resolve(false);
  await act(async () => {
    signingOut = session.signOut();
  });
  await act(async () => {
    await session.refresh();
  });
  await act(async () => {
    finishDeletion();
    await signingOut;
  });

  expect(session.status).toBe("signed_out");
  expect(storedToken()).toBeNull();
});

it("keeps a new sign-in when an older delete finishes after it", async () => {
  storeToken(TOKEN_A);
  mockOpenAuthSession.mockImplementation(async (url: string, redirect: string) => {
    const state = new URL(url).searchParams.get("state");
    return { type: "success", url: `${redirect}?code=${CODE}&state=${state}` };
  });
  mockFetch((url) => {
    if (url.endsWith("/auth/mobile/token")) {
      return respond(200, { access_token: TOKEN_B, token_type: "bearer", expires_in: 2592000 });
    }
    return url.endsWith("/auth/mobile/logout") ? respond(204) : respond(200, {});
  });
  await mount();
  await waitFor(() => expect(session.status).toBe("signed_in"));

  const finishDeletion = holdNextDelete();
  let signingOut: Promise<boolean> = Promise.resolve(false);
  let signingIn: Promise<void> = Promise.resolve();
  await act(async () => {
    signingOut = session.signOut();
  });
  await act(async () => {
    signingIn = session.signIn("/home");
  });
  await act(async () => {
    finishDeletion();
    await signingOut;
    await signingIn;
  });

  expect(session.status).toBe("signed_in");
  expect(storedToken()).toBe(TOKEN_B);
});

describe("sign-in with a code from an app route", () => {
  function server(onToken: () => Promise<Response>) {
    mockFetch((url) => {
      if (url.endsWith("/auth/mobile/token")) return onToken();
      return respond(200, { user_id: "customer:1", email: "pat@example.com", subject_kind: "customer" });
    });
  }
  const issued = () => respond(200, { access_token: TOKEN_A, token_type: "bearer", expires_in: 60 });
  const exchanges = () => calls.filter((call) => call.url.endsWith("/auth/mobile/token"));

  async function signedOut() {
    await mount();
    mockStore.clear();
    await waitFor(() => expect(session.status).not.toBe("loading"));
  }

  it("exchanges the code with this sign-in's verifier and keeps the credential", async () => {
    server(issued);
    await signedOut();
    const grant = jest.fn(async (_challenge: string) => CODE);
    await act(async () => session.signInWithGrant(grant, "/home"));

    expect(grant).toHaveBeenCalledWith("Y2hhbGxlbmdl-_");
    expect(mockOpenAuthSession).not.toHaveBeenCalled();
    const body = JSON.parse(String(exchanges()[0]!.init.body)) as { code: string; code_verifier: string };
    expect(body.code).toBe(CODE);
    expect(body.code_verifier).toMatch(/^[0-9a-f]{64}$/);
    // The verifier stays in the provider: the grant saw only the challenge.
    expect(JSON.stringify(grant.mock.calls)).not.toContain(body.code_verifier);
    expect(storedToken()).toBe(TOKEN_A);
    expect(session.status).toBe("signed_in");
  });

  it("stays signed out after a cancel, a bad code, or a failed grant", async () => {
    server(issued);
    await signedOut();
    await act(async () => session.signInWithGrant(async () => null));
    await act(async () => {
      await expect(session.signInWithGrant(async () => "short")).rejects.toMatchObject({ code: "bad_response" });
      const failure = new Error("grant failed");
      await expect(
        session.signInWithGrant(async () => {
          throw failure;
        }),
      ).rejects.toBe(failure);
    });
    expect(exchanges()).toHaveLength(0);
    expect(storedToken()).toBeNull();
  });

  it("drops the credential when the person signs out during the grant", async () => {
    server(issued);
    await signedOut();
    let finish: (code: string) => void = () => {};
    const waiting = new Promise<string>((resolve) => {
      finish = resolve;
    });
    await act(async () => {
      const running = session.signInWithGrant(() => waiting);
      await session.signOut();
      finish(CODE);
      await running;
    });
    expect(storedToken()).toBeNull();
    expect(session.status).toBe("signed_out");
    const revoked = calls.filter((call) => call.url.endsWith("/auth/mobile/logout"));
    expect(revoked.map(bearerOf)).toContain(`Bearer ${TOKEN_A}`);
  });
});
