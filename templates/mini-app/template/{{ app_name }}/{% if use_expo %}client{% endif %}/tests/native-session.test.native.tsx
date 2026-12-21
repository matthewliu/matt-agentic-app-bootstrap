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
  mockFetch(() => respond(200, { email: "pat@example.com", expires_at: "2027-01-18T00:00:00Z" }));
  await mount();

  await waitFor(() => expect(session.status).toBe("signed_in"));
  expect(session.email).toBe("pat@example.com");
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
    await session.apiFetch("/api/items", { method: "POST", body: { name: "x" } });
  });
  const write = calls.at(-1)!;
  expect(write.url).toBe(`${ORIGIN}/api/items`);
  expect(bearerOf(write)).toBe(`Bearer ${TOKEN_A}`);
  expect(write.init.credentials).toBe("omit");
  expect(write.init.redirect).toBe("error");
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
