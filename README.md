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

On Windows, `.\start_local.ps1` starts both on this PC only (`-Upgrade` first backs up and updates the database).
On first run it writes a random `SECRET_KEY` to `backend/.env` (not committed), so sign-ins survive restarts.
Without one, the backend makes a new key at every start and everyone is signed out.

`sample_documents/` holds a synthetic Emirates ID and trade license as PNG files to upload
(the SVG files are their sources; SVG uploads are refused for security).

A local SQLite database is created automatically. PostgreSQL is managed with `alembic upgrade head`.

## Demo mode

`DEMO_MODE=true` (the default outside production) gives **every visitor admin access to one shared demo tenant**
without a password. Keep it on `127.0.0.1` (the default) unless that is intended, and do not upload real documents.
The server refuses to start with `ENVIRONMENT=production` and demo mode on.

With demo mode off, the web UI shows an email and password form instead. API keys work in both modes.

## Production

Set `ENVIRONMENT=production`, `DEMO_MODE=false`, `SECRET_KEY`, `PLATFORM_ADMIN_API_KEY`, `REDIS_PASSWORD`,
`POSTGRES_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` and `ALLOWED_ORIGINS`. Startup fails on weak or example values,
or if Tesseract lacks Arabic or English.

## How it works

1. **Upload**: type, size, page and decompression limits are checked before storage.
2. **Read**: text and Office files directly; digital PDFs with real word positions; scans through Tesseract after
   orientation, deskew, upscaling and noise removal. A second English-only pass fills values the Arabic model drops.
3. **Extract**: a value is the text next to its label on the same line and page, bounded by the next label.
4. **Validate**: required fields, formats, Emirates ID check digit, TRN, expiry, confidence, type mismatch.
   Built-in checks of the three standard types always run.
5. **Approve**: automatically only if every check passes, including that Arabic and English names, ID and birth
   year, and VAT and total agree; otherwise by a reviewer.
6. **Ask**: field questions are answered from the document of the person or company named, with a request to
   clarify when several match. Other questions use hybrid search over approved documents and the local model.

Viewers and API clients always see masked data and cannot open originals. Questions are audited. The audit log is
append-only, enforced in the ORM and by database triggers. On PostgreSQL, row-level security also separates tenants.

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
- Names are matched between Arabic and English by their consonants; very short names (Ali, Zayed) are not.
- Without the search model, search is keyword-based. Without Ollama, the best excerpt is shown and marked
  "AI model offline".
- Scanned pages beyond `MAX_OCR_PAGES` (30) are not read; the document is flagged for review.
- Documents indexed by earlier versions keep their old fields until reprocessed.
- Technical codes and document data stay in their original language when Arabic is selected.
- Contracts and letters have no fields to check, so a person always approves them before they are searchable.
- Answers across languages are translated by a small local model and may stay in the language of the document.
