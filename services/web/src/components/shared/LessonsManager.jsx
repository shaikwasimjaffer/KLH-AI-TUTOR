import React, { useState } from 'react';
import { Lock } from 'lucide-react';
import { apiFetch } from '../../api';
import { canManageResource, lessonStatusBadge, priorityBadgeStyle, roleLabel } from './utils';

export default function LessonsManager({
  lessons = [],
  role = 'faculty',
  showCourseColumn = false,
  onChanged,
  onFlash,
}) {
  const [filter, setFilter] = useState('all');
  const [selectedLesson, setSelectedLesson] = useState(null);
  const [savingSlide, setSavingSlide] = useState(null);

  const visible = lessons.filter((l) => {
    if (filter === 'published') return l.status === 'published';
    if (filter === 'draft') return l.status === 'draft';
    if (filter === 'admin') return l.created_by_role === 'admin';
    return true;
  });

  async function publishLesson(lessonId) {
    try {
      const pub = await apiFetch(`/api/teach/lessons/${encodeURIComponent(lessonId)}/publish`, {
        method: 'POST',
      });
      if (selectedLesson?.lesson_id === lessonId) setSelectedLesson(pub);
      onFlash?.(`Published "${pub.topic}" — now live on the Student Dashboard.`);
      onChanged?.();
    } catch (e) {
      onFlash?.('', e.message);
    }
  }

  async function unpublishLesson(lessonId) {
    try {
      const draft = await apiFetch(`/api/teach/lessons/${encodeURIComponent(lessonId)}/unpublish`, {
        method: 'POST',
      });
      if (selectedLesson?.lesson_id === lessonId) setSelectedLesson(draft);
      onFlash?.(`Moved "${draft.topic}" back to draft.`);
      onChanged?.();
    } catch (e) {
      onFlash?.('', e.message);
    }
  }

  async function deleteLesson(lesson) {
    if (!window.confirm(`Delete lesson "${lesson.topic}" and its generated media?`)) return;
    try {
      await apiFetch(`/api/teach/lessons/${encodeURIComponent(lesson.lesson_id)}`, { method: 'DELETE' });
      if (selectedLesson?.lesson_id === lesson.lesson_id) setSelectedLesson(null);
      onFlash?.(`Deleted lesson "${lesson.topic}".`);
      onChanged?.();
    } catch (e) {
      onFlash?.('', e.message);
    }
  }

  async function saveSlideAndRegen(slide) {
    if (!selectedLesson) return;
    setSavingSlide(slide.n);
    try {
      await apiFetch(
        `/api/teach/lessons/${encodeURIComponent(selectedLesson.lesson_id)}/slides/${slide.n}`,
        {
          method: 'PUT',
          body: JSON.stringify({
            title: slide.title,
            bullets: slide.bullets,
            check_question: slide.check_question,
          }),
        }
      );
      const updated = await apiFetch(
        `/api/teach/lessons/${encodeURIComponent(selectedLesson.lesson_id)}/slides/${slide.n}/regenerate-audio`,
        { method: 'POST' }
      );
      setSelectedLesson(updated);
      onFlash?.(`Slide ${slide.n} updated, .pptx rebuilt, and narration regenerated.`);
      onChanged?.();
    } catch (e) {
      onFlash?.('', e.message);
    } finally {
      setSavingSlide(null);
    }
  }

  return (
    <div style={{ display: 'grid', gap: '1rem' }}>
      <div className="card" style={{ overflowX: 'auto' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.75rem' }}>
          <h3 style={{ margin: 0, color: 'var(--navy)' }}>
            {showCourseColumn ? `All Lessons Oversight (${visible.length})` : `Course Lessons (${visible.length})`}
          </h3>
          <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
            {[
              { id: 'all', label: 'All' },
              { id: 'published', label: 'Published' },
              { id: 'draft', label: 'Drafts' },
              { id: 'admin', label: 'Admin Official' },
            ].map((f) => (
              <button
                key={f.id}
                type="button"
                className={`chip ${filter === f.id ? 'active' : ''}`}
                onClick={() => setFilter(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>

        {visible.length === 0 ? (
          <p style={{ color: 'var(--muted)', fontSize: '0.86rem' }}>No lessons match this filter yet.</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                {showCourseColumn && <th>Course</th>}
                <th>Priority</th>
                <th>Status</th>
                <th>Topic</th>
                <th>Level</th>
                <th>Slides</th>
                <th>Duration</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((l) => {
                const ownerRole = l.created_by_role || 'faculty';
                const editable = canManageResource(role, ownerRole, Boolean(l.locked));
                const canPublish = editable && l.status !== 'published' && l.status !== 'failed' && l.status !== 'building' && (l.slides?.length || 0) > 0;
                return (
                  <tr key={l.lesson_id}>
                    {showCourseColumn && <td style={{ fontSize: '0.78rem' }}>{l.course_id}</td>}
                    <td>
                      <span
                        style={{
                          ...priorityBadgeStyle(ownerRole, l.locked),
                          fontSize: '0.66rem',
                          fontWeight: 800,
                          textTransform: 'uppercase',
                          padding: '0.14rem 0.45rem',
                          borderRadius: 999,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {l.locked ? 'Locked • ' : ''}
                        {roleLabel(ownerRole)}
                      </span>
                    </td>
                    <td>
                      <span
                        style={{
                          ...lessonStatusBadge(l.status),
                          fontSize: '0.7rem',
                          fontWeight: 700,
                          textTransform: 'uppercase',
                          padding: '0.16rem 0.48rem',
                          borderRadius: 999,
                        }}
                      >
                        {l.status}
                      </span>
                    </td>
                    <td>
                      <strong>{l.topic}</strong>
                      {l.created_by_name && (
                        <div style={{ fontSize: '0.72rem', color: 'var(--muted)' }}>{l.created_by_name}</div>
                      )}
                    </td>
                    <td style={{ textTransform: 'capitalize' }}>{l.level}</td>
                    <td>{l.slides?.length || 0}</td>
                    <td>{l.total_duration_s ? `${Math.round(l.total_duration_s)}s` : '-'}</td>
                    <td>
                      <div style={{ display: 'flex', gap: '0.32rem', flexWrap: 'wrap', alignItems: 'center' }}>
                        {(l.slides?.length || 0) > 0 && editable && (
                          <button className="btn" style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem' }} onClick={() => setSelectedLesson(l)}>
                            Edit Slides
                          </button>
                        )}
                        {!editable && (
                          <span style={{ fontSize: '0.72rem', color: 'var(--muted)', display: 'inline-flex', alignItems: 'center', gap: '0.2rem' }} title="Admin-priority lesson">
                            <Lock size={12} /> Admin
                          </span>
                        )}
                        {l.pptx_url && (
                          <a className="btn" href={l.pptx_url} download style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem', textDecoration: 'none' }}>
                            .pptx
                          </a>
                        )}
                        {canPublish && (
                          <button className="btn btn-ok" style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem' }} onClick={() => publishLesson(l.lesson_id)}>
                            Publish
                          </button>
                        )}
                        {editable && l.status === 'published' && (
                          <button className="btn" style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem' }} onClick={() => unpublishLesson(l.lesson_id)}>
                            Unpublish
                          </button>
                        )}
                        {editable && (
                          <button
                            className="btn"
                            style={{ padding: '0.24rem 0.55rem', fontSize: '0.75rem', color: 'var(--offline)' }}
                            onClick={() => deleteLesson(l)}
                          >
                            Delete
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {selectedLesson && (
        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>
              Slide Editor: {selectedLesson.topic} ({selectedLesson.status})
            </h3>
            <div style={{ display: 'flex', gap: '0.45rem' }}>
              {selectedLesson.status !== 'published' && (
                <button className="btn btn-ok" onClick={() => publishLesson(selectedLesson.lesson_id)}>
                  Publish Lesson
                </button>
              )}
              {selectedLesson.status === 'published' && (
                <button className="btn" onClick={() => unpublishLesson(selectedLesson.lesson_id)}>
                  Unpublish
                </button>
              )}
              <button className="btn" onClick={() => setSelectedLesson(null)}>Close Editor</button>
            </div>
          </div>
          {(selectedLesson.slides || []).map((slide, sIdx) => (
            <div
              key={slide.n}
              style={{ marginTop: '0.85rem', padding: '0.85rem', border: '1px solid var(--border)', borderRadius: 10, background: '#f8fafd' }}
            >
              <div style={{ fontSize: '0.76rem', color: 'var(--muted)', marginBottom: '0.3rem', fontWeight: 700 }}>
                SLIDE {slide.n} • LAYOUT: {slide.layout}
              </div>
              <input
                className="input"
                style={{ fontWeight: 700, marginBottom: '0.5rem' }}
                value={slide.title}
                onChange={(e) => {
                  const copy = structuredClone(selectedLesson);
                  copy.slides[sIdx].title = e.target.value;
                  setSelectedLesson(copy);
                }}
              />
              {(slide.bullets || []).map((b, bIdx) => (
                <div
                  key={bIdx}
                  style={{ display: 'grid', gap: '0.3rem', marginBottom: '0.55rem', padding: '0.55rem', background: '#fff', borderRadius: 8, border: '1px solid var(--border)' }}
                >
                  <input
                    className="input"
                    value={b.text}
                    onChange={(e) => {
                      const copy = structuredClone(selectedLesson);
                      copy.slides[sIdx].bullets[bIdx].text = e.target.value;
                      setSelectedLesson(copy);
                    }}
                  />
                  <textarea
                    className="input"
                    rows={2}
                    value={b.narration}
                    onChange={(e) => {
                      const copy = structuredClone(selectedLesson);
                      copy.slides[sIdx].bullets[bIdx].narration = e.target.value;
                      setSelectedLesson(copy);
                    }}
                  />
                  <div style={{ fontSize: '0.74rem', color: 'var(--muted)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span>Source: {b.source?.file}, p. {b.source?.page}</span>
                    {b.audio?.url && (
                      <audio controls src={b.audio.url} style={{ height: 26, maxWidth: 220 }} />
                    )}
                  </div>
                </div>
              ))}
              <button
                className="btn btn-primary"
                disabled={savingSlide === slide.n}
                onClick={() => saveSlideAndRegen(slide)}
              >
                {savingSlide === slide.n ? 'Saving & Regenerating Audio...' : 'Save Slide & Regenerate Audio'}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
