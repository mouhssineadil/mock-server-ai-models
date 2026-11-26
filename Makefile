.PHONY: help install run test test-live test-postman docker-build docker-run docker-stop clean logs

help:
	@echo "Available commands:"
	@echo "  make install       - Install dependencies"
	@echo "  make run          - Run the server locally"
	@echo "  make test         - Run the in-process test suite"
	@echo "  make test-live    - Start a server and run the live integration scripts"
	@echo "  make test-postman - Start a server and run the Postman collection with newman"
	@echo "  make docker-build - Build Docker image"
	@echo "  make docker-run   - Run with Docker Compose"
	@echo "  make docker-dev   - Run with Docker Compose (dev mode)"
	@echo "  make docker-stop  - Stop Docker containers"
	@echo "  make clean        - Clean up cache and logs"
	@echo "  make logs         - Tail application logs"

install:
	pip install -r requirements.txt
	@if [ ! -f .env ]; then cp .env.example .env; echo "Created .env file"; fi
	mkdir -p logs

run:
	uvicorn main:app --app-dir src --host 0.0.0.0 --port 8000 --log-config logging.yaml

test:
	uv run pytest

test-live:
	@echo "Starting server in background..."
	@uv run uvicorn main:app --app-dir src --host 0.0.0.0 --port 8000 --log-config logging.yaml & \
	SERVER_PID=$$!; \
	sleep 3; \
	uv run pytest -m live; \
	TEST_RESULT=$$?; \
	kill $$SERVER_PID 2>/dev/null || true; \
	exit $$TEST_RESULT

# Folder 12 (manual file uploads) needs a file picked in Postman, so it is skipped.
test-postman:
	@echo "Starting server in background..."
	@API_KEYS_FILE=$$(mktemp -d)/api_keys.json uv run uvicorn main:app --app-dir src --host 0.0.0.0 --port 8000 --log-level warning & \
	SERVER_PID=$$!; \
	sleep 3; \
	npx -y newman@6.2.1 run postman/mock_server.postman_collection.json \
		-e postman/local.postman_environment.json \
		--folder "00 - Setup" \
		--folder "01 - Lingopal - Dubbing (presigned upload)" \
		--folder "02 - Lingopal - Dubbing (source_url)" \
		--folder "03 - Lingopal - Transcription & Translation" \
		--folder "04 - Lingopal - Error cases" \
		--folder "05 - Camb.AI - Dubbing" \
		--folder "06 - Camb.AI - Translation" \
		--folder "07 - Camb.AI - Transcription" \
		--folder "08 - Camb.AI - Error cases" \
		--folder "09 - Azure - Dubbing (mk-brain video translation)" \
		--folder "10 - Azure - Error cases" \
		--folder "11 - Admin & Cleanup"; \
	TEST_RESULT=$$?; \
	kill $$SERVER_PID 2>/dev/null || true; \
	exit $$TEST_RESULT

docker-build:
	docker build -f build/Dockerfile -t mock-provider-server .

docker-run:
	docker compose -f build/docker-compose.yml up -d
	@echo "Server running at http://localhost:8000"

docker-dev:
	docker compose -f build/docker-compose.yml -f build/docker-compose.dev.yml up

docker-stop:
	docker compose -f build/docker-compose.yml down

docker-logs:
	docker compose -f build/docker-compose.yml logs -f

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	rm -rf logs/*.log
	rm -rf .pytest_cache
	rm -rf .coverage

logs:
	@if [ -f logs/app.log ]; then \
		tail -f logs/app.log; \
	else \
		echo "No logs found. Start the server first."; \
	fi

# Development shortcuts
dev: install run

rebuild: clean docker-build docker-run

restart: docker-stop docker-run
