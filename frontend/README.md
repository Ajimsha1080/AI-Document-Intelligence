# Frontend

Next.js app. `/api/v1` is proxied to the backend (`BACKEND_INTERNAL_URL`, read at build time, default `http://127.0.0.1:8000`).

```bash
npm ci
npm run dev     # development
npm run build && npm start
```
