import { useSyncExternalStore } from "react";
import { getEmbedRoot, getOmnigentHostConfig } from "./host";
import { isNativeShell } from "./nativeBridge";
import { withBasePath } from "./basePath";

interface InstallPrompt extends Event {
  prompt: () => Promise<{ outcome: "accepted" | "dismissed" }>;
}

let pendingPrompt: InstallPrompt | null = null;
const listeners = new Set<() => void>();

export function isStandaloneWeb(): boolean {
  return !isNativeShell() && !getEmbedRoot() && !getOmnigentHostConfig().fetcher;
}

export function appWindowHref(conversationId?: string): string {
  return withBasePath(conversationId ? `/c/${encodeURIComponent(conversationId)}` : "/");
}

function notify(): void {
  for (const listener of listeners) listener();
}

function isInstalled(): boolean {
  return ["standalone", "minimal-ui", "window-controls-overlay"].some(
    (mode) => window.matchMedia(`(display-mode: ${mode})`).matches,
  );
}

/** Capture before Settings mounts, since the browser only supplies a prompt once. */
export function initInstallPrompt(): () => void {
  if (!isStandaloneWeb()) return () => {};
  const capture = (event: Event) => {
    event.preventDefault();
    pendingPrompt = event as InstallPrompt;
    notify();
  };
  const clear = () => {
    pendingPrompt = null;
    notify();
  };
  const media = ["standalone", "minimal-ui", "window-controls-overlay"].map((mode) =>
    window.matchMedia(`(display-mode: ${mode})`),
  );
  window.addEventListener("beforeinstallprompt", capture);
  window.addEventListener("appinstalled", clear);
  for (const query of media) query.addEventListener("change", notify);
  return () => {
    window.removeEventListener("beforeinstallprompt", capture);
    window.removeEventListener("appinstalled", clear);
    for (const query of media) query.removeEventListener("change", notify);
    clear();
  };
}

export function useCanInstall(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => isStandaloneWeb() && pendingPrompt !== null && !isInstalled(),
    () => false,
  );
}

/** Call directly from a user gesture; each browser prompt is single-use. */
export async function installApp(): Promise<void> {
  const prompt = pendingPrompt;
  pendingPrompt = null;
  notify();
  if (prompt) await prompt.prompt();
}
