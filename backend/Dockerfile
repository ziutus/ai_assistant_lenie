# syntax=docker/dockerfile:1.7

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1


# Set the working directory in the container
WORKDIR /app

# Update package list and install curl, then clean up apt cache
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Install uv
# Docker Hub, not ghcr.io: the fallback build must work when GHCR is down.
COPY --from=astral/uv:0.9.9 /uv /uvx /bin/

# Copy shared package first (path dependency)
COPY shared_python/unified-config-loader/ /shared_python/unified-config-loader/

# Copy dependency files
COPY backend/pyproject.toml backend/uv.lock ./

# Install dependencies using uv
# Bump when a private registry contains a corrupted cached dependency blob.
# Keeping the revision marker in the layer deliberately gives it a new digest.
ARG DEPENDENCY_LAYER_REV=20260715-provenance
ARG UV_EXTRA_ARGS="--extra docker"
RUN printf '%s\n' "$DEPENDENCY_LAYER_REV" > /app/.dependency-layer-revision && \
    uv sync --frozen $UV_EXTRA_ARGS --no-dev --no-install-project

COPY backend/library ./library/
COPY backend/data ./data/
COPY backend/worker.py ./worker.py
COPY backend/alembic.ini ./alembic.ini
COPY backend/alembic ./alembic/
#COPY backend/tests /app/tests/
COPY backend/server.py .

# Create a non-root user with specific UID and GID. `/app/work` is also
# prepared here because the NAS document worker mounts a named volume there;
# Docker initializes a new empty volume from this directory's ownership.
RUN groupadd -g 1000 lenie-ai-client && \
    useradd -u 1000 -g lenie-ai-client -m lenie-ai-client && \
    mkdir -p /app/data /app/work && \
    chown -R 1000:1000 /app/data /app/work

# Switch to the lenie-ai-client user
USER lenie-ai-client

# Expose port 5000 for the Flask application
EXPOSE 5000

# Define the command to run your application
#CMD ["python", "server.py"]
CMD ["/app/.venv/bin/python", "server.py"]
