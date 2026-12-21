// Expo's lint rules, including the React Hooks and React Compiler checks.
// `pnpm run lint` (`expo lint`) runs them, and CI fails on an error.
// https://docs.expo.dev/guides/using-eslint/
const { defineConfig } = require("eslint/config");
const expoConfig = require("eslint-config-expo/flat");

module.exports = defineConfig([
  expoConfig,
  {
    ignores: ["dist/*"],
  },
]);
