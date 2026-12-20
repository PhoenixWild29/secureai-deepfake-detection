# UAT Quick Start Guide
## SecureAI DeepFake Detection System

### 🚀 Getting Started with UAT

A sample UAT environment is checked in under `archive/uat_environment/`. You can use that archive in place, or generate a fresh `uat_environment/` at the repository root with the setup script.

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

### Step 1: Verify Setup
```bash
# From the repository root — check the archived sample
ls archive/uat_environment/
```

You should see:
- `config/` - Configuration files
- `test_data/` - Test scenarios and metadata
- `start_uat.py` - Quick start script

`start_uat.py` looks for a directory named `uat_environment` in the **current working directory**. Use the archived tree from `archive/`, or create a root-level copy first:

```bash
# Optional: generate ./uat_environment at the repository root
PYTHONPATH=. python scripts/utilities/uat_setup.py
ls uat_environment/
```

### Step 2: Start UAT Testing
```bash
# Run against the archived sample (cwd must be archive/)
cd archive
PYTHONPATH=../scripts/utilities python uat_environment/start_uat.py
```

Or, after `uat_setup.py` created `./uat_environment` at the repo root:

```bash
# From the repository root
PYTHONPATH=scripts/utilities python archive/uat_environment/start_uat.py
```

This will:
- ✅ Validate system health
- ✅ Execute tests for all personas
- ✅ Generate comprehensive reports
- ✅ Provide pass/fail recommendations

### Step 3: Review Results
After execution, check:
- `uat_environment/results/` (or `archive/uat_environment/results/` if you stayed in the archive) - Detailed results for each persona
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
Edit: `archive/uat_environment/test_data/scenarios/test_scenarios.json` (or `uat_environment/...` after setup)
- Add new test cases
- Modify success criteria
- Adjust test parameters

### Update Persona Configurations
Edit: `archive/uat_environment/config/personas/*_config.json`
- Change success thresholds
- Modify test requirements
- Update evaluation criteria

### Customize Performance Requirements
Edit: `archive/uat_environment/config/uat_config.json`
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
**Solution**: `start_uat.py` expects `./uat_environment` relative to your cwd. Either `cd archive` before running, or run `PYTHONPATH=. python scripts/utilities/uat_setup.py` from the repo root first.

**Issue**: "Cannot import UAT test runner"
**Solution**: Set `PYTHONPATH` so `scripts/utilities/uat_test_runner.py` is importable (see Step 2).

**Issue**: "Configuration file missing"
**Solution**: Check that `uat_environment/config/uat_config.json` exists in your cwd's `uat_environment/` (or under `archive/uat_environment/` when using the sample).

**Issue**: "Test execution fails"
**Solution**: Verify system health with `python main.py --mode=test --action=health`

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

Your UAT sample is under `archive/uat_environment/`. From the repository root:

```bash
cd archive
PYTHONPATH=../scripts/utilities python uat_environment/start_uat.py
```

This will execute the complete UAT process across all personas and provide comprehensive results for your system validation.

**Good luck with your User Acceptance Testing! 🚀**

---

*For detailed information, refer to the complete UAT documentation in the main UAT framework files.*
