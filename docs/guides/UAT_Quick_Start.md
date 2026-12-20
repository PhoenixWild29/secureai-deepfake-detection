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
- ✅ **Automated test runner** for comprehensive testing (`scripts/utilities/uat_test_runner.py`)
- ✅ **Monitoring and logging** capabilities
- ✅ **Report generation** and results tracking

---

## 🎯 Quick Start (3 Steps)

Stay in the repository root for every command below so the runner can launch `python main.py --mode=test --action=health` from that directory.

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

These commands load the archived config and import `uat_test_runner`. The legacy runner then stops: it launches `python main.py --mode=test --action=health`, and `main.py` imports `video_processing`, which is checked in only at `archive/video_processing/`. The legacy UAT runner cannot complete on the current tree. For the rebuild API, use `curl http://localhost:8000/health`.

### Step 3: Review Results
After execution, check:
- `uat_environment/results/` - Detailed results for each persona
- `uat_environment/logs/` - Execution logs
- Console output - Summary and recommendations

---

## 👥 Target Personas Ready for Testing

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

**Total Time**: 8-12 hours for complete UAT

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

**Issue**: "Configuration file missing"
**Solution**: Check that `uat_environment/config/uat_config.json` exists at the repository root.

**Issue**: "System health validation failed" / "UAT Execution Failed"
**Solution**: The legacy runner calls `python main.py --mode=test --action=health`. `main.py` imports `video_processing`, and that package is archived at `archive/video_processing/`, not on the import path. The legacy UAT runner cannot complete on the current tree. For the rebuild API, use `curl http://localhost:8000/health`.

**Issue**: "Low test scores"
**Solution**: Review test scenarios and adjust success criteria if appropriate

### Getting Help

1. **Check Logs**: Review `uat_environment/logs/` for detailed error information
2. **Validate System**: Run health checks before UAT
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

Those commands place the harness and import the runner. The legacy UAT process cannot complete on the current tree because the health check cannot import `video_processing`.

**Good luck with your User Acceptance Testing! 🚀**

---

*For detailed information, refer to the complete UAT documentation in the main UAT framework files.*
