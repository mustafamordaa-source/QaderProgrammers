import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Proxy the API in dev so the browser only ever talks to one origin.
    //
    // These prefixes are claimed by the backend, so no client-side route may
    // reuse one: Vite matches by prefix and would hand a hard page load (or a
    // refresh, or a pasted link) to the API instead of the app. The client
    // routes are deliberately named out of the way — /board, /inbox, /documents, /guide,
    // /metrics, /people, /settings, /server-logs, /team-feedback, /team-messages, /login. Adding an API prefix here means checking it
    // against those (npm run check:routes does it).
    proxy: {
      '/auth': 'http://127.0.0.1:8000',
      '/tasks': 'http://127.0.0.1:8000',
      '/areas': 'http://127.0.0.1:8000',
      '/users': 'http://127.0.0.1:8000',
      '/kpi': 'http://127.0.0.1:8000',
      '/library': 'http://127.0.0.1:8000',
      '/notifications': 'http://127.0.0.1:8000',
      '/logs': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
      '/claude': 'http://127.0.0.1:8000',
      '/feedback': 'http://127.0.0.1:8000',
      '/messages': 'http://127.0.0.1:8000',
    },
  },
})
