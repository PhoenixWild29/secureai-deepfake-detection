# UAT Quick Start Guide
## SecureAI DeepFake Detection System

### 🚀 Getting Started with UAT

A sample UAT tree is checked in under `archive/uat_environment/`. The startup and runner scripts expect that tree at `./uat_environment` and expect `main.py` in the current working directory, so run UAT from the **repository root** after placing the sample (or a freshly generated copy) there.

---

## ✅ What's Already Set Up

The archived UAT environment includes:

- ✅ **Complete directory structure** (`archive/uat_environment/`)
- ✅ **Persona configurations** for all three target users
- ✅ **Test scenarios** with realistic test cases
- ✅ **Sample test data** with metadata
- **Automated test runner** (`scripts/utilities/uat_test_runner.py`); on a current checkout it aborts at the legacy `main.py` health check and does not finish persona tests
- **Monitoring and logging** capabilities in the archived tree; the current health-check abort happens before persona logs are written
- **Report generation** and results tracking; result files are not produced while the health check aborts

---

## 🎯 Quick Start (3 Steps)

Stay in the repository root for every command below. The runner still launches `python main.py --mode=test --action=health` from that directory; on a current checkout that health check fails because `main.py` imports `video_processing` from `archive/video_processing/`.

### Step 1: Place the UAT environment at the repository root
```bash
# From the repository root — inspect the archived sample
ls archive/uat_environment/

# Put a working copy at ./uat_environment (start_uat.py looks for this path)
cp -a archive/uat_environment ./uat_environment
ls uat_environment/
```

You should see:
- `config/` - Configuration files
- `test_data/` - Test scenarios and metadata
- `start_uat.py` - Quick start script

To generate a fresh tree instead of copying the archive:

```bash
python scripts/utilities/uat_setup.py
ls uat_environment/
```

### Step 2: Start UAT Testing
```bash
# Repository root; runner must be importable
PYTHONPATH=scripts/utilities python uat_environment/start_uat.py
```

What this command actually does on a current checkout:
- Loads `./uat_environment` config and imports `uat_test_runner`
- Runs the legacy health check (`python main.py --mode=test --action=health`)
- Aborts with `ModuleNotFoundError: No module named 'video_processing'` before persona tests, reports, or pass/fail recommendations

For product readiness, use the rebuild API instead: `curl http://localhost:8000/health`.

### Step 3: Review Results
If the harness ever gets past the health check, look for:
- `uat_environment/results/` - Detailed results for each persona
- `uat_environment/logs/` - Execution logs
- Console output - Summary and recommendations

On a current checkout the start command stops at the health-check failure above, so those result directories are not produced.

---

## 👥 Target Personas

These persona definitions are in the archived UAT tree. The automated start command does not reach them on a current checkout.

### 🔒 Security Professionals
- **Focus**: Threat detection, incident response, forensic analysis
- **Key Tests**: Executive impersonation, zero-day attacks, multi-vector campaigns
- **Success Criteria**: 95%+ accuracy, <2% false positives

### 📋 Compliance Officers
- **Focus**: Regulatory compliance, audit trails, documentation
- **Key Tests**: GDPR, SOX, HIPAA compliance validation
- **Success Criteria**: 100% audit trail coverage, regulatory compliance

### 👥 Content Moderators
- **Focus**: Content review, policy enforcement, user safety
- **Key Tests**: Misinformation detection, harmful content, bulk operations
- **Success Criteria**: <30 second processing, 90%+ confidence accuracy

---

## 📊 Expected UAT Timeline

| Phase | Duration | Activities |
|-------|----------|------------|
| **Setup** | 30 minutes | Environment validation, system health checks |
| **Security Testing** | 4-6 hours | Threat detection, incident response scenarios |
| **Compliance Testing** | 3-4 hours | Regulatory compliance validation |
| **Moderation Testing** | 3-4 hours | Content policy enforcement, bulk operations |
| **Analysis** | 1 hour | Results compilation, report generation |

**Total Time**: 8-12 hours if a manual UAT is run. The archived start command does not complete that timeline on a current checkout.

---

## 🔧 Customization Options

### Modify Test Scenarios
Edit: `uat_environment/test_data/scenarios/test_scenarios.json`
- Add new test cases
- Modify success criteria
- Adjust test parameters

### Update Persona Configurations
Edit: `uat_environment/config/personas/*_config.json`
- Change success thresholds
- Modify test requirements
- Update evaluation criteria

### Customize Performance Requirements
Edit: `uat_environment/config/uat_config.json`
- Adjust performance thresholds
- Modify monitoring settings
- Update environment parameters

---

## 📈 Success Metrics

### Overall Acceptance Criteria
- **Overall Score**: ≥85% required for approval
- **Critical Failures**: 0 tolerance for system crashes or data breaches
- **Performance**: Must meet persona-specific requirements
- **Compliance**: 100% regulatory requirement satisfaction

### Persona-Specific Requirements
- **Security Professionals**: 90%+ overall score, <2% false positives
- **Compliance Officers**: 95%+ overall score, 100% compliance
- **Content Moderators**: 85%+ overall score, <30s processing time

---

## 🚨 Troubleshooting

### Common Issues

**Issue**: "UAT environment not found"
**Solution**: From the repository root, copy or generate `./uat_environment` (`cp -a archive/uat_environment ./uat_environment` or `python scripts/utilities/uat_setup.py`). Keep the working directory at the repo root.

**Issue**: "Cannot import UAT test runner"
**Solution**: Set `PYTHONPATH=scripts/utilities` so `uat_test_runner.py` is importable.

**Issue**: Health check cannot find `main.py`
**Solution**: Run the commands from the repository root so `main.py` is on the working-directory path.

**Issue**: Health check finds `main.py` but fails with `No module named 'video_processing'`
**Solution**: Legacy `main.py` imports `video_processing` from `archive/video_processing/`, which is not on the default path. The archived UAT harness still calls that health check. For product readiness, use the rebuild API instead: `curl http://localhost:8000/health`.

**Issue**: "Configuration file missing"
**Solution**: Check that `uat_environment/config/uat_config.json` exists at the repository root.

**Issue**: "System health validation failed" / "UAT Execution Failed"
**Solution**: The legacy runner calls `python main.py --mode=test --action=health`. `main.py` imports `video_processing`, and that package is archived at `archive/video_processing/`, not on the import path. The legacy UAT runner cannot complete on the current tree. For the rebuild API, use `curl http://localhost:8000/health`.

**Issue**: "Low test scores"
**Solution**: Review test scenarios and adjust success criteria if appropriate

### Getting Help

1. **Check Logs**: Review `uat_environment/logs/` for detailed error information (if the harness got past startup)
2. **Validate System**: Prefer `curl http://localhost:8000/health` for the rebuild API; do not expect legacy `main.py --mode=test --action=health` to pass
3. **Review Configuration**: Ensure all config files are properly formatted
4. **Contact Support**: Use the support documentation in the main UAT framework

---

## 📋 Pre-UAT Checklist

Before starting UAT, ensure:

- [ ] System is running and accessible
- [ ] All dependencies are installed (`pip install -r requirements.txt`)
- [ ] Test environment is isolated from production
- [ ] UAT team is assembled and trained
- [ ] Test data is available (sample data provided)
- [ ] Monitoring is enabled
- [ ] Backup procedures are in place

---

## 🎉 Ready to Start!

From the repository root:

```bash
cp -a archive/uat_environment ./uat_environment
PYTHONPATH=scripts/utilities python uat_environment/start_uat.py
```

That start command imports the runner, then fails the legacy health check with `No module named 'video_processing'`. It does not run persona tests or write comprehensive validation results on a current checkout. Use `curl http://localhost:8000/health` for rebuild readiness.

**Good luck with your User Acceptance Testing! 🚀**

---

*For detailed information, refer to the complete UAT documentation in the main UAT framework files.*
