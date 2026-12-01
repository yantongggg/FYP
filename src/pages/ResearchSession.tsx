// Research data-collection page (consented linked sessions).
// Only routed when VITE_RESEARCH_COLLECTION=1 (see App.tsx) and only usable
// against research/collection/collection_server.py, which refuses sessions
// without an ethics approval ID and a registered consent ID.
// It drives the SAME endpoints as the normal login flow and records derived
// scores, decisions and timings; images are handled exactly as in Login.tsx.
import React, { useEffect, useRef, useState } from 'react';
import BiometricCapture from '../components/BiometricCapture';

const API = 'http://localhost:5000';
const REFERENCE_SENTENCE = 'The quick brown fox jumps over the lazy dog.';
type SessionType = 'genuine' | 'zero_effort_impostor' | 'attack_print' | 'attack_replay';
type Stage = 'setup' | 'password' | 'liveness' | 'face' | 'behaviour' | 'finish' | 'done';
type Status = 'completed' | 'aborted_by_user' | 'system_error' | 'timeout';

interface KeyEv { key: string; code: string; timestamp: number; type: 'keydown' | 'keyup' }
interface MouseEv { x: number; y: number; timestamp: number; type: string }

export default function ResearchSession() {
  const [stage, setStage] = useState<Stage>('setup');
  const [error, setError] = useState('');
  const [config, setConfig] = useState<any>(null);
  const [form, setForm] = useState({
    participant: '', consent_id: '', session_type: 'genuine' as SessionType,
    claimed_identity: '', email: '', password: '', notes: ''
  });
  const [sessionId, setSessionId] = useState('');
  const [appUser, setAppUser] = useState<{ user_id: string; login_challenge_id: string } | null>(null);
  const [typed, setTyped] = useState('');
  const result = useRef<any>({ latency_ms: {} });
  const t = useRef<Record<string, number>>({});
  const keys = useRef<KeyEv[]>([]);
  const mouse = useRef<MouseEv[]>([]);
  const faceImage = useRef<string>('');

  const mark = (name: string) => { t.current[name] = performance.now(); };
  const span = (name: string, a: string, b: string) => {
    if (t.current[a] !== undefined && t.current[b] !== undefined) {
      result.current.latency_ms[name] = Math.round((t.current[b] - t.current[a]) * 1000) / 1000;
    }
  };
  const headers = () => ({ 'Content-Type': 'application/json', 'X-Research-Session': sessionId });

  useEffect(() => {
    fetch(`${API}/api/research/config`).then(r => r.json()).then(setConfig)
      .catch(() => setError('Research collection server not reachable. Start research/collection/collection_server.py.'));
  }, []);

  // Same capture rules as GlobalBehavioralWrapper: 200 ms throttle, 10 px rounding.
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const now = Date.now();
      const last = mouse.current[mouse.current.length - 1];
      if (!last || now - last.timestamp > 200) {
        mouse.current.push({ x: Math.round(e.clientX / 10) * 10, y: Math.round(e.clientY / 10) * 10, timestamp: now, type: 'mousemove' });
        mouse.current = mouse.current.slice(-300);
      }
    };
    const onClick = (e: MouseEvent) => {
      mouse.current.push({ x: Math.round(e.clientX / 10) * 10, y: Math.round(e.clientY / 10) * 10, timestamp: Date.now(), type: 'click' });
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('click', onClick);
    return () => { window.removeEventListener('mousemove', onMove); window.removeEventListener('click', onClick); };
  }, []);

  const start = async () => {
    setError('');
    const r = await fetch(`${API}/api/research/session/start`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ participant: form.participant, consent_id: form.consent_id,
        session_type: form.session_type, claimed_identity: form.claimed_identity })
    });
    const j = await r.json();
    if (!j.success) { setError(j.error); return; }
    setSessionId(j.session_id);
    result.current = { latency_ms: {} };
    t.current = {};
    mark('session_start');
    setStage('password');
  };

  const passwordStep = async () => {
    setError('');
    mark('password_req');
    const r = await fetch(`${API}/api/login`, { method: 'POST', headers: headers(),
      body: JSON.stringify({ email: form.email, password: form.password }) });
    const j = await r.json();
    mark('password_resp');
    span('password_request', 'password_req', 'password_resp');
    if (j.error === 'BIOMETRIC_REQUIRED' && j.login_challenge_id) {
      setAppUser({ user_id: j.user_id, login_challenge_id: j.login_challenge_id });
      mark('liveness_start');
      setStage('liveness');
    } else {
      setError(`Password step did not issue a biometric challenge: ${j.error || 'unknown'}`);
    }
  };

  const onLiveness = (data: any) => {
    mark('liveness_end');
    span('liveness_challenge_total', 'liveness_start', 'liveness_end');
    result.current.liveness_client_passed = !!data?.liveness_validation?.overall_liveness_passed || !!data?.success;
    setStage('face');
  };

  const faceStep = async () => {
    if (!appUser) return;
    mark('face_req');
    const img = faceImage.current.includes(',') ? faceImage.current.split(',')[1] : faceImage.current;
    const r = await fetch(`${API}/api/biometric-login-verify`, { method: 'POST', headers: headers(),
      body: JSON.stringify({ user_id: appUser.user_id, face_image: img, login_challenge_id: appUser.login_challenge_id }) });
    const j = await r.json();
    mark('face_resp');
    span('face_verify_request', 'face_req', 'face_resp');
    result.current.face_similarity = typeof j.similarity_score === 'number' ? j.similarity_score : null;
    result.current.face_decision = !!j.success;
    result.current.face_http_status = r.status;
    mark('typing_start');
    setStage('behaviour');
  };

  const onKey = (e: React.KeyboardEvent, type: 'keydown' | 'keyup') => {
    keys.current.push({ key: e.key, code: e.code, timestamp: Date.now(), type });
  };

  const behaviourStep = async () => {
    if (!appUser) return;
    mark('typing_end');
    span('typing_duration', 'typing_start', 'typing_end');
    mark('beh_req');
    const r = await fetch(`${API}/api/behavioral-check`, { method: 'POST', headers: headers(),
      body: JSON.stringify({ user_id: appUser.user_id, session_id: sessionId, check_type: 'research_linked_session',
        behavioralData: { keystrokes: keys.current.slice(-60), mouseMovements: mouse.current.slice(-100) } }) });
    const j = await r.json();
    mark('beh_resp');
    span('behaviour_request', 'beh_req', 'beh_resp');
    result.current.keystroke_similarity = j.keystroke_similarity ?? null;
    result.current.mouse_similarity = j.mouse_similarity ?? null;
    result.current.behaviour_overall_similarity = j.similarity_score ?? null;
    result.current.behaviour_is_anomaly = j.is_anomaly ?? null;
    result.current.reference_sentence_exact = typed === REFERENCE_SENTENCE;
    setStage('finish');
  };

  const finish = async (status: Status) => {
    mark('session_end');
    span('session_total', 'session_start', 'session_end');
    const r = await fetch(`${API}/api/research/session/finish`, { method: 'POST', headers: headers(),
      body: JSON.stringify({ ...result.current, session_id: sessionId, attempt_status: status,
        app_user_id: appUser?.user_id, notes: form.notes,
        frontend_build: import.meta.env.MODE,
        device: { userAgent: navigator.userAgent, screen: `${screen.width}x${screen.height}`,
                  camera: 'record in notes', resolution: '', fps: '', browser: navigator.userAgent, os: navigator.platform } }) });
    const j = await r.json();
    if (!j.success) { setError(j.error); return; }
    keys.current = []; setTyped(''); setAppUser(null); faceImage.current = '';
    setStage('done');
  };

  const field = (k: keyof typeof form, label: string, type = 'text') => (
    <label className="block text-sm text-gray-300 mb-2">{label}
      <input className="w-full mt-1 p-2 rounded bg-gray-800 text-white border border-gray-600" type={type}
        value={form[k] as string} onChange={e => setForm({ ...form, [k]: e.target.value })} />
    </label>
  );

  return (
    <div className="min-h-screen bg-gray-900 text-white p-6 max-w-3xl mx-auto">
      <h1 className="text-2xl font-bold mb-1">Research session (consented linked data collection)</h1>
      <p className="text-gray-400 text-sm mb-4">Server: {config ? `commit ${String(config.backend_commit).slice(0, 8)}, ethics ID configured: ${config.ethics_id_configured}` : 'not connected'}</p>
      {error && <div className="p-3 mb-4 bg-red-900/40 border border-red-500 rounded text-sm">{error}</div>}

      {stage === 'setup' && (
        <div>
          {field('participant', 'Participant pseudonym (person physically present)')}
          {field('consent_id', 'Consent ID (must exist in the consent registry)')}
          <label className="block text-sm text-gray-300 mb-2">Session type
            <select className="w-full mt-1 p-2 rounded bg-gray-800 border border-gray-600" value={form.session_type}
              onChange={e => setForm({ ...form, session_type: e.target.value as SessionType })}>
              <option value="genuine">genuine (own account)</option>
              <option value="zero_effort_impostor">zero-effort impostor (another participant's account, own face and typing)</option>
              <option value="attack_print">presentation attack: printed photo</option>
              <option value="attack_replay">presentation attack: screen replay</option>
            </select>
          </label>
          {field('claimed_identity', 'Claimed identity (pseudonym of the account owner)')}
          {field('email', 'Account e-mail (test account)')}
          {field('password', 'Account password (typed by the researcher, not stored)', 'password')}
          {field('notes', 'Notes (camera model, lighting, attack instrument)')}
          <button className="px-4 py-2 bg-cyan-600 rounded" onClick={start}>Start session</button>
        </div>
      )}

      {stage === 'password' && <button className="px-4 py-2 bg-cyan-600 rounded" onClick={passwordStep}>Step 1: submit password</button>}

      {stage === 'liveness' && appUser && (
        <div>
          <p className="mb-2">Step 2: follow the on-screen liveness prompts.</p>
          <BiometricCapture mode="login" userId={appUser.user_id} loginChallengeId={appUser.login_challenge_id}
            onFaceCapture={(d: string) => { faceImage.current = d; }} onLivenessCapture={onLiveness} />
          <div className="mt-3 space-x-2">
            <button className="px-3 py-1 bg-yellow-700 rounded" onClick={() => finish('timeout')}>Record: liveness timed out / failed</button>
            <button className="px-3 py-1 bg-gray-700 rounded" onClick={() => finish('aborted_by_user')}>Record: aborted</button>
            <button className="px-3 py-1 bg-red-800 rounded" onClick={() => finish('system_error')}>Record: system error</button>
          </div>
        </div>
      )}

      {stage === 'face' && <button className="px-4 py-2 bg-cyan-600 rounded" onClick={faceStep}>Step 3: verify face</button>}

      {stage === 'behaviour' && (
        <div>
          <p className="mb-2">Step 4: type exactly: <code>{REFERENCE_SENTENCE}</code></p>
          <textarea className="w-full p-2 rounded bg-gray-800 border border-gray-600" rows={2} value={typed}
            onChange={e => setTyped(e.target.value)} onKeyDown={e => onKey(e, 'keydown')} onKeyUp={e => onKey(e, 'keyup')} />
          <button className="mt-2 px-4 py-2 bg-cyan-600 rounded" onClick={behaviourStep}>Submit typing</button>
        </div>
      )}

      {stage === 'finish' && (
        <div className="space-x-2">
          <button className="px-4 py-2 bg-green-700 rounded" onClick={() => finish('completed')}>Save completed session</button>
          <button className="px-4 py-2 bg-red-800 rounded" onClick={() => finish('system_error')}>Save as system error</button>
        </div>
      )}

      {stage === 'done' && (
        <div>
          <p className="mb-2">Session saved ({sessionId}).</p>
          <button className="px-4 py-2 bg-cyan-600 rounded" onClick={() => { setStage('setup'); setSessionId(''); }}>New session</button>
        </div>
      )}
    </div>
  );
}
