import { afterEach, describe, expect, it, vi } from "vitest";
import {
  isConversationViewed,
  notificationScope,
  trackConversationPresence,
} from "./windowPresence";

let dispose: (() => void) | undefined;
afterEach(() => {
  dispose?.();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete window.__OMNIGENT_BASE_PATH__;
});

describe("window presence", () => {
  it("scopes notifications by deployment and identity", () => {
    const root = notificationScope("alice");
    window.__OMNIGENT_BASE_PATH__ = "/other";
    expect(notificationScope("alice")).not.toBe(root);
    expect(notificationScope("bob")).not.toBe(notificationScope("alice"));
  });

  it("holds focused conversation presence and releases it on blur and disposal", async () => {
    const held = new Set<string>();
    const request = vi.fn(
      async (name: string, _options: unknown, callback: () => Promise<void> | undefined) => {
        held.add(name);
        await callback();
        held.delete(name);
      },
    );
    vi.stubGlobal("navigator", {
      locks: { request, query: async () => ({ held: [...held].map((name) => ({ name })) }) },
    });
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    const scope = notificationScope("alice");
    dispose = trackConversationPresence(scope, "one");
    expect(await isConversationViewed(scope, "one")).toBe(true);
    expect(await isConversationViewed(scope, "two")).toBe(false);
    window.dispatchEvent(new Event("blur"));
    await Promise.resolve();
    expect(await isConversationViewed(scope, "one")).toBe(false);
    window.dispatchEvent(new Event("focus"));
    expect(await isConversationViewed(scope, "one")).toBe(true);
    dispose();
    await Promise.resolve();
    expect(await isConversationViewed(scope, "one")).toBe(false);
  });
});
