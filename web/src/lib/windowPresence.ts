import { getBasePath } from "./basePath";

export function notificationScope(userId: string | null): string {
  return `omnigent:${JSON.stringify([getBasePath(), userId])}`;
}

function presenceName(scope: string, conversationId: string): string {
  return `${scope}:viewing:${conversationId}`;
}

/** A focused window holds presence; closing or crashing releases it automatically. */
export function trackConversationPresence(scope: string, conversationId: string): () => void {
  if (!navigator.locks) return () => {};
  let release: (() => void) | undefined;
  let generation = 0;
  let disposed = false;
  const update = () => {
    const current = ++generation;
    release?.();
    release = undefined;
    if (disposed || document.hidden || !document.hasFocus()) return;
    void navigator.locks
      .request(presenceName(scope, conversationId), { mode: "shared" }, () => {
        if (disposed || generation !== current) return;
        return new Promise<void>((resolve) => {
          release = resolve;
        });
      })
      .catch(() => {});
  };
  const suspend = () => {
    ++generation;
    release?.();
    release = undefined;
  };
  window.addEventListener("focus", update);
  window.addEventListener("blur", suspend);
  window.addEventListener("pagehide", suspend);
  window.addEventListener("pageshow", update);
  document.addEventListener("visibilitychange", update);
  document.addEventListener("freeze", suspend);
  document.addEventListener("resume", update);
  update();
  return () => {
    disposed = true;
    suspend();
    window.removeEventListener("focus", update);
    window.removeEventListener("blur", suspend);
    window.removeEventListener("pagehide", suspend);
    window.removeEventListener("pageshow", update);
    document.removeEventListener("visibilitychange", update);
    document.removeEventListener("freeze", suspend);
    document.removeEventListener("resume", update);
  };
}

export async function isConversationViewed(
  scope: string,
  conversationId: string,
): Promise<boolean> {
  if (!navigator.locks) return false;
  try {
    const snapshot = await navigator.locks.query();
    return (
      snapshot.held?.some((lock) => lock.name === presenceName(scope, conversationId)) ?? false
    );
  } catch {
    return false;
  }
}
