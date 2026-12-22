import React, { useEffect, useState } from 'react';
import {
  apiFetch,
  clearAuth,
  getAuth,
  logoutRequest,
  onAuthExpired,
  refreshSession,
  setAuth,
  setStoredUser,
} from './api';
import AdminWorkspace from './components/AdminWorkspace';
import FacultyWorkspace from './components/FacultyWorkspace';
import LoginView from './components/LoginView';
import PracticePanel from './components/PracticePanel';
import ProgressPanel from './components/ProgressPanel';
import QAPanel from './components/QAPanel';
import CourseMaterialsManager from './components/shared/CourseMaterialsManager';
import TeachPlayer from './components/TeachPlayer';

function defaultTabForRole(role) {
  if (role === 'admin') return 'ops';
  if (role === 'faculty') return 'progress_class';
  return 'teach';
}

function tabsForRole(role) {
  if (role === 'admin') {
    return [
      { id: 'ops', label: 'Overview' },
      { id: 'courses', label: 'Courses' },
      { id: 'lesson_admin', label: 'Lessons' },
      { id: 'users', label: 'Users' },
      { id: 'analytics', label: 'Analytics' },
    ];
  }
  if (role === 'faculty') {
    return [
      { id: 'progress_class', label: 'Class Progress' },
      { id: 'lessons', label: 'Lessons' },
      { id: 'content', label: 'Materials' },
      { id: 'eval', label: 'Search Test' },
    ];
  }
  return [
    { id: 'teach', label: 'Learn' },
    { id: 'materials', label: 'Materials' },
    { id: 'qa', label: 'Ask Tutor' },
    { id: 'practice', label: 'Practice' },
    { id: 'progress', label: 'My Progress' },
  ];
}

export default function App() {
  const [user, setUser] = useState(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [loginErr, setLoginErr] = useState('');
  const [courses, setCourses] = useState([]);
  const [selectedId, setSelectedId] = useState('');
  const [tab, setTab] = useState('teach');
  const [mode, setMode] = useState('online');
  const [pendingTopic, setPendingTopic] = useState('');
  const [pendingLesson, setPendingLesson] = useState(null);

  const selectedCourse = courses.find((c) => c.id === selectedId) || courses[0] || null;
  const visibleTabs = user ? tabsForRole(user.role) : [];

  // Listen for session expiration triggered by any API call across all tabs
  useEffect(() => {
    const unsubscribe = onAuthExpired((reason) => {
      setUser(null);
      setCourses([]);
      setSelectedId('');
      setPendingTopic('');
      setTab('teach');
      setPassword('');
      setLoginErr(reason || 'Your session expired. Please sign in again.');
    });
    return unsubscribe;
  }, []);

  // Verify existing session with backend (/api/auth/me) on initial mount
  useEffect(() => {
    let active = true;
    async function restoreSession() {
      const { accessToken, user: cachedUser } = getAuth();
      if (!accessToken && !cachedUser) {
        if (active) setAuthChecking(false);
        return;
      }
      try {
        if (!accessToken) {
          const ok = await refreshSession();
          if (!ok) {
            clearAuth();
            if (active) setAuthChecking(false);
            return;
          }
        }
        const me = await apiFetch('/api/auth/me');
        if (!active) return;
        setStoredUser(me);
        setUser(me);
        setTab(defaultTabForRole(me.role));
      } catch {
        clearAuth();
        if (active) setUser(null);
      } finally {
        if (active) setAuthChecking(false);
      }
    }
    restoreSession();
    return () => {
      active = false;
    };
  }, []);

  async function loadCourses(preferredId) {
    try {
      const res = await apiFetch('/api/courses');
      const list = [...(res.courses || [])].sort((a, b) => {
        if (a.id === 'sdp42-genai-ml-tutor') return -1;
        if (b.id === 'sdp42-genai-ml-tutor') return 1;
        return (b.sdp_no || 0) - (a.sdp_no || 0);
      });
      setCourses(list);
      setSelectedId((current) => {
        const target = preferredId || current;
        return list.some((c) => c.id === target) ? target : list[0]?.id || '';
      });
    } catch (err) {
      if (err.status === 401) {
        clearAuth();
        setUser(null);
      }
    }
  }

  function handleModeUpdate(nextMode, provider) {
    if (!nextMode) return;
    // Ignore local metadata/guardrail/refusal hits so the header reflects true platform connectivity
    if (provider && !['gemini', 'groq', 'ollama', 'health', 'kill-switch'].includes(provider)) {
      return;
    }
    setMode(nextMode);
  }

  async function checkHealth() {
    try {
      const h = await fetch('/api/health').then((r) => r.json());
      setMode(h.mode || 'online');
    } catch {
      setMode('offline');
    }
  }

  useEffect(() => {
    if (user) {
      const allowedIds = tabsForRole(user.role).map((t) => t.id);
      if (!allowedIds.includes(tab)) {
        setTab(defaultTabForRole(user.role));
      }
      loadCourses();
      checkHealth();
    }
  }, [user]);

  async function handleLogin(e) {
    e.preventDefault();
    if (submitting) return;
    setLoginErr('');
    setSubmitting(true);
    try {
      const data = await apiFetch('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
      });
      setAuth(data);
      setPassword('');
      setUser(data.user);
      setTab(defaultTabForRole(data.user?.role));
    } catch (err) {
      setLoginErr(err.message || 'Sign in failed. Please check your credentials.');
    } finally {
      setSubmitting(false);
    }
  }

  async function logout() {
    await logoutRequest();
    setUser(null);
    setCourses([]);
    setSelectedId('');
    setPendingTopic('');
    setPendingLesson(null);
    setPassword('');
    setLoginErr('');
    setTab('teach');
  }

  function startLessonFromProgress(topic) {
    setPendingLesson(null);
    setPendingTopic(topic);
    setTab('teach');
  }

  function openPublishedLesson(lesson) {
    setPendingTopic('');
    setPendingLesson(lesson);
    setTab('teach');
  }

  if (authChecking) {
    return (
      <div className="login-wrap">
        <div className="login-card" style={{ textAlign: 'center' }}>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: '0.5rem', marginBottom: '0.6rem' }}>
            <span className="brand-pill" style={{ color: '#fff' }}>KLH</span>
            <h1 style={{ margin: 0, fontSize: '1.35rem', color: 'var(--navy)' }}>KLH-AI Tutor</h1>
          </div>
          <p style={{ margin: 0, color: 'var(--muted)', fontSize: '0.9rem' }}>Verifying your session…</p>
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <LoginView
        email={email}
        password={password}
        onEmailChange={(val) => {
          setEmail(val);
          if (loginErr) setLoginErr('');
        }}
        onPasswordChange={setPassword}
        onSubmit={handleLogin}
        error={loginErr}
        submitting={submitting}
      />
    );
  }

  return (
    <div className={user.role === 'admin' ? 'admin-console' : undefined}>
      <header className="topbar">
        <div className="brand">
          <span className="brand-pill">KLH</span>
          KLH-AI Tutor
        </div>
        <select
          aria-label="Active course"
          value={selectedCourse?.id || ''}
          onChange={(e) => {
            setSelectedId(e.target.value);
            setPendingTopic('');
          }}
        >
          {courses.map((c) => (
            <option key={c.id} value={c.id}>
              Course: {c.sdp_no ? `SDP #${c.sdp_no} • ` : ''}
              {c.title}
            </option>
          ))}
        </select>
        <div className="topic-label">
          {selectedCourse ? `${selectedCourse.cluster} • ${selectedCourse.audience}` : 'No courses enrolled'}
        </div>
        <span className={`role-pill role-${user.role}`}>{user.role}</span>
        <span className={`mode-badge ${mode === 'online' ? 'mode-online' : 'mode-offline'}`}>
          {mode === 'online' ? 'ONLINE' : 'OFFLINE'}
        </span>
        <button className="signout-btn" onClick={logout} title={`Signed in as ${user.email}`}>
          Sign out
        </button>
      </header>

      <nav className="nav-tabs">
        {visibleTabs.map((t) => (
          <button
            key={t.id}
            className={`nav-tab ${tab === t.id ? 'active' : ''}`}
            aria-current={user.role === 'admin' && tab === t.id ? 'page' : undefined}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main className="container">
        {/* STUDENT WORKSPACE (5 focused tabs) */}
        {user.role === 'student' && tab === 'teach' && (
          <TeachPlayer
            course={selectedCourse}
            role="student"
            initialTopic={pendingTopic}
            initialLesson={pendingLesson}
            onModeUpdate={handleModeUpdate}
          />
        )}
        {user.role === 'student' && tab === 'materials' && (
          <CourseMaterialsManager
            course={selectedCourse}
            role="student"
            mode="student"
            onOpenLesson={openPublishedLesson}
          />
        )}
        {user.role === 'student' && tab === 'qa' && (
          <QAPanel course={selectedCourse} role="student" onModeUpdate={handleModeUpdate} />
        )}
        {user.role === 'student' && tab === 'practice' && (
          <PracticePanel course={selectedCourse} role="student" onModeUpdate={handleModeUpdate} />
        )}
        {user.role === 'student' && tab === 'progress' && (
          <ProgressPanel course={selectedCourse} onStartLessonTopic={startLessonFromProgress} />
        )}

        {/* FACULTY WORKSPACE (4 focused instructor tabs — no Student My Progress / Practice clutter) */}
        {user.role === 'faculty' && (
          <FacultyWorkspace
            course={selectedCourse}
            section={tab === 'progress_class' ? 'progress' : tab}
            onCoursesChanged={loadCourses}
            onModeUpdate={handleModeUpdate}
          />
        )}

        {user.role === 'admin' && (
          <AdminWorkspace
            course={selectedCourse}
            courses={courses}
            section={tab}
            currentUserId={user.id}
            onCourseSelect={setSelectedId}
            onCoursesChanged={loadCourses}
            onModeUpdate={handleModeUpdate}
          />
        )}
      </main>
    </div>
  );
}
