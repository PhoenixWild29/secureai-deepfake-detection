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
  `c37ababec63010e544e874b48d56d63b99322e07` (not `"main"`). The same SHA
  is passed from the three V13 helper scripts under `scripts/`.

flake8 keeps F811/F841 off only for `ai_model/*` and `integration/*` via
`--per-file-ignores` (not a global extend-ignore). Security Scanning Bandit
does not skip B501/B506 in the product scan path (those hits live under
`scripts/utilities/` pen-test helpers, outside that scope).

mypy was cleaned with annotations, bcrypt/optional-import guards, and
`type: ignore` only on ImportError fallback stubs that redefine callables.

## pip-audit ignore (temporary)

`Code Quality Checks` runs `pip-audit -r requirements.txt --desc` and fails on
any finding. One ID is ignored until a fixed Pillow lands on PyPI:

| ID | Package | Why ignored | Remove when |
| --- | --- | --- | --- |
| `CVE-2026-137940` (alias `GHSA-rr9w-vmjp-9cg9`) | pillow 13.0.0 | ImageMath `INT32_MIN / -1` SIGFPE. No patched PyPI release (`first_patched_version` null; upstream fix `f1d7ae17507a` is unreleased `13.1.0.dev0`). Downgrading to 12.3.0 reopens dozens of advisories. Pinning an unreleased git build is rejected. Legacy product code never imports `PIL.ImageMath` (only `Image.open` / `Image.fromarray` for detector frames). | Pillow `>13.0.0` with the ImageMath fix is on PyPI |

The ignore is passed as `--ignore-vuln CVE-2026-137940` only. Any other
advisory still fails the job. Rebuild packages under `apps/` / `packages/` do
not depend on Pillow.
