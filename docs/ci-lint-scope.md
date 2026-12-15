# Legacy CI lint / security scope

Continuous Integration (`.github/workflows/ci.yml`) gates formatting and
static analysis on the maintained Flask surface:

- `api.py`, `run_blocking.py`
- `database/`, `storage/`, `monitoring/`, `performance/`, `utils/`
- `tests/` (Black / isort only)

`apps/` and `packages/` are covered by Rebuild CI (`rebuild.yml`), not these
legacy gates. `archive/` and `secureai-guardian/` stay out of scope.

## Known gap (follow-up)

These live legacy paths are **excluded** today and should be brought into
scope after triage:

| Path | Why it matters |
| --- | --- |
| `ai_model/` | Detector code imported by `api.py` |
| `integration/` | Solana submit path |
| Root entry points: `main.py`, `wsgi.py`, `gunicorn_config.py`, `run_backend.py` | Process boot |

Local Bandit `-ll` on the excluded detector tree previously reported medium+
findings (including multiple unsafe `torch.load` / B614, MD5 B324, and an
unpinned Hugging Face download B615). mypy reported dozens of errors under
`ai_model/`.

### Plan to expand scope

1. Triage Bandit medium+ in `ai_model/` (prefer `weights_only=True` / safer
   load helpers where PyTorch allows; document remaining `# nosec` with
   justification).
2. Add `usedforsecurity=False` (or a non-crypto hash) for identifier MD5s.
3. Pin or hash-verify model downloads where practical.
4. Bring `ai_model/` into Bandit, then mypy (incremental overrides OK), then
   Black/isort.
5. Repeat for `integration/` and the root entry points.
6. Keep `archive/` and retired Guardian trees out of the legacy gate.
