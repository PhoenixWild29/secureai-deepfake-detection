# Legacy CI lint / security scope

Continuous Integration (`.github/workflows/ci.yml`) gates formatting and
static analysis on:

- `api.py`, `run_blocking.py`
- `database/`, `storage/`, `monitoring/`, `performance/`, `utils/`
- `ai_model/`, `integration/`
- Root entry points: `main.py`, `wsgi.py`, `gunicorn_config.py`, `run_backend.py`
- `tests/` (Black / isort only)

`apps/` and `packages/` are covered by Rebuild CI (`rebuild.yml`), not these
legacy gates. `archive/` and `secureai-guardian/` stay out of scope.

## Expansion notes (L1 follow-up)

Bandit medium+ on the detector tree was cleared by:

- `torch.load(..., weights_only=True)` for state-dict loads (B614)
- `hashlib.md5(..., usedforsecurity=False)` for video identity hashing (B324)
- `hf_hub_download(..., revision=HF_REVISION)` for Hugging Face downloads
  (B615). V13 pins `ash12321/deepfake-detector-v13` to commit
  `c37ababec63010e544e874b48d56d63b99322e07` (not `"main"`).

mypy was cleaned with annotations, bcrypt/optional-import guards, and
`type: ignore` only on ImportError fallback stubs that redefine callables.
