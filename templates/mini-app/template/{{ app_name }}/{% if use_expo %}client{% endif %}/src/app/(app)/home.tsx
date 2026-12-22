/**
 * The signed-in starter screen: who is signed in, and Sign out. Replace it
 * with your own screens; docs/add-a-resource.md lists the steps.
 */

import type { Metadata } from "expo-router/server";
import { useEffect } from "react";
import { View } from "react-native";

import { usePageView } from "@/analytics/page-view";
import { APP_NAME } from "@/app-info";
import { Button } from "@/components/button";
import { Page } from "@/components/page";
import { Text } from "@/components/text";
import { useSession } from "@/session";

const TITLE = `Home · ${APP_NAME}`;

export function generateMetadata(): Metadata {
  return { title: TITLE, robots: { index: false } };
}

export default function Home() {
  usePageView("/home");
  const { email, signOut, apiFetch } = useSession();

  // GET /api/me creates the profile on the first visit, with this device's
  // timezone (apiFetch sends X-Timezone). Nothing on screen uses the reply.
  // apiFetch already handles a 401 and a 403 not_allowed; other errors change nothing here.
  useEffect(() => {
    apiFetch("/api/me").catch(() => undefined);
  }, [apiFetch]);

  return (
    <Page
      title={TITLE}
      headerEnd={
        <Button variant="ghost" onPress={() => void signOut()}>
          <Text>Sign out</Text>
        </Button>
      }
    >
      <View className="gap-xs">
        <Text variant="h1">You are signed in</Text>
        {email ? <Text variant="muted">Signed in as {email}</Text> : null}
      </View>
    </Page>
  );
}
