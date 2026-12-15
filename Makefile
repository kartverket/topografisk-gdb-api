.PHONY: lock install docker-build docker-up docker-down docker-delete-db-volumes docker-trivy-scan geocomponents-test

DOCKER_COMPOSE := $(shell command -v docker-compose >/dev/null 2>&1 && echo docker-compose || echo 'docker compose')
DOCKER_SERVICES := geocomponents
TRIVY_SERVICES := $(if $(SERVICE),$(SERVICE),$(DOCKER_SERVICES))
DOCKER_SOCKET ?= /var/run/docker.sock
TRIVY_IMAGE ?= aquasec/trivy:latest
TRIVY_CACHE_DIR ?= $(HOME)/.cache/trivy

lock:
	uv lock --project geocomponents

install:
	uv sync --project geocomponents

docker-build:
	cd geocomponents && $(DOCKER_COMPOSE) build

docker-up:
	cd geocomponents && $(DOCKER_COMPOSE) up --build

docker-down:
	cd geocomponents && $(DOCKER_COMPOSE) down

docker-delete-db-volumes:
	@if docker volume inspect "geocomponents_pgdata" >/dev/null 2>&1; then docker volume rm "geocomponents_pgdata"; fi

docker-trivy-scan:
	@command -v docker >/dev/null 2>&1 || { echo "docker is required"; exit 1; }
	@docker version >/dev/null 2>&1 || { echo "docker daemon is not reachable"; exit 1; }
	@[ -z "$(SERVICE)" ] || echo " $(DOCKER_SERVICES) " | grep -Fq " $(SERVICE) " || { echo "unknown SERVICE '$(SERVICE)'; expected one of: $(DOCKER_SERVICES)"; exit 1; }
	@docker_host="$${DOCKER_HOST:-$$(docker context inspect "$${DOCKER_CONTEXT:-default}" --format '{{(index .Endpoints "docker").Host}}' 2>/dev/null)}"; \
	socket_path="$(DOCKER_SOCKET)"; \
	if [ -z "$$socket_path" ]; then \
		case "$$docker_host" in \
			unix://*) socket_path="$${docker_host#unix://}" ;; \
		esac; \
	fi; \
	if [ -n "$$docker_host" ] && [ -z "$$socket_path" ]; then \
		echo "docker-trivy-scan requires a unix socket Docker host; got '$$docker_host'"; exit 1; \
	fi; \
	[ -n "$$socket_path" ] || { echo "docker socket path could not be determined"; exit 1; }; \
	if [ ! -S "$$socket_path" ]; then \
		echo "warning: docker socket not directly visible at $$socket_path; continuing because docker CLI can reach the daemon"; \
	fi; \
	mkdir -p "$(TRIVY_CACHE_DIR)"; \
	set -e; \
	for service in $(TRIVY_SERVICES); do \
		echo "Building $$service:scan"; \
		docker build --pull --no-cache -t "$$service:scan" "./$$service"; \
		echo "Scanning $$service:scan with Trivy in Docker"; \
		docker run --rm \
			-v "$$socket_path:/var/run/docker.sock" \
			-v "$(TRIVY_CACHE_DIR):/root/.cache/trivy" \
			"$(TRIVY_IMAGE)" image \
			--format table \
			--exit-code 1 \
			--ignore-unfixed \
			--pkg-types os,library \
			--severity CRITICAL,HIGH \
			"$$service:scan"; \
	done

geocomponents-test:
	cd geocomponents && uv run pytest
