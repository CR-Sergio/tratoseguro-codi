# Photos of the item, sealed into the deal

Goal: the seller shows what they are selling, and the buyer sees the same photos before signing.
Once both sign, nobody can swap a photo: each photo's SHA-256 is part of the signed terms. This is
"Carga guiada de evidencia base" and "Revisión conjunta de condiciones" in the journeys document.
Decided by the owner on 2026-12-05 as the next app feature.

## Rules

- 1 to 6 photos per deal, optional. JPEG only, at most 1.5 MB each after the browser shrinks it.
- The browser re-encodes every photo through a canvas: longest side 1600 px, JPEG quality 0.82. That
  also drops EXIF, so no GPS position or phone model leaves the device.
- On a phone the picker opens the camera first (`accept="image/*" capture="environment"`); the
  gallery stays available.
- The server checks the JPEG magic bytes and the size, computes the SHA-256 itself, and never trusts a
  hash or a type the client sends.
- Photos are private. Only someone who can see the deal (capability token or linked session, the
  same `viewer` rule as everything else) gets their URLs, and URLs expire after 10 minutes.
- Uploads are rate limited: 30 per IP per hour, with the `RATE#` rows of the email accounts design.

## Data shape

| Where | What |
|---|---|
| `Terms.photos` (domain) | `tuple[str, ...]` of SHA-256 hex, in the order the seller chose; empty by default |
| `terms_hash` | adds `"photos": [...]` to the canonical JSON only when the tuple is not empty, so the hash of every existing deal stays the same |
| S3 bucket `Photos` | private, SSE-S3, TLS only, public access blocked. `pending/<sha256>.jpg` (lifecycle: deleted after 1 day) and `sealed/<sha256>.jpg` |
| `PhotoStore` port (`backend/trato/ports.py`) | `put_pending(data) -> sha256`, `seal(sha256s)`, `url(sha256) -> str`. `S3PhotoStore` with boto3, `FakePhotoStore` in memory |

Sealing copies `pending/` to `sealed/` when the deal is created. A deal can only name photos that exist
under `pending/` at that moment, so nobody can attach a photo they did not upload.

## API

| Route | Body | Returns |
|---|---|---|
| `POST /photos` | `{data}` (base64 JPEG) | `201 {sha256}`; `400 PHOTO_INVALID`, `413 PHOTO_TOO_BIG`, `429` |
| `POST /deals` | adds `photos: [sha256, ...]` | as today; `400 PHOTO_UNKNOWN` when one was not uploaded |
| `GET /deals/<id>` | | the view adds `photos: [{sha256, url}]` for anyone allowed to see the deal |

The dev server serves the fake store's photos at `GET /dev/photos/<sha256>` (127.0.0.1 only), and
`FakePhotoStore.url` points there.

## Screens

- **Crear trato**: an "Agrega fotos" row under the price with up to 6 thumbnails, each removable,
  uploading as soon as it is picked, with a short line: "Toma fotos del artículo, su número de serie y
  sus detalles. Sin datos personales."
- **Invitación and the deal screen**: a gallery at the top; tapping a photo opens it full screen.
- **Contrato**: "Fotos selladas: 4" and the first 8 characters of the terms hash, so both parties can
  see they signed the same set.

## Out of scope

Video, editing a photo after the deal is proposed, photos as dispute evidence (the dispute feature
will reuse `PhotoStore` when it exists), and image moderation.
