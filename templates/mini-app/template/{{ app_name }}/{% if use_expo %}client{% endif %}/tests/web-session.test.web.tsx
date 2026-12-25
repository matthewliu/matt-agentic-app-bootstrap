/**
 * @jest-environment jsdom
 *
 * Web session: cookie auth only. CSRF on writes, never a bearer header,
 * and nothing written to browser storage.
 */

import { act, render, waitFor } from "@testing-library/react-native";

import { useSession, type Session } from "@/session";
import { fetchWebSession, loginUrl, SessionProvider } from "@/session/provider.web";

type Call = { url: string; init: RequestInit };

let calls: Call[];

function respond(status: number, body?: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: async () => {
      if (body === undefined) throw new SyntaxError("no body");
      return body;
    },
  } as Response);
}

function mockFetch(handler: (url: string, init: RequestInit) => Promise<Response>) {
  globalThis.fetch = jest.fn((url: RequestInfo | URL, init: RequestInit = {}) => {
    calls.push({ url: String(url), init });
    return handler(String(url), init);
  }) as typeof fetch;
}

const SIGNED_IN = {
  user_id: "google:pat-sub",
  email: "pat@example.com",
  csrf_token: "csrf-123",
  subject_kind: "google",
};

let session: Session;
function Probe() {
  session = useSession();
  return null;
}

async function renderSession() {
  await render(
    <SessionProvider>
      <Probe />
    </SessionProvider>,
  );
  await waitFor(() => expect(session.status).not.toBe("loading"));
}

function headersOf(call: Call | undefined): Record<string, string> {
  return (call?.init.headers ?? {}) as Record<string, string>;
}

beforeEach(() => {
  calls = [];
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("fetchWebSession", () => {
  it.each([
    [200, SIGNED_IN, "signed_in"],
    [401, { detail: "not_signed_in" }, "signed_out"],
    [403, { detail: "not_allowed" }, "not_allowed"],
    [403, { detail: "csrf_failed" }, "signed_out"],
    [503, { detail: "auth_not_configured" }, "not_configured"],
    [500, undefined, "error"],
  ])("maps %s %p to %s", async (status, body, expected) => {
    mockFetch(() => respond(status, body));
    expect((await fetchWebSession()).status).toBe(expected);
  });

  it("reports a network failure as error", async () => {
    mockFetch(() => Promise.reject(new TypeError("offline")));
    expect((await fetchWebSession()).status).toBe("error");
  });
});

describe("SessionProvider (web)", () => {
  it("sends the CSRF token on writes only, and never a bearer header", async () => {
    mockFetch((url) => (url === "/auth/session" ? respond(200, SIGNED_IN) : respond(200, [])));
    await renderSession();
    expect(session.status).toBe("signed_in");
    expect(session.email).toBe("pat@example.com");
    expect(session.userId).toBe("google:pat-sub");
    expect(session.subjectKind).toBe("google");

    await act(async () => {
      await session.apiFetch("/api/me");
      await session.apiFetch("/api/me", { method: "PATCH", body: { timezone: "Europe/Paris" } });
    });

    const [read, write] = calls.filter((call) => call.url === "/api/me");
    expect(headersOf(read)["X-CSRF-Token"]).toBeUndefined();
    expect(headersOf(write)["X-CSRF-Token"]).toBe("csrf-123");
    for (const call of calls) {
      expect(headersOf(call).Authorization).toBeUndefined();
      expect(call.init.credentials).toBe("same-origin");
    }
  });

  it("signs out with the CSRF token and writes nothing to browser storage", async () => {
    mockFetch((url) => (url === "/auth/logout" ? respond(204) : respond(200, SIGNED_IN)));
    await renderSession();

    let ended = false;
    await act(async () => {
      ended = await session.signOut();
    });

    expect(ended).toBe(true);
    expect(session.status).toBe("signed_out");
    expect(session.userId).toBeUndefined();
    expect(session.subjectKind).toBeUndefined();
    const logout = calls.find((call) => call.url === "/auth/logout");
    expect(logout?.init.method).toBe("POST");
    expect(headersOf(logout)["X-CSRF-Token"]).toBe("csrf-123");
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("leaves userId undefined when the session reply has no string user_id", async () => {
    mockFetch(() => respond(200, { email: "pat@example.com", user_id: 42, csrf_token: "csrf-123" }));
    await renderSession();
    expect(session.status).toBe("signed_in");
    expect(session.userId).toBeUndefined();
  });

  it("reports a customer session's kind, and no kind for an unknown value", async () => {
    const kinds = ["customer", "admin"];
    mockFetch(() =>
      respond(200, { ...SIGNED_IN, user_id: "customer:3f2a", subject_kind: kinds.shift() }),
    );
    await renderSession();
    expect(session.userId).toBe("customer:3f2a");
    expect(session.subjectKind).toBe("customer");

    await act(async () => {
      await session.refresh();
    });
    expect(session.status).toBe("signed_in");
    expect(session.subjectKind).toBeUndefined();
  });

  it("reports a failed sign-out and asks the backend again", async () => {
    mockFetch((url) => (url === "/auth/logout" ? Promise.reject(new TypeError("offline")) : respond(200, SIGNED_IN)));
    await renderSession();

    let ended = true;
    await act(async () => {
      ended = await session.signOut();
    });

    expect(ended).toBe(false);
    expect(session.status).toBe("signed_in");
  });

  it("moves to signed_out when the API answers 401", async () => {
    mockFetch((url) => (url === "/auth/session" ? respond(200, SIGNED_IN) : respond(401, { detail: "x" })));
    await renderSession();

    await act(async () => {
      await expect(session.apiFetch("/api/me")).rejects.toMatchObject({ status: 401 });
    });
    expect(session.status).toBe("signed_out");
  });

  it("moves to not_allowed when the API says the email left the allowlist", async () => {
    mockFetch((url) =>
      url === "/auth/session" ? respond(200, SIGNED_IN) : respond(403, { detail: "not_allowed" }),
    );
    await renderSession();

    await act(async () => {
      await expect(session.apiFetch("/api/me")).rejects.toMatchObject({ status: 403, detail: "not_allowed" });
    });
    expect(session.status).toBe("not_allowed");
  });
});

/** A 200 reply whose body hands out `chunks`; enough of a streamed Response for apiStream. */
function respondStream(contentType: string, chunks: string[]): Promise<Response> {
  const queue = chunks.map((chunk) => new TextEncoder().encode(chunk));
  return Promise.resolve({
    status: 200,
    ok: true,
    headers: { get: (name: string) => (name.toLowerCase() === "content-type" ? contentType : null) },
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

async function readAll(chunks: AsyncIterable<string>): Promise<string> {
  let text = "";
  for await (const chunk of chunks) text += chunk;
  return text;
}

describe("SessionProvider (web) apiStream", () => {
  it("streams with the cookie, sends CSRF on a write, and never a bearer header", async () => {
    const controller = new AbortController();
    mockFetch((url) =>
      url === "/auth/session" ? respond(200, SIGNED_IN) : respondStream("application/x-ndjson", ['{"a":1}\n', '{"b":2}\n']),
    );
    await renderSession();

    let text = "";
    await act(async () => {
      const chunks = await session.apiStream("/api/ai/chat", {
        method: "POST",
        body: { message: "hi" },
        accept: "application/x-ndjson",
        signal: controller.signal,
      });
      text = await readAll(chunks);
    });

    expect(text).toBe('{"a":1}\n{"b":2}\n');
    const call = calls.find((entry) => entry.url === "/api/ai/chat");
    expect(headersOf(call).Accept).toBe("application/x-ndjson");
    expect(headersOf(call)["X-CSRF-Token"]).toBe("csrf-123");
    expect(headersOf(call).Authorization).toBeUndefined();
    expect(call?.init.credentials).toBe("same-origin");
    expect(call?.init.signal).toBe(controller.signal);
    expect(call?.init.body).toBe(JSON.stringify({ message: "hi" }));
  });

  it("asks for text/event-stream by default and sends no CSRF token on a read", async () => {
    mockFetch((url) => (url === "/auth/session" ? respond(200, SIGNED_IN) : respondStream("text/event-stream", ["data: x\n\n"])));
    await renderSession();

    await act(async () => {
      expect(await readAll(await session.apiStream("/api/events"))).toBe("data: x\n\n");
    });
    const call = calls.find((entry) => entry.url === "/api/events");
    expect(headersOf(call).Accept).toBe("text/event-stream");
    expect(headersOf(call)["X-CSRF-Token"]).toBeUndefined();
  });

  it("throws ApiError and signs out on 401, as apiFetch does", async () => {
    mockFetch((url) => (url === "/auth/session" ? respond(200, SIGNED_IN) : respond(401, { detail: "x" })));
    await renderSession();

    await act(async () => {
      await expect(session.apiStream("/api/ai/chat", { method: "POST" })).rejects.toMatchObject({ status: 401 });
    });
    expect(session.status).toBe("signed_out");
  });

  it("refuses a reply of another media type before any text", async () => {
    mockFetch((url) => (url === "/auth/session" ? respond(200, SIGNED_IN) : respondStream("text/html", ["<html>"])));
    await renderSession();

    await act(async () => {
      await expect(
        session.apiStream("/api/ai/chat", { method: "POST", accept: "application/x-ndjson" }),
      ).rejects.toMatchObject({ status: 200, detail: "unexpected_content_type" });
    });
    expect(session.status).toBe("signed_in");
  });

  it("rejects when the caller aborts", async () => {
    mockFetch((url, init) =>
      url === "/auth/session"
        ? respond(200, SIGNED_IN)
        : new Promise<Response>((_, reject) => {
            init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
          }),
    );
    await renderSession();
    const controller = new AbortController();

    await act(async () => {
      const pending = session.apiStream("/api/ai/chat", { method: "POST", signal: controller.signal });
      controller.abort();
      await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    });
  });

  it("refuses another host before any request", async () => {
    mockFetch(() => respond(200, SIGNED_IN));
    await renderSession();
    calls = [];

    await act(async () => {
      await expect(session.apiStream("//evil.example/api/x", { method: "POST" })).rejects.toMatchObject({
        status: 400,
        detail: "not_an_app_path",
      });
    });
    expect(calls).toEqual([]);
  });
});

describe("SessionProvider (web) races and targets", () => {
  it("does not let a session check that started before sign-out restore the session", async () => {
    let release: (value: Response) => void = () => {};
    let sessionCalls = 0;
    mockFetch((url) => {
      if (url === "/auth/logout") return respond(204);
      sessionCalls += 1;
      if (sessionCalls === 1) return respond(200, SIGNED_IN);
      return new Promise<Response>((resolve) => {
        release = resolve;
      });
    });
    await renderSession();

    let pending: Promise<void> = Promise.resolve();
    await act(async () => {
      pending = session.refresh();
    });
    await act(async () => {
      await session.signOut();
    });
    await act(async () => {
      release(await respond(200, SIGNED_IN));
      await pending;
    });

    expect(session.status).toBe("signed_out");
  });

  it.each(["https://evil.example/api/items", "//evil.example/api/items", "@evil.example/x", "api/items"])(
    "refuses %p before any request, so no CSRF token leaves the app",
    async (path) => {
      mockFetch(() => respond(200, SIGNED_IN));
      await renderSession();
      calls = [];

      await act(async () => {
        await expect(session.apiFetch(path, { method: "POST", body: {} })).rejects.toMatchObject({
          status: 400,
          detail: "not_an_app_path",
        });
      });
      expect(calls).toEqual([]);
    },
  );
});

it("refuses a sign-in with a code, which only the phone app can use", async () => {
  mockFetch(() => respond(401));
  await renderSession();
  const grant = jest.fn(async () => "c".repeat(43));
  await act(async () => {
    await expect(session.signInWithGrant(grant)).rejects.toMatchObject({ code: "not_configured" });
  });
  expect(grant).not.toHaveBeenCalled();
});

describe("loginUrl", () => {
  it("keeps a same-app path", () => {
    expect(loginUrl("/home?tab=1")).toBe("/auth/login?next=%2Fhome%3Ftab%3D1");
  });

  it.each(["https://evil.example", "//evil.example", undefined])("falls back to /home for %p", (next) => {
    expect(loginUrl(next)).toBe("/auth/login?next=%2Fhome");
  });
});
