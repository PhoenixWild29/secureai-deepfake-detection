# Complete Testing and Optimization Guide

## Overview

This guide covers three main tasks:
1. **Large Dataset Testing** - Validate generalization on multiple datasets
2. **Inference Speed Optimization** - Improve CPU performance with batching and quantization
3. **Ensemble Integration** - Test CLIP + ResNet50 ensemble performance

---

## Step 1: Large Dataset Testing

### Purpose
Test ResNet50 on larger, diverse datasets to confirm it generalizes well beyond the initial 100-sample test.

### Run on Server

```bash
# Pull latest changes
git pull origin master

# Copy script to container. docker cp into an existing directory uses the source basename,
# so the file lands at /app/test_large_datasets.py (not /app/scripts/test/...).
docker cp scripts/test/test_large_datasets.py secureai-backend:/app/

# Run the freshly copied file
docker exec secureai-backend python /app/test_large_datasets.py
```

### What It Does
- Finds available test datasets (unified_deepfake, celeb_df_pp, etc.)
- Tests ResNet50 on each dataset
- Calculates accuracy, precision, recall, F1, AUC-ROC
- Generates report: `large_dataset_test_results.json`

### Expected Results
- **Good**: Accuracy >85% across multiple datasets
- **Excellent**: Accuracy >90% with consistent performance
- **Concern**: Accuracy varies significantly between datasets (overfitting)

---

## Step 2: Inference Speed Optimization

### Purpose
Optimize inference speed on CPU using batch processing, quantization, and TorchScript. A GPU is not required.

### Run on Server

```bash
# Copy script to container (basename lands at /app/optimize_inference_speed.py)
docker cp scripts/utilities/optimize_inference_speed.py secureai-backend:/app/

# Run the freshly copied file
docker exec secureai-backend python /app/optimize_inference_speed.py
```

### What It Tests
1. **Baseline Performance**: Current single-image inference speed
2. **Batch Processing**: Tests batch sizes 1, 4, 8, 16, 32
3. **Quantization**: Dynamic INT8 quantization (CPU only)
4. **TorchScript**: JIT compilation for faster inference

### Expected Improvements
- **Batch Processing**: 2-5x speedup (process multiple images together)
- **Quantization**: 2-4x speedup on CPU, smaller model size
- **TorchScript**: 10-30% speedup
- **CPU-only**: SecureAI does not require a GPU for inference

### Output
- Report: `inference_optimization_report.json`
- Recommendations for best optimization strategy

---

## Step 3: Ensemble Integration Testing

### Purpose
Test the new CLIP + ResNet50 ensemble and compare against individual models.

### What Was Integrated
- **New File**: `ai_model/ensemble_detector.py`
  - Combines CLIP + ResNet50 + LAA-Net (when available)
  - Adaptive weighting based on model confidence
  - Better accuracy than individual models

- **Updated**: `ai_model/detect.py`
  - Added `model_type='ensemble'` option
  - Uses full ensemble (CLIP + ResNet50 + LAA-Net)

### Test Ensemble

```bash
# Test ensemble on a video
docker exec secureai-backend python -c "
from ai_model.detect import detect_fake
result = detect_fake('uploads/test_video.mp4', model_type='ensemble')
print(result)
"
```

### Compare Models

```bash
# Copy comparison script (basename lands at /app/test_ensemble_performance.py)
docker cp scripts/test/test_ensemble_performance.py secureai-backend:/app/

# Run comparison (requires test videos)
docker exec secureai-backend python /app/test_ensemble_performance.py
```

### Expected Results
- **Ensemble** should outperform individual models
- **Accuracy**: Ensemble > ResNet > CLIP (typically)
- **Confidence**: Ensemble provides higher confidence scores

---

## Quick Start: Run All Tests

### On Your Server

```bash
# 1. Pull latest code
cd ~/secureai-deepfake-detection
git pull origin master

# 2. Copy all scripts to container (docker cp uses each source basename under /app/)
docker cp scripts/test/test_large_datasets.py secureai-backend:/app/
docker cp scripts/utilities/optimize_inference_speed.py secureai-backend:/app/
docker cp scripts/test/test_ensemble_performance.py secureai-backend:/app/

# 3. Run the freshly copied files
echo "=== Large Dataset Testing ==="
docker exec secureai-backend python /app/test_large_datasets.py

echo "=== Inference Optimization ==="
docker exec secureai-backend python /app/optimize_inference_speed.py

echo "=== Ensemble Testing ==="
docker exec secureai-backend python /app/test_ensemble_performance.py
```

---

## Understanding Results

### Large Dataset Test Results

**Good Generalization:**
- Accuracy >85% across all datasets
- Consistent performance (low variance)
- Low false positive/negative rates

**Overfitting Indicators:**
- High accuracy on one dataset, low on others
- Significant variance between datasets
- **Action**: Need more diverse training data

### Optimization Results

**Best Strategy:**
- **CPU (supported)**: Use quantization + batch processing (2-5x speedup)
- **Production**: Use TorchScript for consistent performance
- A GPU is not required for SecureAI inference

### Ensemble Results

**Expected Improvements:**
- Ensemble accuracy > individual model accuracy
- Higher confidence on correct predictions
- Lower false positive rate

---

## Next Steps After Testing

1. **If Generalization is Good** (accuracy >85% across datasets):
   - ✅ Model is production-ready
   - Consider fine-tuning on specific use cases

2. **If Optimization Shows Significant Speedup**:
   - Implement batch processing in production API
   - Apply quantization for CPU deployments (GPU not required)

3. **If Ensemble Outperforms Individual Models**:
   - Update API to use `model_type='ensemble'` by default
   - Monitor ensemble performance in production
   - Consider adding more models to ensemble

---

## Troubleshooting

### "No test datasets found"
- Download test datasets to `datasets/` directory
- Or use existing `datasets/train/` and `datasets/val/`

### Slow inference / memory pressure
- Reduce batch size in optimization script
- Stay on CPU (product path); a GPU is not required

### "Model file not found"
- Ensure ResNet50 model is in `ai_model/resnet_resnet50_final.pth`
- Check file permissions

### "Import errors"
- Ensure all dependencies installed: `pip install -r requirements.txt`
- Check Python path includes `ai_model/` directory

---

## Files Created

1. **scripts/test/test_large_datasets.py** - Large dataset generalization testing
2. **scripts/utilities/optimize_inference_speed.py** - Inference speed optimization
3. **ai_model/ensemble_detector.py** - CLIP + ResNet50 ensemble
4. **scripts/test/test_ensemble_performance.py** - Ensemble vs individual comparison

All scripts generate JSON reports with detailed metrics.

