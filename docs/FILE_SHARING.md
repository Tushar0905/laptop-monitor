# File sharing: phone ⇄ laptop (spec, 2026-12-01)

Goal: one tap to fetch anything in the laptop's share folder (default `~/Downloads`) onto the phone, and one tap to send phone files to the laptop.
Transport: the existing Tailscale path (`tailscale serve` → 127.0.0.1:8765, tailnet only, never Funnel).

## Security model (this is the first remote *write* path; keep it narrow)

Remote (tailnet-Host) requests are GET/HEAD only, plus exactly TWO writes: `POST /api/pair` (exchange a one-time code for a
device token) and `POST /api/files/upload`. Every other non-GET remote request stays 403.

- Remote requests must carry `Tailscale-User-Login`, must not carry `Tailscale-Funnel-Request`, and (except `POST /api/pair`)
  must carry `Authorization: Bearer <device token>` of a linked phone (missing or wrong token: 401).
- **Uploads also require that device's upload permission** (`can_upload`, default on, toggled per phone in the dashboard's
  Phones page; off: 403). Downloads only need the checks above. This replaces the old `upload_logins` setting.
- The upload route rejects any `Origin` header that is present (the app sends none; this blocks browser CSRF from other sites).
- Local (127.0.0.1) requests keep the existing token + Origin rules.
- No delete, rename, or overwrite routes. Ever.

## Laptop side (backend, new module `backend/ccc/files.py`)

Root folder: setting `share_dir`, default `~/Downloads`. Uploads go into `<share_dir>/From Phone/` (created 0700 on demand).

- `GET /api/files?path=<rel>` → JSON listing of one folder under the root:
  `{"root":"Downloads","path":"<rel>","free_bytes":N,"upload_max_bytes":N,"entries":[{"name","type":"file|dir","size","mtime"}]}`
  newest first (dirs too, by mtime). Hidden entries (dot-files) and `*.part` / in-progress files skipped.
- `GET /api/files/download?path=<rel>` → streams the file (FileResponse / chunked), `Content-Disposition: attachment` with an
  RFC 5987 `filename*` so non-ASCII names survive, `Content-Length`, supports HTTP `Range` (resume). 
- `POST /api/files/upload?name=<filename>` with the raw file as the request body (`Content-Type: application/octet-stream`,
  no multipart, so no extra dependency and streaming is trivial). Response `{"saved_as": "<final name>", "size": N}`.
  - Filename: basename only, strip `/ \ NUL` and control chars, no leading dots, max 200 bytes UTF-8; empty → `upload`.
  - Never overwrite: `name.ext` exists → `name (1).ext`, `name (2).ext`… (O_EXCL create).
  - Stream to `<final>.part` (O_EXCL, 0600) then `os.replace` to the final name; delete the `.part` on any error/disconnect.
  - Limits: `upload_max_gb` setting (default 4 GB) per file, enforced while streaming (not just via Content-Length);
    refuse up front (507) and abort mid-stream if free space would drop below `upload_min_free_gb` (default 3 GB).
  - After success: a desktop notification "Received <name> from phone" (reuse whatever notify helper alerts.py uses,
    best effort), and an event row/log line.
- Path safety for list/download: resolve with `os.path.realpath`, must stay inside realpath(root); reject `..`, absolute
  paths, NUL; symlinks that point outside the root are hidden from listings and refused for download; only regular files
  downloadable. Use `O_NOFOLLOW` where practical.
- Local dashboard may use the same routes (the token/origin rules apply to the upload POST locally).

## Phone side (Android app "Laptop Monitor", 1.3.0, versionCode 5)

New third tab **Files** next to Laptop | Network. Framework-only Kotlin like the rest (no AndroidX).

- Header: "Laptop Downloads" + free space on laptop + **Send files to laptop** button (ACTION_OPEN_DOCUMENT, multi-select, any MIME).
- List of the folder (newest first): icon by type, name, size, relative time. Tap a folder → navigate in (with back/up).
  Tap a file → **one-tap download** into the phone's public `Download/Laptop/` via MediaStore.Downloads (API 29+; no storage
  permission needed), streamed with HttpURLConnection (chunked, never whole file in memory), progress shown in-row and in a
  notification; when done the row shows "Saved · Open" which opens it with ACTION_VIEW (content URI + read grant).
- Uploads: streamed from the content URI with `setFixedLengthStreamingMode` when size is known, else chunked; progress
  notification; per-file result. Long transfers run in a foreground service (type `dataSync`) so they survive leaving the app.
- **Share target**: the app appears in Android's share sheet ("Send to laptop") for ACTION_SEND / ACTION_SEND_MULTIPLE, any
  MIME → uploads straight away with a progress notification. This is the real "one click" path from Gallery/WhatsApp/etc.
- Errors shown plainly: laptop offline, uploads not enabled (403), not enough space on laptop (507), too large (413).
- Pure logic (filename handling, size/time formatting, listing JSON parsing, error mapping) lives in `core/` with JVM tests.

## Not in scope
Delete/rename on either side, syncing, sharing outside the tailnet, the web `/m` page (may get a read-only download list later).

## Status (2026-12-01)

Backend:

- `backend/tests/test_files.py`: 42 tests. Full suite: 214 passed, 1 failure in netmon that predates this work and is unrelated.
- Security review fixes:
  - Fallback for filesystems without hard links (exFAT/FAT): the name is claimed with O_EXCL, then the placeholder is replaced.
  - Writes go through a directory fd, so swapping the folder for a symlink mid-upload cannot redirect them.
  - Concurrent uploads share one free-space reservation, so together they cannot break `upload_min_free_gb`.
  - Hidden files reached through a visible symlink are blocked in listings and downloads.
  - Phone-chosen names are markup-escaped in desktop notifications.
  - A client disconnect removes the `.part` file.

App 1.3.0 (versionCode 5):

- Cancel for transfers, a duplicate-tap guard, and cleanup of stale pending transfers.
- Resume is deliberately skipped. A cut download starts again, which keeps the code simple.

Not yet verified:

- Not yet run on the real phone.
- A successful upload from the app has not been seen yet. Upload was checked only as far as reaching the server, and the backend upload was verified with curl using tailnet headers.
