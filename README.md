# DocIntel: document intelligence for the UAE

Reads Arabic and English business documents (Emirates IDs, trade licenses, tax invoices and custom types),
extracts fields, checks them, sends uncertain ones to a reviewer, and answers questions about approved documents.
OCR, search and the language model all run on your own servers.

## Run it

### Docker

```bash
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5:3b   # once, for "Ask documents"
```

Open http://localhost:3000. The demo opens by itself; there is no login.

### Without Docker

Needs Python 3.12+, Node 20.9+, Tesseract with `ara` and `eng`, and optionally Ollama.

```bash
cd backend
pip install -r requirements.txt
python scripts/download_models.py        # once: multilingual search model (about 240 MB)
python -m uvicorn app.main:app --port 8000

cd frontend
npm ci
npm run build && npm start               # http://localhost:3000
```

A local SQLite database is created automatically. PostgreSQL is managed with `alembic upgrade head`.

## Demo mode

`DEMO_MODE=true` (the default outside production) gives **every visitor admin access to one shared demo tenant**
without a password. Keep it on `127.0.0.1` (the default) unless that is intended, and do not upload real documents.
The server refuses to start with `ENVIRONMENT=production` and demo mode on.

The API also supports password login (`POST /api/v1/auth/login`) and API keys for other tenants. The web UI
only offers the demo session.

## Production

Set `ENVIRONMENT=production`, `DEMO_MODE=false`, `SECRET_KEY`, `PLATFORM_ADMIN_API_KEY`, `REDIS_PASSWORD`,
`POSTGRES_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` and `ALLOWED_ORIGINS`. Startup fails on weak or example values,
or if Tesseract lacks Arabic or English. A password sign-in screen must be added to the web UI first.

## How it works

1. **Upload**: type, size, page and decompression limits are checked before storage.
2. **Read**: text and Office files directly; digital PDFs with real word positions; scans through Tesseract after
   orientation, deskew, upscaling and noise removal. A second English-only pass fills values the Arabic model drops.
3. **Extract**: a value is the text next to its label on the same line and page, bounded by the next label.
4. **Validate**: required fields, formats, Emirates ID check digit, TRN, expiry, confidence, type mismatch.
   Built-in checks of the three standard types always run.
5. **Approve**: automatically only if every check passes; otherwise by a reviewer.
6. **Ask**: field questions are answered from the document of the person or company named, with a request to
   clarify when several match. Other questions use hybrid search over approved documents and the local model.

Viewers and API clients always see masked data and cannot open originals. Questions are audited. The audit log is
append-only, enforced in the ORM and by database triggers.

## Tests

```bash
cd backend && pip install -r requirements-dev.txt && python -m pytest
cd frontend && npm run lint && npx tsc --noEmit && npm run build
```

## Accuracy

Measured results are in [eval/report.md](eval/report.md), produced by `python eval/run_eval.py` (strict whole-value
matching). The 150 images are synthetic and the extractor was tuned on them, so expect lower accuracy on real
documents: measure on your own samples before relying on it.

## Known limits

- Handwriting, stamps, seals, strong glare and perspective distortion are not handled.
- Names written only in one script are not matched to the other script (asking in Arabic about a supplier that
  appears only in English).
- Without the search model, search is keyword-based. Without Ollama, the best excerpt is shown and marked
  "AI model offline".
- Scanned pages beyond `MAX_OCR_PAGES` (30) are not read; the document is flagged for review.
- Documents indexed by earlier versions keep their old fields until reprocessed.
- Parts of the interface are still English-only when Arabic is selected.
