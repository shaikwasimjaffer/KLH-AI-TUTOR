import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import AdminCourses from './AdminCourses';
import TeachPlayer from './TeachPlayer';
import LessonsManager from './shared/LessonsManager';
import StatusBanner from './shared/StatusBanner';
import './admin.css';

export default function AdminWorkspace({ course, courses = [], section = 'ops', currentUserId, onCourseSelect, onCoursesChanged, onModeUpdate }) {
  const [health, setHealth] = useState(null);
  const [traces, setTraces] = useState(null);
  const [routing, setRouting] = useState(null);
  const forceOffline = routing?.force_offline;
  const [showPlayer, setShowPlayer] = useState(false);
  const [traceFilterMode, setTraceFilterMode] = useState('all');
  const [traceFilterCourse, setTraceFilterCourse] = useState('all');

  const [evalReports, setEvalReports] = useState([]);
  const [overview, setOverview] = useState([]);
  const [allLessons, setAllLessons] = useState([]);

  const [users, setUsers] = useState([]);
  const [newUserEmail, setNewUserEmail] = useState('');
  const [newUserName, setNewUserName] = useState('');
  const [newUserPass, setNewUserPass] = useState('');
  const [newUserRole, setNewUserRole] = useState('student');
  const [newUserCourses, setNewUserCourses] = useState([]);
  const [editingUserId, setEditingUserId] = useState(null);
  const [editingCourses, setEditingCourses] = useState([]);

  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState('');

  function flash(okMsg = '', errMsg = '') {
    setMsg(okMsg);
    setErr(errMsg);
  }

  async function refresh() {
    const requests = {
      ops: [
        ['System health', async () => {
          const response = await fetch('/api/health');
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const data = await response.json();
          setHealth(data);
          onModeUpdate(data.mode);
        }],
        ['Routing settings', async () => setRouting(await apiFetch('/api/admin/status'))],
        ['Request traces', async () => setTraces(await apiFetch('/api/admin/traces?limit=50'))],
      ],
      courses: [['Evaluation reports', async () => setEvalReports((await apiFetch('/api/rag/eval')).reports || [])]],
      users: [['Users', async () => setUsers((await apiFetch('/api/auth/users')).users || [])]],
      analytics: [['Class progress', async () => setOverview((await apiFetch('/api/practice/faculty/overview')).courses || [])]],
      lesson_admin: [['Lessons', async () => setAllLessons((await apiFetch('/api/teach/lessons')).lessons || [])]],
    }[section];
    const results = await Promise.allSettled(requests.map(([, load]) => load()));
    setErr(results.flatMap((result, index) =>
      result.status === 'rejected' ? [`${requests[index][0]}: ${result.reason.message}`] : []
    ).join(' · '));
  }

  useEffect(() => {
    flash();
    refresh();
  }, [section]);

  async function toggleKillSwitch() {
    setBusy('kill');
    try {
      const next = !forceOffline;
      const result = await apiFetch('/api/admin/kill-switch', {
        method: 'POST',
        body: JSON.stringify({ force_offline: next }),
      });
      setRouting({ ...routing, ...result });
      onModeUpdate(result.cloud.cloud_reachable ? 'online' : 'offline');
      flash(next ? 'Offline routing forced.' : 'Automatic routing restored.');
      await refresh();
    } catch (e) {
      flash('', e.message);
    } finally {
      setBusy('');
    }
  }

  const filteredTraces = (traces?.traces || []).filter((t) => {
    if (traceFilterMode !== 'all' && t.mode !== traceFilterMode) return false;
    if (traceFilterCourse !== 'all' && t.course_id !== traceFilterCourse) return false;
    return true;
  });

  function exportTracesCsv() {
    const header = 'ts,course_id,task,provider,model,mode,latency_ms,tokens_in,tokens_out,audio_s,cost_usd';
    const body = filteredTraces.map((t) =>
      [t.ts, t.course_id, t.task, t.provider, t.model, t.mode, t.latency_ms, t.tokens_in, t.tokens_out, t.audio_s, t.cost_usd]
        .map((value) => {
          const cell = String(value ?? '');
          const text = typeof value === 'string' && /^[\s]*[=+@-]/.test(cell) ? "'" + cell : cell;
          return `"${text.replace(/"/g, '""')}"`;
        })
        .join(',')
    );
    const blob = new Blob([[header, ...body].join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'klh_ai_tutor_traces.csv';
    a.click();
    URL.revokeObjectURL(url);
  }

  async function createUser(e) {
    e.preventDefault();
    if (!newUserEmail.trim() || !newUserPass) return;
    setBusy('user');
    try {
      await apiFetch('/api/auth/users', {
        method: 'POST',
        body: JSON.stringify({
          email: newUserEmail.trim(),
          name: newUserName.trim() || newUserEmail.split('@')[0],
          password: newUserPass,
          role: newUserRole,
          courses: newUserRole === 'admin' ? ['*'] : newUserCourses,
        }),
      });
      flash(`Added ${newUserRole} "${newUserEmail.trim()}".`);
      setNewUserEmail('');
      setNewUserName('');
      setNewUserPass('');
      setNewUserCourses([]);
      await refresh();
    } catch (e) {
      flash('', e.message);
    } finally {
      setBusy('');
    }
  }

  async function saveUserCourses(userId) {
    try {
      await apiFetch(`/api/auth/users/${encodeURIComponent(userId)}/courses`, {
        method: 'PUT',
        body: JSON.stringify({ courses: editingCourses }),
      });
      setEditingUserId(null);
      flash('Updated enrollments.');
      await refresh();
    } catch (e) {
      flash('', e.message);
    }
  }

  async function deleteUser(userId, email) {
    if (!window.confirm(`Delete user "${email}"?`)) return;
    try {
      await apiFetch(`/api/auth/users/${encodeURIComponent(userId)}`, { method: 'DELETE' });
      flash(`Deleted "${email}".`);
      await refresh();
    } catch (e) {
      flash('', e.message);
    }
  }

  // -------------------------------------------------------------------------
  // 1. OVERVIEW (Kill Switch, Health Matrix, Cost per Course, Last 50 Traces)
  // -------------------------------------------------------------------------
  const notices = <StatusBanner message={msg} error={err} onDismiss={() => flash()} />;

  if (section === 'ops') {
    const totalReq = (traces?.cost_by_course || []).reduce((acc, c) => acc + Number(c.requests || 0), 0);
    const totalCost = (traces?.cost_by_course || []).reduce((acc, c) => acc + Number(c.cost_usd || 0), 0);
    const servicesList = Object.values(health?.services || {});
    const cloud = routing?.cloud || health?.cloud;
    const mode = cloud ? (cloud.cloud_reachable ? 'Online' : 'Offline') : '—';
    const upCount = servicesList.filter((s) => s.status === 'ok').length;
    const modelName = health?.offline_model;
    const modelTag = modelName && (modelName.split('/').at(-1).includes(':') ? modelName : `${modelName}:latest`);
    const modelInstalled = health?.services?.ollama?.detail?.models?.some(
      (model) => model.name === modelTag || model.model === modelTag
    );

    return (
      <div className="admin-stack">
        {notices}

        <div className="stat-grid">
          <div className="stat-card">
            <div className="stat-val" style={{ color: mode === 'Offline' ? 'var(--offline)' : 'var(--ok)' }}>
              {mode}
            </div>
            <div className="stat-lbl">Routing Mode</div>
          </div>
          <div className="stat-card">
            <div className="stat-val">{health ? `${upCount} / ${servicesList.length}` : '—'}</div>
            <div className="stat-lbl">Services Healthy</div>
          </div>
          <div className="stat-card">
            <div className="stat-val">{courses.length}</div>
            <div className="stat-lbl">Active Courses</div>
          </div>
          <div className="stat-card">
            <div className="stat-val">{traces ? totalReq : '—'}</div>
            <div className="stat-lbl">Traced Requests</div>
          </div>
          <div className="stat-card">
            <div className="stat-val">{traces ? '$' + totalCost.toFixed(4) : '—'}</div>
            <div className="stat-lbl">Est. Cloud Spend</div>
          </div>
        </div>

        <div className="two-col">
          <div className="card">
            <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Offline Kill Switch</h3>
            <p style={{ fontSize: '0.86rem', color: 'var(--muted)', lineHeight: 1.45 }}>
              Force new tutor requests to use local models and speech for the offline demo.
            </p>
            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
              <button className={`btn ${forceOffline ? 'btn-ok' : 'btn-maroon'}`} disabled={busy === 'kill' || !routing || routing.cloud_enabled === false} onClick={toggleKillSwitch}>
                {forceOffline ? 'Restore automatic routing' : 'Force offline mode'}
              </button>
              <button className="btn" onClick={refresh}>Refresh</button>
            </div>
            {cloud && (
              <div className="admin-actions admin-cloud">
                <span className="chip">Gemini {cloud.gemini_configured ? 'configured' : 'unconfigured'}</span>
                <span className="chip">Groq {cloud.groq_configured ? 'configured' : 'unconfigured'}</span>
                <span className="chip">{routing?.cloud_enabled === false ? 'Cloud disabled by deployment' : forceOffline ? 'Offline forced' : 'Automatic routing'}</span>
              </div>
            )}
          </div>

          <div className="card">
            <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>System Health</h3>
            <table className="table">
              <thead>
                <tr><th>Service</th><th>Status</th><th>Detail</th></tr>
              </thead>
              <tbody>
                {!servicesList.length && <tr><td colSpan={3}>Service health is unavailable.</td></tr>}
                {servicesList.map((s) => (
                  <tr key={s.service}>
                    <td><strong>{s.service}</strong></td>
                    <td>{({ ok: 'Healthy', degraded: 'Degraded', down: 'Down' })[s.status] || s.status}</td>
                    <td style={{ fontSize: '0.76rem', color: 'var(--muted)' }}>
                      {s.status !== 'ok' ? 'Check service logs' : s.service === 'tts'
                        ? (s.detail?.piper_ready ? 'Piper ready' : s.detail?.espeak_ready ? 'eSpeak ready' : 'No local speech engine ready')
                        : s.service === 'ollama' && modelName
                          ? `${modelName} ${modelInstalled ? 'installed' : 'missing'}`
                          : s.detail?.embedding_model || s.detail?.whisper_model || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card" style={{ overflowX: 'auto' }}>
          <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Cost by Course</h3>
          <table className="table">
            <thead>
              <tr><th>Course</th><th>Requests</th><th>Online</th><th>Offline</th><th>Tokens (In / Out)</th><th>Audio (s)</th><th>Est. Cost</th></tr>
            </thead>
            <tbody>
              {!traces?.cost_by_course?.length && <tr><td colSpan={7}>{traces ? 'No usage recorded yet.' : 'Cost data is unavailable.'}</td></tr>}
              {(traces?.cost_by_course || []).map((c) => (
                <tr key={c.course_id}>
                  <td><strong>{c.course_id}</strong></td>
                  <td>{c.requests}</td>
                  <td>{c.online_requests}</td>
                  <td>{c.offline_requests}</td>
                  <td>{c.tokens_in} / {c.tokens_out}</td>
                  <td>{c.audio_s}</td>
                  <td>${Number(c.cost_usd || 0).toFixed(6)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="card" style={{ overflowX: 'auto' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.65rem' }}>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>Recent Requests (Last 50)</h3>
            <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
              <select className="input" style={{ width: 120 }} aria-label="Trace mode" value={traceFilterMode} onChange={(e) => setTraceFilterMode(e.target.value)}>
                <option value="all">All modes</option>
                <option value="online">Online</option>
                <option value="offline">Offline</option>
              </select>
              <select className="input" style={{ width: 200 }} aria-label="Trace course" value={traceFilterCourse} onChange={(e) => setTraceFilterCourse(e.target.value)}>
                <option value="all">All courses</option>
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>{c.title}</option>
                ))}
              </select>
              <button className="btn btn-primary" disabled={!filteredTraces.length} onClick={exportTracesCsv}>Export CSV</button>
            </div>
          </div>
          <table className="table">
            <thead>
              <tr><th>Time</th><th>Course</th><th>Task</th><th>Model</th><th>Mode</th><th>Latency</th><th>Tokens</th><th>Audio</th></tr>
            </thead>
            <tbody>
              {!filteredTraces.length && <tr><td colSpan={8}>{traces ? 'No matching traces.' : 'Traces are unavailable.'}</td></tr>}
              {filteredTraces.map((t, i) => (
                <tr key={i}>
                  <td>{String(t.ts || '').slice(11, 19)}</td>
                  <td>{t.course_id}</td>
                  <td>{t.task}</td>
                  <td>{t.provider}/{t.model}</td>
                  <td><strong style={{ color: t.mode === 'offline' ? 'var(--offline)' : 'var(--ok)' }}>{t.mode}</strong></td>
                  <td>{t.latency_ms} ms</td>
                  <td>{t.tokens_in}/{t.tokens_out}</td>
                  <td>{t.audio_s}s</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  if (section === 'courses') {
    return (
      <div className="admin-stack">
        {notices}
        <AdminCourses course={course} courses={courses} evalReports={evalReports}
          onCourseSelect={onCourseSelect} onCoursesChanged={onCoursesChanged}
          onEvaluated={setEvalReports} onModeUpdate={onModeUpdate} refresh={refresh} />
      </div>
    );
  }

  if (section === 'lesson_admin') {
    return (
      <div className="admin-stack">
        {notices}
        <section className="card admin-card-header">
          <h3>Lesson preview{course ? ' · ' + course.title : ''}</h3>
          <div className="admin-actions">
            <button className="btn" onClick={refresh}>Refresh lesson list</button>
            <button className="btn btn-primary" disabled={!course} aria-expanded={showPlayer} onClick={() => setShowPlayer(!showPlayer)}>
              {showPlayer ? 'Close player' : 'Build or play a lesson'}
            </button>
          </div>
        </section>
        {showPlayer && course && (
          <TeachPlayer key={course.id} role="admin" course={course} onModeUpdate={onModeUpdate} onLessonReady={refresh} />
        )}
        <LessonsManager lessons={allLessons} role="admin" showCourseColumn onChanged={refresh} onFlash={flash} />
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // 3. USERS (Clean CRUD + Course Enrollment)
  // -------------------------------------------------------------------------
  if (section === 'users') {
    const toggleCourse = (list, setList, cid) => {
      setList(list.includes(cid) ? list.filter((x) => x !== cid) : [...list, cid]);
    };

    return (
      <div className="admin-stack">
        {notices}

        <div className="two-col">
          <form className="card" onSubmit={createUser} style={{ display: 'grid', gap: '0.55rem', alignContent: 'start' }}>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>Add User</h3>
            <input className="input" type="email" aria-label="New user email" placeholder="email@klh.edu.in" value={newUserEmail} onChange={(e) => setNewUserEmail(e.target.value)} required />
            <input className="input" aria-label="Full name" placeholder="Full name" value={newUserName} onChange={(e) => setNewUserName(e.target.value)} />
            <input className="input" type="password" aria-label="Initial password" autoComplete="new-password" minLength={6} placeholder="Password (min 6 chars)" value={newUserPass} onChange={(e) => setNewUserPass(e.target.value)} required />
            <select className="input" aria-label="New user role" value={newUserRole} onChange={(e) => setNewUserRole(e.target.value)}>
              <option value="student">Student</option>
              <option value="faculty">Faculty</option>
              <option value="admin">Admin</option>
            </select>
            {newUserRole !== 'admin' && (
              <div style={{ fontSize: '0.82rem' }}>
                <strong>Courses:</strong>
                <div style={{ display: 'grid', gap: '0.25rem', marginTop: '0.3rem' }}>
                  {courses.map((c) => (
                    <label key={c.id} style={{ cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={newUserCourses.includes(c.id)}
                        onChange={() => toggleCourse(newUserCourses, setNewUserCourses, c.id)}
                      />{' '}
                      {c.title}
                    </label>
                  ))}
                </div>
              </div>
            )}
            <button className="btn btn-primary" type="submit" disabled={busy === 'user'}>
              {busy === 'user' ? 'Adding…' : 'Add User'}
            </button>
          </form>

          <div className="card" style={{ overflowX: 'auto' }}>
            <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Users ({users.length})</h3>
            <table className="table">
              <thead>
                <tr><th>User</th><th>Role</th><th>Courses</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td>
                      <strong>{u.name}</strong>
                      <div style={{ fontSize: '0.75rem', color: 'var(--muted)' }}>{u.email}</div>
                    </td>
                    <td><span className={`role-pill role-${u.role}`}>{u.role}</span></td>
                    <td style={{ fontSize: '0.78rem' }}>
                      {editingUserId === u.id ? (
                        <div style={{ display: 'grid', gap: '0.2rem' }}>
                          {courses.map((c) => (
                            <label key={c.id} style={{ cursor: 'pointer' }}>
                              <input
                                type="checkbox"
                                checked={editingCourses.includes(c.id)}
                                onChange={() => toggleCourse(editingCourses, setEditingCourses, c.id)}
                              />{' '}
                              {c.title}
                            </label>
                          ))}
                        </div>
                      ) : u.role === 'admin' ? (
                        'All courses'
                      ) : (
                        (u.courses || []).join(', ') || 'None'
                      )}
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                        {u.role !== 'admin' && (
                          editingUserId === u.id ? (
                            <>
                              <button className="btn btn-ok" style={{ padding: '0.22rem 0.5rem', fontSize: '0.75rem' }} onClick={() => saveUserCourses(u.id)}>Save</button>
                              <button className="btn" style={{ padding: '0.22rem 0.5rem', fontSize: '0.75rem' }} onClick={() => setEditingUserId(null)}>Cancel</button>
                            </>
                          ) : (
                            <button className="btn" style={{ padding: '0.22rem 0.5rem', fontSize: '0.75rem' }} onClick={() => { setEditingUserId(u.id); setEditingCourses(u.courses || []); }}>
                              Edit
                            </button>
                          )
                        )}
                        <button className="btn" style={{ padding: '0.22rem 0.5rem', fontSize: '0.75rem', color: 'var(--offline)' }} disabled={u.id === currentUserId} onClick={() => deleteUser(u.id, u.email)}>
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // 4. ANALYTICS (Cross-course progress)
  // -------------------------------------------------------------------------
  return (
    <div className="admin-stack">
      {notices}

      <div className="card" style={{ overflowX: 'auto' }}>
        <div className="admin-card-header">
          <h3>Class progress across courses</h3>
          <button className="btn" onClick={refresh}>Refresh</button>
        </div>
        <table className="table">
          <thead>
            <tr><th>Course</th><th>Students</th><th>Lessons Watched</th><th>Attempts</th><th>Avg Score</th><th>Three weakest topics</th></tr>
          </thead>
          <tbody>
            {!overview.length && <tr><td colSpan={6}>No class progress available.</td></tr>}
            {overview.map((row) => (
              <tr key={row.course_id}>
                <td><strong>{row.course_title || row.course_id}</strong></td>
                <td>{row.students}</td>
                <td>{row.lessons_watched}</td>
                <td>{row.attempts}</td>
                <td>{row.average_score_pct}%</td>
                <td style={{ fontSize: '0.8rem' }}>
                  {row.weakest_topics?.length
                    ? <ul className="admin-topics">{row.weakest_topics.slice(0, 3).map((item) => (
                      <li key={item.topic}>{item.topic} · {item.average_score_pct}%</li>
                    ))}</ul>
                    : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

    </div>
  );
}
