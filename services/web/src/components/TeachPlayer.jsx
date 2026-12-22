import React, { useEffect, useRef, useState } from 'react';
import {
  Download,
  Hand,
  Mic,
  Pause,
  Play,
  RotateCcw,
  SkipBack,
  SkipForward,
  Subtitles,
  Volume2,
} from 'lucide-react';
import { apiFetch } from '../api';
import RobotTutor from './RobotTutor';

const BUILD_STEPS = [
  { key: 'retrieving_notes', label: 'Find notes', min: 15 },
  { key: 'planning_lesson', label: 'Plan', min: 30 },
  { key: 'writing_slides', label: 'Write slides', min: 50 },
  { key: 'building_pptx', label: 'Build PPTX', min: 75 },
  { key: 'recording_voice', label: 'Record voice', min: 88 },
];

export default function TeachPlayer({ course, role = 'student', initialTopic = '', initialLesson = null, onModeUpdate, onLessonReady }) {
  const isStaff = role === 'faculty' || role === 'admin';
  const [topic, setTopic] = useState(initialTopic || course?.topics?.[0] || '');
  const [level, setLevel] = useState('beginner');
  const [lengthMin, setLengthMin] = useState(5);
  const [lesson, setLesson] = useState(null);
  const [existingLessons, setExistingLessons] = useState([]);
  const [building, setBuilding] = useState(false);
  const [buildError, setBuildError] = useState('');

  // Player state
  const [slideIdx, setSlideIdx] = useState(0);
  const [bulletIdx, setBulletIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1.0);
  const [showCaptions, setShowCaptions] = useState(true);
  const [currentTime, setCurrentTime] = useState(0);
  const [elapsedTotal, setElapsedTotal] = useState(0);
  const [wakeWordOn, setWakeWordOn] = useState(false);
  const [wakeNotice, setWakeNotice] = useState('');

  // Raise hand / Ask tutor state
  const [pausedForQuestion, setPausedForQuestion] = useState(false);
  const [askInput, setAskInput] = useState('');
  const [askAnswer, setAskAnswer] = useState(null);
  const [asking, setAsking] = useState(false);
  const [speakingAnswer, setSpeakingAnswer] = useState(false);
  const [recording, setRecording] = useState(false);

  // Closing 3-question quick check
  const [showCheck, setShowCheck] = useState(false);
  const [checkIdx, setCheckIdx] = useState(0);
  const [checkText, setCheckText] = useState('');
  const [checkResults, setCheckResults] = useState([]);
  const [checkRec, setCheckRec] = useState(false);
  const [checkBusy, setCheckBusy] = useState(false);
  const [checkErr, setCheckErr] = useState('');

  const audioRef = useRef(null);
  const qaAudioRef = useRef(null);
  const mediaRecRef = useRef(null);
  const checkRecRef = useRef(null);
  const chunksRef = useRef([]);
  const checkChunksRef = useRef([]);
  const pollRef = useRef(null);
  const wakeRef = useRef(null);

  function stopQaAudio() {
    if (qaAudioRef.current) {
      qaAudioRef.current.pause();
      qaAudioRef.current = null;
      setSpeakingAnswer(false);
    }
  }

  useEffect(() => {
    stopQaAudio();
    setTopic(initialTopic || initialLesson?.topic || course?.topics?.[0] || '');
    setLesson(initialLesson && (!course?.id || initialLesson.course_id === course.id) ? initialLesson : null);
    setSlideIdx(0);
    setBulletIdx(0);
    setPlaying(false);
    setPausedForQuestion(false);
    setAskAnswer(null);
    setAskInput('');
    setShowCheck(false);
    setCheckIdx(0);
    setCheckResults([]);
    setCheckErr('');
    setBuildError('');
    if (course?.id) {
      apiFetch(`/api/teach/lessons?course_id=${encodeURIComponent(course.id)}`)
        .then((res) => setExistingLessons(res.lessons || []))
        .catch(() => setExistingLessons([]));
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      stopQaAudio();
    };
  }, [course?.id, initialTopic, initialLesson?.lesson_id]);

  // Spoken wake-phrase detector: "I have a question"
  useEffect(() => {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!wakeWordOn) {
      setWakeNotice('');
      if (wakeRef.current) {
        try { wakeRef.current.stop(); } catch {}
        wakeRef.current = null;
      }
      return;
    }
    if (!SpeechRec) {
      setWakeNotice('Voice wake requires Chrome or Edge. Use the Raise hand button anytime.');
      setWakeWordOn(false);
      return;
    }
    if (!playing || pausedForQuestion) {
      if (wakeRef.current) {
        try { wakeRef.current.stop(); } catch {}
        wakeRef.current = null;
      }
      return;
    }
    try {
      const rec = new SpeechRec();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = 'en-IN';
      rec.onresult = (event) => {
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const phrase = String(event.results[i][0]?.transcript || '').toLowerCase();
          if (phrase.includes('i have a question') || phrase.includes('raise hand')) {
            setPlaying(false);
            setPausedForQuestion(true);
            setAskAnswer({
              question: 'Hand raised by voice',
              result: { answer: 'Lesson paused. Click the mic or type your question below!' },
              sources: [],
            });
            try { rec.stop(); } catch {}
            break;
          }
        }
      };
      rec.onerror = () => {};
      rec.start();
      wakeRef.current = rec;
    } catch {
      setWakeNotice('Microphone unavailable for continuous wake listening.');
    }
    return () => {
      if (wakeRef.current) {
        try { wakeRef.current.stop(); } catch {}
        wakeRef.current = null;
      }
    };
  }, [wakeWordOn, playing, pausedForQuestion]);

  const slides = lesson?.slides || [];
  const currentSlide = slides[slideIdx] || null;
  const currentBullet = currentSlide?.bullets?.[bulletIdx] || null;

  // Drive HTML5 audio playback when playing / slide / bullet changes
  useEffect(() => {
    const el = audioRef.current;
    if (!el || !lesson || pausedForQuestion || showCheck) return;
    const url = currentBullet?.audio?.url;
    if (!playing) {
      el.pause();
      return;
    }
    if (url) {
      stopQaAudio();
      if (el.getAttribute('data-src') !== url) {
        el.src = url;
        el.setAttribute('data-src', url);
      }
      el.playbackRate = speed;
      el.play().catch(() => {});
    } else {
      const timer = setTimeout(() => advanceBullet(), 3400 / speed);
      return () => clearTimeout(timer);
    }
  }, [playing, slideIdx, bulletIdx, lesson, pausedForQuestion, showCheck]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.playbackRate = speed;
    if (qaAudioRef.current) qaAudioRef.current.playbackRate = speed;
  }, [speed]);

  function computeElapsedBefore(sIdx, bIdx) {
    let sum = 0;
    for (let i = 0; i < slides.length; i++) {
      const bs = slides[i].bullets || [];
      for (let j = 0; j < bs.length; j++) {
        if (i < sIdx || (i === sIdx && j < bIdx)) {
          sum += Number(bs[j]?.audio?.duration_s || 0);
        }
      }
    }
    return sum;
  }

  function advanceBullet() {
    if (!currentSlide) return;
    if (bulletIdx + 1 < (currentSlide.bullets?.length || 0)) {
      setBulletIdx(bulletIdx + 1);
    } else if (slideIdx + 1 < slides.length) {
      setSlideIdx(slideIdx + 1);
      setBulletIdx(0);
    } else {
      setPlaying(false);
      setShowCheck(true);
      apiFetch('/api/practice/lessons/complete', {
        method: 'POST',
        body: JSON.stringify({
          course_id: course.id,
          lesson_id: lesson.lesson_id,
          topic: lesson.topic,
        }),
      }).catch(() => {});
    }
  }

  function jumpToBullet(i) {
    stopQaAudio();
    setPausedForQuestion(false);
    setBulletIdx(i);
    setCurrentTime(0);
  }

  async function startTopic(targetTopic) {
    const clean = (targetTopic || topic).trim();
    if (!course || !clean) return;
    setTopic(clean);
    setBuildError('');
    setBuilding(true);
    setPlaying(false);
    stopQaAudio();
    setShowCheck(false);
    setCheckIdx(0);
    setCheckResults([]);
    setCheckErr('');
    try {
      const env = await apiFetch('/api/teach/lessons', {
        method: 'POST',
        body: JSON.stringify({
          course_id: course.id,
          topic: clean,
          level,
          length_minutes: Number(lengthMin),
        }),
      });
      if (env.model?.mode && onModeUpdate) onModeUpdate(env.model.mode, env.model.provider);
      const data = env.result;
      setLesson(data);
      if (data.status === 'published' || data.status === 'draft') {
        onLessonReady?.();
        setBuilding(false);
        setSlideIdx(0);
        setBulletIdx(0);
        return;
      }
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(async () => {
        try {
          const updated = await apiFetch(`/api/teach/lessons/${encodeURIComponent(data.lesson_id)}`);
          setLesson(updated);
          if (updated.model?.mode && onModeUpdate) onModeUpdate(updated.model.mode, updated.model.provider);
          if (updated.status === 'draft' || updated.status === 'published') {
            clearInterval(pollRef.current);
            pollRef.current = null;
            setBuilding(false);
            setSlideIdx(0);
            setBulletIdx(0);
            onLessonReady?.();
            apiFetch(`/api/teach/lessons?course_id=${encodeURIComponent(course.id)}`)
              .then((r) => setExistingLessons(r.lessons || []))
              .catch(() => {});
          } else if (updated.status === 'failed') {
            clearInterval(pollRef.current);
            pollRef.current = null;
            setBuilding(false);
            setBuildError(updated.error || 'Could not prepare this lesson.');
          }
        } catch {
          // keep polling briefly
        }
      }, 2000);
    } catch (err) {
      setBuilding(false);
      setBuildError(err.message);
    }
  }

  function handleRaiseHand() {
    setPlaying(false);
    stopQaAudio();
    setPausedForQuestion(true);
  }

  function handleResume() {
    stopQaAudio();
    setPausedForQuestion(false);
    setPlaying(true);
  }

  async function submitQuestion(qText) {
    const q = (qText || askInput).trim();
    if (!q || !course) return;
    setAsking(true);
    setPlaying(false);
    stopQaAudio();
    setPausedForQuestion(true);
    try {
      const env = await apiFetch('/api/rag/ask', {
        method: 'POST',
        body: JSON.stringify({ course_id: course.id, question: q, top_k: 5 }),
      });
      if (env.model?.mode && onModeUpdate) onModeUpdate(env.model.mode, env.model.provider);
      setAskAnswer({ question: q, ...env });
      setAskInput('');
      try {
        const tts = await apiFetch('/api/tts/synthesize', {
          method: 'POST',
          body: JSON.stringify({
            text: env.result?.answer || '',
            course_id: course.id,
            lesson_id: lesson?.lesson_id || 'raise_hand',
            clip_name: `qa_${Date.now()}`,
            voice: course.teach?.voice,
          }),
        });
        if (tts.url) {
          const a = new Audio(tts.url);
          a.playbackRate = speed;
          qaAudioRef.current = a;
          setSpeakingAnswer(true);
          a.onended = () => setSpeakingAnswer(false);
          a.play().catch(() => setSpeakingAnswer(false));
        }
      } catch {
        setSpeakingAnswer(false);
      }
    } catch (err) {
      setAskAnswer({ question: q, error: err.message, result: { answer: err.message }, sources: [] });
    } finally {
      setAsking(false);
    }
  }

  async function toggleMicRecording() {
    if (recording) {
      mediaRecRef.current?.stop();
      setRecording(false);
      return;
    }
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
        fd.append('file', blob, 'question.webm');
        try {
          const stt = await apiFetch('/api/practice/stt', { method: 'POST', body: fd });
          if (stt.transcript) {
            await submitQuestion(stt.transcript);
          } else {
            setAskAnswer({
              question: 'Voice question',
              result: { answer: 'No speech detected. Try speaking closer to the mic or type below.' },
              sources: [],
            });
          }
        } catch (err) {
          setAskAnswer({ question: 'Voice question', result: { answer: err.message }, sources: [] });
        }
      };
      mediaRecRef.current = mr;
      mr.start();
      setPausedForQuestion(true);
      setPlaying(false);
      stopQaAudio();
      setRecording(true);
    } catch {
      setAskAnswer({
        question: 'Microphone blocked',
        result: { answer: 'Microphone permission was denied. Please allow mic access or type your question.' },
        sources: [],
      });
    }
  }

  async function toggleCheckMic() {
    if (checkRec) {
      checkRecRef.current?.stop();
      setCheckRec(false);
      return;
    }
    setCheckErr('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      checkChunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) checkChunksRef.current.push(ev.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(checkChunksRef.current, { type: mr.mimeType || 'audio/webm' });
        await submitQuickCheck(blob);
      };
      checkRecRef.current = mr;
      mr.start();
      setCheckRec(true);
    } catch {
      setCheckErr('Microphone access denied. Type your answer below instead.');
    }
  }

  async function submitQuickCheck(audioBlob = null) {
    const qs = lesson?.quick_check_questions || [];
    const current = qs[checkIdx];
    if (!current || (!audioBlob && !checkText.trim())) return;
    setCheckErr('');
    setCheckBusy(true);
    const fd = new FormData();
    fd.append('course_id', course.id);
    fd.append('question', current.question);
    fd.append('transcript_override', checkText.trim());
    fd.append('topic', lesson.topic);
    if (audioBlob) fd.append('file', audioBlob, `check_${checkIdx}.webm`);
    try {
      const env = await apiFetch('/api/practice/spoken-answer', { method: 'POST', body: fd });
      setCheckResults((prev) => [...prev, { q: current.question, ...env.result }]);
      setCheckText('');
      if (checkIdx + 1 < qs.length) setCheckIdx(checkIdx + 1);
    } catch (err) {
      setCheckErr(err.message);
    } finally {
      setCheckBusy(false);
    }
  }

  const fmtTime = (sec) => {
    const s = Math.max(0, Math.floor(sec || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };

  const suggestedNextTopic = (() => {
    const allTopics = course?.topics || [];
    const other = allTopics.find((t) => t.toLowerCase() !== (lesson?.topic || '').toLowerCase());
    return other || allTopics[0] || '';
  })();

  const totalCheckScore = checkResults.reduce((sum, r) => sum + Number(r.score || 0), 0);
  const maxCheckScore = checkResults.length * 10;

  const OUTLINE_PREVIEW = [
    'Title & overview',
    'Learning objectives',
    'Core concepts',
    'Key comparisons & flow',
    'Worked example',
    'Summary & quick check',
  ];

  function renderSlideContent() {
    if (!currentSlide) {
      const published = existingLessons.filter((l) => l.status === 'published');
      return (
        <div className="slide-empty">
          <div className="slide-empty-badge">AI LECTURER • 6–8 GROUNDED SLIDES</div>
          <h3>{course?.title || 'Select a course'}</h3>
          <p>
            Every bullet is cited directly from your course notes, narrated aloud in Indian English, and exported as a downloadable KLH PowerPoint deck.
          </p>
          <div className="slide-empty-meta">
            <span>🎙️ Voice-over + Captions</span>
            <span>✋ Voice Raise Hand</span>
            <span>📊 Real .pptx Export</span>
          </div>
          <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'center', flexWrap: 'wrap', marginTop: '0.9rem' }}>
            <button
              type="button"
              className="btn btn-maroon"
              style={{ padding: '0.52rem 1.05rem' }}
              disabled={building || !topic.trim()}
              onClick={() => startTopic(topic)}
            >
              <Play size={15} /> Start “{topic || course?.topics?.[0] || 'Lesson'}”
            </button>
          </div>
          {published.length > 0 && (
            <div style={{ marginTop: '1rem', paddingTop: '0.8rem', borderTop: '1px solid var(--border)', width: '100%' }}>
              <div style={{ fontSize: '0.72rem', fontWeight: 700, color: 'var(--muted)', marginBottom: '0.45rem', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                Ready to replay instantly
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', justifyContent: 'center' }}>
                {published.slice(0, 4).map((l) => (
                  <button
                    key={l.lesson_id}
                    type="button"
                    className="chip"
                    onClick={() => {
                      stopQaAudio();
                      setLesson(l);
                      setSlideIdx(0);
                      setBulletIdx(0);
                      setPlaying(false);
                      setShowCheck(false);
                    }}
                  >
                    ▶ {l.topic}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      );
    }

    const bullets = currentSlide.bullets || [];
    if (currentSlide.layout === 'compare' && bullets.length >= 2) {
      const mid = Math.ceil(bullets.length / 2);
      return (
        <div className="slide-cols">
          <ul className="bullet-list">
            {bullets.slice(0, mid).map((b, i) => (
              <li key={i} className={`bullet-item ${bulletIdx === i ? 'active' : ''}`} onClick={() => jumpToBullet(i)}>
                • {b.text}
                <span className="bullet-src">{b.source?.file}, p. {b.source?.page}</span>
              </li>
            ))}
          </ul>
          <ul className="bullet-list">
            {bullets.slice(mid).map((b, j) => {
              const i = j + mid;
              return (
                <li key={i} className={`bullet-item ${bulletIdx === i ? 'active' : ''}`} onClick={() => jumpToBullet(i)}>
                  • {b.text}
                  <span className="bullet-src">{b.source?.file}, p. {b.source?.page}</span>
                </li>
              );
            })}
          </ul>
        </div>
      );
    }
    if (currentSlide.layout === 'diagram') {
      return (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.55rem', alignItems: 'center', justifyContent: 'center', paddingTop: '1.25rem' }}>
          {bullets.map((b, i) => (
            <React.Fragment key={i}>
              <div
                onClick={() => jumpToBullet(i)}
                className={`bullet-item ${bulletIdx === i ? 'active' : ''}`}
                style={{ minWidth: 140, flex: 1, textAlign: 'center', borderWidth: 2, borderColor: bulletIdx === i ? 'var(--maroon)' : 'var(--navy)' }}
              >
                <div style={{ fontSize: '0.7rem', fontWeight: 800, color: i % 2 ? 'var(--maroon)' : 'var(--navy)', marginBottom: '0.25rem' }}>
                  STEP {i + 1}
                </div>
                {b.text}
                <span className="bullet-src">{b.source?.file}, p. {b.source?.page}</span>
              </div>
              {i < bullets.length - 1 && (
                <span style={{ fontSize: '1.3rem', fontWeight: 900, color: 'var(--maroon)' }}>→</span>
              )}
            </React.Fragment>
          ))}
        </div>
      );
    }
    if (currentSlide.layout === 'table') {
      return (
        <table className="table">
          <thead>
            <tr>
              <th>Key Concept</th>
              <th>Source</th>
            </tr>
          </thead>
          <tbody>
            {bullets.map((b, i) => (
              <tr
                key={i}
                onClick={() => jumpToBullet(i)}
                style={{
                  cursor: 'pointer',
                  background: bulletIdx === i ? '#fff5f5' : undefined,
                  fontWeight: bulletIdx === i ? 600 : 400,
                }}
              >
                <td>{b.text}</td>
                <td>{b.source?.file}, p. {b.source?.page}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    return (
      <ul className="bullet-list">
        {bullets.map((b, i) => (
          <li key={i} className={`bullet-item ${bulletIdx === i ? 'active' : ''}`} onClick={() => jumpToBullet(i)}>
            • {b.text}
            <span className="bullet-src">Source: {b.source?.file}, p. {b.source?.page}</span>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <div>
      {course?.notice && <div className="notice-banner">Notice: {course.notice}</div>}

      {/* Compact Topic Launcher */}
      <form
        className="card"
        onSubmit={(e) => {
          e.preventDefault();
          startTopic(topic);
        }}
        style={{ marginBottom: '1rem' }}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.6rem', alignItems: 'center' }}>
          <input
            className="input"
            style={{ flex: 2, minWidth: 220 }}
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder={`Enter a topic (e.g. ${course?.topics?.[0] || 'Transformers'})`}
          />
          <select className="input" style={{ width: 145 }} value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="beginner">Beginner</option>
            <option value="intermediate">Intermediate</option>
            <option value="exam">Exam Prep</option>
          </select>
          <select
            className="input"
            style={{ width: 105 }}
            value={lengthMin}
            onChange={(e) => setLengthMin(Number(e.target.value))}
          >
            <option value={5}>5 min</option>
            <option value={10}>10 min</option>
          </select>
          <button className="btn btn-maroon" type="submit" disabled={building}>
            {building ? `Preparing (${lesson?.progress || 5}%)...` : isStaff ? 'Build & Preview' : 'Start Lesson'}
          </button>
          {existingLessons.length > 0 && (
            <select
              className="input"
              style={{ width: 220 }}
              defaultValue=""
              onChange={(e) => {
                const picked = existingLessons.find((l) => l.lesson_id === e.target.value);
                if (picked) {
                  stopQaAudio();
                  setLesson(picked);
                  setSlideIdx(0);
                  setBulletIdx(0);
                  setPlaying(false);
                  setShowCheck(false);
                }
              }}
            >
              <option value="">Open saved lesson...</option>
              {existingLessons.map((l) => (
                <option key={l.lesson_id} value={l.lesson_id}>
                  {isStaff ? `[${l.status}] ` : ''}
                  {l.topic} ({l.level})
                </option>
              ))}
            </select>
          )}
        </div>

        {/* One-click topic chips */}
        {(course?.topics?.length || 0) > 0 && !building && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', marginTop: '0.6rem', alignItems: 'center' }}>
            <span style={{ fontSize: '0.76rem', color: 'var(--muted)', fontWeight: 600 }}>Quick topics:</span>
            {course.topics.map((t) => (
              <button
                key={t}
                type="button"
                className={`chip ${topic.toLowerCase() === t.toLowerCase() ? 'active' : ''}`}
                onClick={() => setTopic(t)}
              >
                {t}
              </button>
            ))}
          </div>
        )}

        {/* 5-step Visual Build Stepper */}
        {building && (
          <div style={{ marginTop: '0.7rem' }}>
            <div className="stepper">
              {BUILD_STEPS.map((st) => {
                const pct = Number(lesson?.progress || 5);
                const state = pct > st.min ? 'done' : pct >= st.min - 14 ? 'current' : '';
                return (
                  <span key={st.key} className={`step-pill ${state}`}>
                    {state === 'done' ? '✓ ' : ''}
                    {st.label}
                  </span>
                );
              })}
            </div>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${lesson?.progress || 5}%` }} />
            </div>
          </div>
        )}
        {buildError && <div className="banner-err" style={{ marginTop: '0.6rem' }}>{buildError}</div>}
        {wakeNotice && <div style={{ marginTop: '0.45rem', fontSize: '0.78rem', color: 'var(--warn)' }}>{wakeNotice}</div>}
      </form>

      {/* Main 10-Part Unified AI Tutor Screen */}
      <div className="tutor-grid">
        <div>
          <div className="lecture-stage">
            <div className="stage-wrap">
              {/* (1) Generated KLH Slide + (2) Highlighted Point */}
              <div className="slide-frame">
                <div className="slide-header">
                  <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.2rem' }}>
                    <h2>{currentSlide ? currentSlide.title : course?.title || 'KLH-AI Tutor'}</h2>
                    {currentSlide?.layout && (
                      <span className="slide-layout-pill">{currentSlide.layout.replace('_', ' ')}</span>
                    )}
                  </div>
                  <span className="slide-klh">KLH</span>
                </div>
                <div className="slide-body">
                  {renderSlideContent()}
                  {currentSlide?.check_question && (
                    <div
                      style={{
                        marginTop: '0.85rem',
                        padding: '0.62rem 0.9rem',
                        background: 'var(--maroon)',
                        color: '#fff',
                        borderRadius: 9,
                        fontSize: '0.86rem',
                        fontWeight: 600,
                      }}
                    >
                      Quick check: {currentSlide.check_question}
                    </div>
                  )}
                </div>
                <div className="slide-footer">
                  <span>
                    {course?.title}
                    {currentBullet?.source?.file
                      ? `  |  Source: ${currentBullet.source.file}, p. ${currentBullet.source.page}`
                      : ''}
                    {currentSlide?.bullets?.length
                      ? `  |  Point ${bulletIdx + 1}/${currentSlide.bullets.length}`
                      : ''}
                  </span>
                  <span>
                    Slide {slides.length ? slideIdx + 1 : 0} / {slides.length}
                  </span>
                </div>
              </div>

              {/* (3) Animated AI Robot Guide inside studio stage */}
              <RobotTutor
                speaking={(playing && !pausedForQuestion) || speakingAnswer}
                message={
                  speakingAnswer
                    ? 'Answering your question!'
                    : pausedForQuestion
                    ? 'Paused — ask me anything!'
                    : currentSlide
                    ? currentSlide.title
                    : 'Ready to teach!'
                }
              />
            </div>

            {/* (4) Live Captions — flush integrated strip */}
            {showCaptions && (
              <div className="caption-bar">
                {currentBullet?.narration
                  ? `“${currentBullet.narration}”`
                  : 'Live voice-over captions appear here as the KLH robot tutor speaks.'}
              </div>
            )}

            {/* (5) Player Controls + (6) Raise Hand + (9) Download .pptx — flush integrated bar */}
            <div className="controls-bar">
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.32rem', flexWrap: 'wrap' }}>
                <button
                  className="btn btn-icon"
                  title="Previous slide"
                  disabled={!slides.length || slideIdx === 0}
                  onClick={() => {
                    setSlideIdx((s) => Math.max(0, s - 1));
                    setBulletIdx(0);
                  }}
                >
                  <SkipBack size={15} />
                </button>
                <button
                  className="btn btn-primary"
                  disabled={!slides.length}
                  onClick={() => {
                    stopQaAudio();
                    setPausedForQuestion(false);
                    setPlaying((p) => !p);
                  }}
                >
                  {playing ? <Pause size={15} /> : <Play size={15} />}
                  {playing ? 'Pause' : 'Play'}
                </button>
                <button
                  className="btn btn-icon"
                  title="Next slide"
                  disabled={!slides.length || slideIdx + 1 >= slides.length}
                  onClick={() => {
                    setSlideIdx((s) => Math.min(slides.length - 1, s + 1));
                    setBulletIdx(0);
                  }}
                >
                  <SkipForward size={15} />
                </button>
                <button
                  className="btn"
                  title="Replay slide"
                  disabled={!slides.length}
                  onClick={() => {
                    stopQaAudio();
                    setBulletIdx(0);
                    setPausedForQuestion(false);
                    setPlaying(true);
                  }}
                >
                  <RotateCcw size={14} /> Replay
                </button>
                <span className="time-readout">
                  {fmtTime(elapsedTotal + currentTime)} / {fmtTime(lesson?.total_duration_s || 0)}
                </span>
                <select
                  className="input speed-select"
                  value={speed}
                  onChange={(e) => setSpeed(Number(e.target.value))}
                >
                  <option value={0.75}>0.75x</option>
                  <option value={1}>1.0x</option>
                  <option value={1.25}>1.25x</option>
                  <option value={1.5}>1.5x</option>
                </select>
                <button
                  className={`btn ${showCaptions ? 'btn-primary' : ''}`}
                  title="Toggle captions"
                  onClick={() => setShowCaptions((c) => !c)}
                >
                  <Subtitles size={14} /> CC
                </button>
                <button
                  className={`btn ${wakeWordOn ? 'btn-ok' : ''}`}
                  title='Hands-free: say "I have a question" to pause'
                  onClick={() => setWakeWordOn((w) => !w)}
                >
                  <Mic size={14} /> {wakeWordOn ? 'Listening' : 'Hands-free'}
                </button>
              </div>

              <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap' }}>
                <button className="btn btn-maroon" onClick={handleRaiseHand}>
                  <Hand size={14} /> Raise hand
                </button>
                {lesson?.pptx_url ? (
                  <a className="btn btn-ok" href={lesson.pptx_url} download style={{ textDecoration: 'none' }}>
                    <Download size={14} /> Download .pptx
                  </a>
                ) : (
                  <button className="btn" disabled title="Start a lesson to download its PowerPoint file">
                    <Download size={14} /> .pptx
                  </button>
                )}
              </div>
            </div>
          </div>

          <audio
            ref={audioRef}
            onTimeUpdate={(e) => {
              setCurrentTime(e.currentTarget.currentTime);
              setElapsedTotal(computeElapsedBefore(slideIdx, bulletIdx));
            }}
            onEnded={() => {
              setCurrentTime(0);
              advanceBullet();
            }}
          />

          {/* Closing 3-question Quick Check */}
          {showCheck && (lesson?.quick_check_questions?.length || 0) > 0 && (
            <div className="card" style={{ marginTop: '1rem' }}>
              <h3 style={{ marginTop: 0, color: 'var(--navy)' }}>Closing Quick Check (3 Spoken Questions)</h3>
              {checkErr && <div className="banner-err" style={{ marginBottom: '0.6rem' }}>{checkErr}</div>}
              {checkResults.length < lesson.quick_check_questions.length ? (
                <div>
                  <p style={{ fontWeight: 600 }}>
                    Q{checkIdx + 1} of {lesson.quick_check_questions.length}:{' '}
                    {lesson.quick_check_questions[checkIdx]?.question}
                  </p>
                  <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                    <input
                      className="input"
                      style={{ flex: 1, minWidth: 200 }}
                      value={checkText}
                      onChange={(e) => setCheckText(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && submitQuickCheck(null)}
                      placeholder="Speak with mic or type your answer..."
                    />
                    <button
                      className={`btn ${checkRec ? 'btn-maroon' : ''}`}
                      onClick={toggleCheckMic}
                      disabled={checkBusy}
                    >
                      {checkRec ? <><span className="rec-dot" /> Stop</> : <><Mic size={16} /> Speak</>}
                    </button>
                    <button className="btn btn-primary" disabled={checkBusy} onClick={() => submitQuickCheck(null)}>
                      {checkBusy ? 'Scoring...' : 'Submit'}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="banner-ok" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.6rem' }}>
                  <span>
                    Quick Check complete: <strong>{totalCheckScore} / {maxCheckScore}</strong> (saved to My Progress!)
                  </span>
                  {suggestedNextTopic && (
                    <button className="btn btn-maroon" onClick={() => startTopic(suggestedNextTopic)}>
                      Next lesson: {suggestedNextTopic} →
                    </button>
                  )}
                </div>
              )}
              {checkResults.map((r, i) => (
                <div key={i} style={{ marginTop: '0.55rem', padding: '0.6rem 0.75rem', background: 'var(--surface-soft)', border: '1px solid var(--border)', borderRadius: 9, fontSize: '0.86rem' }}>
                  <strong>Q{i + 1}:</strong> Score <strong>{r.score}/10</strong> — {r.feedback}
                  {r.transcript && <div style={{ fontSize: '0.78rem', color: 'var(--muted)', marginTop: '0.2rem' }}>You said: {r.transcript}</div>}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Right Sidebar: (7) Lesson Outline + (8) Ask the Tutor */}
        <div className="tutor-sidebar">
          <div className="card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <h3 style={{ margin: 0, fontSize: '0.96rem', color: 'var(--navy)' }}>Lesson outline</h3>
              {!slides.length && (
                <span style={{ fontSize: '0.68rem', color: 'var(--muted)', fontWeight: 700, textTransform: 'uppercase' }}>
                  Preview
                </span>
              )}
            </div>
            {!slides.length ? (
              <ul className="outline-list outline-preview">
                {OUTLINE_PREVIEW.map((label, idx) => (
                  <li key={label} className="outline-item muted">
                    <span>{idx + 1}. {label}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <ul className="outline-list">
                {slides.map((s, idx) => (
                  <li
                    key={s.n}
                    className={`outline-item ${idx === slideIdx ? 'current' : ''}`}
                    onClick={() => {
                      stopQaAudio();
                      setSlideIdx(idx);
                      setBulletIdx(0);
                    }}
                  >
                    <span>{s.n}. {s.title}</span>
                    {idx < slideIdx && <span style={{ color: 'var(--ok)', fontWeight: 800 }}>✓</span>}
                    {idx === slideIdx && <span className="now-tag">NOW</span>}
                  </li>
                ))}
                {(lesson?.quick_check_questions?.length || 0) > 0 && (
                  <li className="outline-item" onClick={() => setShowCheck(true)}>
                    <span>{slides.length + 1}. Quick check ({lesson.quick_check_questions.length} Qs)</span>
                  </li>
                )}
              </ul>
            )}
          </div>

          <div className="card">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
              <h3 style={{ margin: 0, fontSize: '1rem', color: 'var(--navy)' }}>Ask the tutor</h3>
              {pausedForQuestion && lesson && (
                <span style={{ fontSize: '0.7rem', fontWeight: 700, color: 'var(--maroon)' }}>
                  Paused at S{slideIdx + 1}·P{bulletIdx + 1}
                </span>
              )}
            </div>
            {askAnswer && (
              <div
                style={{
                  background: askAnswer.result?.found === false ? '#fef2f2' : 'var(--surface-soft)',
                  border: `1px solid ${askAnswer.result?.found === false ? '#fca5a5' : 'var(--border)'}`,
                  borderRadius: 10,
                  padding: '0.7rem',
                  fontSize: '0.84rem',
                  marginBottom: '0.65rem',
                }}
              >
                <div style={{ fontWeight: 700, color: 'var(--navy)', marginBottom: '0.28rem' }}>
                  {askAnswer.question}
                </div>
                <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.45 }}>{askAnswer.result?.answer}</div>
                {askAnswer.sources?.length > 0 && (
                  <div style={{ fontSize: '0.74rem', color: 'var(--muted)', marginTop: '0.35rem', fontWeight: 600 }}>
                    Source: {askAnswer.sources.map((s) => `${s.file}, p. ${s.page}`).join('; ')}
                  </div>
                )}
                {speakingAnswer && (
                  <div style={{ marginTop: '0.35rem', fontSize: '0.75rem', color: 'var(--maroon)', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '0.3rem' }}>
                    <Volume2 size={14} /> Speaking answer...
                  </div>
                )}
                {pausedForQuestion && lesson && (
                  <button className="btn btn-primary" style={{ width: '100%', marginTop: '0.55rem' }} onClick={handleResume}>
                    Resume lesson
                  </button>
                )}
              </div>
            )}

            <div style={{ display: 'flex', gap: '0.4rem' }}>
              <input
                className="input"
                value={askInput}
                onChange={(e) => setAskInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && submitQuestion()}
                placeholder="Type or ask by voice..."
              />
              <button
                className={`btn ${recording ? 'btn-maroon' : ''}`}
                title="Ask by voice"
                onClick={toggleMicRecording}
              >
                {recording ? <span className="rec-dot" /> : <Mic size={16} />}
              </button>
            </div>
            <button
              className="btn btn-primary"
              style={{ width: '100%', marginTop: '0.45rem' }}
              disabled={asking || !askInput.trim()}
              onClick={() => submitQuestion()}
            >
              {asking ? 'Searching course notes...' : 'Ask Tutor'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
