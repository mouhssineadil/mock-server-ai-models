# Build context is the project root; build with:
#   docker build -f build/Dockerfile -t mock-provider-server .
FROM python:3.13.6-slim

# Bring in the uv package manager (pin the tag for reproducible builds)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
# Install into the system environment (no venv) so `uvicorn` is on PATH.
RUN uv pip install --system --no-cache -r requirements.txt

# Copy application code (src/, data/, logging.yaml, ...)
COPY . .

# Make the src/ layout importable
ENV PYTHONPATH=/app/src

# Create logs directory
RUN mkdir -p /app/logs

# Expose port
EXPOSE 8000

# Run the application (src/ added to the import path via --app-dir)
CMD ["uvicorn", "main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000", "--log-config", "logging.yaml"]