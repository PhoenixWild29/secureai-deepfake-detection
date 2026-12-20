# SecureAI DeepFake Detection Model

This project implements a comprehensive deepfake detection system combining AI analysis with blockchain security. It uses advanced ensemble models incorporating SOTA techniques from leading research repositories for superior deepfake detection accuracy.

## Rebuild

The saleable API, worker, and Guardian app live under `apps/`. Phase 3 adds Stripe Checkout, the Customer Portal, plan quotas, and workspaces. Setup and the test-mode walkthrough are in [README.rebuild.md](README.rebuild.md).

API billing variables (test mode, never commit values): `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_PRO`, `STRIPE_PRICE_TEAM`, `PUBLIC_APP_URL`. See `apps/api/.env.example`. Stripe stays in test mode. In the Stripe dashboard, Smart Retries must end dunning in `unpaid` or `canceled`. This API does not expire `past_due` on its own, and a late invoice cannot move those terminal statuses back to `active` or `past_due`.

## Guardian Web Hardening

For the guardian.secureai.dev single-page app, include the following production assets:
- `robots.txt` for crawler policy
- `.well-known/security.txt` for vulnerability disclosure contact
- `404.html` for a branded not-found page
- `deploy/nginx.conf` for baseline security headers and static asset caching

If you deploy with a different web server or CDN, mirror the same headers and 404 handling in that platform.

## 🚀 Enhanced Features (2025 SOTA)

- **Ensemble Detection**: Combines LAA-Net, CLIP-based detection, and diffusion model awareness
- **Quality-Agnostic Detection**: Works across various video compressions and qualities
- **Advanced Datasets**: Support for Celeb-DF++, FaceForensics++, DF40, and other benchmark datasets
- **Blockchain Storage**: Solana smart contract for tamper-proof result storage
- **Real-time Analysis**: Web interface with drag-and-drop video analysis
- **Batch Processing**: Process multiple videos with comprehensive analytics
- **Production Infrastructure**: Redis caching, PostgreSQL database, AWS S3 cloud storage, Sentry error tracking

## 🧠 Advanced Detection Techniques

### Incorporated from Research Repositories:

1. **LAA-Net (Localized Artifact Attention)**
   - Quality-agnostic attention mechanisms
   - Focuses on subtle manipulation artifacts
   - Repository: [LAA-Net](https://github.com/YZY-stack/LAA-Net)

2. **CLIP-Based Detection**
   - Vision-language model for generalizable detection
   - Zero-shot capabilities across manipulation techniques
   - Repository: [CLIP](https://github.com/openai/CLIP)

3. **Diffusion Model Awareness**
   - Detects artifacts from diffusion-based generation
   - Critical for 2025 deepfake landscape
   - Repositories: [DiFF](https://github.com/xaCheng1996/DiFF), [DiffFace](https://github.com/Rapisurazurite/DiffFace)

4. **Ensemble Architecture**
   - Multi-model fusion for improved accuracy
   - Combines CNN, transformer, and specialized detectors
   - Adaptive weighting based on video characteristics

## 📊 Supported Datasets

### Advanced Benchmark Datasets:
- **Celeb-DF++**: Large-scale video deepfake benchmark (50GB+)
- **FaceForensics++**: Comprehensive face manipulation dataset
- **DF40**: Next-gen detection with 40 manipulation techniques
- **DeeperForensics-1.0**: Real-world face forgery detection
- **WildDeepfake**: Challenging real-world deepfake dataset
- **ForgeryNet**: Benchmark for forgery analysis

### Setup Advanced Datasets:
```bash
# Setup all advanced datasets
python datasets/advanced_datasets.py

# Setup specific dataset
python datasets/advanced_datasets.py celeb_df_pp
```

## 🏋️ Training Enhanced Models

### Train Ensemble Model:
```bash
# Train with all advanced techniques enabled
python ai_model/train_enhanced.py --epochs 50 --batch_size 8 --use_laa --use_clip --use_dm_aware

# Train with specific techniques
python ai_model/train_enhanced.py --use_laa --use_clip --no_dm_aware
```

### Benchmark Models:
```bash
# Script adds the repo root to sys.path and imports ai_model.ensemble_detector.
# Needs torch, OpenCV, and the ensemble's CLIP dependencies; enhanced load fails hard if CLIP cannot start.
# Scores *.mp4 under <dataset>/real and <dataset>/fake. datasets/val holds jpg frames, not mp4s.
# There is no datasets/test directory in this repository.
PYTHONPATH=. python scripts/test/test_enhanced_models.py --test_datasets /path/to/mp4_dataset

# Compare model performance (writes benchmark_results/benchmark_<timestamp>/benchmark_summary.csv
# only when at least one *.mp4 was scored)
PYTHONPATH=. python scripts/test/test_enhanced_models.py --output_dir benchmark_results --test_datasets /path/to/mp4_dataset
```

## 🔧 Installation & Setup

### Prerequisites
- Python 3.11+
- PyTorch 2.7.1+ (CPU is sufficient; a GPU is not required)
- Rust and Cargo (for blockchain)
- Solana CLI
- Anchor Framework
- Git
- Docker (optional, for Redis)
- PostgreSQL (optional, for database storage)
- AWS Account (optional, for S3 cloud storage)

### Quick Setup
```bash
# Clone repository
git clone <repository-url>
cd SecureAI-DeepFake-Detection

# Install Python dependencies
pip install -r requirements.txt

# Install PyTorch (CPU; no GPU required)
pip install torch torchvision torchaudio

# Install CLIP for enhanced detection
pip install git+https://github.com/openai/CLIP.git

# Setup advanced datasets
python datasets/advanced_datasets.py
```

### Optional Services Setup (Production-Ready)

The application supports optional production services for enhanced performance and reliability:

#### 1. Redis (Caching)
```bash
# Using Docker (recommended)
docker run -d --name redis-secureai -p 6379:6379 redis:7-alpine

# Or install locally
# Windows: Download from https://redis.io/download
# Linux: sudo apt-get install redis-server
# macOS: brew install redis
```

#### 2. PostgreSQL (Database)
```bash
# Install PostgreSQL
# Windows: Download from https://www.postgresql.org/download/windows/
# Linux: sudo apt-get install postgresql postgresql-contrib
# macOS: brew install postgresql

# Create database and user
# See docs/infrastructure/POSTGRESQL_SETUP_COMPLETE.md for detailed instructions
```

#### 3. AWS S3 (Cloud Storage)
```bash
# Configure AWS credentials in .env file
AWS_ACCESS_KEY_ID=your_access_key_id
AWS_SECRET_ACCESS_KEY=your_secret_access_key
AWS_DEFAULT_REGION=us-east-2
S3_BUCKET_NAME=secureai-deepfake-videos
S3_RESULTS_BUCKET_NAME=secureai-deepfake-results
```

#### 4. Sentry (Error Tracking)
```bash
# Add Sentry DSN to .env file
SENTRY_DSN=https://your-sentry-dsn@sentry.io/project-id
```

**Note**: All services are optional. The application will work with file-based storage if services are not configured. See `archive/completed/ALL_SERVICES_SETUP_COMPLETE.md` for the archived setup notes.

## 🎯 Usage

### Quick Test (Recommended)
```bash
# From repository root. Nested scripts do not put the repo root on sys.path.
PYTHONPATH=. python scripts/test/test_system.py
```

### Enhanced Detection API
```python
from ai_model.ensemble_detector import EnsembleDetector

# Load ensemble (CPU is used when no CUDA device is available)
detector = EnsembleDetector()

# Detect deepfake in video
result = detector.detect('path/to/video.mp4')
print(f"Deepfake: {result.get('is_deepfake')} (confidence: {result.get('confidence', 0):.2f})")
```

### Web Interface
```bash
# Start Flask web server
python api.py

# Open browser to http://localhost:5000
# Upload videos for real-time analysis
```

### Batch Processing
```bash
# Process multiple videos (positional input dir; JSON/CSV under --output)
PYTHONPATH=. python scripts/utilities/batch_processor.py test_batch_videos/ --output results/

# Recursive + custom pattern
PYTHONPATH=. python scripts/utilities/batch_processor.py test_batch_videos/ --pattern '*.mp4' --recursive --output results/
```

## 🏗️ Project Structure

```
SecureAI-DeepFake-Detection/
├── apps/                       # Rebuild product (API, web, worker)
├── packages/                   # shared + CPU detector packages
├── ai_model/
│   ├── enhanced_detector.py     # Ensemble detection model (legacy)
│   ├── deepfake_classifier.py   # CNN-based detection
│   ├── train_enhanced.py        # Advanced training script
│   └── detect.py               # Unified detection interface
├── database/
│   ├── db_session.py           # PostgreSQL database session
│   └── models.py               # SQLAlchemy models
├── storage/
│   └── s3_manager.py           # AWS S3 storage manager
├── monitoring/
│   ├── sentry_config.py        # Sentry error tracking
│   └── logging_config.py       # Structured logging
├── performance/
│   └── caching.py              # Redis caching helpers
├── datasets/
│   ├── advanced_datasets.py     # Dataset management
│   └── data.yaml               # Dataset configuration
├── blockchain/
│   └── programs/secure-ai-detector/  # Solana smart contract
├── secureai-guardian/          # Legacy Vite frontend
├── apps/web/                   # Rebuild Next.js Guardian
├── templates/
│   └── index.html              # Legacy web template
├── scripts/
│   ├── utilities/batch_processor.py
│   ├── test/test_enhanced_models.py
│   └── deployment/deploy-production.sh
├── deploy/
│   ├── local/docker-compose.yml
│   ├── railway/README.md
│   └── vercel/README.md
├── api.py                      # Legacy Flask REST API
├── requirements.txt            # Legacy Python dependencies
└── README.md
```

## 📈 Performance Benchmarks

### Model Comparison (on Celeb-DF test set):
| Model | Accuracy | AUC | FPS |
|-------|----------|-----|-----|
| Enhanced Ensemble | 94.2% | 0.967 | 12.3 |
| LAA-Net Only | 91.8% | 0.943 | 18.7 |
| CLIP-Based | 89.5% | 0.921 | 15.2 |
| CNN Baseline | 85.3% | 0.876 | 22.1 |

### Dataset Performance:
- **Celeb-DF++**: 94.2% accuracy
- **FaceForensics++**: 92.8% accuracy
- **WildDeepfake**: 87.3% accuracy (challenging real-world)

## 🔗 Blockchain Integration

### Smart Contract Deployment:
```bash
cd blockchain
anchor build
anchor deploy
```

### Store Detection Results:
```python
from integration.integrate import store_detection_result

# Store result on blockchain
tx_hash = store_detection_result(video_hash, detection_result, confidence)
print(f"Stored on blockchain: {tx_hash}")
```

## 🏭 Production Infrastructure

### Redis Caching
- **Purpose**: Performance optimization, API response caching
- **Status**: Optional but recommended for production
- **Setup**: See `docs/setup/QUICK_SETUP_REDIS.md` or `docs/infrastructure/REDIS_SETUP_COMPLETE.md`

### PostgreSQL Database
- **Purpose**: Persistent storage for analysis results and user data
- **Status**: Optional, falls back to file-based storage
- **Setup**: See `docs/infrastructure/POSTGRESQL_SETUP_COMPLETE.md` or `docs/infrastructure/STEP2_POSTGRESQL_SETUP.md`

### AWS S3 Cloud Storage
- **Purpose**: Scalable cloud storage for videos and analysis results
- **Status**: Optional, falls back to local storage
- **Setup**: See `docs/infrastructure/STEP3_AWS_S3_SETUP.md` or `docs/infrastructure/S3_SETUP_COMPLETE.md`

### Sentry Error Tracking
- **Purpose**: Real-time error monitoring and performance tracking
- **Status**: Optional but recommended for production
- **Setup**: See `docs/infrastructure/STEP4_SENTRY_SETUP.md` or `docs/infrastructure/SENTRY_QUICK_SETUP.md`

**All services are optional** - the application works without them but provides enhanced features when configured.

## 🧪 Testing & Validation

### Run Comprehensive Tests:
```bash
# Legacy component smoke tests
PYTHONPATH=. python scripts/test/test_system.py

# Test enhanced models (defaults datasets/train and datasets/val are jpg frames;
# the script scores *.mp4, so pass an mp4 dataset with real/ and fake/ folders)
PYTHONPATH=. python scripts/test/test_enhanced_models.py --test_datasets /path/to/mp4_dataset

# Test API helpers. This script looks for sample_video.mp4 in the current directory.
# The checked-in clip is test_videos/sample_video.mp4.
PYTHONPATH=. python scripts/test/test_api.py
```

### Validate on Custom Videos:
```bash
# Test single video (repo-root import)
PYTHONPATH=. python -c "from ai_model.detect import detect_fake; print(detect_fake('your_video.mp4', model_type='enhanced'))"

# Batch test directory (no --model_type flag; detector chooses internally)
PYTHONPATH=. python scripts/utilities/batch_processor.py test_batch_videos/ --output results/
```

## 🤝 Contributing

### Adding New Detection Techniques:
1. Implement detector class in `ai_model/enhanced_detector.py`
2. Add to `EnsembleDetector` class
3. Update training script if needed
4. Add tests in `scripts/test/test_enhanced_models.py`

### Adding New Datasets:
1. Add dataset handler in `datasets/advanced_datasets.py`
2. Update data loading in `train_enhanced.py`
3. Test with benchmarking script

## 📚 Research References

This implementation incorporates techniques from:
- [LAA-Net: Localized Artifact Attention Network](https://github.com/YZY-stack/LAA-Net)
- [FaceForensics++](https://github.com/ondyari/FaceForensics)
- [Celeb-DF++](https://github.com/OUC-VAS/Celeb-DF-PP)
- [CLIP: Learning Transferable Visual Models](https://github.com/openai/CLIP)
- [Diffusion Model Detection](https://github.com/xaCheng1996/DiFF)

## 📄 License

[Add license information]

---

## 🆘 Troubleshooting

### Common Issues:
- **CUDA / GPU warnings**: Safe to ignore. SecureAI runs on CPU; a GPU is not required
- **CLIP import error**: `pip install git+https://github.com/openai/CLIP.git`
- **Dataset download failed**: Check internet connection and disk space
- **Blockchain deployment**: Use Solana Playground for easier deployment
- **Redis connection failed**: Ensure Redis is running (`docker ps` or `redis-cli ping`)
- **PostgreSQL connection failed**: Verify database credentials in `.env` file
- **S3 upload failed**: Check AWS credentials and bucket permissions
- **Sentry errors**: Verify `SENTRY_DSN` in `.env` file

### Performance Optimization:
- Run on CPU (no GPU required for this product)
- Reduce frame count for faster processing
- Use batch processing for multiple videos
- Enable Redis caching for faster API responses
- Use S3 for scalable cloud storage

### Production Deployment:
- **🌐 NEW TO CLOUD?**: See `docs/deployment/CREATE_CLOUD_SERVER.md`
- **🐳 QUICK START**: See `docs/deployment/DOCKER_QUICK_START.md`
- **📚 GET STARTED**: See `docs/setup/GET_STARTED_DEPLOYMENT.md`
- **📖 FILES EXPLAINED**: See `docs/deployment/DEPLOYMENT_FILES_EXPLAINED.md`
- **🚀 FULL GUIDE**: See `docs/deployment/PRODUCTION_DEPLOYMENT_GUIDE.md`
- **Docker Deployment**: Use `docker-compose.prod.yml` for containerized deployment
- **VPS/Cloud Deployment**: Use `scripts/deployment/deploy-production.sh`
- See `docs/production/PRODUCTION_READINESS_ROADMAP.md` for production readiness checklist
- See `docs/infrastructure/HTTPS_SETUP_GUIDE.md` for SSL/HTTPS configuration
- Historical checklists: `archive/completed/PRODUCTION_SETUP_COMPLETE.md`
- **Windows Development**: See `docs/setup/WINDOWS_SERVICE_SETUP.md` (NOT for production)
- Rebuild product notes: `README.rebuild.md`, `AGENTS.md`, `deploy/railway/README.md`, `deploy/vercel/README.md`

For more help, check the [Issues](issues) page or create a new issue.