#!/bin/bash

# Always operate from the project root (this script lives in scripts/)
cd "$(dirname "$0")/.." || exit 1

# Create logs directory if it doesn't exist
mkdir -p logs

# Check if .env file exists, if not copy from .env.example
if [ ! -f .env ]; then
    echo "Creating .env file from .env.example..."
    cp .env.example .env
fi

# Check if uv is installed
if ! command -v uv &> /dev/null; then
    echo "Error: uv is not installed. Please install it first:"
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
    exit 1
fi

# Create virtual environment if it doesn't exist
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    uv venv .venv
fi

# Install/sync dependencies using uv
echo "Installing dependencies with uv..."
uv pip install -r requirements.txt

# Activate virtual environment and start the server
echo "Starting Mock Provider API Server..."
echo "Server will be available at http://localhost:8000"
echo "API Documentation: http://localhost:8000/docs"
echo "Health Check: http://localhost:8000/health"

# Run with the virtual environment's Python (src/ added to the import path)
source .venv/bin/activate && uv run uvicorn main:app \
    --app-dir src \
    --host 0.0.0.0 \
    --port 8000 \
    --log-config logging.yaml