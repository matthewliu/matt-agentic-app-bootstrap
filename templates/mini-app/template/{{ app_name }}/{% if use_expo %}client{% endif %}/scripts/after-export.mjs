// Runs after `expo export --platform web`.
//
// - `app.json` turns off the Expo Router `/_sitemap` route. The backend
//   serves robots.txt and sitemap.xml for public pages only. An older
//   `_sitemap.html` is removed in case the setting is lost.
// - The static export gives `+not-found.html` no <title>. This script adds
//   one, so the 404 page has a title without JavaScript.
// - The script stops the build when an exported page holds an obvious leak
//   of server settings.

import { readdir, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// A file path, not a URL path: a folder name with a space must still work.
const DIST = fileURLToPath(new URL("../dist/", import.meta.url));

await rm(join(DIST, "_sitemap.html"), { force: true });

const NOT_FOUND = join(DIST, "+not-found.html");
const notFound = await readFile(NOT_FOUND, "utf8");
if (!/<title>/i.test(notFound)) {
  if (!notFound.includes("</head>")) {
    console.error(`Stopped: ${NOT_FOUND} has no </head>, so its <title> cannot be added.`);
    process.exit(1);
  }
  await writeFile(NOT_FOUND, notFound.replace("</head>", "<title>Page not found</title></head>"));
}

async function htmlFiles(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const nested = await Promise.all(
    entries.map((entry) => {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) return htmlFiles(path);
      return entry.name.endsWith(".html") ? [path] : [];
    }),
  );
  return nested.flat();
}

const FORBIDDEN = [/GOOGLE_CLIENT_SECRET/, /SESSION_SECRET/, /DATABASE_URL/, /\bagk\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/, /\bmbl1\.[A-Za-z0-9_-]{20,}/];

for (const file of await htmlFiles(DIST)) {
  const html = await readFile(file, "utf8");
  const hit = FORBIDDEN.find((pattern) => pattern.test(html));
  if (hit) {
    console.error(`Stopped: ${file} matches ${hit}. Static pages must hold no secrets.`);
    process.exit(1);
  }
}
