import React, { useState } from 'react';
import { apiFetch } from '../api';
import EvalPanel from './EvalPanel';
import QAPanel from './QAPanel';
import CourseMaterialsManager from './shared/CourseMaterialsManager';
import StatusBanner from './shared/StatusBanner';
import { fmtBytes } from './shared/utils';

const COURSE_TEMPLATE = `title: Surprise Course
cluster: General
audience: University students
persona: Explain concepts using examples supported by the course sources.
topics: [overview]
teach:
  slides: 6-8
  voice: en-IN, calm, 140 words per minute
refuse_when: no source supports the answer
`;

function CourseConfigLock({ course, onChanged }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function toggleLock() {
    setSaving(true);
    setError('');
    try {
      await apiFetch(`/api/admin/courses/${encodeURIComponent(course.id)}/lock`, {
        method: 'POST',
        body: JSON.stringify({ yaml_locked: !course.yaml_locked }),
      });
      await onChanged();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card">
      <StatusBanner error={error} onDismiss={() => setError('')} />
      <div className="admin-card-header">
        <h3>Configuration access</h3>
        <div className="admin-actions">
          <span className="admin-muted">{course.yaml_locked ? 'Faculty access is read-only' : 'Assigned faculty can edit'}</span>
          <button className="btn" onClick={toggleLock} disabled={saving}>
            {saving ? 'Saving…' : course.yaml_locked ? 'Unlock configuration' : 'Lock configuration'}
          </button>
        </div>
      </div>
    </section>
  );
}

function CourseEvaluation({ course, onChanged, onEvaluated, onModeUpdate }) {
  const [uploading, setUploading] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [showQA, setShowQA] = useState(false);

  async function uploadEvaluation(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    setUploading(true);
    setMessage('');
    setError('');
    try {
      const result = await apiFetch(`/api/admin/courses/${encodeURIComponent(course.id)}/eval-file`, { method: 'POST', body });
      form.reset();
      setMessage(`Saved ${result.num_questions} evaluation questions. Run the search test to update the scores.`);
      await onChanged();
      setRevision((value) => value + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  }

  return (
    <>
      <form className="card admin-form" onSubmit={uploadEvaluation}>
        <h3>Evaluation questions</h3>
        <p>Upload JSON Lines with a question and an expected source file on each line. Standard packs need at least 10 questions. The surprise pack can use the five supplied by the judges.</p>
        <StatusBanner message={message} error={error} onDismiss={() => { setMessage(''); setError(''); }} />
        <label htmlFor="admin-eval-file">Evaluation file</label>
        <div className="admin-actions">
          <input id="admin-eval-file" type="file" name="file" accept=".jsonl,.json" required disabled={uploading} />
          <button className="btn btn-primary" disabled={uploading}>{uploading ? 'Uploading…' : 'Upload questions'}</button>
        </div>
      </form>
      <EvalPanel key={revision} course={course} enabled={Boolean(course.has_eval)}
        onEvaluated={onEvaluated} showAllReports={false} />
      <div className="card">
        <button className="btn" aria-expanded={showQA} onClick={() => setShowQA(!showQA)}>
          {showQA ? 'Close Q&A test' : 'Test grounded Q&A'}
        </button>
      </div>
      {showQA && <QAPanel course={course} role="admin" onModeUpdate={onModeUpdate} />}
    </>
  );
}

export default function AdminCourses({
  course, courses, evalReports, onCourseSelect, onCoursesChanged, onEvaluated, onModeUpdate, refresh,
}) {
  const [courseId, setCourseId] = useState('');
  const [yaml, setYaml] = useState(COURSE_TEMPLATE);
  const [creating, setCreating] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const results = new Map(evalReports.map((report) => [report.course_id, report]));

  async function createCourse(event) {
    event.preventDefault();
    setCreating(true);
    setMessage('');
    setError('');
    try {
      const pack = await apiFetch('/api/admin/courses', {
        method: 'POST',
        body: JSON.stringify({ course_id: courseId.trim(), yaml_content: yaml }),
      });
      await Promise.all([onCoursesChanged(pack.id), refresh()]);
      setShowCreate(false);
      setCourseId('');
      setYaml(COURSE_TEMPLATE);
      setMessage(`Created ${pack.title}. Add sources, upload the evaluation questions, then test retrieval before building a lesson.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  }

  async function refreshCourses() {
    await Promise.all([onCoursesChanged(), refresh()]);
  }

  return (
    <>
      <StatusBanner message={message} error={error} onDismiss={() => { setMessage(''); setError(''); }} />
      <section className="card admin-table">
        <div className="admin-card-header">
          <h3>Course packs</h3>
          <div className="admin-actions">
            <button className="btn" onClick={refreshCourses}>Refresh</button>
            <button className="btn btn-primary" aria-expanded={showCreate} onClick={() => setShowCreate(!showCreate)}>
              {showCreate ? 'Close course form' : 'Add course pack'}
            </button>
          </div>
        </div>
        <table className="table">
          <thead>
            <tr><th>Course</th><th>Cluster</th><th>Sources</th><th>Size</th><th>Hit Rate@5</th><th>MRR</th><th>Action</th></tr>
          </thead>
          <tbody>
            {courses.map((pack) => {
              const report = results.get(pack.id);
              return (
                <tr key={pack.id}>
                  <td><strong>{pack.title}</strong><div className="admin-muted">{pack.id}</div></td>
                  <td>{pack.cluster}</td>
                  <td>{pack.source_files?.length ?? 0}</td>
                  <td>{fmtBytes(pack.total_source_bytes)}</td>
                  <td>{report ? `${(report.hit_rate_at_5 * 100).toFixed(1)}%` : '—'}</td>
                  <td>{report ? report.mrr.toFixed(3) : '—'}</td>
                  <td><button className="btn" onClick={() => onCourseSelect(pack.id)} aria-pressed={course?.id === pack.id}>
                    {course?.id === pack.id ? 'Selected' : 'Select'}
                  </button></td>
                </tr>
              );
            })}
            {!courses.length && <tr><td colSpan={7}>No course packs loaded.</td></tr>}
          </tbody>
        </table>
      </section>

      {showCreate && (
        <form className="card admin-form" onSubmit={createCourse}>
          <h3>New course pack</h3>
          <label htmlFor="admin-course-id">Course ID</label>
          <input id="admin-course-id" className="input" value={courseId} onChange={(e) => setCourseId(e.target.value)}
            placeholder="surprise-robotics" pattern="[A-Za-z0-9][A-Za-z0-9_\-]{2,79}" required />
          <label htmlFor="admin-course-yaml">Course configuration (course.yaml)</label>
          <textarea id="admin-course-yaml" className="input admin-yaml" rows={10} value={yaml}
            onChange={(e) => setYaml(e.target.value)} required />
          <button className="btn btn-primary" disabled={creating}>{creating ? 'Creating…' : 'Create course pack'}</button>
        </form>
      )}

      {course && (
        <section key={course.id} className="admin-stack" aria-label={`Manage ${course.title}`}>
          <CourseConfigLock course={course} onChanged={onCoursesChanged} />
          <CourseMaterialsManager course={course} role="admin" mode="manage" showYaml onCoursesChanged={refreshCourses} />
          <CourseEvaluation course={course} onChanged={refreshCourses} onEvaluated={onEvaluated} onModeUpdate={onModeUpdate} />
        </section>
      )}
    </>
  );
}
