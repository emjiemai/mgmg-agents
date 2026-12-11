/** The Hub mark: four platforms joined at one centre. Original artwork. */
export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden focusable="false">
      <defs>
        <linearGradient id="hub-logo-bg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#3a8dff" />
          <stop offset="1" stopColor="#0060df" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="7.2" fill="url(#hub-logo-bg)" />
      <g stroke="#fff" strokeWidth="1.9" strokeLinecap="round" fill="none" opacity="0.92">
        <path d="M16 16 9.5 9.5M16 16l6.5-6.5M16 16l-6.5 6.5M16 16l6.5 6.5" />
      </g>
      <g fill="#fff">
        <circle cx="16" cy="16" r="3.6" />
        <circle cx="8.8" cy="8.8" r="2.3" />
        <circle cx="23.2" cy="8.8" r="2.3" />
        <circle cx="8.8" cy="23.2" r="2.3" />
        <circle cx="23.2" cy="23.2" r="2.3" />
      </g>
    </svg>
  );
}
