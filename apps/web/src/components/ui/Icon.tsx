/** Minimal inline icon set (stroke icons, 24px grid, currentColor). */
const PATHS: Record<string, string> = {
  today: 'M4 5h16v15H4zM4 9h16M8 3v4M16 3v4M9 14l2 2 4-4',
  plan: 'M4 6h16M4 12h16M4 18h10',
  coach: 'M4 5h16v11H9l-5 4z',
  you: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0',
  check: 'M5 12l5 5 9-10',
  minus: 'M6 12h12',
  more: 'M5.6 12a.6.6 0 1 1-1.2 0 .6.6 0 0 1 1.2 0zM12.6 12a.6.6 0 1 1-1.2 0 .6.6 0 0 1 1.2 0zM19.6 12a.6.6 0 1 1-1.2 0 .6.6 0 0 1 1.2 0z',
  chevron: 'M9 6l6 6-6 6',
  pause: 'M9 6v12M15 6v12',
  swap: 'M7 4L3 8l4 4M3 8h13M17 12l4 4-4 4M21 16H8',
  down: 'M6 9l6 6 6-6',
  // Liked it / not for me (the log's thumbs).
  thumbup: 'M7 10v10H4V10zM7 10l4-7c1.5 0 2.5 1 2.2 2.6L12.6 9H18a2 2 0 0 1 2 2.3l-1.2 6.6A2.5 2.5 0 0 1 16.3 20H7',
  thumbdown: 'M7 14V4H4v10zM7 14l4 7c1.5 0 2.5-1 2.2-2.6L12.6 15H18a2 2 0 0 0 2-2.3l-1.2-6.6A2.5 2.5 0 0 0 16.3 4H7',
  send: 'M5 12h14M13 6l6 6-6 6',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  close: 'M6 6l12 12M18 6L6 18',
  watch: 'M8 3h8l1 4H7zM7 17h10l-1 4H8zM6 7h12v10H6zM12 10v3h2',
  plus: 'M12 5v14M5 12h14',
  info: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8h.01',
  alert: 'M12 4l9 16H3zM12 10v4M12 17h.01',
  sync: 'M4 12a8 8 0 0 1 14-5l2 2M20 12a8 8 0 0 1-14 5l-2-2M20 4v5h-5M4 20v-5h5',
  bolt: 'M13 3L5 14h6l-1 7 8-11h-6z',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7 7 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z',
  back: 'M15 6l-6 6 6 6',
  // Setup flow: goals, experience, equipment, the body.
  muscle: 'M4 18c1-5 3-9 6-12h3l-1 3-2 1 1 3c2-2 6-2 8 0s1 5-2 6c-4 1-9 0-13-1z',
  barbell: 'M2 12h20M5 8v8M8 6v12M16 6v12M19 8v8',
  flame: 'M12 3c1 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-4 2-6 2 1 3 3 3 5 2-3 2-7 1-10z',
  run: 'M15 4.5a1.5 1.5 0 1 0 0 .1M6 21l4-5 3 2 1 3M8 12l3-3 4 1 2 3h3M11 9l-2 6',
  heart: 'M12 20s-7-4.5-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.5-7 10-7 10z',
  stretch: 'M12 6.5a1.7 1.7 0 1 0 0-3.4 1.7 1.7 0 0 0 0 3.4M5 4c1 4 3.5 6 7 6s6-2 7-6M12 10v5M12 15l-4 6M12 15l4 6',
  stroller: 'M9 19a2 2 0 1 0 0 .1M17 19a2 2 0 1 0 0 .1M4 6h2l2 8h10l2-6H7M14 4v4',
  seed: 'M12 20v-8M12 12c0-4 3-7 7-7 0 4-3 7-7 7zM12 14c0-3-2-5-6-5 0 3 2 5 6 5z',
  bars: 'M4 20h16M7 20v-6M12 20V9M17 20v-9',
  mountain: 'M3 20l6-10 4 6 2-3 6 7z',
  gym: 'M3 21V9l9-5 9 5v12M8 21v-6h8v6M3 21h18',
  dumbbell: 'M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11',
  band: 'M6 4c-3 4-3 12 0 16M18 4c3 4 3 12 0 16M6 4c4 3 8 3 12 0M6 20c4-3 8-3 12 0',
  bench: 'M3 11h18M6 11v7M18 11v7M10 11V7h4v4',
  pullup: 'M3 5h18M7 5v4M17 5v4M9 13a3 3 0 1 0 6 0M12 16v5',
  kettlebell: 'M8 9V7a4 4 0 0 1 8 0v2M5 15a7 7 0 0 0 14 0c0-3-3-6-7-6s-7 3-7 6z',
  machine: 'M5 21V3h4v18M9 7h7v14M16 11h3M12 7v5h2',
  bodyweight: 'M12 7a2 2 0 1 0 0-.1M8 21l2-7h4l2 7M6 11h12',
  okcircle: 'M8 12l3 3 5-6M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z',
  bandage: 'M4 15l11-11 5 5-11 11zM9 9l6 6M10 13h.01M13 10h.01',
  pencil: 'M4 20h4L19 9l-4-4L4 16zM13 7l4 4',
  camera: 'M4 8h3l2-3h6l2 3h3v11H4zM12 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z',
}

export function Icon({ name, size = 20, className }: { name: keyof typeof PATHS | string; size?: number; className?: string }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name] ?? ''} />
    </svg>
  )
}
