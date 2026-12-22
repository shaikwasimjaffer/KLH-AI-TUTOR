import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle,
  Image as ImageIcon,
  Layers,
  MessageSquare,
  Mic,
  Upload,
  Volume2,
  X,
  XCircle,
} from 'lucide-react';
import { apiFetch } from '../api';

function courseDiagramCopy(course) {
  const id = String(course?.id || '').toLowerCase();
  if (id.includes('genai') || id.includes('ml')) {
    return {
      short: 'ML plot or architecture',
      drop: 'Upload a Transformer diagram, RAG pipeline sketch, loss curve, or handwritten derivation',
      placeholder: 'What should I check? (e.g. Attention block connections or overfitting in loss curve)',
    };
  }
  if (id.includes('sql')) {
    return {
      short: 'ER diagram or schema',
      drop: 'Upload an ER diagram, table schema screenshot, query plan, or handwritten SQL solution',
      placeholder: 'What should I check? (e.g. Foreign keys, joins, or normalization level)',
    };
  }
  if (id.includes('electronics') || id.includes('circuit')) {
    return {
      short: 'Circuit or lab photo',
      drop: 'Upload a circuit schematic, breadboard photo, oscilloscope plot, or lab reading sheet',
      placeholder: 'What should I check? (e.g. Op-amp pinout, biasing resistors, or waveform)',
    };
  }
  if (id.includes('paper')) {
    return {
      short: 'Paper figure or table',
      drop: 'Upload an architecture figure, benchmark table, or ablation chart from a research paper',
      placeholder: 'What should I check? (e.g. Key baseline gap or ablation takeaway)',
    };
  }
  return {
    short: 'Diagram or handwritten work',
    drop: 'Upload a diagram, chart, lab photo, or handwritten answer for structured review',
    placeholder: 'Describe what you want checked in this image',
  };
}

export default function PracticePanel({ course, role = 'student', onModeUpdate }) {
  const isStaff = role === 'faculty' || role === 'admin';
  const [activeMode, setActiveMode] = useState('quiz'); // 'quiz' | 'viva' | 'spoken' | 'diagram'
  const [globalErr, setGlobalErr] = useState('');
  const [recommendedLevel, setRecommendedLevel] = useState('beginner');

  // Image check
  const [imgFile, setImgFile] = useState(null);
  const [imgPreview, setImgPreview] = useState('');
  const [imgNote, setImgNote] = useState('');
  const [imgRes, setImgRes] = useState(null);
  const [imgBusy, setImgBusy] = useState(false);

  // Spoken answer
  const [spokenTopic, setSpokenTopic] = useState('');
  const [spokenQ, setSpokenQ] = useState('');
  const [spokenText, setSpokenText] = useState('');
  const [spokenFile, setSpokenFile] = useState(null);
  const [spokenRes, setSpokenRes] = useState(null);
  const [spokenBusy, setSpokenBusy] = useState(false);
  const [spokenRec, setSpokenRec] = useState(false);

  // Quiz
  const [difficulty, setDifficulty] = useState('beginner');
  const [numQ, setNumQ] = useState(5);
  const [quiz, setQuiz] = useState(null);
  const [answers, setAnswers] = useState({});
  const [quizRes, setQuizRes] = useState(null);
  const [quizBusy, setQuizBusy] = useState(false);

  // Viva (interactive 5 questions + live mic + 1 follow-up per answer)
  const [viva, setViva] = useState(null);
  const [vivaBusy, setVivaBusy] = useState(false);
  const [vivaAnswers, setVivaAnswers] = useState({});
  const [vivaScores, setVivaScores] = useState({});
  const [vivaFollowups, setVivaFollowups] = useState({});
  const [vivaFollowupScores, setVivaFollowupScores] = useState({});
  const [vivaRecKey, setVivaRecKey] = useState(null);

  const mrRef = useRef(null);
  const chunksRef = useRef([]);
  const vivaMrRef = useRef(null);
  const vivaChunksRef = useRef([]);

  const diagramCopy = courseDiagramCopy(course);

  useEffect(() => {
    setGlobalErr('');
    setImgRes(null);
    setImgFile(null);
    setImgPreview('');
    setImgNote('');
    setSpokenRes(null);
    setSpokenFile(null);
    setSpokenText('');
    setQuiz(null);
    setAnswers({});
    setQuizRes(null);
    setViva(null);
    setVivaAnswers({});
    setVivaScores({});
    setVivaFollowups({});
    setVivaFollowupScores({});
    const firstTopic = course?.topics?.[0] || '';
    setSpokenTopic(firstTopic);
    setSpokenQ(
      firstTopic
        ? `Explain ${firstTopic} in your own words.`
        : 'Explain the core concept of this course.'
    );
    if (course?.id) {
      apiFetch(`/api/practice/progress/${encodeURIComponent(course.id)}`)
        .then((p) => {
          if (p.recommended_difficulty) {
            setDifficulty(p.recommended_difficulty);
            setRecommendedLevel(p.recommended_difficulty);
          }
        })
        .catch(() => {});
    }
  }, [course?.id]);

  function notifyMode(env) {
    if (env?.model?.mode && onModeUpdate) {
      onModeUpdate(env.model.mode, env.model.provider);
    }
  }

  function pickSpokenTopic(t) {
    setSpokenTopic(t);
    setSpokenQ(`Explain ${t} in your own words.`);
    setSpokenRes(null);
  }

  function onPickImage(file) {
    if (imgPreview) URL.revokeObjectURL(imgPreview);
    setImgFile(file || null);
    setImgRes(null);
    setImgPreview(file ? URL.createObjectURL(file) : '');
  }

  async function toggleSpokenMic() {
    if (spokenRec) {
      mrRef.current?.stop();
      setSpokenRec(false);
      return;
    }
    setGlobalErr('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      mr.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunksRef.current, { type: mr.mimeType || 'audio/webm' });
        setSpokenFile(new File([blob], 'spoken_answer.webm', { type: blob.type }));
      };
      mrRef.current = mr;
      mr.start();
      setSpokenRec(true);
    } catch {
      setGlobalErr('Microphone access denied. Upload an audio file or type your answer instead.');
    }
  }

  async function runImageCheck(e) {
    e.preventDefault();
    if (!imgFile || !course) return;
    setGlobalErr('');
    setImgBusy(true);
    try {
      const fd = new FormData();
      fd.append('course_id', course.id);
      fd.append('note', imgNote);
      fd.append('file', imgFile);
      const env = await apiFetch('/api/practice/image-check', { method: 'POST', body: fd });
      notifyMode(env);
      setImgRes(env);
    } catch (err) {
      setGlobalErr(err.message);
    } finally {
      setImgBusy(false);
    }
  }

  async function runSpokenCheck(e) {
    e.preventDefault();
    if (!course) return;
    setGlobalErr('');
    setSpokenBusy(true);
    try {
      const fd = new FormData();
      fd.append('course_id', course.id);
      fd.append('question', spokenQ);
      fd.append('transcript_override', spokenText);
      fd.append('topic', spokenTopic || course.topics?.[0] || 'general');
      if (spokenFile) fd.append('file', spokenFile);
      const env = await apiFetch('/api/practice/spoken-answer', { method: 'POST', body: fd });
      notifyMode(env);
      setSpokenRes(env);
    } catch (err) {
      setGlobalErr(err.message);
    } finally {
      setSpokenBusy(false);
    }
  }

  async function startQuiz(overrideDifficulty) {
    if (!course) return;
    const lvl = typeof overrideDifficulty === 'string' ? overrideDifficulty : difficulty;
    setGlobalErr('');
    setQuizBusy(true);
    setQuizRes(null);
    setAnswers({});
    try {
      const env = await apiFetch('/api/practice/quiz', {
        method: 'POST',
        body: JSON.stringify({ course_id: course.id, difficulty: lvl, num_questions: Number(numQ) }),
      });
      notifyMode(env);
      setQuiz(env.result);
    } catch (err) {
      setGlobalErr(err.message);
    } finally {
      setQuizBusy(false);
    }
  }

  async function submitQuiz() {
    if (!quiz) return;
    setGlobalErr('');
    const arr = quiz.questions.map((_, i) => (answers[i] !== undefined ? answers[i] : -1));
    try {
      const env = await apiFetch('/api/practice/quiz/submit', {
        method: 'POST',
        body: JSON.stringify({ course_id: course.id, quiz_id: quiz.quiz_id, answers: arr }),
      });
      setQuizRes(env.result);
      if (env.result?.next_difficulty) {
        setDifficulty(env.result.next_difficulty);
        setRecommendedLevel(env.result.next_difficulty);
      }
    } catch (err) {
      setGlobalErr(err.message);
    }
  }

  async function startViva() {
    if (!course) return;
    setGlobalErr('');
    setVivaBusy(true);
    setVivaAnswers({});
    setVivaScores({});
    setVivaFollowups({});
    setVivaFollowupScores({});
    try {
      const env = await apiFetch('/api/practice/viva', {
        method: 'POST',
        body: JSON.stringify({ course_id: course.id, difficulty }),
      });
      notifyMode(env);
      setViva(env.result);
    } catch (err) {
      setGlobalErr(err.message);
    } finally {
      setVivaBusy(false);
    }
  }

  async function readQuestionAloud(text) {
    try {
      const tts = await apiFetch('/api/tts/synthesize', {
        method: 'POST',
        body: JSON.stringify({
          text,
          course_id: course.id,
          lesson_id: 'viva_prompt',
          clip_name: `vq_${Date.now()}`,
          voice: course.teach?.voice,
        }),
      });
      if (tts.url) {
        new Audio(tts.url).play().catch(() => {});
      }
    } catch (err) {
      setGlobalErr(err.message || 'Could not play audio prompt.');
    }
  }

  async function toggleVivaMic(v, isFollowUp) {
    const key = `${v.id}_${isFollowUp ? 'fu' : 'main'}`;
    if (vivaRecKey === key) {
      vivaMrRef.current?.stop();
      setVivaRecKey(null);
      return;
    }
    setGlobalErr('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      vivaChunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) vivaChunksRef.current.push(ev.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(vivaChunksRef.current, { type: mr.mimeType || 'audio/webm' });
        await scoreVivaTurn(v, isFollowUp, blob);
      };
      vivaMrRef.current = mr;
      mr.start();
      setVivaRecKey(key);
    } catch {
      setGlobalErr('Microphone access denied. Type your viva answer instead.');
    }
  }

  async function scoreVivaTurn(v, isFollowUp = false, audioBlob = null) {
    const answerText = (isFollowUp ? vivaFollowups[v.id] : vivaAnswers[v.id]) || '';
    if (!audioBlob && !answerText.trim()) return;
    setGlobalErr('');
    const fd = new FormData();
    fd.append('course_id', course.id);
    fd.append('question', isFollowUp ? v.follow_up : v.question);
    fd.append('transcript_override', answerText.trim());
    fd.append('topic', v.topic || 'viva');
    if (audioBlob) fd.append('file', audioBlob, `${v.id}.webm`);
    try {
      const env = await apiFetch('/api/practice/spoken-answer', { method: 'POST', body: fd });
      notifyMode(env);
      if (isFollowUp) {
        setVivaFollowupScores((prev) => ({ ...prev, [v.id]: env.result }));
      } else {
        setVivaScores((prev) => ({ ...prev, [v.id]: env.result }));
      }
    } catch (err) {
      setGlobalErr(err.message);
    }
  }

  const answeredCount = Object.keys(answers).length;
  const vivaAnsweredCount = Object.keys(vivaScores).length;

  const MODES = [
    {
      id: 'quiz',
      label: 'Adaptive Quiz',
      sub: '5–10 cited MCQs • Auto-levels',
      icon: Layers,
      badge: quizRes ? `${quizRes.score}/${quizRes.max_score}` : quiz ? `${answeredCount}/${quiz.questions.length}` : 'Start here',
    },
    {
      id: 'viva',
      label: 'Spoken Viva',
      sub: '5 oral Qs • Follow-up probing',
      icon: MessageSquare,
      badge: viva ? `${vivaAnsweredCount}/${viva.questions.length}` : null,
    },
    {
      id: 'spoken',
      label: 'Spoken Answer',
      sub: 'Quick 1-question voice check',
      icon: Mic,
      badge: spokenRes ? `${spokenRes.result?.score}/10` : null,
    },
    {
      id: 'diagram',
      label: 'Diagram Check',
      sub: diagramCopy.short,
      icon: ImageIcon,
      badge: imgRes ? `${imgRes.result?.score}/10` : null,
    },
  ];

  return (
    <div className="practice-shell">
      {course?.notice && <div className="notice-banner">{course.notice}</div>}

      {/* Focused Practice Studio Header */}
      <div className="card practice-header">
        <div>
          <h2 className="practice-title">Practice Studio</h2>
          <p className="practice-sub">
            Pick one activity for <strong>{course?.title || 'this course'}</strong>. Every score automatically updates your plan in <strong>My Progress</strong>.
          </p>
        </div>
        <div className="practice-meta">
          <span className="practice-level-pill">
            Adaptive level: <strong style={{ textTransform: 'capitalize' }}>{recommendedLevel}</strong>
          </span>
        </div>
      </div>

      {/* 4 Clean Mode Selector Cards */}
      <div className="practice-mode-grid" role="tablist" aria-label="Practice modes">
        {MODES.map((m) => {
          const Icon = m.icon;
          const active = activeMode === m.id;
          return (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={`practice-mode-card ${active ? 'active' : ''}`}
              onClick={() => {
                setGlobalErr('');
                setActiveMode(m.id);
              }}
            >
              <div className="practice-mode-top">
                <span className="practice-mode-icon">
                  <Icon size={18} />
                </span>
                {m.badge && (
                  <span className={`practice-mode-badge ${active ? 'active' : ''}`}>{m.badge}</span>
                )}
              </div>
              <div className="practice-mode-label">{m.label}</div>
              <div className="practice-mode-sub">{m.sub}</div>
            </button>
          );
        })}
      </div>

      {globalErr && <div className="banner-err">{globalErr}</div>}

      {/* Single Focused Workspace for Active Mode */}
      <div className="practice-stage">
        {activeMode === 'quiz' && (
          <div className="card">
            <div className="practice-stage-head">
              <div>
                <h3>Adaptive MCQ Quiz</h3>
                <p>Multiple-choice questions cited straight from your course materials.</p>
              </div>
              <div className="practice-controls">
                <select className="input" style={{ width: 136 }} value={difficulty} onChange={(e) => setDifficulty(e.target.value)}>
                  <option value="beginner">Beginner</option>
                  <option value="intermediate">Intermediate</option>
                  <option value="exam">Exam Prep</option>
                </select>
                <select className="input" style={{ width: 92 }} value={numQ} onChange={(e) => setNumQ(Number(e.target.value))}>
                  <option value={5}>5 Qs</option>
                  <option value={7}>7 Qs</option>
                  <option value={10}>10 Qs</option>
                </select>
                <button className="btn btn-maroon" onClick={() => startQuiz()} disabled={quizBusy}>
                  {quizBusy ? 'Generating…' : quiz ? 'New Quiz' : 'Start Quiz'}
                </button>
              </div>
            </div>

            {!quiz ? (
              <div className="practice-empty">
                <div className="practice-empty-title">Ready to test your understanding?</div>
                <p>
                  Scoring <strong>75% or higher</strong> promotes you to the next level; scoring under <strong>50%</strong> shifts back to strengthen fundamentals.
                </p>
                <button className="btn btn-maroon" onClick={() => startQuiz()} disabled={quizBusy}>
                  {quizBusy ? 'Preparing questions…' : `Start ${numQ}-Question ${difficulty.charAt(0).toUpperCase() + difficulty.slice(1)} Quiz`}
                </button>
              </div>
            ) : (
              <div>
                {!quizRes && (
                  <div className="quiz-progress-wrap">
                    <div className="quiz-progress-meta">
                      <span>Answered {answeredCount} of {quiz.questions.length}</span>
                      <span style={{ textTransform: 'capitalize' }}>Level: {difficulty}</span>
                    </div>
                    <div className="progress-track">
                      <div
                        className="progress-fill"
                        style={{ width: `${Math.round((answeredCount / quiz.questions.length) * 100)}%` }}
                      />
                    </div>
                  </div>
                )}

                {quizRes && (
                  <div className="banner-ok practice-score-banner">
                    <span>
                      Final Score: <strong>{quizRes.score}/{quizRes.max_score}</strong> ({quizRes.score_pct}%) • Next adaptive level:{' '}
                      <strong style={{ textTransform: 'capitalize' }}>{quizRes.next_difficulty}</strong>
                    </span>
                    <button className="btn btn-maroon" onClick={() => startQuiz(quizRes.next_difficulty)} disabled={quizBusy}>
                      Try {quizRes.next_difficulty.charAt(0).toUpperCase() + quizRes.next_difficulty.slice(1)} Quiz →
                    </button>
                  </div>
                )}

                <div className="quiz-list">
                  {quiz.questions.map((q, idx) => {
                    const review = quizRes?.breakdown?.[idx];
                    return (
                      <div
                        key={q.id}
                        className={`quiz-card ${review ? (review.is_correct ? 'correct' : 'wrong') : ''}`}
                      >
                        <div className="quiz-q-row">
                          <div className="quiz-q-text">
                            <span className="quiz-num">Q{idx + 1}</span>
                            <span>
                              {q.question}{' '}
                              <span className="quiz-cite">
                                [{q.source?.file}, p. {q.source?.page}]
                              </span>
                            </span>
                          </div>
                          {review &&
                            (review.is_correct ? (
                              <CheckCircle size={18} color="#15803d" />
                            ) : (
                              <XCircle size={18} color="#dc2626" />
                            ))}
                        </div>
                        <div className="quiz-options">
                          {q.options.map((opt, oi) => {
                            const selected = answers[idx] === oi;
                            const isCorrectOpt = review && review.correct_index === oi;
                            const isWrongSelected = review && selected && !review.is_correct;
                            return (
                              <label
                                key={oi}
                                className={`quiz-option ${selected ? 'selected' : ''} ${
                                  isCorrectOpt ? 'opt-correct' : ''
                                } ${isWrongSelected ? 'opt-wrong' : ''} ${quizRes ? 'locked' : ''}`}
                              >
                                <input
                                  type="radio"
                                  name={`q_${idx}`}
                                  disabled={Boolean(quizRes)}
                                  checked={selected}
                                  onChange={() => setAnswers((prev) => ({ ...prev, [idx]: oi }))}
                                />
                                <span>{opt}</span>
                              </label>
                            );
                          })}
                        </div>
                        {review && review.explanation && (
                          <div className="quiz-expl">
                            <strong>Explanation:</strong> {review.explanation}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {!quizRes && (
                  <div className="practice-submit-row">
                    <span className="quiz-cite">
                      {answeredCount < quiz.questions.length
                        ? `${quiz.questions.length - answeredCount} question(s) left`
                        : 'All questions answered — ready to submit!'}
                    </span>
                    <button className="btn btn-ok" disabled={answeredCount === 0} onClick={submitQuiz}>
                      Submit Quiz
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {activeMode === 'viva' && (
          <div className="card">
            <div className="practice-stage-head">
              <div>
                <h3>Spoken Viva (5 Questions)</h3>
                <p>Practice an oral exam with live voice recording and one tailored follow-up after every answer.</p>
              </div>
              <div className="practice-controls">
                {viva && (
                  <span className="practice-level-pill">
                    Answered <strong>{vivaAnsweredCount}/{viva.questions.length}</strong>
                  </span>
                )}
                <button className="btn btn-primary" onClick={startViva} disabled={vivaBusy}>
                  {vivaBusy ? 'Preparing…' : viva ? 'New Viva Set' : 'Start Viva'}
                </button>
              </div>
            </div>

            {!viva ? (
              <div className="practice-empty">
                <div className="practice-empty-title">Simulate a real engineering viva</div>
                <p>
                  Hear each question read aloud, answer by voice or text, get scored out of 10, and handle one follow-up probing question per item.
                </p>
                <button className="btn btn-primary" onClick={startViva} disabled={vivaBusy}>
                  {vivaBusy ? 'Generating questions…' : 'Start 5-Question Viva'}
                </button>
              </div>
            ) : (
              <div className="quiz-list">
                {viva.questions.map((v, i) => {
                  const mainKey = `${v.id}_main`;
                  const fuKey = `${v.id}_fu`;
                  return (
                    <div key={v.id} className="viva-card">
                      <div className="quiz-q-row">
                        <div className="quiz-q-text">
                          <span className="quiz-num">V{i + 1}</span>
                          <span>{v.question}</span>
                        </div>
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: '0.28rem 0.55rem' }}
                          title="Read question aloud"
                          onClick={() => readQuestionAloud(v.question)}
                        >
                          <Volume2 size={15} />
                        </button>
                      </div>
                      <div className="quiz-cite" style={{ marginBottom: '0.55rem' }}>
                        Source: {v.source?.file}, p. {v.source?.page}
                      </div>
                      <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
                        <input
                          className="input"
                          style={{ flex: 1, minWidth: 220 }}
                          value={vivaAnswers[v.id] || ''}
                          onChange={(e) => setVivaAnswers((prev) => ({ ...prev, [v.id]: e.target.value }))}
                          placeholder="Speak with mic or type your answer…"
                        />
                        <button
                          type="button"
                          className={`btn ${vivaRecKey === mainKey ? 'btn-maroon' : ''}`}
                          onClick={() => toggleVivaMic(v, false)}
                          title="Record voice answer"
                        >
                          {vivaRecKey === mainKey ? (
                            <>
                              <span className="rec-dot" /> Stop
                            </>
                          ) : (
                            <>
                              <Mic size={15} /> Speak
                            </>
                          )}
                        </button>
                        <button
                          className="btn btn-primary"
                          disabled={!(vivaAnswers[v.id] || '').trim()}
                          onClick={() => scoreVivaTurn(v, false)}
                        >
                          Score
                        </button>
                      </div>
                      {vivaScores[v.id] && (
                        <div className="viva-followup-box">
                          <div>
                            <strong>Score: {vivaScores[v.id].score}/10</strong> — {vivaScores[v.id].feedback}
                          </div>
                          <div style={{ color: 'var(--maroon)', marginTop: '0.4rem', fontWeight: 600 }}>
                            Follow-up: {v.follow_up}
                          </div>
                          <div style={{ display: 'flex', gap: '0.45rem', marginTop: '0.45rem', flexWrap: 'wrap' }}>
                            <input
                              className="input"
                              style={{ flex: 1, minWidth: 200 }}
                              value={vivaFollowups[v.id] || ''}
                              onChange={(e) => setVivaFollowups((prev) => ({ ...prev, [v.id]: e.target.value }))}
                              placeholder="Speak or type your follow-up…"
                            />
                            <button
                              type="button"
                              className={`btn ${vivaRecKey === fuKey ? 'btn-maroon' : ''}`}
                              onClick={() => toggleVivaMic(v, true)}
                            >
                              {vivaRecKey === fuKey ? <span className="rec-dot" /> : <Mic size={15} />}
                            </button>
                            <button
                              className="btn btn-maroon"
                              disabled={!(vivaFollowups[v.id] || '').trim()}
                              onClick={() => scoreVivaTurn(v, true)}
                            >
                              Score
                            </button>
                          </div>
                          {vivaFollowupScores[v.id] && (
                            <div style={{ marginTop: '0.4rem', color: 'var(--ok)', fontWeight: 600 }}>
                              Follow-up score: {vivaFollowupScores[v.id].score}/10 — {vivaFollowupScores[v.id].feedback}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {activeMode === 'spoken' && (
          <form className="card" onSubmit={runSpokenCheck}>
            <div className="practice-stage-head">
              <div>
                <h3>
                  Spoken Answer Practice
                  {isStaff && course?.tasks?.audio?.name && (
                    <span className="quiz-cite" style={{ marginLeft: '0.45rem' }}>
                      ({course.tasks.audio.name})
                    </span>
                  )}
                </h3>
                <p>Pick a topic, explain it in your own words by voice or text, and get instant rubric feedback.</p>
              </div>
            </div>

            {(course?.topics?.length || 0) > 0 && (
              <div className="practice-topic-row">
                <span className="practice-topic-label">Topic:</span>
                {course.topics.map((t) => (
                  <button
                    key={t}
                    type="button"
                    className={`chip ${spokenTopic === t ? 'active' : ''}`}
                    onClick={() => pickSpokenTopic(t)}
                  >
                    {t}
                  </button>
                ))}
              </div>
            )}

            <div className="practice-field">
              <label className="practice-field-label">Prompt question</label>
              <input
                className="input"
                value={spokenQ}
                onChange={(e) => setSpokenQ(e.target.value)}
                placeholder="Question you are answering"
              />
            </div>

            <div className="practice-field">
              <label className="practice-field-label">Record or upload audio (optional)</label>
              <div style={{ display: 'flex', gap: '0.55rem', flexWrap: 'wrap', alignItems: 'center' }}>
                <button
                  type="button"
                  className={`btn ${spokenRec ? 'btn-maroon' : 'btn-primary'}`}
                  onClick={toggleSpokenMic}
                >
                  {spokenRec ? (
                    <>
                      <span className="rec-dot" /> Stop Recording
                    </>
                  ) : (
                    <>
                      <Mic size={15} /> Record Voice
                    </>
                  )}
                </button>
                <label className="btn" style={{ cursor: 'pointer' }}>
                  <Upload size={15} /> Upload Audio File
                  <input
                    type="file"
                    accept="audio/*,video/webm"
                    style={{ display: 'none' }}
                    onChange={(e) => setSpokenFile(e.target.files?.[0] || null)}
                  />
                </label>
                {spokenFile && (
                  <span className="practice-file-pill">
                    {spokenFile.name}
                    <button
                      type="button"
                      aria-label="Remove audio"
                      onClick={() => setSpokenFile(null)}
                    >
                      <X size={13} />
                    </button>
                  </span>
                )}
              </div>
            </div>

            <div className="practice-field">
              <label className="practice-field-label">Or type your explanation</label>
              <textarea
                className="input"
                rows={4}
                value={spokenText}
                onChange={(e) => setSpokenText(e.target.value)}
                placeholder="Write a clear explanation in your own words…"
              />
            </div>

            <div className="practice-submit-row">
              <span className="quiz-cite">Scored out of 10 with missing concepts highlighted</span>
              <button
                className="btn btn-primary"
                type="submit"
                disabled={spokenBusy || (!spokenFile && !spokenText.trim())}
              >
                {spokenBusy ? 'Scoring…' : 'Submit Answer'}
              </button>
            </div>

            {spokenRes && (
              <div className="practice-result-card">
                <div className="practice-result-score">
                  Score: <strong>{spokenRes.result?.score}/10</strong>
                </div>
                <div><strong>Transcript:</strong> {spokenRes.result?.transcript}</div>
                <div><strong>Missing points:</strong> {(spokenRes.result?.missing_points || []).join('; ') || 'None'}</div>
                <div><strong>Feedback:</strong> {spokenRes.result?.feedback}</div>
              </div>
            )}
          </form>
        )}

        {activeMode === 'diagram' && (
          <form className="card" onSubmit={runImageCheck}>
            <div className="practice-stage-head">
              <div>
                <h3>
                  Diagram / Photo Check
                  {isStaff && course?.tasks?.image?.name && (
                    <span className="quiz-cite" style={{ marginLeft: '0.45rem' }}>
                      ({course.tasks.image.name})
                    </span>
                  )}
                </h3>
                <p>Get structured, course-cited feedback on your diagrams, plots, or handwritten solutions.</p>
              </div>
            </div>

            <label className="dropzone practice-dropzone">
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                style={{ display: 'none' }}
                onChange={(e) => onPickImage(e.target.files?.[0] || null)}
              />
              {imgPreview ? (
                <div style={{ display: 'grid', justifyItems: 'center', gap: '0.5rem' }}>
                  <img
                    src={imgPreview}
                    alt="Uploaded preview"
                    style={{ maxHeight: 210, maxWidth: '100%', borderRadius: 10, objectFit: 'contain' }}
                  />
                  <div className="practice-file-pill">
                    {imgFile?.name}
                    <button
                      type="button"
                      aria-label="Remove image"
                      onClick={(e) => {
                        e.preventDefault();
                        onPickImage(null);
                      }}
                    >
                      <X size={13} />
                    </button>
                  </div>
                </div>
              ) : (
                <div style={{ color: 'var(--muted)', fontSize: '0.9rem' }}>
                  <Upload size={26} style={{ marginBottom: '0.4rem', color: 'var(--navy)' }} />
                  <div style={{ fontWeight: 600, color: 'var(--navy)' }}>{diagramCopy.drop}</div>
                  <div style={{ fontSize: '0.78rem', marginTop: '0.28rem' }}>PNG, JPG, WEBP, or GIF</div>
                </div>
              )}
            </label>

            <div className="practice-field" style={{ marginTop: '0.85rem' }}>
              <label className="practice-field-label">Optional context note</label>
              <input
                className="input"
                value={imgNote}
                onChange={(e) => setImgNote(e.target.value)}
                placeholder={diagramCopy.placeholder}
              />
            </div>

            <div className="practice-submit-row">
              <span className="quiz-cite">
                {imgFile ? 'Ready to analyze with course rubric' : 'Upload an image above to enable feedback'}
              </span>
              <button className="btn btn-primary" type="submit" disabled={imgBusy || !imgFile}>
                {imgBusy ? 'Analyzing image…' : 'Get Structured Feedback'}
              </button>
            </div>

            {imgRes && (
              <div className="practice-result-card">
                <div className="practice-result-score">
                  Score: <strong>{imgRes.result?.score}/{imgRes.result?.max_score || 10}</strong>
                </div>
                <div>{imgRes.result?.summary}</div>
                <div><strong>Missed:</strong> {(imgRes.result?.missed_items || []).join('; ') || 'None'}</div>
                <div><strong>Feedback:</strong> {imgRes.result?.feedback}</div>
                {imgRes.sources?.length > 0 && (
                  <div className="quiz-cite">
                    Source: {imgRes.sources.map((s) => `${s.file}, p. ${s.page}`).join('; ')}
                  </div>
                )}
              </div>
            )}
          </form>
        )}
      </div>
    </div>
  );
}
