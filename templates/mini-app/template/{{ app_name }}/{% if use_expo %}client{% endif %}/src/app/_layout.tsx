import "../../global.css";

import { PortalHost } from "@rn-primitives/portal";
import { Stack } from "expo-router";
import { ThemeProvider } from "expo-router/react-navigation";
import { StatusBar } from "expo-status-bar";
import { Platform, View } from "react-native";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { AppearanceProvider, useAppearance } from "@/design/appearance";
import { nativeThemeVars, navigationTheme } from "@/design/theme";
import { SessionProvider } from "@/session";

export { ErrorBoundary } from "expo-router";

function ThemedApp() {
  const { resolved } = useAppearance();
  return (
    <ThemeProvider value={navigationTheme[resolved]}>
      {/*
        iOS and Android: this style sets the color variables. The web gets them
        from the `:root` and `:root.dark` rules in +html.tsx; an inline style
        here would override the `dark` class that the page script sets.
      */}
      <View style={Platform.OS === "web" ? undefined : nativeThemeVars[resolved]} className="flex-1 bg-canvas">
        <StatusBar style={resolved === "dark" ? "light" : "dark"} />
        <Stack screenOptions={{ headerShown: false }} />
        <PortalHost />
      </View>
    </ThemeProvider>
  );
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <AppearanceProvider>
        <SessionProvider>
          <ThemedApp />
        </SessionProvider>
      </AppearanceProvider>
    </SafeAreaProvider>
  );
}
