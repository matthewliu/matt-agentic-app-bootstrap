import { render } from "@testing-library/react-native";

import Login from "@/app/login";
import { openServerPage } from "@/session/server-page";

const AUTHORIZE_NEXT = "/auth/mobile/authorize?code_challenge=c&state=s";
// jest.mock factories may use outer names only when they start with `mock`.
const mockRedirects: string[] = [];
let mockNext = AUTHORIZE_NEXT;

jest.mock("expo-router", () => ({
  Redirect: ({ href }: { href: string }) => {
    mockRedirects.push(href);
    return null;
  },
  useLocalSearchParams: () => ({ next: mockNext }),
}));

jest.mock("@/analytics/page-view", () => ({ usePageView: () => undefined }));

jest.mock("@/session", () => ({
  ...jest.requireActual("@/session"),
  useSession: () => ({ status: "signed_in", signIn: jest.fn() }),
}));

jest.mock("@/session/server-page", () => ({
  ...jest.requireActual("@/session/server-page"),
  openServerPage: jest.fn(),
}));

beforeEach(() => {
  mockRedirects.length = 0;
  jest.mocked(openServerPage).mockClear();
});

// The backend sends a browser to /login with the phone sign-in confirmation
// as `next`. That page is served by the backend, so the router cannot open it.
it("loads a server page in `next` as a full page", async () => {
  mockNext = AUTHORIZE_NEXT;
  await render(<Login />);
  expect(openServerPage).toHaveBeenCalledWith(AUTHORIZE_NEXT);
  expect(mockRedirects).toEqual([]);
});

it("routes to an app screen in `next` as before", async () => {
  mockNext = "/home?tab=1";
  await render(<Login />);
  expect(mockRedirects).toEqual(["/home?tab=1"]);
  expect(openServerPage).not.toHaveBeenCalled();
});
