const c = (v) => `rgb(var(--${v}) / <alpha-value>)`
/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: { sans: ['"Inter Variable"', 'Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'], mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'] },
      colors: {
        bg: c('bg'), panel: c('panel'), panel2: c('panel2'), line: c('line'), fg: c('fg'), muted: c('muted'), faint: c('faint'),
        accent: c('accent'), ok: c('ok'), warn: c('warn'), bad: c('bad'), claude: c('claude'), fable: c('fable'), cool: c('cool'),
      },
      fontSize: { '2xs': ['0.6875rem', '1rem'] },
    },
  },
  plugins: [],
}
