import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import type { IncomingMessage } from "node:http"
import { defineConfig, createLogger, type ProxyOptions } from "vite"
import react from "@vitejs/plugin-react"
import tailwindcss from "@tailwindcss/vite"

// memoryd listens on loopback only. The dev server proxies /v1 and /health to it and adds the
// console bearer token, read fresh from disk on every request (memoryd rewrites it on each start).
const PORT = process.env.MEMORYLAYER_PORT || "7341"
const TARGET = `http://127.0.0.1:${PORT}`
const HOME = (process.env.MEMORYLAYER_HOME || path.join(os.homedir(), ".memorylayer")).replace(/^~(?=$|\/)/, os.homedir())
const TOKEN_FILE = path.join(HOME, "run", "console.token")

function readToken(): string | null {
  try {
    const t = fs.readFileSync(TOKEN_FILE, "utf8").trim()
    return t || null
  } catch {
    return null
  }
}

type FlaggedReq = IncomingMessage & { mlTokenMissing?: boolean }

const memorydProxy: ProxyOptions = {
  target: TARGET,
  changeOrigin: false,
  configure(proxy) {
    proxy.on("proxyReq", (proxyReq, req: FlaggedReq) => {
      const token = readToken()
      if (token) proxyReq.setHeader("Authorization", `Bearer ${token}`)
      else {
        proxyReq.removeHeader("Authorization")
        req.mlTokenMissing = true
      }
    })
    proxy.on("proxyRes", (proxyRes, req: FlaggedReq) => {
      if (req.mlTokenMissing) proxyRes.headers["x-memorylayer-token"] = "missing"
    })
    // Runs before Vite's own handler, which then sees headersSent and leaves the response alone.
    proxy.on("error", (_err, _req, res) => {
      if ("writeHead" in res && !res.headersSent && !res.writableEnded) {
        res.writeHead(502, { "Content-Type": "application/json", "x-memorylayer-unreachable": "1" })
        res.end(JSON.stringify({ error: `memoryd is not reachable at ${TARGET}` }))
      }
    })
  },
}

// Vite logs a full stack trace for every failed proxy request. The console polls every 3 s,
// so collapse those into one short line at most every 30 s.
const logger = createLogger()
const baseError = logger.error.bind(logger)
let lastProxyError = 0
logger.error = (msg, opts) => {
  if (msg.includes("http proxy error")) {
    const now = Date.now()
    if (now - lastProxyError > 30_000) {
      lastProxyError = now
      logger.warn(`memoryd not reachable at ${TARGET} (proxy errors muted for 30 s)`, { timestamp: true })
    }
    return
  }
  baseError(msg, opts)
}

export default defineConfig({
  customLogger: logger,
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  // Relative asset paths so the same build works under Tauri's custom protocol.
  base: "./",
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: { "/v1": memorydProxy, "/health": memorydProxy },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    proxy: { "/v1": memorydProxy, "/health": memorydProxy },
  },
  build: {
    target: "es2022",
    chunkSizeWarningLimit: 1200,
  },
})
