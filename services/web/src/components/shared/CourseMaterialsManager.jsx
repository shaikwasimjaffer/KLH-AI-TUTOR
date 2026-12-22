import React, { useEffect, useState } from 'react';
import { Download, FileText, Play, RefreshCw, Trash2, Upload } from 'lucide-react';
import { apiFetch } from '../../api';
import StatusBanner from './StatusBanner';
import { downloadAuthenticated, fmtBytes } from './utils';

export default function CourseMaterialsManager({
  course,
  role = 'student',
  mode = 'student', // 'student' | 'manage'
  showYaml = false,
  onCoursesChanged,
  onOpenLesson,
}) {
  const canManage = mode === 'manage' && (role === 'faculty' || role === 'admin');

  const [materials, setMaterials] = useState([]);
  const [lessons, setLessons] = useState([]);
  const [loading, setLoading] = useState(false);

  // Simple upload form
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState('');
  const [uploading, setUploading] = useState(false);
  const [ingesting, setIngesting] = useState(false);

  // Advanced YAML (tucked neatly inside collapsible section)
  const [yamlText, setYamlText] = useState('');
  const [yamlLocked, setYamlLocked] = useState(false);

  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  function flash(ok = '', bad = '') {
    setMsg(ok);
    setErr(bad);
  }

  async function loadAll() {
    if (!course?.id) return;
    setLoading(true);
    try {
      const reqs = [apiFetch(`/api/courses/${encodeURIComponent(course.id)}/sources`)];
      if (mode === 'student') {
        reqs.push(
          apiFetch(`/api/teach/lessons?course_id=${encodeURIComponent(course.id)}`).catch(() => ({
            lessons: [],
          }))
        );
      }
      if (showYaml && canManage) {
        reqs.push(apiFetch(`/api/courses/${encodeURIComponent(course.id)}/yaml`).catch(() => null));
      }
      const results = await Promise.all(reqs);
      setMaterials(results[0]?.sources || []);
      let idx = 1;
      if (mode === 'student') {
        setLessons((results[idx]?.lessons || []).filter((l) => l.status === 'published'));
        idx += 1;
      }
      if (showYaml && canManage && results[idx]) {
        setYamlText(results[idx].yaml_content || '');
        setYamlLocked(Boolean(results[idx].yaml_locked));
      }
    } catch (e) {
      flash('', e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setMsg('');
    setErr('');
    setFile(null);
    setTitle('');
    loadAll();
  }, [course?.id, mode, role]);

  async function handleUpload(e) {
    e.preventDefault();
    if (!file || !course) return;
    setUploading(true);
    flash('', '');
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', title.trim());
    fd.append('description', '');
    fd.append('category', 'lecture_notes');
    fd.append('auto_ingest', 'true');
    try {
      const res = await apiFetch(`/api/courses/${encodeURIComponent(course.id)}/sources`, {
        method: 'POST',
        body: fd,
      });
      setFile(null);
      setTitle('');
      flash(
        res.indexed
          ? `Uploaded "${res.title || res.saved_as}" and updated the AI search index (${res.chunks_indexed} chunks).`
          : `Uploaded "${res.title || res.saved_as}". Click "Refresh AI Index" if you want to re-index.`
      );
      await loadAll();
      if (onCoursesChanged) onCoursesChanged();
    } catch (e) {
      flash('', e.message);
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(item) {
    if (!course || !window.confirm(`Delete "${item.title || item.name}"?`)) return;
    try {
      await apiFetch(
        `/api/courses/${encodeURIComponent(course.id)}/sources/${encodeURIComponent(item.name)}`,
        { method: 'DELETE' }
      );
      flash(`Deleted "${item.title || item.name}" and updated the AI search index.`);
      await loadAll();
      if (onCoursesChanged) onCoursesChanged();
    } catch (e) {
      flash('', e.message);
    }
  }

  async function handleIngest() {
    if (!course) return;
    setIngesting(true);
    flash('', '');
    try {
      const res = await apiFetch(`/api/rag/ingest/${encodeURIComponent(course.id)}`, {
        method: 'POST',
      });
      flash(`AI search index refreshed: ${res.files_indexed} files (${res.chunks_indexed} searchable chunks).`);
      await loadAll();
    } catch (e) {
      flash('', e.message);
    } finally {
      setIngesting(false);
    }
  }

  async function handleSaveYaml() {
    if (!course) return;
    try {
      await apiFetch(`/api/courses/${encodeURIComponent(course.id)}/yaml`, {
        method: 'PUT',
        body: JSON.stringify({ yaml_content: yamlText }),
      });
      flash('Course config (course.yaml) saved.');
      await loadAll();
      if (onCoursesChanged) onCoursesChanged();
    } catch (e) {
      flash('', e.message);
    }
  }

  async function handleDownload(item) {
    try {
      await downloadAuthenticated(item.download_url, item.name);
    } catch (e) {
      flash('', e.message);
    }
  }

  // -------------------------------------------------------------------------
  // STUDENT VIEW — Clean published lessons + downloadable course notes
  // -------------------------------------------------------------------------
  if (mode === 'student') {
    return (
      <div style={{ display: 'grid', gap: '1rem' }}>
        {course?.notice && <div className="notice-banner">Notice: {course.notice}</div>}
        <StatusBanner message={msg} error={err} onDismiss={() => flash('', '')} />

        {lessons.length > 0 && (
          <div className="card">
            <h3 style={{ margin: '0 0 0.75rem', color: 'var(--navy)' }}>
              Published Lessons ({lessons.length})
            </h3>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: '0.75rem' }}>
              {lessons.map((l) => (
                <div
                  key={l.lesson_id}
                  style={{
                    border: '1px solid var(--border)',
                    borderTop: '3px solid var(--navy)',
                    borderRadius: 12,
                    padding: '0.9rem',
                    background: 'var(--surface-soft)',
                    display: 'grid',
                    gap: '0.45rem',
                  }}
                >
                  <strong style={{ color: 'var(--navy)', fontSize: '0.96rem' }}>{l.topic}</strong>
                  <div style={{ fontSize: '0.78rem', color: 'var(--muted)', textTransform: 'capitalize' }}>
                    {l.level} • {l.slides?.length || 0} slides
                  </div>
                  <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.2rem', flexWrap: 'wrap' }}>
                    {onOpenLesson && (
                      <button className="btn btn-maroon" style={{ padding: '0.34rem 0.72rem', fontSize: '0.78rem' }} onClick={() => onOpenLesson(l)}>
                        <Play size={13} /> Watch
                      </button>
                    )}
                    {l.pptx_url && (
                      <a className="btn" href={l.pptx_url} download style={{ padding: '0.34rem 0.65rem', fontSize: '0.78rem', textDecoration: 'none' }}>
                        <Download size={13} /> Slides
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem', gap: '0.5rem' }}>
            <div>
              <h3 style={{ margin: 0, color: 'var(--navy)' }}>Study Files ({materials.length})</h3>
              <p style={{ margin: '0.15rem 0 0', fontSize: '0.83rem', color: 'var(--muted)' }}>
                Source notes powering your AI tutor for {course?.title}.
              </p>
            </div>
            <button className="btn" onClick={loadAll} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>

          {materials.length === 0 ? (
            <p style={{ color: 'var(--muted)', fontSize: '0.86rem' }}>No study files uploaded yet.</p>
          ) : (
            <div style={{ display: 'grid', gap: '0.55rem' }}>
              {materials.map((item) => (
                <div
                  key={item.name}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: '0.75rem',
                    flexWrap: 'wrap',
                    padding: '0.75rem 0.95rem',
                    borderRadius: 10,
                    border: '1px solid var(--border)',
                    background: '#fff',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem', minWidth: 200, flex: 1 }}>
                    <FileText size={18} color="var(--navy)" />
                    <div>
                      <strong style={{ color: 'var(--navy)', fontSize: '0.92rem' }}>{item.title || item.name}</strong>
                      <div style={{ fontSize: '0.75rem', color: 'var(--muted)' }}>
                        {item.name} • {fmtBytes(item.size_bytes)}
                      </div>
                    </div>
                  </div>
                  <button className="btn btn-primary" onClick={() => handleDownload(item)}>
                    <Download size={14} /> Download
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // FACULTY MANAGE VIEW — Clean, simple 2-step layout
  // -------------------------------------------------------------------------
  return (
    <div style={{ display: 'grid', gap: '1rem' }}>
      <StatusBanner message={msg} error={err} onDismiss={() => flash('', '')} />

      {/* Step 1: Simple Upload Card */}
      <form className="card" onSubmit={handleUpload}>
        <h3 style={{ margin: '0 0 0.2rem', color: 'var(--navy)' }}>
          1. Add Course Material — {course?.title}
        </h3>
        <p style={{ margin: '0 0 0.85rem', fontSize: '0.84rem', color: 'var(--muted)' }}>
          Upload PDFs, text notes, CSV tables, JSON files, or web pages. The AI tutor automatically reads them for lessons, Q&amp;A, and quizzes.
        </p>

        <div style={{ display: 'flex', gap: '0.65rem', flexWrap: 'wrap', alignItems: 'center' }}>
          <label
            className="btn"
            style={{
              cursor: 'pointer',
              background: file ? '#eff6ff' : '#fff',
              borderColor: file ? 'var(--navy)' : 'var(--border)',
              minWidth: 210,
              justifyContent: 'flex-start',
            }}
          >
            <Upload size={15} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 230 }}>
              {file ? file.name : 'Choose a file...'}
            </span>
            <input
              type="file"
              accept=".pdf,.txt,.md,.csv,.json,.html,.htm"
              style={{ display: 'none' }}
              onChange={(e) => setFile(e.target.files?.[0] || null)}
            />
          </label>

          <input
            className="input"
            style={{ flex: 1, minWidth: 200 }}
            placeholder="Friendly title (optional, e.g. Unit 2 Transformers Notes)"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />

          <button className="btn btn-maroon" type="submit" disabled={!file || uploading}>
            <Upload size={15} /> {uploading ? 'Uploading & Indexing…' : 'Upload & Index'}
          </button>
        </div>
      </form>

      {/* Step 2: Clean Current Files Table */}
      <div className="card" style={{ overflowX: 'auto' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.75rem' }}>
          <div>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>
              2. Files in This Course ({materials.length})
            </h3>
            <p style={{ margin: '0.15rem 0 0', fontSize: '0.82rem', color: 'var(--muted)' }}>
              Everything listed below is available to students and searchable by the AI tutor.
            </p>
          </div>
          <button className="btn" onClick={handleIngest} disabled={ingesting || !course}>
            <RefreshCw size={14} /> {ingesting ? 'Refreshing…' : 'Refresh AI Index'}
          </button>
        </div>

        {materials.length === 0 ? (
          <p style={{ color: 'var(--muted)', fontSize: '0.86rem' }}>
            No files uploaded yet. Add your first PDF or notes file above.
          </p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Title</th>
                <th>File Name</th>
                <th>Size</th>
                <th>Added By</th>
                <th style={{ textAlign: 'right' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {materials.map((item) => {
                const lockedForFaculty = item.locked && role !== 'admin';
                return (
                  <tr key={item.name}>
                    <td><strong>{item.title || item.name}</strong></td>
                    <td style={{ fontSize: '0.8rem', color: 'var(--muted)' }}>{item.name}</td>
                    <td>{fmtBytes(item.size_bytes)}</td>
                    <td style={{ fontSize: '0.8rem' }}>{item.uploaded_by_name || item.uploaded_by_role || '-'}</td>
                    <td style={{ textAlign: 'right' }}>
                      <div style={{ display: 'inline-flex', gap: '0.35rem' }}>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: '0.26rem 0.6rem', fontSize: '0.78rem' }}
                          onClick={() => handleDownload(item)}
                        >
                          <Download size={13} /> Download
                        </button>
                        <button
                          type="button"
                          className="btn"
                          disabled={lockedForFaculty}
                          title={lockedForFaculty ? 'Locked by Admin' : 'Delete file'}
                          style={{
                            padding: '0.26rem 0.6rem',
                            fontSize: '0.78rem',
                            color: lockedForFaculty ? 'var(--muted)' : 'var(--offline)',
                          }}
                          onClick={() => handleDelete(item)}
                        >
                          <Trash2 size={13} /> {lockedForFaculty ? 'Locked' : 'Delete'}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Collapsible Advanced Course Config (keeps main UI clean & uncluttered) */}
      {showYaml && canManage && (
        <details className="card">
          <summary style={{ cursor: 'pointer', fontWeight: 700, color: 'var(--navy)', fontSize: '0.94rem' }}>
            Advanced: Edit Course Configuration (<code>course.yaml</code>)
            {yamlLocked && role !== 'admin' ? ' — Locked by Admin' : ''}
          </summary>
          <p style={{ margin: '0.5rem 0', fontSize: '0.82rem', color: 'var(--muted)' }}>
            Optional — controls this course’s title, topics, persona, and voice style without touching code.
          </p>
          <textarea
            className="input"
            rows={12}
            disabled={yamlLocked && role !== 'admin'}
            style={{ fontFamily: 'Consolas, monospace', fontSize: '0.82rem' }}
            value={yamlText}
            onChange={(e) => setYamlText(e.target.value)}
          />
          <button
            className="btn btn-ok"
            style={{ marginTop: '0.6rem' }}
            disabled={yamlLocked && role !== 'admin'}
            onClick={handleSaveYaml}
          >
            Save Configuration
          </button>
        </details>
      )}
    </div>
  );
}
