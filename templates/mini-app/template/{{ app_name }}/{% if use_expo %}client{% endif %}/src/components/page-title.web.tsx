import Head from "expo-router/head";

/**
 * Sets the browser tab title, also after client navigation.
 *
 * `generateMetadata` writes the title into the exported HTML only. Without
 * this, the title stays the one from the first page loaded. Pass the same
 * value that the route's `generateMetadata` returns.
 */
export function PageTitle({ title }: { title: string }) {
  return (
    <Head>
      <title>{title}</title>
    </Head>
  );
}
