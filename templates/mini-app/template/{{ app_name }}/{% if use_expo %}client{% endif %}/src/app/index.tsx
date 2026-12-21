/**
 * The public landing page. Expo exports it as static HTML at `/`, so search
 * engines and link previews read the title, description, and text without
 * JavaScript. Public pages hold no user data. To add a public page, add a
 * route file and a `PublicPage` to `PUBLIC_PAGES` in `app/routes/llms_txt.py`.
 * Every other page is served with `X-Robots-Tag: noindex` (app/web_client.py).
 */

import { Link } from "expo-router";
import type { Metadata } from "expo-router/server";
import { View } from "react-native";

import { usePageView } from "@/analytics/page-view";
import { APP_DESCRIPTION, APP_NAME } from "@/app-info";
import { Button } from "@/components/button";
import { Page } from "@/components/page";
import { Text } from "@/components/text";

const TITLE = APP_NAME;

export function generateMetadata(): Metadata {
  return {
    title: TITLE,
    description: APP_DESCRIPTION,
    openGraph: { title: APP_NAME, description: APP_DESCRIPTION },
  };
}

export default function Landing() {
  usePageView("/");
  return (
    <Page title={TITLE}>
      <Text variant="h1">{APP_NAME}</Text>
      <Text variant="muted">{APP_DESCRIPTION}</Text>
      <View className="flex-row flex-wrap gap-md">
        {/* Link outside: the web page gets a real <a href> that looks like a button. */}
        <Link href="/home" asChild>
          <Button>
            <Text>Open the app</Text>
          </Button>
        </Link>
      </View>
    </Page>
  );
}
