import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, Eye, EyeOff, Lock, Mail } from 'lucide-react';

const KLH_LOGO_URL = 'https://upload.wikimedia.org/wikipedia/en/7/78/KL_University_logo.svg';

const DEMO_ROLES = [
  { label: 'Student', email: 'student@klh.edu.in' },
  { label: 'Faculty', email: 'faculty@klh.edu.in' },
  { label: 'Admin', email: 'admin@klh.edu.in' },
];

export default function LoginView({
  email,
  password,
  onEmailChange,
  onPasswordChange,
  onSubmit,
  error,
  submitting = false,
}) {
  const rootRef = useRef(null);
  const canvasRef = useRef(null);
  const passwordRef = useRef(null);
  const [showPassword, setShowPassword] = useState(false);
  const [logoFailed, setLogoFailed] = useState(false);

  // Smooth mouse-tracking parallax for spotlight beam, shadow, 3D logo pedestal, and sheen
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return undefined;

    const prefersReduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced) return undefined;

    let targetX = 0;
    let targetY = 0;
    let currentX = 0;
    let currentY = 0;
    let rafId = 0;

    const handleMove = (e) => {
      const rect = el.getBoundingClientRect();
      const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = ((e.clientY - rect.top) / rect.height) * 2 - 1;
      targetX = Math.max(-1, Math.min(1, nx));
      targetY = Math.max(-1, Math.min(1, ny));
    };

    const handleLeave = () => {
      targetX = 0;
      targetY = 0;
    };

    const tick = () => {
      currentX += (targetX - currentX) * 0.08;
      currentY += (targetY - currentY) * 0.08;
      el.style.setProperty('--lx', currentX.toFixed(4));
      el.style.setProperty('--ly', currentY.toFixed(4));
      rafId = requestAnimationFrame(tick);
    };

    el.addEventListener('pointermove', handleMove);
    el.addEventListener('pointerleave', handleLeave);
    rafId = requestAnimationFrame(tick);

    return () => {
      el.removeEventListener('pointermove', handleMove);
      el.removeEventListener('pointerleave', handleLeave);
      cancelAnimationFrame(rafId);
    };
  }, []);

  // Ambient floating dust motes canvas inside the spotlight cone
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const prefersReduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced) return undefined;

    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;

    let width = 0;
    let height = 0;
    let rafId = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resize();
    window.addEventListener('resize', resize);

    const count = 42;
    const motes = Array.from({ length: count }, (_, i) => ({
      x: Math.random() * width,
      y: Math.random() * height,
      r: 0.7 + Math.random() * 1.9,
      vy: 0.14 + Math.random() * 0.34,
      vx: (Math.random() - 0.5) * 0.16,
      alpha: 0.14 + Math.random() * 0.36,
      gold: i % 5 === 0,
    }));

    const draw = () => {
      ctx.clearRect(0, 0, width, height);
      for (const m of motes) {
        m.y -= m.vy;
        m.x += m.vx;
        if (m.y < -8) {
          m.y = height + 8;
          m.x = Math.random() * width;
        }
        if (m.x < -8) m.x = width + 8;
        if (m.x > width + 8) m.x = -8;

        ctx.beginPath();
        ctx.arc(m.x, m.y, m.r, 0, Math.PI * 2);
        ctx.fillStyle = m.gold
          ? `rgba(212, 160, 23, ${m.alpha})`
          : `rgba(226, 232, 240, ${m.alpha})`;
        ctx.fill();
      }
      rafId = requestAnimationFrame(draw);
    };

    rafId = requestAnimationFrame(draw);

    return () => {
      window.removeEventListener('resize', resize);
      cancelAnimationFrame(rafId);
    };
  }, []);

  const titleText = 'KLH-AI Tutor';

  return (
    <div ref={rootRef} className="klh-login">
      {/* Ambient spotlight floor */}
      <div className="klh-login-floor" aria-hidden="true" />

      {/* Volumetric overhead beam */}
      <div className="klh-login-beam" aria-hidden="true">
        <i />
      </div>

      {/* Concentric radiating pulse rings beneath the pedestal */}
      <div className="klh-login-rings" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>

      {/* Floating ambient dust motes */}
      <canvas ref={canvasRef} className="klh-login-dust" aria-hidden="true" />

      {/* Cast shadow cone behind form */}
      <div className="klh-login-shadow" aria-hidden="true">
        <i />
      </div>

      {/* Foreground centered composition */}
      <div className="klh-login-content">
        {/* 3D tilting KLH logo pedestal ("the key") */}
        <div className="klh-login-drop">
          <div className="klh-login-key">
            <div className="klh-login-logo-plate">
              {!logoFailed ? (
                <img
                  src={KLH_LOGO_URL}
                  alt="KLH — KL Deemed to be University"
                  className="klh-login-logo-img"
                  onError={() => setLogoFailed(true)}
                />
              ) : (
                <span className="klh-login-logo-fallback">KLH</span>
              )}
            </div>
            <span className="klh-login-live" aria-hidden="true" />
            <span className="klh-login-sheen" aria-hidden="true" />
          </div>
        </div>

        {/* Title & Subtitle */}
        <div className="klh-login-header">
          <p className="klh-login-kicker klh-login-rise" style={{ animationDelay: '0.12s' }}>
            Dept. of AI &amp; DS • KLH Engineering
          </p>
          <h1 className="klh-login-title" aria-label={titleText}>
            {titleText.split('').map((ch, idx) => (
              <span
                key={`${ch}-${idx}`}
                className="klh-login-char"
                style={{ animationDelay: `${0.2 + idx * 0.032}s` }}
              >
                {ch === ' ' ? '\u00A0' : ch}
              </span>
            ))}
          </h1>
          <p className="klh-login-subtitle klh-login-rise" style={{ animationDelay: '0.58s' }}>
            Your AI engineering lecturer — Generative AI, DBMS, Electronics Labs, and AI Research Papers taught aloud from grounded course notes.
          </p>
        </div>

        {/* Auth Form Panel (keeps exact JWT email/password auth) */}
        <form
          className="klh-login-panel klh-login-rise"
          style={{ animationDelay: '0.7s' }}
          onSubmit={onSubmit}
        >
          <div className="klh-login-field-group">
            <label className="klh-login-label" htmlFor="klh-login-email">
              University Email
            </label>
            <div className="klh-login-input-wrap">
              <Mail size={16} className="klh-login-input-icon" aria-hidden="true" />
              <input
                id="klh-login-email"
                className="klh-login-input"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => onEmailChange(e.target.value)}
                placeholder="you@klh.edu.in"
                required
              />
            </div>
          </div>

          <div className="klh-login-field-group">
            <label className="klh-login-label" htmlFor="klh-login-password">
              Password
            </label>
            <div className="klh-login-input-wrap">
              <Lock size={16} className="klh-login-input-icon" aria-hidden="true" />
              <input
                ref={passwordRef}
                id="klh-login-password"
                className="klh-login-input klh-login-input-pw"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => onPasswordChange(e.target.value)}
                placeholder="Enter password"
                required
              />
              <button
                type="button"
                className="klh-login-pw-toggle"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </div>

          {error && (
            <div className="klh-login-error" role="alert">
              {error}
            </div>
          )}

          <button className="klh-login-submit" type="submit" disabled={submitting}>
            <span>{submitting ? 'Signing in…' : 'Sign in to KLH-AI Tutor'}</span>
            {!submitting && <ArrowRight size={17} aria-hidden="true" />}
          </button>

          <div className="klh-login-divider">
            <i />
            <span>Demo roles</span>
            <i />
          </div>

          <div className="klh-login-roles" role="group" aria-label="Demo account email shortcuts">
            {DEMO_ROLES.map((r) => {
              const active = email.trim().toLowerCase() === r.email;
              return (
                <button
                  key={r.email}
                  type="button"
                  className={`klh-login-role-chip ${active ? 'active' : ''}`}
                  aria-pressed={active}
                  disabled={submitting}
                  onClick={() => {
                    if (!active) onPasswordChange('');
                    setShowPassword(false);
                    onEmailChange(r.email);
                    passwordRef.current?.focus();
                  }}
                  title={`Use ${r.email}`}
                >
                  {r.label}
                </button>
              );
            })}
          </div>
        </form>
      </div>

      {/* Vignette & subtle film grain overlays */}
      <div className="klh-login-vig" aria-hidden="true" />
      <svg className="klh-login-grain" aria-hidden="true">
        <filter id="klh-login-noise">
          <feTurbulence
            type="fractalNoise"
            baseFrequency=".82"
            numOctaves={2}
            stitchTiles="stitch"
          />
        </filter>
        <rect width="100%" height="100%" filter="url(#klh-login-noise)" />
      </svg>
    </div>
  );
}
