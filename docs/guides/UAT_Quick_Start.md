# UAT Quick Start Guide
## SecureAI DeepFake Detection System

### 🚀 Getting Started with UAT

The UAT environment has been set up and is ready for testing! Here's how to get started quickly.

---

## ✅ What's Already Set Up

Your UAT environment includes:

- ✅ **Archived directory structure** (`archive/uat_environment/`)
- ✅ **Persona configurations** for all three target users
- ✅ **Test scenarios** with realistic test cases
- ✅ **Sample test data** with metadata
- ✅ **Automated test runner** for comprehensive testing
- ✅ **Monitoring and logging** capabilities
- ✅ **Report generation** and results tracking

---

## 🎯 Quick Start (3 Steps)

### Step 1: Verify Setup
```bash
# The checked-in UAT harness is archived. start_uat.py looks for ./uat_environment
# relative to the current working directory, so run from archive/.
ls archive/uat_environment/
```

You should see:
- `config/` - Configuration files
- `test_data/` - Test scenarios and metadata
- `start_uat.py` - Quick start script

A fresh local harness can also be created with `python scripts/utilities/uat_setup.py`, which writes `./uat_environment/` in the current directory.

### Step 2: Start UAT Testing
```bash
# start_uat.py expects cwd to contain ./uat_environment
cd archive
python uat_environment/start_uat.py
```

This will:
- ✅ Validate system health
- ✅ Execute tests for all personas
- ✅ Generate comprehensive reports
- ✅ Provide pass/fail recommendations

### Step 3: Review Results
After execution from `archive/`, check:
- `archive/uat_environment/results/` - Detailed results for each persona
- `archive/uat_environment/logs/` - Execution logs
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
Edit: `archive/uat_environment/test_data/scenarios/test_scenarios.json`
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
**Solution**: Run from `archive/` so `./uat_environment` resolves, or create a local harness with `python scripts/utilities/uat_setup.py`

**Issue**: "Configuration file missing"
**Solution**: Check that `archive/uat_environment/config/uat_config.json` (or a local `uat_environment/config/uat_config.json`) exists

**Issue**: "Test execution fails"
**Solution**: `python main.py --mode=test --action=health` does not start from the repository root. `main.py` imports `video_processing`, and that package is archived at `archive/video_processing/`, not on the import path. For the rebuild API, use `curl http://localhost:8000/health`.

**Issue**: "Low test scores"
**Solution**: Review test scenarios and adjust success criteria if appropriate

### Getting Help

1. **Check Logs**: Review `archive/uat_environment/logs/` for detailed error information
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

Your UAT environment is fully configured and ready for testing. Simply run:

```bash
cd archive
python uat_environment/start_uat.py
```

This will execute the complete UAT process across all personas and provide comprehensive results for your system validation.

**Good luck with your User Acceptance Testing! 🚀**

---

*For detailed information, refer to the complete UAT documentation in the main UAT framework files.*
