import { getBasePath, withBasePath } from "./basePath";
import { hostFetch } from "./host";
import { getCurrentUserId, subscribeIdentity } from "./identity";
import { isStandaloneWeb } from "./installableApp";
import { discardSessionDrafts } from "./sessionDrafts";
import { clearWindowWorkspaceState } from "./sessionWorkspaceState";

function channelName(): string {
  return `omnigent:auth:${getBasePath()}`;
}

export function clearWindowSession(): void {
  if (!isStandaloneWeb()) return;
  discardSessionDrafts();
  clearWindowWorkspaceState();
}

/** Only call after the server has confirmed that its login cookie was cleared. */
export function publishSignOut(): void {
  if (!isStandaloneWeb()) return;
  clearWindowSession();
  if (typeof BroadcastChannel === "undefined") return;
  const channel = new BroadcastChannel(channelName());
  channel.postMessage({ type: "signed-out", userId: getCurrentUserId() });
  channel.close();
}

/** Revalidate on focus because cookies can change while another window signs in. */
export function initWindowSession(
  onInvalidate: () => void,
  navigate: (target: string) => void = (target) => window.location.replace(target),
): () => void {
  if (!isStandaloneWeb()) return () => {};
  let stopped = false;
  let checking = false;
  let invalidated = false;
  const invalidate = (target: string) => {
    if (stopped || invalidated) return;
    invalidated = true;
    clearWindowSession();
    onInvalidate();
    navigate(target);
  };
  const channel =
    typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(channelName());
  if (channel)
    channel.onmessage = (event: MessageEvent<unknown>) => {
      const data = event.data as { type?: string; userId?: string | null } | null;
      if (data?.type === "signed-out" && data.userId === getCurrentUserId())
        invalidate(withBasePath("/login"));
    };
  const check = async () => {
    const previousUser = getCurrentUserId();
    if (stopped || invalidated || checking || !previousUser || document.hidden) return;
    checking = true;
    try {
      const response = await hostFetch("/v1/me");
      if (stopped) return;
      if (response.status === 401) {
        const data = (await response.json()) as { login_url?: string };
        invalidate(data.login_url || withBasePath("/login"));
      } else if (response.ok) {
        const data = (await response.json()) as { user_id?: string | null };
        if (data.user_id !== undefined && data.user_id !== previousUser)
          invalidate(window.location.href);
      }
    } catch {
      // A network outage is not a sign-out.
    } finally {
      checking = false;
    }
  };
  const rememberIdentity = () => {
    const userId = getCurrentUserId();
    if (userId === null || stopped || invalidated) return;
    try {
      const key = `omnigent:auth-user:${getBasePath()}`;
      const previousUser = window.sessionStorage.getItem(key);
      window.sessionStorage.setItem(key, userId);
      if (previousUser !== null && previousUser !== userId) invalidate(window.location.href);
    } catch {
      // Identity checks still work when session storage is unavailable.
    }
  };
  const unsubscribeIdentity = subscribeIdentity(rememberIdentity);
  rememberIdentity();
  const onUnauthorized = () => {
    if (stopped || invalidated) return;
    invalidated = true;
    clearWindowSession();
    onInvalidate();
  };
  window.addEventListener("omnigent:auth-invalid", onUnauthorized);
  window.addEventListener("focus", check);
  document.addEventListener("visibilitychange", check);
  return () => {
    stopped = true;
    channel?.close();
    unsubscribeIdentity();
    window.removeEventListener("omnigent:auth-invalid", onUnauthorized);
    window.removeEventListener("focus", check);
    document.removeEventListener("visibilitychange", check);
  };
}
