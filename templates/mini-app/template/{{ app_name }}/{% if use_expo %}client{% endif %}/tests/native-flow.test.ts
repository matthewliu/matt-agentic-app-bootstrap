import {
  base64Url,
  MAX_SESSION_SECONDS,
  readClientConfig,
  readTokenResponse,
  runSignIn,
  type SignInSteps,
} from "@/session/native-flow";
import { SignInError } from "@/session/types";

const SCHEME = "com.example.demo-app";
const CONFIG = { origin: "https://demo.example.com", redirectUri: `${SCHEME}://oauth/callback` };
const CODE = "c".repeat(43);
const TOKEN = `mbl1.${"t".repeat(43)}`;

function steps(url: string | undefined, type = "success"): SignInSteps & { opened: string[]; exchanged: string[][] } {
  const secrets = ["verifier-secret", "state-secret"];
  const opened: string[] = [];
  const exchanged: string[][] = [];
  return {
    config: CONFIG,
    secret: async () => secrets.shift() ?? "extra",
    challenge: async (verifier) => `challenge-of-${verifier}`,
    openBrowser: async (target) => {
      opened.push(target);
      return { type, url };
    },
    exchange: async (code, verifier) => {
      exchanged.push([code, verifier]);
      return TOKEN;
    },
    opened,
    exchanged,
  };
}

async function failureCode(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof SignInError) return error.code;
    throw error;
  }
  throw new Error("expected a SignInError");
}

describe("readClientConfig", () => {
  it("accepts an HTTPS origin and a reverse-domain scheme", () => {
    expect(readClientConfig("https://demo.example.com/", SCHEME, false)).toEqual(CONFIG);
  });

  it("accepts local HTTP only when allowed", () => {
    expect(readClientConfig("http://localhost:8000", SCHEME, true).origin).toBe("http://localhost:8000");
    expect(() => readClientConfig("http://localhost:8000", SCHEME, false)).toThrow(SignInError);
    expect(() => readClientConfig("http://demo.example.com", SCHEME, true)).toThrow(SignInError);
  });

  it.each([
    undefined,
    "",
    "demo.example.com",
    "https://demo.example.com/api",
    "https://user@demo.example.com",
    "https://demo.example.com?x=1",
    "https://demo.example.com#x",
  ])("refuses the API URL %p", (url) => {
    expect(() => readClientConfig(url, SCHEME, false)).toThrow(SignInError);
  });

  it.each([undefined, "", "demo", "exp", "com.example", ["com.example.demo"], "Com.Example.Demo"])(
    "refuses the scheme %p",
    (scheme) => {
      expect(() => readClientConfig("https://demo.example.com", scheme as never, false)).toThrow(SignInError);
    },
  );
});

describe("runSignIn", () => {
  it("sends the PKCE challenge and state, then exchanges the code with the verifier", async () => {
    const flow = steps(`${CONFIG.redirectUri}?code=${CODE}&state=state-secret`);

    await expect(runSignIn(flow)).resolves.toBe(TOKEN);

    const opened = new URL(flow.opened[0]!);
    expect(`${opened.origin}${opened.pathname}`).toBe("https://demo.example.com/auth/mobile/authorize");
    expect(opened.searchParams.get("code_challenge")).toBe("challenge-of-verifier-secret");
    expect(opened.searchParams.get("state")).toBe("state-secret");
    expect(opened.searchParams.has("code_verifier")).toBe(false);
    expect(flow.exchanged).toEqual([[CODE, "verifier-secret"]]);
  });

  it.each(["cancel", "dismiss"])("resolves to null without an exchange on %s", async (type) => {
    const flow = steps(undefined, type);
    await expect(runSignIn(flow)).resolves.toBeNull();
    expect(flow.exchanged).toEqual([]);
  });

  it.each([
    ["a wrong state", `${CONFIG.redirectUri}?code=${CODE}&state=other`],
    ["a missing state", `${CONFIG.redirectUri}?code=${CODE}`],
    ["two states", `${CONFIG.redirectUri}?code=${CODE}&state=state-secret&state=state-secret`],
    ["two codes", `${CONFIG.redirectUri}?code=${CODE}&code=${CODE}&state=state-secret`],
    ["a short code", `${CONFIG.redirectUri}?code=abc&state=state-secret`],
    ["another app's scheme", `com.evil.app://oauth/callback?code=${CODE}&state=state-secret`],
    ["a fragment", `${CONFIG.redirectUri}?code=${CODE}&state=state-secret#x`],
    ["no URL", undefined],
  ])("refuses %s without an exchange", async (_label, url) => {
    const flow = steps(url);
    expect(await failureCode(runSignIn(flow))).toBe("bad_response");
    expect(flow.exchanged).toEqual([]);
  });
});

describe("readTokenResponse", () => {
  it("returns a valid credential", () => {
    expect(readTokenResponse({ access_token: TOKEN, token_type: "bearer", expires_in: 3600 })).toBe(TOKEN);
  });

  it.each([
    null,
    {},
    { access_token: "agk.x.y", token_type: "bearer", expires_in: 3600 },
    { access_token: TOKEN, token_type: "Bearer", expires_in: 3600 },
    { access_token: TOKEN, token_type: "bearer", expires_in: 0 },
    { access_token: TOKEN, token_type: "bearer", expires_in: MAX_SESSION_SECONDS + 1 },
    { access_token: TOKEN, token_type: "bearer", expires_in: 1.5 },
  ])("refuses %p", (body) => {
    expect(() => readTokenResponse(body)).toThrow(SignInError);
  });
});

it("makes base64 URL-safe without padding", () => {
  expect(base64Url("ab+/cd==")).toBe("ab-_cd");
});
