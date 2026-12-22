# Mobile App Bulk Upload Integration Guide

## 3-Step High-Throughput Upload Flow (Flutter / Swift / Kotlin)

1. **Compute SHA-256 locally in background** for each selected photo (`jpeg`, `heic`, `png`, `dng`, `cr3`, `arw`).
2. **Request presigned batch plan** (up to 200 files per call):
   `POST /api/v1/studio/events/{slug}/photos/presign/`
   - Include a stable `idempotency_key` (UUID generated once per upload session).
   - Server skips any photo whose `sha256_checksum` already exists in the event.
3. **Upload directly to S3 / Cloudflare R2**:
   - `mode == "single_put"` (`< 10 MB`): Single HTTP `PUT` to `upload_url` with `headers`.
   - `mode == "multipart"` (`>= 10 MB`): Slice file into `8 MB` chunks (`part_size_bytes`), upload `4–6` chunks in parallel, capture each `ETag` response header, retry failed chunks with exponential backoff (1s, 2s, 4s).
4. **Confirm & trigger async Celery pipeline**:
   `POST /api/v1/studio/events/{slug}/photos/confirm/`
   - Send `{ "batch_id": "...", "items": [{ "photo_id": "...", "parts": [{ "part_number": 1, "etag": "..." }] }] }`.
   - Poll `GET /api/v1/studio/events/{slug}/index-status/` every 3 seconds until `pending == 0 && processing == 0`.
