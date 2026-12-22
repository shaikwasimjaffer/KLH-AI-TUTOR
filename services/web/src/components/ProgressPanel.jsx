import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';

function ScoreTrendChart({ trend = [] }) {
  if (!trend.length) return null;
  const recent = trend.slice(-12);
  const w = 640;
  const h = 150;
  const pad = 26;
  const stepX = recent.length > 1 ? (w - pad * 2) / (recent.length - 1) : 0;
  const pts = recent.map((d, i) => {
    const x = pad + (recent.length > 1 ? i * stepX : (w - pad * 2) / 2);
    const y = h - pad - ((Math.max(0, Math.min(100, Number(d.score_pct || 0))) / 100) * (h - pad * 2));
    return { x, y, val: Number(d.score_pct || 0), label: d.kind?.replace('_', ' ') };
  });
  const line = pts.map((p) => `${p.x},${p.y}`).join(' ');

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', maxHeight: 170 }}>
      {[0, 50, 100].map((v) => {
        const y = h - pad - (v / 100) * (h - pad * 2);
        return (
          <g key={v}>
            <line x1={pad} y1={y} x2={w - pad} y2={y} stroke="#e2e8f0" strokeDasharray="4 4" />
            <text x={6} y={y + 4} fontSize="10" fill="#64748b">{v}%</text>
          </g>
        );
      })}
      {pts.length > 1 && (
        <polyline fill="none" stroke="#0b2545" strokeWidth="3" points={line} strokeLinecap="round" strokeLinejoin="round" />
      )}
      {pts.map((p, i) => (
        <g key={i}>
          <circle cx={p.x} cy={p.y} r="5.5" fill={p.val >= 70 ? '#15803d' : '#8b1e24'} stroke="#fff" strokeWidth="2" />
          <text x={p.x} y={p.y - 10} textAnchor="middle" fontSize="10" fontWeight="700" fill="#0b2545">
            {Math.round(p.val)}%
          </text>
        </g>
      ))}
    </svg>
  );
}

export default function ProgressPanel({ course, onStartLessonTopic }) {
  const [progress, setProgress] = useState(null);
  const [loading, setLoading] = useState(false);

  async function load() {
    if (!course) return;
    setLoading(true);
    try {
      const p = await apiFetch(`/api/practice/progress/${encodeURIComponent(course.id)}`);
      setProgress(p);
    } catch {
      setProgress(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [course?.id]);

  return (
    <div style={{ display: 'grid', gap: '1rem' }}>
      {course?.notice && <div className="notice-banner">{course.notice}</div>}

      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
          <div>
            <h3 style={{ margin: 0, color: 'var(--navy)' }}>My Progress — {course?.title}</h3>
            <p style={{ margin: '0.2rem 0 0', fontSize: '0.84rem', color: 'var(--muted)' }}>
              {course?.cluster} • {course?.audience}
            </p>
          </div>
          <button className="btn" onClick={load} disabled={loading}>
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
        </div>

        {!progress ? (
          <p style={{ color: 'var(--muted)', fontSize: '0.88rem' }}>
            Complete a lesson, quiz, or spoken practice to see your progress chart here.
          </p>
        ) : (
          <div style={{ marginTop: '1rem' }}>
            <div className="stat-grid">
              <div className="stat-card">
                <div className="stat-val">{progress.average_score_pct}%</div>
                <div className="stat-lbl">Average Score</div>
              </div>
              <div className="stat-card">
                <div className="stat-val">{progress.lessons_completed}</div>
                <div className="stat-lbl">Lessons Completed</div>
              </div>
              <div className="stat-card">
                <div className="stat-val">{progress.total_attempts}</div>
                <div className="stat-lbl">Practice Attempts</div>
              </div>
              <div className="stat-card">
                <div className="stat-val" style={{ textTransform: 'capitalize' }}>
                  {progress.recommended_difficulty}
                </div>
                <div className="stat-lbl">Adaptive Next Level</div>
              </div>
            </div>

            {progress.score_trend?.length > 0 && (
              <div style={{ marginBottom: '1rem', padding: '0.85rem', background: 'var(--surface-soft)', border: '1px solid var(--border)', borderRadius: 10 }}>
                <h4 style={{ margin: '0 0 0.45rem', color: 'var(--navy)', fontSize: '0.9rem' }}>Score Trend</h4>
                <ScoreTrendChart trend={progress.score_trend} />
              </div>
            )}

            <div className="two-col">
              <div style={{ background: 'var(--surface-soft)', border: '1px solid var(--border)', borderRadius: 10, padding: '0.9rem' }}>
                <h4 style={{ margin: '0 0 0.55rem', color: 'var(--navy)' }}>Mastery Snapshot</h4>
                <div style={{ marginBottom: '0.6rem' }}>
                  <div style={{ fontSize: '0.78rem', fontWeight: 700, color: 'var(--ok)', marginBottom: '0.28rem' }}>
                    STRONG TOPICS
                  </div>
                  {progress.strong_topics?.length ? (
                    <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                      {progress.strong_topics.map((t) => (
                        <span key={t} style={{ background: '#dcfce7', color: '#166534', padding: '0.22rem 0.6rem', borderRadius: 999, fontSize: '0.8rem', fontWeight: 600 }}>
                          {t}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span style={{ fontSize: '0.82rem', color: 'var(--muted)' }}>Keep practicing to unlock strong topics!</span>
                  )}
                </div>
                <div>
                  <div style={{ fontSize: '0.78rem', fontWeight: 700, color: 'var(--maroon)', marginBottom: '0.28rem' }}>
                    NEEDS REVIEW
                  </div>
                  {progress.weak_topics?.length ? (
                    <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                      {progress.weak_topics.map((t) => (
                        <span key={t} style={{ background: '#fee2e2', color: '#991b1b', padding: '0.22rem 0.6rem', borderRadius: 999, fontSize: '0.8rem', fontWeight: 600 }}>
                          {t}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span style={{ fontSize: '0.82rem', color: 'var(--muted)' }}>No weak topics right now!</span>
                  )}
                </div>
              </div>

              <div style={{ background: 'var(--surface-soft)', border: '1px solid var(--border)', borderRadius: 10, padding: '0.9rem' }}>
                <h4 style={{ margin: '0 0 0.55rem', color: 'var(--navy)' }}>Recommended Next Steps</h4>
                <div style={{ display: 'grid', gap: '0.5rem' }}>
                  {(progress.next_steps || []).map((step, i) => {
                    const match = step.match(/'([^']+)'/);
                    const topic = match ? match[1] : '';
                    return (
                      <div key={i} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', background: '#fff', border: '1px solid var(--border)', borderRadius: 8, padding: '0.5rem 0.7rem', fontSize: '0.84rem' }}>
                        <span>{step}</span>
                        {onStartLessonTopic && topic && (
                          <button
                            className="btn btn-maroon"
                            style={{ padding: '0.25rem 0.6rem', fontSize: '0.75rem', whiteSpace: 'nowrap' }}
                            onClick={() => onStartLessonTopic(topic)}
                          >
                            Start →
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {progress?.score_trend?.length > 0 && (
        <div className="card" style={{ overflowX: 'auto' }}>
          <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Attempt History</h3>
          <table className="table">
            <thead>
              <tr><th>Date</th><th>Activity</th><th>Topic</th><th>Level</th><th>Score</th></tr>
            </thead>
            <tbody>
              {[...progress.score_trend].reverse().slice(0, 15).map((row, idx) => (
                <tr key={idx}>
                  <td>{String(row.ts || '').slice(0, 10)}</td>
                  <td style={{ textTransform: 'capitalize' }}>{String(row.kind || '').replace('_', ' ')}</td>
                  <td>{row.topic}</td>
                  <td style={{ textTransform: 'capitalize' }}>{row.difficulty}</td>
                  <td><strong>{row.score_pct}%</strong></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
