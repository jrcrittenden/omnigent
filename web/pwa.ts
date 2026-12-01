import { readFileSync } from "node:fs";
import type { Plugin } from "vite";

export const webManifest = {
  name: "Omnigent",
  short_name: "Omnigent",
  start_url: "./",
  scope: "./",
  display: "standalone",
  background_color: "#0d1218",
  theme_color: "#0d1218",
  launch_handler: { client_mode: "navigate-new" },
  icons: [192, 512].flatMap((size) =>
    ["any", "maskable"].map((purpose) => ({
      src: `pwa-${purpose}-${size}.png`,
      sizes: `${size}x${size}`,
      type: "image/png",
      purpose,
    })),
  ),
};

/** Standalone-only assets; the embed build must not install into its host origin. */
export function installableApp(): Plugin {
  const assets = new Map<string, string | Buffer>([
    ["manifest.webmanifest", JSON.stringify(webManifest)],
    ...webManifest.icons.map(
      ({ src }) =>
        [src, readFileSync(new URL(`./pwa-icons/${src}`, import.meta.url))] as [string, Buffer],
    ),
  ]);
  return {
    name: "omnigent-installable-app",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const name = request.url?.split("?")[0]?.slice(1) ?? "";
        const asset = assets.get(name);
        if (!asset) return next();
        response.setHeader(
          "Content-Type",
          name.endsWith(".png") ? "image/png" : "application/manifest+json",
        );
        response.end(asset);
      });
    },
    generateBundle() {
      for (const [fileName, source] of assets) this.emitFile({ type: "asset", fileName, source });
    },
  };
}
