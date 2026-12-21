import { Link } from "expo-router";

import { Page } from "@/components/page";
import { Text } from "@/components/text";

// The static export does not apply `generateMetadata` to `+not-found`.
// `scripts/after-export.mjs` adds the same <title> to the exported file, and
// `Page` sets it again when the page loads. The
// backend sends this page with status 404 and `X-Robots-Tag: noindex`
// (app/web_client.py).
export default function NotFound() {
  return (
    <Page title="Page not found">
      <Text variant="h1">Page not found</Text>
      <Text variant="muted">This page does not exist.</Text>
      <Link href="/" className="flex min-h-11 flex-row items-center self-start">
        {/* Ink, not accent: the accent is a fill color and is below 4.5:1 as dark-mode text. */}
        <Text className="text-ink underline">Go to the start page</Text>
      </Link>
    </Page>
  );
}
