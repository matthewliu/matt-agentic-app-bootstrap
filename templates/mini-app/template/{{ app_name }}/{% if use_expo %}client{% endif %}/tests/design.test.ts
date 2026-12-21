/**
 * Design rules that keep `src/design/tokens.ts` the one source of values.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { colorVariable, kebab, rgbChannels } from "@/design/names";
import { tokens } from "@/design/tokens";

const ROOT = join(__dirname, "..");
const SRC = join(ROOT, "src");

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx|css)$/.test(name) ? [path] : [];
  });
}

/** Token files may hold hex colors: the host tokens and a theme recipe's tokens. */
function isTokenFile(path: string): boolean {
  const rel = relative(ROOT, path).split("\\").join("/");
  return rel === "src/design/tokens.ts" || /^src\/themes\/[^/]+\/tokens\.ts$/.test(rel);
}

describe("tokens", () => {
  it("gives light and dark mode the same color keys", () => {
    expect(Object.keys(tokens.dark).sort()).toEqual(Object.keys(tokens.light).sort());
  });

  it("uses six-digit hex colors", () => {
    for (const hex of [...Object.values(tokens.light), ...Object.values(tokens.dark)]) {
      expect(hex).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });

  it("names CSS variables in kebab case", () => {
    expect(kebab("onAccent")).toBe("on-accent");
    expect(kebab("ink2")).toBe("ink2");
    expect(colorVariable("signinBorder")).toBe("--color-signin-border");
    expect(rgbChannels("#4f46e5")).toBe("79 70 229");
  });
});

describe("source files", () => {
  const files = [...sourceFiles(SRC), join(ROOT, "global.css"), join(ROOT, "tailwind.config.ts")];

  it("hold no hex colors outside the token files", () => {
    const offenders = files
      .filter((path) => !isTokenFile(path))
      .filter((path) => /#[0-9a-f]{3,8}\b/i.test(readFileSync(path, "utf8").replace(/href="#\w+"/g, "")))
      .map((path) => relative(ROOT, path));
    expect(offenders).toEqual([]);
  });

  it("import lucide icons one at a time, never the whole set", () => {
    const offenders = files
      .filter((path) => /from\s+["']lucide-react-native["']/.test(readFileSync(path, "utf8")))
      .map((path) => relative(ROOT, path));
    expect(offenders).toEqual([]);
  });
});
