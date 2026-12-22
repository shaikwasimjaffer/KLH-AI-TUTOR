import React, { useEffect, useRef, useState } from 'react';
import { Mic, Trash2, Volume2 } from 'lucide-react';
import { apiFetch } from '../api';

export default function QAPanel({ course, role = 'student', onModeUpdate }) {
  const [question, setQuestion] = useState('');
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(false);
  const [recording, setRecording] = useState(false);
  const [speakingIdx, setSpeakingIdx] = useState(null);
  const [expandedChunks, setExpandedChunks] = useState({});
  const [errMsg, setErrMsg] = useState('');
  const mrRef = useRef(null);
  const chunksRef = useRef([]);
  const audioRef = useRef(null);

  useEffect(() => {
    setHistory([]);
    setQuestion('');
    setErrMsg('');
    setExpandedChunks({});
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
      setSpeakingIdx(null);
    }
  }, [course?.id]);

  async function ask(qText) {
    const q = (qText ?? question).trim();
    if (!q || !course) return;
    setLoading(true);
    setErrMsg('');
    setQuestion('');
    try {
      const env = await apiFetch('/api/rag/ask', {
        method: 'POST',
        body: JSON.stringify({ course_id: course.id, question: q, top_k: 5 }),
      });
      if (env.model?.mode && onModeUpdate) onModeUpdate(env.model.mode, env.model.provider);
      setHistory((prev) => [...prev, { q, env }]);
    } catch (err) {
      setErrMsg(err.message || 'Failed to fetch an answer. Please try again.');
    } finally {
      setLoading(false);
    }
  }

  async function toggleMic() {
    if (recording) {
      mrRef.current?.stop();
      setRecording(false);
      return;
    }
    setErrMsg('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: mr.mimeType || 'audio/webm' });
        const fd = new FormData();
        fd.append('file', blob, 'qa_question.webm');
        try {
          const stt = await apiFetch('/api/practice/stt', { method: 'POST', body: fd });
          if (stt.transcript) {
            await ask(stt.transcript);
          } else {
            setErrMsg('No speech detected. Try speaking again or type your question.');
          }
        } catch (err) {
          setErrMsg(err.message);
        }
      };
      mrRef.current = mr;
      mr.start();
      setRecording(true);
    } catch {
      setErrMsg('Microphone permission denied. Please allow mic access or type your question.');
    }
  }

  async function readAloud(idx, text) {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
      if (speakingIdx === idx) {
        setSpeakingIdx(null);
        return;
      }
    }
    setSpeakingIdx(idx);
    try {
      const tts = await apiFetch('/api/tts/synthesize', {
        method: 'POST',
        body: JSON.stringify({
          text: String(text || '').slice(0, 1200),
          course_id: course.id,
          lesson_id: 'ask_tutor',
          clip_name: `read_${Date.now()}`,
          voice: course.teach?.voice,
        }),
      });
      if (tts.url) {
        const a = new Audio(tts.url);
        audioRef.current = a;
        a.onended = () => setSpeakingIdx(null);
        a.play().catch(() => setSpeakingIdx(null));
      } else {
        setSpeakingIdx(null);
      }
    } catch (err) {
      setSpeakingIdx(null);
      setErrMsg(err.message || 'Audio playback failed. Please try again.');
    }
  }

  return (
    <div className="card" style={{ maxWidth: 920, margin: '0 auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
        <div>
          <h3 style={{ margin: 0, color: 'var(--navy)' }}>
            {role === 'student' ? 'Ask Course Tutor' : 'Grounded Q&A Retrieval Inspector'}
          </h3>
          <p style={{ margin: '0.2rem 0 0', fontSize: '0.85rem', color: 'var(--muted)' }}>
            Every answer comes strictly from <strong>{course?.title || 'this course'}</strong> with exact source citations.
          </p>
        </div>
        {history.length > 0 && (
          <button className="btn" onClick={() => setHistory([])}>
            <Trash2 size={14} /> Clear chat
          </button>
        )}
      </div>

      {course?.notice && <div className="notice-banner" style={{ marginTop: '0.75rem' }}>{course.notice}</div>}
      {errMsg && <div className="banner-err" style={{ marginTop: '0.75rem' }}>{errMsg}</div>}

      {/* Conversation thread */}
      {history.length > 0 ? (
        <div className="qa-thread">
          {history.map((item, idx) => {
            const refused = item.env?.result?.found === false;
            const chunks = item.env?.result?.retrieved_chunks || [];
            const isOpen = role !== 'student' ? expandedChunks[idx] !== false : Boolean(expandedChunks[idx]);
            return (
              <React.Fragment key={idx}>
                <div className="qa-bubble-user">{item.q}</div>
                <div className={`qa-bubble-bot ${refused ? 'refused' : ''}`}>
                  <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, fontSize: '0.92rem' }}>
                    {item.env?.result?.answer}
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', marginTop: '0.65rem' }}>
                    <div style={{ fontSize: '0.78rem', color: 'var(--navy)', fontWeight: 700 }}>
                      {item.env?.sources?.length > 0
                        ? `Sources: ${item.env.sources.map((s) => `${s.file} (p. ${s.page})`).join(' • ')}`
                        : refused
                        ? 'Refused — not covered in this course'
                        : ''}
                    </div>
                    <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
                      <button
                        type="button"
                        className="btn"
                        style={{ padding: '0.26rem 0.6rem', fontSize: '0.76rem' }}
                        onClick={() => readAloud(idx, item.env?.result?.answer)}
                      >
                        <Volume2 size={13} /> {speakingIdx === idx ? 'Stop' : 'Read aloud'}
                      </button>
                      {chunks.length > 0 && (
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: '0.26rem 0.6rem', fontSize: '0.76rem' }}
                          onClick={() => setExpandedChunks((prev) => ({ ...prev, [idx]: !isOpen }))}
                        >
                          {isOpen ? 'Hide' : 'Sources'} ({chunks.length})
                        </button>
                      )}
                    </div>
                  </div>
                  {role !== 'student' && (
                    <div style={{ marginTop: '0.4rem', fontSize: '0.74rem', color: 'var(--muted)' }}>
                      Model: {item.env?.model?.provider}/{item.env?.model?.name} ({item.env?.model?.mode}) •{' '}
                      {item.env?.metrics?.latency_ms} ms
                    </div>
                  )}
                  {isOpen && chunks.length > 0 && (
                    <div style={{ marginTop: '0.6rem', display: 'grid', gap: '0.4rem' }}>
                      {chunks.map((c, ci) => (
                        <div
                          key={ci}
                          style={{
                            padding: '0.5rem 0.7rem',
                            background: '#fff',
                            border: '1px solid var(--border)',
                            borderRadius: 8,
                            fontSize: '0.8rem',
                            lineHeight: 1.4,
                          }}
                        >
                          <strong>
                            {c.file}, p. {c.page}
                          </strong>
                          {role !== 'student' && <span style={{ color: 'var(--muted)' }}> (score: {c.score})</span>}
                          <div style={{ marginTop: '0.2rem', color: 'var(--muted)' }}>{c.text.slice(0, 300)}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </React.Fragment>
            );
          })}
        </div>
      ) : (
        course?.topics?.length > 0 && (
          <div style={{ marginTop: '1.1rem', padding: '1rem', background: 'var(--surface-soft)', borderRadius: 12, border: '1px solid var(--border)' }}>
            <div style={{ fontSize: '0.82rem', fontWeight: 700, color: 'var(--navy)', marginBottom: '0.5rem' }}>
              Suggested questions for {course.title}
            </div>
            <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
              {course.topics.map((t) => (
                <button key={t} type="button" className="chip" onClick={() => ask(`Explain ${t} clearly with an example.`)}>
                  Explain {t}
                </button>
              ))}
            </div>
          </div>
        )
      )}

      {/* Ask input bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask();
        }}
        style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem', flexWrap: 'wrap' }}
      >
        <input
          className="input"
          style={{ flex: 1, minWidth: 220 }}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={`Ask about ${course?.title || 'this course'}...`}
        />
        <button
          type="button"
          className={`btn ${recording ? 'btn-maroon' : ''}`}
          onClick={toggleMic}
          title="Ask by voice"
        >
          {recording ? <><span className="rec-dot" /> Stop</> : <Mic size={16} />}
        </button>
        <button className="btn btn-primary" type="submit" disabled={loading || !question.trim()}>
          {loading ? 'Searching...' : 'Ask'}
        </button>
      </form>
    </div>
  );
}
