import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  appWindowHref,
  initInstallPrompt,
  installApp,
  isStandaloneWeb,
  useCanInstall,
} from "./installableApp";
import * as host from "./host";
import * as native from "./nativeBridge";

let dispose: (() => void) | undefined;
afterEach(() => {
  cleanup();
  dispose?.();
  dispose = undefined;
  delete window.__OMNIGENT_BASE_PATH__;
  vi.restoreAllMocks();
});

describe("installable app", () => {
  it("captures installation before Settings mounts and consumes prompts once", async () => {
    dispose = initInstallPrompt();
    const prompt = vi.fn().mockResolvedValue({ outcome: "dismissed" });
    const event = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), { prompt });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    const { result } = renderHook(useCanInstall);
    expect(result.current).toBe(true);
    await act(async () => {
      await installApp();
      await installApp();
    });
    expect(prompt).toHaveBeenCalledOnce();
    expect(result.current).toBe(false);
    act(() => window.dispatchEvent(Object.assign(new Event("beforeinstallprompt"), { prompt })));
    expect(result.current).toBe(true);
    act(() => window.dispatchEvent(new Event("appinstalled")));
    expect(result.current).toBe(false);
  });

  it("clears a rejected prompt and allows a subsequent browser event", async () => {
    dispose = initInstallPrompt();
    window.dispatchEvent(
      Object.assign(new Event("beforeinstallprompt"), {
        prompt: vi.fn().mockRejectedValue(new Error("blocked")),
      }),
    );
    await expect(installApp()).rejects.toThrow("blocked");
    const { result } = renderHook(useCanInstall);
    expect(result.current).toBe(false);
  });

  it("hides installation in installed and native windows", () => {
    dispose = initInstallPrompt();
    window.dispatchEvent(Object.assign(new Event("beforeinstallprompt"), { prompt: vi.fn() }));
    vi.spyOn(window, "matchMedia").mockImplementation(
      (query) =>
        ({
          matches: query.includes("standalone"),
          addEventListener() {},
          removeEventListener() {},
        }) as unknown as MediaQueryList,
    );
    const { result } = renderHook(useCanInstall);
    expect(result.current).toBe(false);
    vi.spyOn(native, "isNativeShell").mockReturnValue(true);
    expect(isStandaloneWeb()).toBe(false);
  });

  it("keeps window links within the deployment and encodes conversation ids", () => {
    window.__OMNIGENT_BASE_PATH__ = "/proxy/6767";
    expect(appWindowHref()).toBe("/proxy/6767/");
    expect(appWindowHref("a/b?c")).toBe("/proxy/6767/c/a%2Fb%3Fc");
  });

  it("does not expose installation inside an embedding host", () => {
    vi.spyOn(host, "getOmnigentHostConfig").mockReturnValue({ fetcher: vi.fn() });
    expect(isStandaloneWeb()).toBe(false);
    dispose = initInstallPrompt();
    window.dispatchEvent(Object.assign(new Event("beforeinstallprompt"), { prompt: vi.fn() }));
    const { result } = renderHook(useCanInstall);
    expect(result.current).toBe(false);
  });
});
