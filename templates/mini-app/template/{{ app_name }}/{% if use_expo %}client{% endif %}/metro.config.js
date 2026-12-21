// Metro bundles the app for the web, iOS, and Android.
//
// Development only: Metro serves the web app on http://localhost:8081 and
// forwards the backend paths below to the FastAPI server, so the browser
// sees one origin and the session cookie works like production. The Host
// header is kept, so the backend builds its Google callback URL for :8081
// (`[auth].app_base_url` in config/app.toml). `expo export` does not use
// this proxy; in production FastAPI serves the exported files itself.

const http = require("node:http");
const { getDefaultConfig } = require("expo/metro-config");
const { withNativeWind } = require("nativewind/metro");

const BACKEND = new URL(process.env.API_PROXY_TARGET || "http://127.0.0.1:8000");
const BACKEND_PATHS = ["/api/", "/auth/", "/health", "/robots.txt", "/sitemap.xml", "/llms.txt"];

function isBackendPath(url) {
  const path = (url || "").split("?")[0];
  return BACKEND_PATHS.some((prefix) => (prefix.endsWith("/") ? path.startsWith(prefix) : path === prefix));
}

function proxy(req, res) {
  const upstream = http.request(
    {
      hostname: BACKEND.hostname,
      port: BACKEND.port,
      method: req.method,
      path: req.url,
      headers: req.headers,
    },
    (response) => {
      // Redirects and Set-Cookie pass through unchanged; nothing is followed.
      res.writeHead(response.statusCode || 502, response.headers);
      response.pipe(res);
    },
  );
  upstream.on("error", () => {
    if (!res.headersSent) res.writeHead(502, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ detail: "backend_unreachable" }));
  });
  req.pipe(upstream);
}

const config = getDefaultConfig(__dirname);

const previous = config.server.enhanceMiddleware;
config.server.enhanceMiddleware = (middleware, server) => {
  const next = previous ? previous(middleware, server) : middleware;
  return (req, res, done) => (isBackendPath(req.url) ? proxy(req, res) : next(req, res, done));
};

module.exports = withNativeWind(config, { input: "./global.css", inlineRem: 16 });
