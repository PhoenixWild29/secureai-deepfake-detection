# CodeQL triage (legacy Flask surface)

Notes for the L1 follow-up after #143. Alerts that looked "new" were mostly
pre-existing code surfaced by a large Black/isort reformat.

## Fixed in code

| Alert theme | Location | Action |
| --- | --- | --- |
| Weak password hashing (SHA-256 fallback for **new** hashes) | `api.py` `hash_password` | Removed. New hashes require bcrypt; raise if unavailable. |

## Dismiss / accept (false positive or intentional)

| Alert theme | Why |
| --- | --- |
| Weak hash in `verify_password` salted SHA-256 branch | **Legacy verify only** for already-stored `digest:salt` hashes. New passwords never use SHA-256. Product auth is Clerk/passkey; local password paths are residual. |
| Path injection via `unique_id` in upload/result paths | Server generates UUIDs, or client `analysis_id` is restricted to alphanumeric/`-`/`_` with length cap before path join. Not attacker-controlled path segments. |
| Path / file expressions using `unique_id` in `utils/video_downloader.py` | Same: `uuid.uuid4()` only; output template is under a controlled temp/output dir. |
| URL / SSRF in URL-analysis download | Product feature (`/api/analyze-url`). URLs must pass `is_valid_video_url` (scheme/host allowlist or direct video extension). Residual risk is accepted for the feature; keep the allowlist tight. |
| `subprocess` / yt-dlp command construction | Arguments are a fixed argv list plus a validated URL; `shell=False`. Not shell injection. |
| Unused import / style CodeQL noise | Non-security; clean opportunistically. |

## Out of scope here

Expanding Bandit/mypy to `ai_model/`, `integration/`, and root entry points is
tracked separately (see `docs/ci-lint-scope.md` and the lint-scope follow-up PR).
