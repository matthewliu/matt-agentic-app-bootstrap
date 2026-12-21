// Serve client/dist for the accessibility tests, in the same order as the
// backend (app/web_client.py): the exact file, `<path>.html`,
// `<path>/index.html`, then `+not-found.html` with status 404.
// The tests mock `/auth/*` and `/api/*` in the browser, so this serves files only.
import { createReadStream, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, normalize, resolve, sep } from "node:path";

const root = resolve(process.argv[2] ?? "dist");
const port = Number(process.env.PORT ?? 4173);
const types = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".svg": "image/svg+xml",
  ".ttf": "font/ttf",
};

function isFile(path) {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

function find(pathname) {
  const relative = normalize(decodeURIComponent(pathname)).replace(/^[/\\]+|[/\\]+$/g, "");
  const base = relative || "index.html";
  for (const candidate of [base, `${base}.html`, join(base, "index.html")]) {
    const path = resolve(root, candidate);
    if ((path === root || path.startsWith(root + sep)) && isFile(path)) return [path, 200];
  }
  return [join(root, "+not-found.html"), 404];
}

createServer((request, response) => {
  const [path, status] = find(new URL(request.url ?? "/", "http://localhost").pathname);
  response.writeHead(status, { "Content-Type": types[extname(path)] ?? "application/octet-stream" });
  createReadStream(path).pipe(response);
}).listen(port, "127.0.0.1");
