import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { pipeline } from "node:stream";

import { DIST, ROOT, SRC } from "./lib/project.mjs";

const useDist = process.argv.includes("--dist");
const host = "127.0.0.1";
const port = Number(process.env.PORT || 5173);
const backendHost = process.env.AMBIENT_API_HOST || "127.0.0.1";
const backendPort = Number(process.env.AMBIENT_API_PORT || 8766);

const RESERVED_PREFIXES = ["/api/", "/docs", "/redoc"];
const CONTENT_TYPES = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
]);

function isReservedPath(pathname) {
  return RESERVED_PREFIXES.some((prefix) => pathname === prefix.replace(/\/$/, "") || pathname.startsWith(prefix));
}

function proxy(req, res) {
  const headers = { ...req.headers, host: `${backendHost}:${backendPort}` };
  const upstream = http.request(
    { host: backendHost, port: backendPort, method: req.method, path: req.url, headers },
    (response) => {
      res.writeHead(response.statusCode || 502, response.headers);
      pipeline(response, res, () => {});
    },
  );

  upstream.on("error", (error) => {
    if (!res.headersSent) res.writeHead(502, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({
      error: { code: "dev_proxy_error", message: error.message, request_id: "dev-proxy" },
    }));
  });
  pipeline(req, upstream, () => {});
}

function safeFile(base, requestPath) {
  const cleaned = decodeURIComponent(requestPath).replace(/^\/+/, "");
  const resolved = path.resolve(base, cleaned);
  return resolved === base || resolved.startsWith(`${base}${path.sep}`) ? resolved : null;
}

function sendFile(res, file, cache = "no-cache") {
  if (!file || !fs.existsSync(file) || !fs.statSync(file).isFile()) return false;
  res.writeHead(200, {
    "content-type": CONTENT_TYPES.get(path.extname(file)) || "application/octet-stream",
    "cache-control": cache,
  });
  fs.createReadStream(file).pipe(res);
  return true;
}

function sendStatus(res, status, message = "") {
  res.writeHead(status);
  res.end(message);
}

function renderDevIndex(res) {
  let html = fs.readFileSync(path.join(SRC, "index.html"), "utf8");
  html = html
    .replace("__APP_ASSET__", "/src/app.js")
    .replace("__STYLE_ASSET__", "/src/styles.css");
  res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-cache" });
  res.end(html);
}

function serveDist(url, req, res) {
  const exact = safeFile(DIST, url.pathname);
  const cache = url.pathname.startsWith("/assets/")
    ? "public, max-age=31536000, immutable"
    : "no-cache";
  if (sendFile(res, exact, cache)) return;

  const accept = req.headers.accept || "";
  if (accept.includes("text/html") || url.pathname === "/") {
    sendFile(res, path.join(DIST, "index.html"));
    return;
  }
  sendStatus(res, 404, "Not Found");
}

function serveSource(url, req, res) {
  if (url.pathname.startsWith("/src/")) {
    if (!sendFile(res, safeFile(ROOT, url.pathname))) sendStatus(res, 404, "Not Found");
    return;
  }
  if (url.pathname === "/favicon.ico") {
    sendStatus(res, 204);
    return;
  }

  const accept = req.headers.accept || "";
  if (url.pathname === "/" || accept.includes("text/html")) {
    renderDevIndex(res);
    return;
  }
  sendStatus(res, 404, "Not Found");
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host || `${host}:${port}`}`);
  if (isReservedPath(url.pathname)) {
    proxy(req, res);
    return;
  }
  if (!["GET", "HEAD"].includes(req.method || "GET")) {
    sendStatus(res, 405, "Method Not Allowed");
    return;
  }

  if (useDist) serveDist(url, req, res);
  else serveSource(url, req, res);
});

server.listen(port, host, () => {
  console.log(`Ambient UI ${useDist ? "preview" : "dev"}: http://${host}:${port}`);
  console.log(`Proxy API: http://${backendHost}:${backendPort}`);
});
