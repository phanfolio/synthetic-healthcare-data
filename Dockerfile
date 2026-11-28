# Reproducible generation runtime (skeleton — finalized in Phase 1).
#
# Intended: bundle the Python engine with Synthea (Java 17+) so clinical
# record generation is reproducible across environments.
#
# TODO(Phase 1): add Synthea JAR + modules, wire an entrypoint, pin versions.

FROM eclipse-temurin:17-jdk

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY common ./common
COPY projects ./projects

RUN pip install --no-cache-dir .

# Placeholder — replaced by the actual generate CLI in Phase 1.
CMD ["python3", "-c", "print('synthetic-healthcare-data')"]
