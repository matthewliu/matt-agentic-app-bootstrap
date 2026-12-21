import { Link } from "expo-router";
import type { ReactNode } from "react";
import { ScrollView, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { APP_NAME } from "@/app-info";
import { AppearanceToggle } from "@/components/appearance-toggle";
import { PageTitle } from "@/components/page-title";
import { SkipLink } from "@/components/skip-link";
import { Text } from "@/components/text";
import { cn } from "@/lib/utils";

/**
 * The page frame: a skip link (web), a header landmark with the app name and
 * the appearance choice, and a main landmark that holds the page.
 */
export function Page({
  title,
  children,
  headerEnd,
  className,
}: {
  /** The browser tab title. Use the same value as the route's `generateMetadata`. */
  title: string;
  children: ReactNode;
  /** Extra header controls, such as a sign-out button. */
  headerEnd?: ReactNode;
  className?: string;
}) {
  return (
    <SafeAreaView className="flex-1 bg-canvas">
      <PageTitle title={title} />
      <SkipLink />
      <View
        role="banner"
        className="w-full flex-row flex-wrap items-center justify-between gap-md border-b border-border px-lg py-sm"
      >
        <Link href="/" className="flex min-h-11 flex-row items-center rounded-sm">
          <Text className="font-head text-lg font-semibold">{APP_NAME}</Text>
        </Link>
        <View className="flex-row flex-wrap items-center gap-sm">
          <AppearanceToggle />
          {headerEnd}
        </View>
      </View>
      <ScrollView contentContainerClassName="grow">
        <View
          role="main"
          id="main"
          tabIndex={-1}
          className={cn("w-full max-w-3xl self-center gap-lg px-lg py-xl outline-none", className)}
        >
          {children}
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}
