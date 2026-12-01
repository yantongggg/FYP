// Step-up re-authentication (behavioural engine v2; only used when the backend
// has step_up_enabled = true — in monitor-only mode the endpoint answers 409).
// The attempt is bound to the server-issued, single-use challenge and to the
// server session (Authorization: Bearer). Keystroke verification is a weak
// modality, so a stronger fallback is always offered: a full biometric login
// (password + liveness + face), which issues a fresh strong session.
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { authHeaders, getStepUpChallenge, setStepUpChallenge } from '../lib/serverSession';

const REFERENCE_SENTENCE = 'The quick brown fox jumps over the lazy dog.';

export default function ReAuth() {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const [typed, setTyped] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [keys, setKeys] = useState<any[]>([]);
  const returnTo = new URLSearchParams(window.location.search).get('return') || '/dashboard';

  const onKey = (e: React.KeyboardEvent, type: 'keydown' | 'keyup') => {
    const ev = { key: e.key, code: e.code, timestamp: Date.now(), type };
    setKeys(k => [...k, ev]);
  };

  const biometricFallback = async () => {
    await logout();
    navigate(`/login?reason=step_up&return=${encodeURIComponent(returnTo)}`);
  };

  const submit = async () => {
    setBusy(true);
    try {
      const r = await fetch('http://localhost:5000/api/behavioral-reauth', {
        method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ challenge_id: getStepUpChallenge(), keystrokes: keys })
      });
      const j = await r.json();
      if (r.status === 401) { await biometricFallback(); return; }
      if (r.status === 409) {
        setMessage(j.status === 'disabled'
          ? 'Re-authentication is not active on this server.'
          : 'This verification request has expired. Please sign in again with your face.');
        return;
      }
      if (j.verified) { setStepUpChallenge(null); navigate(returnTo); return; }
      if (j.recommended_action === 'lock_recommended' || j.session_revoked) {
        setStepUpChallenge(null);
        await logout();
        navigate('/login?reason=security_reauth_failed');
        return;
      }
      setStepUpChallenge(j.next_challenge_id);
      setMessage(j.status === 'invalid_sample'
        ? 'Please type the sentence exactly, without corrections.'
        : j.status === 'not_enrolled'
          ? 'No typing profile is enrolled for this account. Please sign in again with your face.'
          : `Verification did not match (${j.failed_step_ups} failed attempt(s)). Try again or sign in with your face.`);
    } finally {
      setKeys([]);
      setTyped('');
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <div className="glass-card rounded-lg p-6 max-w-xl w-full">
        <h1 className="text-xl font-bold text-cyan-400 mb-2">Please confirm it is you</h1>
        <p className="text-gray-300 text-sm mb-4">Unusual activity was noticed during this session. Type the sentence below at your normal speed, or sign in again with your face.</p>
        <p className="font-mono text-green-400 mb-2">{REFERENCE_SENTENCE}</p>
        <textarea className="w-full p-2 rounded bg-black/30 border border-green-500/30 text-green-400 font-mono" rows={2}
          value={typed} onChange={e => setTyped(e.target.value)} onPaste={e => e.preventDefault()}
          onKeyDown={e => onKey(e, 'keydown')} onKeyUp={e => onKey(e, 'keyup')} />
        {message && <p className="text-yellow-400 text-sm mt-2">{message}</p>}
        <div className="mt-3 space-x-2">
          <button className="terminal-button px-4 py-2 rounded" disabled={busy || typed !== REFERENCE_SENTENCE} onClick={submit}>
            Verify by typing
          </button>
          <button className="px-4 py-2 rounded border border-cyan-500/40 text-cyan-300" disabled={busy} onClick={biometricFallback}>
            Sign in again with face (stronger)
          </button>
        </div>
      </div>
    </div>
  );
}
