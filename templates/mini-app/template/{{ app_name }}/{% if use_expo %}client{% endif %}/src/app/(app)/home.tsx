/**
 * The signed-in starter screen: a list of the person's own items, with add
 * and delete. It calls the same `/api/items` routes as the CLI and the MCP
 * server (`items_list`, `items_create`, `items_delete`). Replace it with
 * your own screens.
 */

import type { Metadata } from "expo-router/server";
import { useEffect, useRef, useState } from "react";
import { TextInput, View } from "react-native";
import * as Label from "@rn-primitives/label";

import { usePageView } from "@/analytics/page-view";
import { APP_NAME } from "@/app-info";
import { Button } from "@/components/button";
import { Page } from "@/components/page";
import { Text } from "@/components/text";
import { ApiError, useSession } from "@/session";

const TITLE = `Home · ${APP_NAME}`;

export function generateMetadata(): Metadata {
  return { title: TITLE, robots: { index: false } };
}

type Item = { id: string; name: string; description: string | null };

export default function Home() {
  usePageView("/home");
  const { email, signOut, apiFetch } = useSession();
  const [items, setItems] = useState<Item[] | null>(null);
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // State changes only in the reply callbacks, never during the effect run.
  // A reply that arrives after unmount or a new apiFetch is dropped.
  useEffect(() => {
    let current = true;
    apiFetch<Item[]>("/api/items").then(
      (list) => {
        if (!current) return;
        setItems(list);
        setProblem(null);
      },
      (error: unknown) => {
        if (!current) return;
        if (!(error instanceof ApiError) || error.status !== 401) setProblem("Could not load your items. Try again.");
      },
    );
    return () => {
      current = false;
    };
  }, [apiFetch]);

  // Enter and the Add button share this guard. The ref blocks a second add
  // before React re-renders. No add before the list loads, so the first
  // list reply cannot hide a new item.
  const savingRef = useRef(false);
  async function add() {
    const trimmed = name.trim();
    if (!trimmed || savingRef.current || items === null) return;
    savingRef.current = true;
    setSaving(true);
    try {
      const created = await apiFetch<Item>("/api/items", { method: "POST", body: { name: trimmed } });
      setItems((current) => [created, ...(current ?? [])]);
      setName("");
      setProblem(null);
    } catch {
      setProblem("Could not add the item. Try again.");
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  async function remove(item: Item) {
    try {
      await apiFetch(`/api/items/${encodeURIComponent(item.id)}`, { method: "DELETE" });
      setItems((current) => (current ?? []).filter((entry) => entry.id !== item.id));
    } catch {
      setProblem(`Could not delete "${item.name}". Try again.`);
    }
  }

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
        <Text variant="h1">Your items</Text>
        {email ? <Text variant="muted">Signed in as {email}</Text> : null}
      </View>

      <View className="gap-sm">
        <Label.Root nativeID="new-item-label">
          <Label.Text className="font-body text-sm font-medium text-ink">New item</Label.Text>
        </Label.Root>
        <View className="flex-row flex-wrap gap-sm">
          <TextInput
            aria-labelledby="new-item-label"
            value={name}
            onChangeText={setName}
            onSubmitEditing={() => void add()}
            maxLength={255}
            returnKeyType="done"
            // The border identifies the empty field, so it uses `muted` (3:1 or more, WCAG 1.4.11), not `border`.
            className="min-h-11 min-w-0 flex-1 rounded-md border border-muted bg-surface px-md font-body text-base text-ink focus:border-focus"
          />
          <Button onPress={() => void add()} disabled={saving || items === null || !name.trim()}>
            <Text>Add</Text>
          </Button>
        </View>
      </View>

      {problem ? (
        <View role="alert">
          <Text className="text-danger">{problem}</Text>
        </View>
      ) : null}

      {items === null ? (
        <Text variant="muted">Loading…</Text>
      ) : items.length === 0 ? (
        <Text variant="muted">No items yet. Add one above.</Text>
      ) : (
        <View role="list" className="gap-sm">
          {items.map((item) => (
            <View
              key={item.id}
              role="listitem"
              className="flex-row items-center justify-between gap-md rounded-md border border-border bg-surface px-md py-sm"
            >
              <Text className="flex-1">{item.name}</Text>
              <Button variant="ghost" onPress={() => void remove(item)} aria-label={`Delete ${item.name}`}>
                <Text>Delete</Text>
              </Button>
            </View>
          ))}
        </View>
      )}
    </Page>
  );
}
