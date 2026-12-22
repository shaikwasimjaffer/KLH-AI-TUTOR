import React, { useEffect, useRef, useState } from 'react';
import { apiFetch } from '../api';
import EvalPanel from './EvalPanel';
import QAPanel from './QAPanel';
import CourseMaterialsManager from './shared/CourseMaterialsManager';
import LessonsManager from './shared/LessonsManager';
import StatusBanner from './shared/StatusBanner';
import { studentStatusStyle } from './shared/utils';

export default function FacultyWorkspace({ course, section = 'progress', onCoursesChanged, onModeUpdate }) {
  const [roster, setRoster] = useState(null);
  const [selectedStudent, setSelectedStudent] = useState(null);
  const [studentDetail, setStudentDetail] = useState(null);
  const [loadingStudent, setLoadingStudent] = useState(false);

  const [lessons, setLessons] = useState([]);
  const [newTopic, setNewTopic] = useState('');
  const [newLevel, setNewLevel] = useState('beginner');
  const [newLen, setNewLen] = useState(5);
  const [building, setBuilding] = useState(false);
  const [buildJob, setBuildJob] = useState(null);

  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const pollRef = useRef(null);

  function flash(okMsg = '', errMsg = '') {
    setMsg(okMsg);
    setErr(errMsg);
  }

  async function loadAll() {
    if (!course) return;
    try {
      const [rosterRes, less] = await Promise.all([
        apiFetch(`/api/courses/${encodeURIComponent(course.id)}/roster`),
        apiFetch(`/api/teach/lessons?course_id=${encodeURIComponent(course.id)}`),
      ]);
      setRoster(rosterRes);
      setLessons(less.lessons || []);
    } catch (e) {
      flash('', e.message);
    }
  }

  useEffect(() => {
    setSelectedStudent(null);
    setStudentDetail(null);
    setNewTopic(course?.topics?.[0] || '');
    flash('', '');
    loadAll();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [course?.id]);

  async function inspectStudent(student) {
    if (!course) return;
    setSelectedStudent(student);
    setStudentDetail(null);
    setLoadingStudent(true);
    try {
      const detail = await apiFetch(
        `/api/practice/faculty/courses/${encodeURIComponent(course.id)}/students/${encodeURIComponent(student.user_id)}/progress`
      );
      setStudentDetail(detail);
    } catch (e) {
      flash('', e.message);
    } finally {
      setLoadingStudent(false);
    }
  }

  async function generateDraftLesson(e) {
    e.preventDefault();
    if (!course || !newTopic.trim()) return;
    setBuilding(true);
    flash('', '');
    try {
      const env = await apiFetch('/api/teach/lessons', {
        method: 'POST',
        body: JSON.stringify({
          course_id: course.id,
          topic: newTopic.trim(),
          level: newLevel,
          length_minutes: Number(newLen),
        }),
      });
      if (env.model?.mode && onModeUpdate) onModeUpdate(env.model.mode, env.model.provider);
      const data = env.result;
      setBuildJob(data);
      if (data.status === 'draft' || data.status === 'published') {
        setBuilding(false);
        flash(
          data.cache_hit
            ? `Loaded cached ${data.created_by_role === 'admin' ? 'Admin Official' : 'published'} lesson "${data.topic}".`
            : `Draft lesson "${data.topic}" is ready.`
        );
        loadAll();
        return;
      }
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(async () => {
        try {
          const updated = await apiFetch(`/api/teach/lessons/${encodeURIComponent(data.lesson_id)}`);
          setBuildJob(updated);
          if (updated.status === 'draft' || updated.status === 'published') {
            clearInterval(pollRef.current);
            pollRef.current = null;
            setBuilding(false);
            flash(`Draft "${updated.topic}" ready (${updated.slides?.length || 0} slides). Review & publish when ready.`);
            loadAll();
          } else if (updated.status === 'failed') {
            clearInterval(pollRef.current);
            pollRef.current = null;
            setBuilding(false);
            flash('', updated.error || 'Lesson build failed.');
            loadAll();
          }
        } catch {
          // keep polling briefly
        }
      }, 2000);
    } catch (e) {
      setBuilding(false);
      flash('', e.message);
    }
  }

  // -------------------------------------------------------------------------
  // SECTION 1: Class Progress & Enrolled Student Roster
  // -------------------------------------------------------------------------
  if (section === 'progress') {
    const breakdown = roster?.student_breakdown || [];
    return (
      <div style={{ display: 'grid', gap: '1rem' }}>
        <StatusBanner message={msg} error={err} onDismiss={() => flash('', '')} />

        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
            <div>
              <h3 style={{ margin: 0, color: 'var(--navy)' }}>Class Progress — {course?.title}</h3>
              <p style={{ margin: '0.2rem 0 0', fontSize: '0.84rem', color: 'var(--muted)' }}>
                {course?.cluster} • {course?.audience}
                {course?.yaml_locked ? ' • Course config locked by Admin' : ''}
              </p>
            </div>
            <button className="btn" onClick={loadAll}>Refresh</button>
          </div>

          {roster && (
            <div style={{ marginTop: '1rem' }}>
              <div className="stat-grid">
                <div className="stat-card">
                  <div className="stat-val">{roster.enrolled_count ?? roster.students}</div>
                  <div className="stat-lbl">Enrolled Students</div>
                </div>
                <div className="stat-card">
                  <div className="stat-val">{roster.active_students ?? roster.students}</div>
                  <div className="stat-lbl">Active Students</div>
                </div>
                <div className="stat-card">
                  <div className="stat-val">{roster.lessons_watched}</div>
                  <div className="stat-lbl">Lessons Watched</div>
                </div>
                <div className="stat-card">
                  <div className="stat-val">{roster.attempts}</div>
                  <div className="stat-lbl">Practice Attempts</div>
                </div>
                <div className="stat-card">
                  <div className="stat-val">{roster.average_score_pct}%</div>
                  <div className="stat-lbl">Class Average</div>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="card" style={{ overflowX: 'auto' }}>
          <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Enrolled Student Roster ({breakdown.length})</h3>
          {breakdown.length === 0 ? (
            <p style={{ color: 'var(--muted)', fontSize: '0.86rem' }}>
              No students are enrolled in this course yet.
            </p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Student</th>
                  <th>Email</th>
                  <th>Status</th>
                  <th>Lessons</th>
                  <th>Attempts</th>
                  <th>Avg Score</th>
                  <th>Weakest Topic</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {breakdown.map((s) => (
                  <tr key={s.user_id}>
                    <td><strong>{s.user_name}</strong></td>
                    <td>{s.user_email || '-'}</td>
                    <td>
                      <span
                        style={{
                          ...studentStatusStyle(s.status),
                          fontSize: '0.7rem',
                          fontWeight: 700,
                          padding: '0.16rem 0.5rem',
                          borderRadius: 999,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {s.status || 'Active'}
                      </span>
                    </td>
                    <td>{s.lessons_watched}</td>
                    <td>{s.attempts}</td>
                    <td><strong>{s.attempts > 0 ? `${s.average_score_pct}%` : '-'}</strong></td>
                    <td>{s.weakest_topic}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        className="btn"
                        style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem' }}
                        onClick={() => inspectStudent(s)}
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {selectedStudent && (
          <div className="card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
              <div>
                <h3 style={{ margin: 0, color: 'var(--navy)' }}>Student Detail: {selectedStudent.user_name}</h3>
                <p style={{ margin: '0.15rem 0 0', fontSize: '0.82rem', color: 'var(--muted)' }}>
                  {selectedStudent.user_email}
                </p>
              </div>
              <button className="btn" onClick={() => { setSelectedStudent(null); setStudentDetail(null); }}>
                Close
              </button>
            </div>
            {loadingStudent ? (
              <p style={{ color: 'var(--muted)', fontSize: '0.86rem' }}>Loading student progress...</p>
            ) : studentDetail ? (
              <div style={{ marginTop: '0.85rem', display: 'grid', gap: '0.85rem' }}>
                <div className="stat-grid" style={{ marginBottom: 0 }}>
                  <div className="stat-card">
                    <div className="stat-val">{studentDetail.average_score_pct}%</div>
                    <div className="stat-lbl">Average Score</div>
                  </div>
                  <div className="stat-card">
                    <div className="stat-val">{studentDetail.lessons_completed}</div>
                    <div className="stat-lbl">Lessons Completed</div>
                  </div>
                  <div className="stat-card">
                    <div className="stat-val">{studentDetail.total_attempts}</div>
                    <div className="stat-lbl">Attempts</div>
                  </div>
                  <div className="stat-card">
                    <div className="stat-val" style={{ textTransform: 'capitalize' }}>
                      {studentDetail.recommended_difficulty}
                    </div>
                    <div className="stat-lbl">Recommended Level</div>
                  </div>
                </div>
                <div className="two-col">
                  <div style={{ padding: '0.75rem', borderRadius: 10, background: '#f0fdf4', border: '1px solid #86efac' }}>
                    <strong style={{ color: '#166534', fontSize: '0.82rem' }}>Strong Topics</strong>
                    <div style={{ marginTop: '0.3rem', fontSize: '0.84rem' }}>
                      {studentDetail.strong_topics?.length ? studentDetail.strong_topics.join(', ') : 'None yet'}
                    </div>
                  </div>
                  <div style={{ padding: '0.75rem', borderRadius: 10, background: '#fef2f2', border: '1px solid #fca5a5' }}>
                    <strong style={{ color: '#991b1b', fontSize: '0.82rem' }}>Needs Review</strong>
                    <div style={{ marginTop: '0.3rem', fontSize: '0.84rem' }}>
                      {studentDetail.weak_topics?.length ? studentDetail.weak_topics.join(', ') : 'None right now'}
                    </div>
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // SECTION 2: Lessons & Studio (uses shared LessonsManager)
  // -------------------------------------------------------------------------
  if (section === 'lessons') {
    return (
      <div style={{ display: 'grid', gap: '1rem' }}>
        <StatusBanner message={msg} error={err} onDismiss={() => flash('', '')} />

        <form className="card" onSubmit={generateDraftLesson}>
          <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Prepare New Course Lesson</h3>
          <p style={{ margin: '0 0 0.65rem', fontSize: '0.84rem', color: 'var(--muted)' }}>
            Generate a grounded 6–8 slide draft deck with KLH template and narration, then publish it straight to the Student Dashboard.
          </p>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center' }}>
            <input
              className="input"
              style={{ flex: 2, minWidth: 220 }}
              value={newTopic}
              onChange={(e) => setNewTopic(e.target.value)}
              placeholder="Topic name (e.g. SQL joins and subqueries)"
            />
            <select className="input" style={{ width: 140 }} value={newLevel} onChange={(e) => setNewLevel(e.target.value)}>
              <option value="beginner">Beginner</option>
              <option value="intermediate">Intermediate</option>
              <option value="exam">Exam Prep</option>
            </select>
            <select className="input" style={{ width: 100 }} value={newLen} onChange={(e) => setNewLen(Number(e.target.value))}>
              <option value={5}>5 min</option>
              <option value={10}>10 min</option>
            </select>
            <button className="btn btn-maroon" type="submit" disabled={building}>
              {building ? `Building (${buildJob?.progress || 5}%)...` : 'Generate Draft Deck'}
            </button>
          </div>
          {building && (
            <div style={{ marginTop: '0.55rem', fontSize: '0.82rem' }}>
              Stage: <strong>{buildJob?.stage || 'starting'}</strong> — {buildJob?.progress || 5}%
              <div className="progress-track">
                <div className="progress-fill" style={{ width: `${buildJob?.progress || 5}%` }} />
              </div>
            </div>
          )}
        </form>

        <LessonsManager lessons={lessons} role="faculty" onChanged={loadAll} onFlash={flash} />
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // SECTION 3: Course Materials & YAML (uses shared CourseMaterialsManager)
  // -------------------------------------------------------------------------
  if (section === 'content') {
    return (
      <CourseMaterialsManager
        course={course}
        role="faculty"
        mode="manage"
        showYaml
        onCoursesChanged={onCoursesChanged}
      />
    );
  }

  // -------------------------------------------------------------------------
  // SECTION 4: RAG Evaluation & Grounding Inspector
  // -------------------------------------------------------------------------
  return (
    <div style={{ display: 'grid', gap: '1rem' }}>
      <EvalPanel course={course} />
      <QAPanel course={course} role="faculty" onModeUpdate={onModeUpdate} />
    </div>
  );
}
