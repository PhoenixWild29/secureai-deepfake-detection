# Security Issues Fix Plan

## Issues to Fix

### 1. Dependency Security Vulnerabilities
- **Action**: Update all packages to latest secure versions
- **Method**: Run `safety check` and `pip-audit` to identify vulnerabilities, then update packages

#### Temporary: Pillow CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9)
- **Finding**: ImageMath integer divide/modulo overflow (`INT32_MIN` / `-1`) on mode-`I` images; availability crash only.
- **Why not upgrade**: PyPI latest is still `13.0.0`. Upstream fix is unreleased (`f1d7ae17507a`, reports `13.1.0.dev0`). Pinning that git build is rejected; downgrading to `12.3.0` reintroduces older advisories.
- **Why ignore is acceptable**: This repo never imports `ImageMath` (legacy detectors use `PIL.Image` open/convert/fromarray only). `pip-audit` in `ci.yml` / `security.yml` ignores **only** `CVE-2026-137940`, and **only** while PyPI latest remains `13.0.0`, so any other finding still fails the gate.
- **Remove when**: A Pillow release newer than `13.0.0` is on PyPI; the CI ignore drops automatically — confirm audit is clean, then delete the temporary comments.

### 2. License Compliance
- **Action**: Ensure all dependencies have compatible licenses
- **Method**: Use `pip-licenses` to check and document all licenses

### 3. CodeQL High Severity Issues
- **Action**: Fix actual security vulnerabilities in code
- **Issues to address**:
  - Weak password hashing (SHA-256) → Fixed with bcrypt
  - Unused variables → Fixed by proper usage
  - Potential SQL injection → Using SQLAlchemy ORM (parameterized queries)
  - SSL verification disabled → Need to check and fix

### 4. CodeQL Actions Deprecation
- **Action**: Update from v2 to v3
- **Status**: ✅ Updated

## Next Steps

1. Update packages based on safety/pip-audit results
2. Fix any remaining CodeQL alerts
3. Ensure license compliance
4. Test all fixes

