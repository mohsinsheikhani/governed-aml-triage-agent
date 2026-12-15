#!/usr/bin/env bash
# Package the export Lambda: handler + pg8000 (pure Python) + the RDS CA bundle.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf build && mkdir -p build/lambda
uv pip install --quiet --target build/lambda --python-version 3.13 --only-binary :all: pg8000
cp lambda/handler.py build/lambda/
curl -fsS -o build/lambda/rds-ca.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
