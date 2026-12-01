// Server-issued session token (backend/utils/session_tokens.py).
// Kept in sessionStorage (tab-scoped, cleared when the tab closes). Sent as
// "Authorization: Bearer" to endpoints that derive the user from the session.
const KEY = 'server_session_token';
const CHALLENGE_KEY = 'step_up_challenge_id';

export function setServerSession(token?: string | null) {
  if (token) sessionStorage.setItem(KEY, token);
}

export function getServerSession(): string | null {
  return sessionStorage.getItem(KEY);
}

export function clearServerSession() {
  sessionStorage.removeItem(KEY);
  sessionStorage.removeItem(CHALLENGE_KEY);
}

export function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const t = getServerSession();
  return t ? { ...extra, Authorization: `Bearer ${t}` } : { ...extra };
}

export function setStepUpChallenge(id?: string | null) {
  if (id) sessionStorage.setItem(CHALLENGE_KEY, id);
  else sessionStorage.removeItem(CHALLENGE_KEY);
}

export function getStepUpChallenge(): string | null {
  return sessionStorage.getItem(CHALLENGE_KEY);
}
