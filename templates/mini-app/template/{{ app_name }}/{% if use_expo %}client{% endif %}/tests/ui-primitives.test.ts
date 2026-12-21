// @rn-primitives ships JSX in its published files. Each Jest project in
// package.json lists it in transformIgnorePatterns, so a test can import a
// component built on it. Without that entry this import fails with
// "SyntaxError: Unexpected token '<'" on every platform.
import { Button } from "@/components/button";

it("imports a component built on @rn-primitives", () => {
  expect(typeof Button).toBe("function");
});
