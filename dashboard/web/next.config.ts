import path from "node:path";

import type { NextConfig } from "next";

/**
 * The Hub's pages are plain static files (`out/`), built once per language. The Rust server
 * (../src) embeds them and serves them with the API, the sign-in gate and security headers.
 *
 * `npm run dev` is the one exception: Next's dev server serves the pages and forwards /api/* to
 * the Rust server running on HUB_API_DEV (default http://127.0.0.1:3001).
 */
const isDev = process.env.NODE_ENV === "development";
const apiDev = process.env.HUB_API_DEV ?? "http://127.0.0.1:3001";

const nextConfig: NextConfig = {
  output: isDev ? undefined : "export",
  poweredByHeader: false,
  images: { unoptimized: true },
  turbopack: {
    // The catalog (../catalog/platforms.json) is shared with the Rust server.
    root: path.join(__dirname, ".."),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  ...(isDev
    ? {
        async rewrites() {
          return [{ source: "/api/:path*", destination: `${apiDev}/api/:path*` }];
        },
      }
    : {}),
};

export default nextConfig;
