# Morpheus + Federated Learning Hybrid Design for SecureAI DeepFake Detection

> **Product note:** SecureAI AI inference is CPU-only. A GPU is **not required** for this product. The supported path uses CPU detectors (`DETECTOR_MODE=cpu|stub`) and enhanced rule-based monitoring without Morpheus or a GPU.

> **Repository note:** This document is a **design sketch only**. None of the Morpheus/FL directories or files named below (`triton_model_repository/`, `federated/`, `morpheus_ext/`, `helm/`, `infra/`, `scripts/synthetic_logs.py`, Grafana JSON dashboards) exist in this repository. Do not treat the lists as checked-in code.

## Overview

Optional design ideas for anomaly detection using NVIDIA Morpheus with a federated learning (FL) coordinator:

* **Optional Morpheus streaming path:** A third-party Morpheus evaluation may use GPU hosts. SecureAI product inference does not.
* **Digital Fingerprinting:** Unsupervised anomaly detection that learns per-entity baselines and flags deviations.
* **Federated Learning:** A Flower-based coordinator that aggregates model deltas without sharing raw data.

## Proposed architecture (not implemented in this repo)

1. **Edge pipeline**
   * Collect logs/netflow/auth events into Kafka.
   * A Morpheus pipeline featurizes events and scores anomalies via Triton models.
   * Local mini-batch training refreshes per-identity baselines; updates go to an FL coordinator.

2. **Federated coordinator**
   * Flower server/client processes with FedMedian aggregation and Prometheus metrics.
   * Container and Kubernetes packaging would be separate from the SecureAI product tree.

3. **Core/SOC**
   * Triton serving and cross-site correlation would be part of that optional stack, not SecureAI CPU detection.

## Proposed layouts (out of tree)

If this design were implemented elsewhere, a typical layout might include:

* A Triton model repository (encoder / autoencoder / post-process / ensemble)
* Flower `server.py` / `client.py` plus container and K8s manifests
* A small featurizer module and synthetic log generator for smoke tests
* Optional Helm charts and Terraform for clusters

**This repository does not contain** `triton_model_repository/`, `federated/`, `morpheus_ext/`, `helm/`, or `infra/`.

## What this repository actually ships

* Root `docker-compose.yml` runs the legacy SecureAI app and nginx — not Redpanda, Triton, Morpheus, FL, Prometheus, or Grafana for this design.
* Local rebuild dependencies: `deploy/local/docker-compose.yml` (Postgres/Redis/optional MinIO).
* API/worker images: `apps/api/Dockerfile`, `apps/worker/Dockerfile`.
* Deploy notes: `deploy/railway/README.md`, `deploy/vercel/README.md`.
* Enhanced CPU monitoring fallback lives in `ai_model/morpheus_security.py` (rule-based; Morpheus itself is optional and not required).

## CI/CD

GitHub Actions in `.github/workflows/` run rebuild and legacy CI. They do **not** deploy Helm releases for a Morpheus/FL stack via OIDC.

---

This sketch is for future exploration only. SecureAI detection and monitoring remain CPU-only with no GPU required.
