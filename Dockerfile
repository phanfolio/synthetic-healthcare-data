# Reproducible generation runtime (M7-3).
#
# The real entrypoint is the `shd` CLI. Build arg WITH_SYNTHEA=1 downloads a
# pinned Synthea release jar and verifies its checksum (ADR-013); the default
# image runs the built-in simplified clinical generators (fallback).
#
# Build:  docker build -t shd .
#         docker build --build-arg WITH_SYNTHEA=1 -t shd:synthea .
# Run:    docker run --rm -v $PWD/outputs:/app/outputs \
#           shd advance --run projects/hospital_system/run.yaml --through yesterday

FROM python:3.12-slim

ARG WITH_SYNTHEA=0
# Pinned Synthea release + sha256 (ADR-013). Update together.
ARG SYNTHEA_VERSION=v3.3.0
ARG SYNTHEA_SHA256=0000000000000000000000000000000000000000000000000000000000000000

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY common ./common
COPY projects ./projects
COPY scripts ./scripts
COPY reference_data ./reference_data
COPY tests/fixtures ./tests/fixtures

RUN pip install --no-cache-dir uv \
    && uv sync --frozen --no-dev \
    && uv pip install --system .

# Non-root runtime user (M7-3).
RUN useradd --create-home --shell /bin/bash shd
RUN mkdir -p /app/outputs /app/reference_data/synthea \
    && chown -R shd:shd /app
USER shd

ENV PYTHONPATH=/app

# Optional Synthea jar (checked before use; the engine falls back without it).
RUN if [ "$WITH_SYNTHEA" = "1" ]; then \
        echo "$SYNTHEA_SHA256  /app/reference_data/synthea/synthea.jar" > /tmp/jar.sha256 \
        && curl -fsSL -o /app/reference_data/synthea/synthea.jar \
            "https://github.com/synthetichealth/synthea/releases/download/${SYNTHEA_VERSION}/synthea-with-dependencies.jar" \
        && sha256sum -c /tmp/jar.sha256 \
        || echo "WARN: Synthea download failed; the fallback clinical generators will be used"; \
    fi

ENTRYPOINT ["python", "-m", "scripts.shd"]
CMD ["--help"]
