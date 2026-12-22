import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';

export default function EvalPanel({ course, onEvaluated, enabled = true, showAllReports = true }) {
  const [evalReport, setEvalReport] = useState(null);
  const [evalLoading, setEvalLoading] = useState(false);
  const [allReports, setAllReports] = useState([]);
  const [err, setErr] = useState('');

  async function loadReports() {
    try {
      const res = await apiFetch('/api/rag/eval');
      const list = res.reports || [];
      setAllReports(list);
      const match = list.find((r) => r.course_id === course?.id);
      setEvalReport(match || null);
    } catch (e) {
      setErr(e.message);
    }
  }

  useEffect(() => {
    setErr('');
    loadReports();
  }, [course?.id]);

  async function runEval() {
    if (!course) return;
    setErr('');
    setEvalLoading(true);
    try {
      const rep = await apiFetch(`/api/rag/eval/${encodeURIComponent(course.id)}`, { method: 'POST' });
      setEvalReport(rep);
      const list = await apiFetch('/api/rag/eval');
      setAllReports(list.reports || []);
      onEvaluated?.(list.reports || []);
    } catch (e) {
      setErr(e.message);
    } finally {
      setEvalLoading(false);
    }
  }

  return (
    <div style={{ display: 'grid', gap: '1rem' }}>
      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.6rem' }}>
          <div>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>
              AI Search Accuracy Check — {course?.title || 'Select a course'}
            </h3>
            <p style={{ margin: '0.2rem 0 0', fontSize: '0.84rem', color: 'var(--muted)' }}>
              Tests whether the AI finds the right PDF/notes page for sample student questions. Required for hackathon scoring (<strong>Hit Rate@5</strong> &amp; <strong>MRR</strong>).
            </p>
          </div>
          <button className="btn btn-maroon" onClick={runEval} disabled={evalLoading || !course || !enabled}>
            {evalLoading ? 'Testing...' : 'Run Search Test'}
          </button>
        </div>

        {err && (
          <div style={{ marginTop: '0.75rem', color: 'var(--offline)', fontSize: '0.86rem' }}>{err}</div>
        )}

        {evalReport ? (
          <div style={{ marginTop: '1rem' }}>
            <div className="stat-grid">
              <div className="stat-card">
                <div className="stat-val">{(evalReport.hit_rate_at_5 * 100).toFixed(1)}%</div>
                <div className="stat-lbl">Hit Rate@5</div>
              </div>
              <div className="stat-card">
                <div className="stat-val">{evalReport.mrr.toFixed(3)}</div>
                <div className="stat-lbl">MRR</div>
              </div>
              <div className="stat-card">
                <div className="stat-val">{evalReport.num_questions}</div>
                <div className="stat-lbl">Test Questions</div>
              </div>
            </div>
            <div style={{ maxHeight: 380, overflowY: 'auto' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>Question</th>
                    <th>Expected Source</th>
                    <th>Top Retrieved</th>
                    <th>Hit@5</th>
                    <th>Rank</th>
                  </tr>
                </thead>
                <tbody>
                  {(evalReport.details || []).map((d, i) => (
                    <tr key={i}>
                      <td>{d.question}</td>
                      <td>
                        {d.expected_file} p.{d.expected_page}
                      </td>
                      <td>
                        {d.top_file ? `${d.top_file} p.${d.top_page} (${d.top_score})` : '-'}
                      </td>
                      <td>{d.hit_at_5 ? '✅' : '❌'}</td>
                      <td>{d.rank || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          <p style={{ marginTop: '1rem', fontSize: '0.86rem', color: 'var(--muted)' }}>
            No search test report saved for this course yet. Click <strong>Run Search Test</strong> after adding course materials.
          </p>
        )}
      </div>

      {showAllReports && allReports.length > 0 && (
        <div className="card">
          <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>All Evaluated Courses</h3>
          <table className="table">
            <thead>
              <tr>
                <th>Course</th>
                <th>Questions</th>
                <th>Hit Rate@5</th>
                <th>MRR</th>
              </tr>
            </thead>
            <tbody>
              {allReports.map((r) => (
                <tr key={r.course_id}>
                  <td>{r.course_title || r.course_id}</td>
                  <td>{r.num_questions}</td>
                  <td>{(r.hit_rate_at_5 * 100).toFixed(1)}%</td>
                  <td>{r.mrr.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
