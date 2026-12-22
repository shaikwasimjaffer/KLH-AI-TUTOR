import React from 'react';

export default function RobotTutor({ speaking = false, message = 'Ready to teach!' }) {
  return (
    <div className="robot-pane">
      <div className="speech-bubble">{message}</div>
      <div className={`robot-figure ${speaking ? 'speaking' : ''}`}>
        <svg
          width="156"
          height="196"
          viewBox="0 0 160 210"
          role="img"
          aria-label="KLH AI Robot Tutor"
        >
          {/* Speaking glow ring */}
          {speaking && (
            <ellipse
              cx="80"
              cy="108"
              rx="66"
              ry="82"
              fill="rgba(139, 30, 36, 0.12)"
              stroke="rgba(212, 160, 23, 0.6)"
              strokeWidth="2"
              className="robot-aura"
            />
          )}

          {/* Ground contact shadow */}
          <ellipse cx="80" cy="202" rx="42" ry="6" fill="rgba(11, 37, 69, 0.16)" />

          {/* Equalizer sound bars while speaking */}
          {speaking && (
            <g fill="#d4a017">
              <rect x="134" y="54" width="4" height="16" rx="2" className="eq-bar eq-1" />
              <rect x="142" y="48" width="4" height="28" rx="2" className="eq-bar eq-2" />
              <rect x="150" y="57" width="4" height="12" rx="2" className="eq-bar eq-3" />
            </g>
          )}

          {/* Antenna */}
          <line x1="80" y1="18" x2="80" y2="38" stroke="#0b2545" strokeWidth="4" />
          <circle cx="80" cy="13" r="7" fill={speaking ? '#d4a017' : '#8b1e24'} />

          {/* Pointer arm toward slide */}
          <line
            x1="40"
            y1="115"
            x2="8"
            y2={speaking ? '74' : '94'}
            stroke="#0b2545"
            strokeWidth="8"
            strokeLinecap="round"
          />
          <circle cx="8" cy={speaking ? '74' : '94'} r="6.5" fill="#8b1e24" />

          {/* Right arm */}
          <line x1="120" y1="115" x2="144" y2="142" stroke="#0b2545" strokeWidth="8" strokeLinecap="round" />
          <circle cx="144" cy="142" r="6" fill="#0b2545" />

          {/* Head */}
          <rect x="34" y="38" width="92" height="62" rx="18" fill="#0b2545" />
          <rect x="44" y="48" width="72" height="42" rx="11" fill="#ffffff" />

          {/* Eyes */}
          <circle cx="64" cy="64" r="6" fill="#0b2545" />
          <circle cx="96" cy="64" r="6" fill="#0b2545" />
          <circle cx="66" cy="62" r="2.2" fill={speaking ? '#fde68a' : '#ffffff'} />
          <circle cx="98" cy="62" r="2.2" fill={speaking ? '#fde68a' : '#ffffff'} />

          {/* Animated mouth */}
          <ellipse
            cx="80"
            cy="79"
            rx="12"
            ry="3"
            fill="#8b1e24"
            className={speaking ? 'robot-mouth-talking' : ''}
          />

          {/* Body */}
          <rect x="40" y="106" width="80" height="70" rx="18" fill="#0b2545" />
          <circle cx="80" cy="141" r="22" fill="#8b1e24" stroke="#d4a017" strokeWidth="2.5" />
          <text
            x="80"
            y="146"
            textAnchor="middle"
            fill="#ffffff"
            fontSize="14"
            fontWeight="800"
            fontFamily="Segoe UI, sans-serif"
          >
            KLH
          </text>

          {/* Legs */}
          <rect x="55" y="176" width="16" height="22" rx="6" fill="#0b2545" />
          <rect x="89" y="176" width="16" height="22" rx="6" fill="#0b2545" />
        </svg>
      </div>
    </div>
  );
}
