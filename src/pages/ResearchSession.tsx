// Research data-collection page (consented linked sessions, protocol v2).
// Only routed when VITE_RESEARCH_COLLECTION=1 (see App.tsx) and only usable
// against research/collection/collection_server.py, which enforces consent,
// identity roles and pre-registered dev/test partitions.
//
// Every attempt measures EVERY modality: the liveness gate (production
// endpoint), a counterfactual face score and a counterfactual behaviour score
// (side-effect-free research endpoints).  A failed liveness gate does not end
// the session.  Scores are computed and stored server-side; this page only
// reports timings, device details, notes and the attempt status.
import { useEffect, useRef, useState } from 'react';
import BiometricCapture from '../components/BiometricCapture';

const API = 'http://localhost:5000';
const REFERENCE_SENTENCE = 'The quick brown fox jumps over the lazy dog.';
type SessionType = 'genuine' | 'zero_effort_impostor' | 'attack_print' | 'attack_replay';
type Stage = 'setup' | 'password' | 'liveness' | 'face_capture' | 'face_production' | 'behaviour' | 'finish' | 'done';
type Status = 'completed' | 'aborted_by_user' | 'system_error' | 'timeout';

interface KeyEv { key: string; code: string; timestamp: number; type: 'keydown' | 'keyup' }
interface MouseEv { x: number; y: number; timestamp: number; type: string }

export default function ResearchSession() {
  const [stage, setStage] = useState<Stage>('setup');
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const [config, setConfig] = useState<any>(null);
  const [form, setForm] = useState({
    session_type: 'genuine' as SessionType, claimed_identity: '', acting_identity: '', presenter_id: '',
    email: '', password: '', notes: ''
  });
  const [sessionId, setSessionId] = useState('');
  const [appUser, setAppUser] = useState<{ user_id: string; login_challenge_id: string } | null>(null);
  const [livenessPassed, setLivenessPassed] = useState(false);
  const [typed, setTyped] = useState('');
  const result = useRef<any>({ latency_ms: {} });
  const t = useRef<Record<string, number>>({});
  const keys = useRef<KeyEv[]>([]);
  const mouse = useRef<MouseEv[]>([]);
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);

  const mark = (name: string) => { t.current[name] = performance.now(); };
  const span = (name: string, a: string, b: string) => {
    if (t.current[a] !== undefined && t.current[b] !== undefined) {
      result.current.latency_ms[name] = Math.round((t.current[b] - t.current[a]) * 1000) / 1000;
    }
  };
  const headers = () => ({ 'Content-Type': 'application/json', 'X-Research-Session': sessionId });
  const post = async (path: string, body: any) => {
    const r = await fetch(`${API}${path}`, { method: 'POST', headers: headers(), body: JSON.stringify(body) });
    return { status: r.status, json: await r.json() };
  };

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

  const stopCamera = () => { streamRef.current?.getTracks().forEach(tr => tr.stop()); streamRef.current = null; };
  useEffect(() => {
    if (stage !== 'face_capture') { stopCamera(); return; }
    navigator.mediaDevices.getUserMedia({ video: true }).then(s => {
      streamRef.current = s;
      if (videoRef.current) { videoRef.current.srcObject = s; videoRef.current.play(); }
    }).catch(() => setError('Camera not available for the counterfactual face capture.'));
    return stopCamera;
  }, [stage]);

  const start = async () => {
    setError('');
    const r = await fetch(`${API}/api/research/session/start`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_type: form.session_type, claimed_identity: form.claimed_identity,
        acting_identity: form.session_type === 'zero_effort_impostor' ? form.acting_identity : null,
        presenter_id: form.session_type.startsWith('attack') ? form.presenter_id : null })
    });
    const j = await r.json();
    if (!j.success) { setError(j.error); return; }
    setSessionId(j.session_id);
    setInfo(`Session ${j.session_id} (partition: ${j.partition})`);
    result.current = { latency_ms: {} };
    t.current = {};
    keys.current = [];
    setLivenessPassed(false);
    mark('session_start');
    setStage('password');
  };

  const passwordStep = async () => {
    setError('');
    mark('password_req');
    const { json } = await post('/api/login', { email: form.email, password: form.password });
    mark('password_resp');
    span('password_request', 'password_req', 'password_resp');
    if (json.error === 'BIOMETRIC_REQUIRED' && json.login_challenge_id) {
      const b = await post('/api/research/session/bind', { session_id: sessionId, app_user_id: json.user_id });
      if (!b.json.success) { setError(b.json.error); return; }
      setAppUser({ user_id: json.user_id, login_challenge_id: json.login_challenge_id });
      mark('liveness_start');
      setStage('liveness');
    } else {
      setError(`Password step did not issue a biometric challenge: ${json.error || 'unknown'}`);
    }
  };

  const livenessDone = (passed: boolean) => {
    mark('liveness_end');
    span('liveness_challenge_total', 'liveness_start', 'liveness_end');
    setLivenessPassed(passed);
    setStage('face_capture');   // counterfactual measurement continues regardless of the gate
  };

  const captureFace = async () => {
    if (!appUser || !videoRef.current) return;
    const v = videoRef.current;
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d')?.drawImage(v, 0, 0);
    const img = c.toDataURL('image/jpeg', 0.92);
    mark('cf_face_req');
    const { json } = await post('/api/research/score/face', { session_id: sessionId, app_user_id: appUser.user_id, face_image: img });
    mark('cf_face_resp');
    span('counterfactual_face_score', 'cf_face_req', 'cf_face_resp');
    if (!json.success) { setError(json.error); return; }
    setInfo(json.measured ? 'Counterfactual face score recorded.' : `Face not measured (${json.missing_reason}); recorded as missing.`);
    result.current.face_image_for_production = img;
    setStage(livenessPassed ? 'face_production' : 'behaviour');
    if (!livenessPassed) mark('typing_start');
  };

  const productionFace = async () => {
    if (!appUser) return;
    mark('face_req');
    const img = String(result.current.face_image_for_production || '').split(',')[1] || '';
    await post('/api/biometric-login-verify', { user_id: appUser.user_id, face_image: img, login_challenge_id: appUser.login_challenge_id });
    mark('face_resp');
    span('face_verify_request', 'face_req', 'face_resp');
    delete result.current.face_image_for_production;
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
    const { json } = await post('/api/research/score/behaviour', { session_id: sessionId, app_user_id: appUser.user_id,
      behavioralData: { keystrokes: keys.current.slice(-60), mouseMovements: mouse.current.slice(-100) } });
    mark('beh_resp');
    span('counterfactual_behaviour_score', 'beh_req', 'beh_resp');
    if (!json.success) { setError(json.error); return; }
    result.current.reference_sentence_exact = typed === REFERENCE_SENTENCE;
    setStage('finish');
  };

  const finish = async (status: Status) => {
    mark('session_end');
    span('session_total', 'session_start', 'session_end');
    delete result.current.face_image_for_production;
    const { json } = await post('/api/research/session/finish', { ...result.current, session_id: sessionId,
      attempt_status: status, notes: form.notes, frontend_build: import.meta.env.MODE,
      device: { userAgent: navigator.userAgent, screen: `${screen.width}x${screen.height}`, platform: navigator.platform } });
    if (!json.success) { setError(json.error); return; }
    keys.current = []; setTyped(''); setAppUser(null);
    setStage('done');
  };

  const field = (k: keyof typeof form, label: string, type = 'text') => (
    <label className="block text-sm text-gray-300 mb-2">{label}
      <input className="w-full mt-1 p-2 rounded bg-gray-800 text-white border border-gray-600" type={type}
        value={form[k] as string} onChange={e => setForm({ ...form, [k]: e.target.value })} />
    </label>
  );
  const isAttack = form.session_type.startsWith('attack');
  const abortButtons = (
    <div className="mt-3 space-x-2">
      <button className="px-3 py-1 bg-gray-700 rounded" onClick={() => finish('aborted_by_user')}>Record: aborted</button>
      <button className="px-3 py-1 bg-red-800 rounded" onClick={() => finish('system_error')}>Record: system error</button>
    </div>
  );

  return (
    <div className="min-h-screen bg-gray-900 text-white p-6 max-w-3xl mx-auto">
      <h1 className="text-2xl font-bold mb-1">Research session (consented linked data collection)</h1>
      <p className="text-gray-400 text-sm mb-4">Server: {config ? `protocol ${config.protocol_version}, commit ${String(config.backend_commit).slice(0, 8)}, ethics ID configured: ${config.ethics_id_configured}` : 'not connected'}</p>
      {error && <div className="p-3 mb-4 bg-red-900/40 border border-red-500 rounded text-sm">{error}</div>}
      {info && <div className="p-3 mb-4 bg-cyan-900/30 border border-cyan-600 rounded text-sm">{info}</div>}

      {stage === 'setup' && (
        <div>
          <label className="block text-sm text-gray-300 mb-2">Session type
            <select className="w-full mt-1 p-2 rounded bg-gray-800 border border-gray-600" value={form.session_type}
              onChange={e => setForm({ ...form, session_type: e.target.value as SessionType })}>
              <option value="genuine">genuine: the account owner, own face and typing</option>
              <option value="zero_effort_impostor">zero-effort impostor: another participant, own face and typing</option>
              <option value="attack_print">presentation attack: printed photo (researcher presents)</option>
              <option value="attack_replay">presentation attack: screen replay (researcher presents)</option>
            </select>
          </label>
          {field('claimed_identity', 'Claimed identity: pseudonym of the account owner')}
          {form.session_type === 'zero_effort_impostor' && field('acting_identity', 'Acting identity: pseudonym of the participant physically present')}
          {isAttack && (
            <label className="block text-sm text-gray-300 mb-2">Presenter (registered researcher)
              <select className="w-full mt-1 p-2 rounded bg-gray-800 border border-gray-600" value={form.presenter_id}
                onChange={e => setForm({ ...form, presenter_id: e.target.value })}>
                <option value="">select</option>
                {(config?.researchers || []).map((r: string) => <option key={r} value={r}>{r}</option>)}
              </select>
            </label>
          )}
          {field('email', 'Account e-mail of the claimed identity (test account)')}
          {field('password', 'Account password (typed by the researcher, not stored)', 'password')}
          {field('notes', 'Notes (camera model, lighting, attack instrument)')}
          <button className="px-4 py-2 bg-cyan-600 rounded" onClick={start}>Start session</button>
        </div>
      )}

      {stage === 'password' && <div><button className="px-4 py-2 bg-cyan-600 rounded" onClick={passwordStep}>Step 1: submit password</button>{abortButtons}</div>}

      {stage === 'liveness' && appUser && (
        <div>
          <p className="mb-2">Step 2 (production liveness gate): follow the on-screen prompts{isAttack ? ' while presenting the attack instrument' : ''}.</p>
          <BiometricCapture mode="login" userId={appUser.user_id} loginChallengeId={appUser.login_challenge_id}
            onFaceCapture={() => { /* the counterfactual frame is captured in step 3 */ }}
            onLivenessCapture={(d: any) => livenessDone(!!d?.success || !!d?.liveness_validation?.overall_liveness_passed)} />
          <div className="mt-3">
            <button className="px-3 py-1 bg-yellow-700 rounded" onClick={() => livenessDone(false)}>Liveness failed / timed out: continue measuring</button>
          </div>
          {abortButtons}
        </div>
      )}

      {stage === 'face_capture' && (
        <div>
          <p className="mb-2">Step 3 (counterfactual face score, always measured): {isAttack ? 'present the SAME attack instrument' : 'look at the camera'} and capture one frame.</p>
          <video ref={videoRef} className="w-full max-w-md rounded mb-2" muted playsInline />
          <button className="px-4 py-2 bg-cyan-600 rounded" onClick={captureFace}>Capture and score face</button>
          {abortButtons}
        </div>
      )}

      {stage === 'face_production' && <div><button className="px-4 py-2 bg-cyan-600 rounded" onClick={productionFace}>Step 4: production face verification (liveness passed)</button>{abortButtons}</div>}

      {stage === 'behaviour' && (
        <div>
          <p className="mb-2">Step 5 (counterfactual behaviour score): {isAttack ? 'the presenter' : 'the person present'} types exactly: <code>{REFERENCE_SENTENCE}</code></p>
          <textarea className="w-full p-2 rounded bg-gray-800 border border-gray-600" rows={2} value={typed}
            onChange={e => setTyped(e.target.value)} onKeyDown={e => onKey(e, 'keydown')} onKeyUp={e => onKey(e, 'keyup')} />
          <button className="mt-2 px-4 py-2 bg-cyan-600 rounded" onClick={behaviourStep}>Submit typing</button>
          {abortButtons}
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
          <button className="px-4 py-2 bg-cyan-600 rounded" onClick={() => { setStage('setup'); setSessionId(''); setInfo(''); }}>New session</button>
        </div>
      )}
    </div>
  );
}
