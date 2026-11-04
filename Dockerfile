# Stage 1: Build Node.js Frontend (Matches Volta Node 24 & pnpm)
FROM node:24-alpine AS frontend-builder
WORKDIR /app/control

# Enable pnpm inside official Node container
RUN corepack enable && corepack prepare pnpm@latest --activate

# Copy only package definition and lockfile for caching
COPY control/package.json control/pnpm-lock.yaml control/pnpm-workspace.yaml* ./

# Install frontend dependencies cleanly using pnpm
RUN pnpm install --frozen-lockfile

# Copy ONLY necessary frontend source files & configs
COPY control/index.html ./
COPY control/tsconfig*.json ./
COPY control/vite.config.ts ./
COPY control/src/ ./src/
# COPY control/public/ ./public/

# Build Vite static assets
RUN pnpm run build

# --------------------------------------------------

# Stage 2: Python Backend Runtime (Using uv)
FROM python:3.11-slim
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgssapi-krb5-2 \
    && rm -rf /var/lib/apt/lists/*

# Install uv from official binary
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_PROJECT_ENVIRONMENT="/usr/local"

# Copy Python project definition and lock files
COPY compute/pyproject.toml compute/uv.lock ./compute/

# Install Python dependencies using uv
WORKDIR /app/compute
RUN uv sync --frozen --no-install-project --no-dev

# Copy Python backend source code
WORKDIR /app
COPY compute/ ./compute/

# Copy compiled Vite assets into Python static dir
COPY --from=frontend-builder /app/compute/src/dist ./compute/src/dist/

EXPOSE 8000

ENV PYTHONUNBUFFERED=1

# Start application using uv
CMD ["python", "compute/src/main.py"]
