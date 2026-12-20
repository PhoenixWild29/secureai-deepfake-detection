# Morpheus Security Monitoring Setup Guide

## Current Status

Your application shows: `⚠️ Morpheus not available, using rule-based monitoring`

This is **normal** - the app works with enhanced rule-based monitoring as a fallback.

**SecureAI does not require a GPU.** Product AI inference and security monitoring run on CPU. An NVIDIA GPU is not required for this product.

## What is NVIDIA Morpheus?

NVIDIA Morpheus is a third-party cybersecurity AI framework. It is **not required** for SecureAI. The product ships with enhanced rule-based monitoring that runs on CPU without Morpheus or a GPU.

## Option 1: Enhanced Rule-Based Monitoring (Current - Recommended)

The application uses **Enhanced Rule-Based Monitoring** which provides:
- ✅ Statistical anomaly detection
- ✅ Pattern recognition
- ✅ Multi-feature correlation
- ✅ Temporal analysis
- ✅ Adaptive thresholds
- ✅ Works on CPU with no GPU required

**This is already active and working!** The warning message is informational.

## Option 2: Install NVIDIA Morpheus (Optional / Not Required)

Installing NVIDIA Morpheus is an optional third-party path outside SecureAI's CPU product. SecureAI AI inference does **not** require Morpheus or an NVIDIA GPU. Skip this section unless you are intentionally evaluating that external framework on your own hardware.

If you still choose to install Morpheus separately, that third-party project typically expects GPU-capable hosts, CUDA tooling, Docker or Conda, and optionally Triton. Those are Morpheus's own prerequisites—not SecureAI product requirements.

### Installation Steps (third-party only)

#### Method 1: Docker

```bash
# Pull Morpheus Docker image
docker pull nvcr.io/nvidia/morpheus/morpheus:latest

# Run Morpheus container (third-party image; not used by SecureAI CPU path)
docker run -it --rm \
  -v $(pwd):/workspace \
  nvcr.io/nvidia/morpheus/morpheus:latest
```

#### Method 2: Conda

```bash
# Create conda environment
conda create -n morpheus python=3.10
conda activate morpheus

# Install Morpheus
conda install -c conda-forge -c rapidsai -c nvidia morpheus
```

#### Method 3: From Source

```bash
# Clone Morpheus repository
git clone https://github.com/NVIDIA/Morpheus.git
cd Morpheus

# Install dependencies
pip install -r requirements.txt

# Build and install
python setup.py install
```

### Configure Environment

After a separate Morpheus install (optional only):

```bash
# In your .env file or environment
MORPHEUS_AVAILABLE=true
```

### Verify Installation

```python
# Test import
python -c "import morpheus; print('Morpheus installed successfully')"
```

## Option 3: Enable Enhanced Monitoring (Already Active)

The enhanced monitoring is **already enabled** by default. It provides Morpheus-like functionality on CPU without requiring a GPU.

To verify it's working:

```bash
# Check logs
docker logs secureai-backend | grep -i "monitoring\|morpheus"
```

You should see:
- `✅ Enhanced rule-based security monitoring initialized (Morpheus-like)`

## Current Implementation

The application uses:

1. **Enhanced Anomaly Detection:**
   - Statistical analysis with adaptive thresholds
   - Pattern recognition
   - Multi-feature correlation

2. **Threat Pattern Matching:**
   - Suspicious pattern detection
   - Behavioral analysis
   - Confidence scoring

3. **Real-time Monitoring:**
   - Continuous threat scanning
   - Queue-based threat processing
   - Alert generation

## Recommendation

**Use Enhanced Rule-Based Monitoring.** It is the supported SecureAI path and provides:
- ✅ No GPU required
- ✅ Lower infrastructure costs
- ✅ Good performance on CPU
- ✅ Morpheus-like capabilities without Morpheus

Do **not** install Morpheus for SecureAI product AI inference. A GPU is not required.

## Troubleshooting

### "Morpheus not available" Warning

This is **normal** and expected if:
- Morpheus is not installed
- Running in the supported CPU-only environment

The app will automatically use enhanced monitoring. No GPU is required.

### Enable Enhanced Monitoring Explicitly

Add to `.env`:
```env
ENABLE_ENHANCED_MONITORING=true
```

### Check Monitoring Status

```bash
# Check if monitoring is active
docker exec secureai-backend python -c "
from ai_model.morpheus_security import get_security_status
import json
print(json.dumps(get_security_status(), indent=2))
"
```

## Summary

- ✅ **Enhanced monitoring is active** - provides Morpheus-like functionality on CPU
- ✅ **No GPU required** - SecureAI product AI inference and monitoring are CPU-only
- ✅ **No action needed** - the app works with enhanced monitoring
- ⚠️ **Warning is informational** - doesn't affect functionality
- 🚫 **Do not treat Morpheus/GPU as a product requirement**

Your security monitoring is working! The warning just indicates that the full NVIDIA Morpheus framework isn't installed, but the enhanced fallback provides similar capabilities on CPU.
