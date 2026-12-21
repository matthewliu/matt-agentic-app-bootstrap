import { render, screen } from "@testing-library/react-native";
import type { ReactNode } from "react";
import { StyleSheet, type ImageStyle } from "react-native";

import Login from "@/app/login";

jest.mock("expo-router", () => ({
  Redirect: () => null,
  useLocalSearchParams: () => ({}),
}));

jest.mock("@/components/page", () => {
  const { View: Frame } = jest.requireActual<typeof import("react-native")>("react-native");
  return { Page: ({ children }: { children: ReactNode }) => <Frame>{children}</Frame> };
});

jest.mock("@/session", () => ({
  ...jest.requireActual("@/session"),
  useSession: () => ({ status: "signed_out", signIn: jest.fn() }),
}));

// React Native Web ignores a className size on Image, so the 78 px source
// image showed at full size on the web sign-in page. The size must be an
// explicit style, which every platform applies.
it("gives the Google logo an explicit 20 px size", async () => {
  await render(<Login />);
  expect(screen.getByText("Sign in with Google")).toBeTruthy();

  const images = hostNodes(screen.toJSON(), "Image");
  expect(images).toHaveLength(1);
  const style = images[0]?.props.style as ImageStyle | ImageStyle[] | undefined;
  expect(StyleSheet.flatten(style)).toMatchObject({ width: 20, height: 20 });
});

type Node = { type: string; props: Record<string, unknown>; children: (Node | string)[] | null };

/** The logo is aria-hidden, so the accessible queries skip it. Walk the tree. */
function hostNodes(tree: unknown, type: string): Node[] {
  const roots = (Array.isArray(tree) ? tree : [tree]) as (Node | string | null)[];
  return roots.flatMap((node) => {
    if (!node || typeof node === "string") return [];
    return [...(node.type === type ? [node] : []), ...hostNodes(node.children ?? [], type)];
  });
}
