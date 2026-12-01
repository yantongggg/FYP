// Step-up re-authentication (behavioural engine v2).
// Requested when continuous monitoring raises the risk level. The user types
// the reference sentence once; the backend verifies it with the enrolled
// keystroke template (backend/ml_models/keystroke_auth.py). Repeated failures
// lead to sign-out; behaviour alone never locks the account.
import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

const REFERENCE_SENTENCE = 'The quick brown fox jumps over the lazy dog.';

export default function ReAuth() {
  const { userData, logout } = useAuth();
  const navigate = useNavigate();
  const [typed, setTyped] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const keys = useRef<any[]>([]);
  const returnTo = new URLSearchParams(window.location.search).get('return') || '/dashboard';

  useEffect(() => { keys.current = []; }, []);

  const onKey = (e: React.KeyboardEvent, type: 'keydown' | 'keyup') => {
    keys.current.push({ key: e.key, code: e.code, timestamp: Date.now(), type });
  };

  const submit = async () => {
    if (!userData?.uid) return;
    setBusy(true);
    try {
      const r = await fetch('http://localhost:5000/api/behavioral-reauth', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userData.uid, keystrokes: keys.current })
      });
      const j = await r.json();
      if (j.verified) {
        navigate(returnTo);
        return;
      }
      if (j.recommended_action === 'lock_recommended') {
        await logout();
        navigate('/login?reason=security_reauth_failed');
        return;
      }
      setMessage(j.status === 'invalid_sample'
        ? 'Please type the sentence exactly, without corrections.'
        : j.status === 'not_enrolled'
          ? 'No typing profile is enrolled for this account. Please contact support.'
          : `Verification did not match (${j.failed_step_ups} failed attempt(s)). Please try again.`);
    } finally {
      keys.current = [];
      setTyped('');
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <div className="glass-card rounded-lg p-6 max-w-xl w-full">
        <h1 className="text-xl font-bold text-cyan-400 mb-2">Please confirm it is you</h1>
        <p className="text-gray-300 text-sm mb-4">Unusual activity was noticed during this session. Type the sentence below at your normal speed.</p>
        <p className="font-mono text-green-400 mb-2">{REFERENCE_SENTENCE}</p>
        <textarea className="w-full p-2 rounded bg-black/30 border border-green-500/30 text-green-400 font-mono" rows={2}
          value={typed} onChange={e => setTyped(e.target.value)} onPaste={e => e.preventDefault()}
          onKeyDown={e => onKey(e, 'keydown')} onKeyUp={e => onKey(e, 'keyup')} />
        {message && <p className="text-yellow-400 text-sm mt-2">{message}</p>}
        <button className="terminal-button px-4 py-2 rounded mt-3" disabled={busy || typed !== REFERENCE_SENTENCE} onClick={submit}>
          Verify
        </button>
      </div>
    </div>
  );
}
