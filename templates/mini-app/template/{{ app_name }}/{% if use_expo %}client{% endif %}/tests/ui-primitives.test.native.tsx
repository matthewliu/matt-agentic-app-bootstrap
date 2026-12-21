import { render, screen } from "@testing-library/react-native";

import { Button } from "@/components/button";
import { Text } from "@/components/text";

// A recipe screen test renders kit components without mocking
// @rn-primitives. See ui-primitives.test.ts for the transform it needs.
it("renders a button built on @rn-primitives", async () => {
  await render(
    <Button accessibilityLabel="Save">
      <Text>Save</Text>
    </Button>,
  );
  expect(screen.getByText("Save")).toBeTruthy();
});
