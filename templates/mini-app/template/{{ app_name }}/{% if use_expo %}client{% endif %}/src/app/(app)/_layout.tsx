/**
 * The sign-in gate for every screen in `(app)`. Theme recipes add screens
 * here and may wrap the outlet in their own frame, but this gate stays in
 * charge: no screen in `(app)` renders until the session is `signed_in`.
 *
 * The static web export renders this gate in its `loading` state, so the
 * exported HTML for these routes holds no user data.
 */

import { Redirect, Slot, usePathname } from "expo-router";
import { ActivityIndicator, View } from "react-native";

import { APP_NAME } from "@/app-info";
import { Button } from "@/components/button";
import { Page } from "@/components/page";
import { Text } from "@/components/text";
import { useSession } from "@/session";

export default function SignedInLayout() {
  const { status, refresh } = useSession();
  const pathname = usePathname();

  if (status === "signed_in") return <Slot />;

  if (status === "loading") {
    return (
      <View className="flex-1 items-center justify-center bg-canvas" aria-busy>
        <ActivityIndicator accessibilityLabel="Loading" />
      </View>
    );
  }

  if (status === "error") {
    return (
      <Page title={`Connection problem · ${APP_NAME}`}>
        <View role="alert" className="gap-sm">
          <Text variant="h1">Could not reach the app server</Text>
          <Text variant="muted">Check your connection, then try again.</Text>
        </View>
        <Button onPress={() => void refresh()} className="self-start">
          <Text>Try again</Text>
        </Button>
      </Page>
    );
  }

  // signed_out, not_allowed, and not_configured: the login page explains each.
  return <Redirect href={`/login?next=${encodeURIComponent(pathname)}` as never} />;
}
