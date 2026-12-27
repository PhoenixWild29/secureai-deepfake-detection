# Legacy Flask image. Rebuild services must not build this file.
# Set the Railway Dockerfile path to apps/api/Dockerfile or apps/worker/Dockerfile.
# See deploy/railway/README.md.
#
# SecureAI DeepFake Detection - Production Dockerfile

FROM python:3.11-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND=noninteractive
# Force CPU mode (disable CUDA) for CPU-only servers
ENV CUDA_VISIBLE_DEVICES=""
ENV TF_CPP_MIN_LOG_LEVEL=3
ENV TF_FORCE_GPU_ALLOW_GROWTH=false
ENV TF_ENABLE_ONEDNN_OPTS=0
# NNPACK often fails on cloud VMs ("Unsupported hardware"); disable to avoid log spam. PyTorch uses oneDNN/default CPU.
ENV USE_NNPACK=0
# Gunicorn 26+ dropped the eventlet worker. Keep Socket.IO on gevent so it
# matches gunicorn_config.py (default worker_class=gevent). Without this,
# api.py still defaults SocketIO to eventlet.
ENV SOCKETIO_ASYNC_MODE=gevent
# Hub threadpool headroom for analysis + heartbeat OS threads (see run_blocking.py).
ENV GEVENT_THREADPOOL_SIZE=20

# Install system dependencies. apt-get upgrade pulls fixable base CVEs
# (e.g. openssl/libssl3t64 CVE-2026-107494, util-linux) from Debian security.
RUN apt-get update && apt-get upgrade -y && apt-get install -y \
    build-essential \
    libglib2.0-0 \
    libgl1 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    libgomp1 \
    libgthread-2.0-0 \
    ffmpeg \
    curl \
    libopencv-dev \
    python3-opencv \
    && rm -rf /var/lib/apt/lists/*

# Create app user
RUN useradd --create-home --shell /bin/bash app

# Set work directory
WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
# IMPORTANT: Install CPU-only PyTorch wheels to avoid pulling massive CUDA/NVIDIA packages
# (those CUDA wheels frequently cause "no space left on device" on smaller servers)
RUN pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision torchaudio && \
    pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir gunicorn gevent eventlet && \
    pip install --no-cache-dir solana solders base58 && \
    python -c "import solana; import solders; print('Solana packages verified')" || echo "Solana packages verification failed" && \
    pip install --no-cache-dir git+https://github.com/NVIDIA/aistore.git || echo "AIStore install failed (optional - will use S3/local storage)" && \
    # Re-assert after later pip installs (CVE-2025-47273). Trivy may still
    # report 70.3.0 from pip's vendored bom.cdx.json — see .trivyignore.
    pip install --no-cache-dir --upgrade "setuptools>=78.1.1" && \
    pip show setuptools

# Copy application code
COPY . .

# Stop the build when Debian's ffmpeg is older than the app accepts. An old
# cached layer is the usual cause: rebuild with --pull --no-cache.
RUN python -m utils.video_decode

# Create necessary directories with proper permissions
RUN mkdir -p uploads results logs run test_videos && \
    chmod 755 uploads results logs run test_videos && \
    chown -R app:app /app

# Switch to non-root user
USER app

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=30s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/api/health || exit 1

# Run application: wrapper filters NNPACK C++ warning from gunicorn stderr so logs stay readable
# (Pre-built PyTorch wheels often ignore USE_NNPACK=0; filtering at process level is reliable.)
CMD ["python", "run_backend.py"]