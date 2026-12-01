import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initWindowSession, publishSignOut } from "./windowSession";
import { clearSessionDrafts, getSessionDraft, setSessionDraft } from "./sessionDrafts";

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), userId: "alice", native: false }));
vi.mock("./host", () => ({
  hostFetch: mocks.fetch,
  getOmnigentHostConfig: () => ({}),
  getEmbedRoot: () => null,
}));
vi.mock("./identity", () => ({
  getCurrentUserId: () => mocks.userId,
  subscribeIdentity: () => () => {},
}));
vi.mock("./nativeBridge", () => ({ isNativeShell: () => mocks.native }));

const channels: FakeChannel[] = [];
class FakeChannel {
  onmessage: ((event: MessageEvent) => void) | null = null;
  closed = false;
  readonly name: string;
  constructor(name: string) {
    this.name = name;
    channels.push(this);
  }
  postMessage(data: unknown) {
    for (const channel of channels) {
      if (channel !== this && !channel.closed && channel.name === this.name)
        channel.onmessage?.({ data } as MessageEvent);
    }
  }
  close() {
    this.closed = true;
  }
}

let dispose: (() => void) | undefined;
beforeEach(() => {
  mocks.fetch.mockReset();
  mocks.native = false;
  mocks.userId = "alice";
  vi.stubGlobal("BroadcastChannel", FakeChannel);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  clearSessionDrafts();
  setSessionDraft("chat", { text: "private draft", files: [] });
});
afterEach(() => {
  dispose?.();
  channels.length = 0;
  sessionStorage.clear();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete window.__OMNIGENT_BASE_PATH__;
});

async function focusAndSettle() {
  window.dispatchEvent(new Event("focus"));
  await new Promise((resolve) => {
    setTimeout(resolve, 0);
  });
}

describe("window authentication", () => {
  it("clears drafts and invalidates peers exactly once after a confirmed logout", () => {
    const invalidate = vi.fn();
    const navigate = vi.fn();
    dispose = initWindowSession(invalidate, navigate);
    publishSignOut();
    publishSignOut();
    setSessionDraft("chat", { text: "late cleanup", files: [] });
    expect(getSessionDraft("chat")).toBeUndefined();
    expect(invalidate).toHaveBeenCalledOnce();
    expect(navigate).toHaveBeenCalledExactlyOnceWith("/login");
  });

  it("does not sign out a separate deployment on the same origin", () => {
    const navigate = vi.fn();
    dispose = initWindowSession(vi.fn(), navigate);
    window.__OMNIGENT_BASE_PATH__ = "/other";
    publishSignOut();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("reloads a stale window after the cookie changes to another user", async () => {
    const invalidate = vi.fn();
    const navigate = vi.fn();
    dispose = initWindowSession(invalidate, navigate);
    mocks.fetch.mockResolvedValue({ ok: true, json: async () => ({ user_id: "bob" }) });
    await focusAndSettle();
    expect(invalidate).toHaveBeenCalledOnce();
    expect(navigate).toHaveBeenCalledWith(window.location.href);
    expect(getSessionDraft("chat")).toBeUndefined();
  });

  it("uses the server login URL on unauthorized focus, but preserves drafts during outages", async () => {
    const navigate = vi.fn();
    dispose = initWindowSession(vi.fn(), navigate);
    mocks.fetch.mockRejectedValueOnce(new Error("offline"));
    await focusAndSettle();
    expect(getSessionDraft("chat")?.text).toBe("private draft");
    expect(navigate).not.toHaveBeenCalled();
    mocks.fetch.mockResolvedValue({
      status: 401,
      json: async () => ({ login_url: "/auth/login" }),
    });
    await focusAndSettle();
    expect(navigate).toHaveBeenCalledWith("/auth/login");
    expect(getSessionDraft("chat")).toBeUndefined();
  });

  it("clears a window before the existing unauthorized redirect", () => {
    const invalidate = vi.fn();
    const navigate = vi.fn();
    dispose = initWindowSession(invalidate, navigate);
    window.dispatchEvent(new Event("omnigent:auth-invalid"));
    expect(invalidate).toHaveBeenCalledOnce();
    expect(navigate).not.toHaveBeenCalled();
    expect(getSessionDraft("chat")).toBeUndefined();
  });

  it("discards drafts from a previous identity when a stale window reloads", () => {
    sessionStorage.setItem("omnigent:auth-user:", "bob");
    const navigate = vi.fn();
    dispose = initWindowSession(vi.fn(), navigate);
    expect(navigate).toHaveBeenCalledWith(window.location.href);
    expect(getSessionDraft("chat")).toBeUndefined();
    expect(sessionStorage.getItem("omnigent:auth-user:")).toBe("alice");
  });

  it("leaves native authentication unchanged", async () => {
    mocks.native = true;
    dispose = initWindowSession(vi.fn(), vi.fn());
    await focusAndSettle();
    expect(mocks.fetch).not.toHaveBeenCalled();
  });
});
