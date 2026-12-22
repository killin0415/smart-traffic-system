/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        // Themed: the values live in src/index.css and flip with `.dark`.
        surface: { DEFAULT: 'var(--surface)', 2: 'var(--surface-2)' },
        ink: 'var(--ink)',
        muted: 'var(--muted)',
        line: 'var(--line)',
        field: 'var(--field)',
        tint: 'var(--tint)',
        sign: { DEFAULT: 'var(--sign)', soft: '#dbe8f8' },
        link: 'var(--link)',
        ok: 'var(--ok)',
        warn: 'var(--warn)',
        bad: 'var(--bad)',
        map: 'var(--map)',
        // Same in both themes: they sit on the map, a sign or a camera image.
        plate: '#17232d',
        route: '#1761c4',
        signal: '#8fb4e3',
        caution: '#ffc22e',
        screen: { DEFAULT: '#10181e', ink: '#c3ced6' },
      },
      // Sizes only: the line height is 1.5 throughout, set once on the body.
      fontSize: { xs: '12px', sm: '14px', base: '16px', lg: '18px' },
      borderRadius: { control: '14px' },
      boxShadow: {
        panel: 'var(--shadow)',
        sheet: '0 -4px 20px rgb(23 35 45 / 0.16)',
        pin: '0 1px 3px rgb(23 35 45 / 0.35)',
      },
      fontFamily: {
        sans: ["'Noto Sans TC'", "'PingFang TC'", "'Microsoft JhengHei'", 'sans-serif'],
        num: ["'Barlow Semi Condensed'", "'Noto Sans TC'", 'sans-serif'],
      },
    },
  },
  plugins: [],
}
