# Round 2 - documents, files, encryption, privacy

All findings probed against the code with the test client (probe script in the scratchpad, not in the repo).

## Important

### 1. A rider's protected download (Labour contract) returns a 500 for any PDF that pypdf can't re-write
- app/files.py:98 `lock_pdf`, called from app/rider.py:303 (`/me/documents/<id>/unlock`).
- Upload checks only the first 5 bytes (`%PDF-`, files.py:20-34). Two normal inputs pass the check and then crash the rider's download:
  1. A PDF that is already password-protected (very common for contracts exported from government portals). `PdfWriter(clone_from=...)` raises FileNotDecryptedError.
  2. A truncated or corrupt PDF (any file starting with `%PDF-`).
- Repro: operator uploads `b"%PDF-garbage"` or a `lock_pdf(...)` output as the UAE Labour contract; the rider enters their right password on `/me/documents/<id>/unlock`. Both gave HTTP 500 (probed). The rider sees the generic error page and cannot get their contract. The operator who uploaded it is never told, because the upload succeeded.
- Fix: in `read_upload`, for PDFs of password-protected types (ideally all PDFs) try `PdfReader(io.BytesIO(data))`; reject if it fails or `.is_encrypted` ("This PDF is damaged / already has a password. Upload one without a password."). Also catch the exception in `unlock` and show a form error.

### 2. Imported documents carry `verified_by` but no `verified_at`, so a rider can silently replace them
- app/imports.py:344 (`doc.verified_by = by`; `verified_at` stays None).
- Round 1 I2 made a rider's upload wait as "pending" only when the current document has `verified_at` (files.py:51). An imported (operator-entered) document has none, so the rider's upload supersedes it at once, with no review. Also the operator page shows no "Verified" label for it.
- Repro: run the "documents" CSV import for a rider, then upload a new Medical test or Driving licence as that rider: probe showed `verified_at` is None, so `hold` is False and the imported record is superseded by the rider's unchecked one (it appears in "To check", but it is already current and drives alerts and "missing").
- Fix: set `doc.verified_at = utcnow()` next to `verified_by` in `_documents`.

### 3. Exited, inactive and absconded riders still produce document alerts and fill the expiring board
- app/alerts.py:31-38 and app/operator.py:31-37 (`_current_documents`, used by the expiring board, urgent counts, dashboard ageing in ops_admin.py:48).
- Neither filters on `Rider.status`. Probe: a rider with status `exited` and an expired Emirates ID gets an email alert ("A document needs renewing") and is counted in the operator digest ("1 expired") and listed on `/operator/expiring`.
- Why it matters: the operator's expired count never reaches zero because of people who left; a departed rider is emailed. The operator has no way to clear it except deleting the rider (which also erases history).
- Fix: filter `Rider.status.in_(("onboarding","active","on_hold"))` (or exclude exited/absconded/inactive) in `_current_documents` and `build_alerts`; keep the per-rider view unchanged.

## Minor

### 4. History list labels every non-current document "Expired <date>", including pending and turned-down ones
- app/templates/operator/rider.html (history block, ~line 106-110): `<span class="label">{{ state }}</span> ... Expired {{ expiry }}`.
- A held rider upload (state `pending`) with expiry 2027 shows as "Pending - Expired 12 Mar 2027". A revoked one hides its rejection reason. Fix: show "Expires" when the date is in the future, and print `rejection_reason` for revoked rows.

### 5. Turned-down notice stays on the rider's page after they upload again, and after an operator enters a replacement
- app/rider.py:42-52. The check `cur.file_uploaded_at > rejected.verified_at` looks only at the *current* document. A re-upload held as pending (when a verified one exists) is not current, so the rider sees both "Your X upload was turned down" and "Your new X is waiting". If an operator enters the replacement without a scan, `file_uploaded_at` is None and the "turned down" to-do never clears.
- Fix: also compare against pending documents; clear when any newer document for the type exists.

### 6. A KSA rider whose licence number can't match their Iqama is stuck with an error they can't fix
- app/documents.py:`check` (KSA licence must equal the Iqama number). The message says "doesn't match the rider's Iqama" (third person), and the rider can't edit the Iqama; nothing tells them to ask the operator. Fix: word it to the rider ("ask your operator to check your Iqama number") and/or let the operator override.

### 7. Uploads over 6 MB get the generic error page, not the form message
- app/__init__.py:53 `MAX_CONTENT_LENGTH` 6 MB. A 7 MB upload returns the 413 error page (probed) and the rider loses the form they typed. 5-6 MB gets the friendly "over 5 MB" message. Fix: have the 413 page say "File is over 5 MB" with a back link, or put the cap at 5 MB + form overhead only for the message.

### 8. There is no way to remove a document or its scan (retention / wrong rider)
- No route deletes or purges a Document (grep: only `delete_rider` removes them). A scan uploaded to the wrong rider, a scan the rider asks to have erased, or documents of a rider who left can only be removed by deleting the whole rider, which also erases their payslips. Superseded and revoked scans are kept forever with `file_data` encrypted but present. No retention period is stated in the code or README.
- Fix: an operator action "Remove file" (clears `file_data`, `file_type`, `file_name`, audit-logged) and a stated retention rule for exited riders.

### 9. An operator upload silently discards a rider's pending upload
- app/files.py:54-57: with `by_rider=False`, `hold` is False, so every `pending` row is marked superseded. The rider's waiting upload (never reviewed) disappears from "To check" with no notice. Low risk, but the rider is not told it was dropped.

### 10. Unlock limiter is per IP and counts successes
- app/rider.py:293 `5 per minute` keyed by remote address (same shared-IP issue as round 1 I1 for login). Several riders downloading contracts from one depot get 429s. Fix: key by user id.

## Verified correct (no finding)
- Rider file access is filtered by `rider_id` (404 for others' ids); operator download is filtered by market; no filesystem storage, so no path traversal or orphaned files (files live in `document.file_data`, deleted with the row when a rider is deleted).
- Type sniffed from bytes; downloads are always attachments with `no-store`; filename passes `secure_filename` and is re-extensioned from the sniffed type; 5 MB cap enforced by reading at most cap+1.
- Document numbers are encrypted and shown masked (last 4); no document numbers or phones in the riders CSV; names/values pass `csv_cell`.
- Encrypted columns: AES-GCM with random nonces; undecryptable data is logged as critical, not leaked. Operator "unlocked copy" download is intentionally unlocked.
- Pending approve/reject state transitions kept the one-current index consistent in the paths read (approve pending supersedes current; reject of an unchecked current restores the latest superseded).

## Areas covered
app/files.py, documents.py, crypto.py, alerts.py, rider.py (upload, download, unlock, todos), operator.py (upload, review, download, delete_rider, expiring, export), imports `_documents`, models Document/DocumentType, upload/unlock/rider templates.

## Not covered / worth a further pass
- Key rotation (documented shortcut; no version byte) and blind-index collisions across riders (same Emirates ID on two riders is not checked).
- Browser rendering of the upload flow on a phone; payslip print layout for personal data; API (/api/v1) exposure of document fields.
- Behaviour on PostgreSQL for the partial unique index when approving a pending document.
