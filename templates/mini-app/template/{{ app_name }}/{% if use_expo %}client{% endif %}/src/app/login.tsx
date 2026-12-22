/**
 * Sign in with Google. Web: the backend Google flow and session cookie.
 * iOS and Android: the system browser and a device credential. The page
 * never shows text from the URL: an `error` code maps to fixed text.
 */

import { Redirect, useLocalSearchParams } from "expo-router";
import type { Metadata } from "expo-router/server";
import { useEffect, useState } from "react";
import { Image, Platform, View } from "react-native";

import { usePageView } from "@/analytics/page-view";
import { APP_NAME } from "@/app-info";
import { Button } from "@/components/button";
import { Page } from "@/components/page";
import { Text } from "@/components/text";
import { safeNextPath, SignInError, useSession, type SessionStatus } from "@/session";
import { isServerPath, openServerPage } from "@/session/server-page";

const TITLE = `Sign in · ${APP_NAME}`;

export function generateMetadata(): Metadata {
  return { title: TITLE, robots: { index: false } };
}

/** Fixed text per error code. */
export const SIGN_IN_ERRORS = {
  not_allowed:
    "This Google account is not on the list of people who can use this app. " +
    "Sign in with another account, or ask the app operator to add you.",
  email_not_verified:
    "Google has not verified the email address of this account. Verify it with Google, then try again.",
  session_expired: "Your session ended. Sign in again to continue.",
  login_failed: "Sign-in did not finish. Try again.",
  unreachable: "Could not reach the app server. Check your connection, then try again.",
  not_configured: "Sign-in is not set up for this app yet. The operator must set the Google sign-in settings.",
} satisfies Record<string, string>;

type MessageCode = keyof typeof SIGN_IN_ERRORS;

/** Own keys only: a code such as `constructor` must not reach the object prototype. */
function isMessageCode(code: string): code is MessageCode {
  return Object.prototype.hasOwnProperty.call(SIGN_IN_ERRORS, code);
}

export function messageFor(code: string | undefined, status: SessionStatus): string | null {
  if (status === "not_allowed") return SIGN_IN_ERRORS.not_allowed;
  if (status === "not_configured") return SIGN_IN_ERRORS.not_configured;
  if (status === "error") return SIGN_IN_ERRORS.unreachable;
  if (!code) return null;
  return isMessageCode(code) ? SIGN_IN_ERRORS[code] : SIGN_IN_ERRORS.login_failed;
}

export default function Login() {
  usePageView("/login");
  const { status, signIn } = useSession();
  const params = useLocalSearchParams<{ next?: string; error?: string }>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | undefined>();
  const next = safeNextPath(typeof params.next === "string" ? params.next : undefined);

  if (status === "signed_in") {
    // The backend can send a browser here with a server page as `next`, such
    // as the phone sign-in confirmation. The router cannot open that page.
    if (Platform.OS === "web" && isServerPath(next)) return <ServerPage path={next} />;
    return <Redirect href={next as never} />;
  }

  const message = messageFor(failure ?? (typeof params.error === "string" ? params.error : undefined), status);

  async function start() {
    setBusy(true);
    setFailure(undefined);
    try {
      await signIn(next);
    } catch (error) {
      setFailure(error instanceof SignInError && error.code === "unreachable" ? "unreachable" : "login_failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Page title={TITLE} className="max-w-sm">
      <Text variant="h1">Sign in</Text>
      <Text variant="muted">Continue to {APP_NAME}.</Text>
      {message ? (
        <View role="alert" className="rounded-md border border-danger bg-surface p-md">
          <Text className="text-danger">{message}</Text>
        </View>
      ) : null}
      <Button
        variant="secondary"
        onPress={start}
        disabled={busy || status === "loading" || status === "not_configured"}
        aria-busy={busy}
        className="border-signin-border bg-signin-bg"
      >
        {/* Decorative: the button text names the action. The size is an
            explicit style: React Native Web ignores a className size on
            Image, so the 78 px source showed at full size. 20 px is the
            Google brand mark size, not a theme value. */}
        <Image
          source={require("../../assets/google-g.png")}
          alt=""
          aria-hidden
          style={{ width: 20, height: 20 }}
        />
        <Text className="text-signin-ink">Sign in with Google</Text>
      </Button>
      <Text variant="small">Use a Google account approved by the app operator.</Text>
    </Page>
  );
}

function ServerPage({ path }: { path: string }) {
  useEffect(() => openServerPage(path), [path]);
  return null;
}
