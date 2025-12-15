.PHONY: help build up down logs restart clean init-db test

help: ## Show this help message
	@echo 'Usage: make [target]'
	@echo ''
	@echo 'Available targets:'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-15s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

build: ## Build all Docker images
	docker-compose build

up: ## Start all services
	docker-compose up -d

down: ## Stop all services
	docker-compose down

logs: ## View logs from all services
	docker-compose logs -f

logs-api: ## View API logs
	docker-compose logs -f api

logs-worker: ## View worker logs
	docker-compose logs -f worker-sentinel worker-rs-preprocessing worker-rice-training worker-rice-inference worker-default

restart: ## Restart all services
	docker-compose restart

restart-api: ## Restart API service
	docker-compose restart api

restart-workers: ## Restart all workers
	docker-compose restart worker-sentinel worker-rs-preprocessing worker-rice-training worker-rice-inference worker-default

clean: ## Stop and remove containers, networks
	docker-compose down

clean-all: ## Stop and remove containers, networks, volumes, and images
	docker-compose down -v --rmi all --remove-orphans

init-db: ## Initialize database
	docker-compose exec api python setup_database.py

recreate-db: ## Recreate database tables
	docker-compose exec api python recreate_tables.py

ps: ## Show running containers
	docker-compose ps

shell-api: ## Access API container shell
	docker-compose exec api bash

shell-redis: ## Access Redis CLI
	docker-compose exec redis redis-cli

shell-postgres: ## Access PostgreSQL
	docker-compose exec postgres psql -U rice_user -d rice_monitoring

scale-workers: ## Scale workers (usage: make scale-workers QUEUE=sentinel_download COUNT=3)
	docker-compose up -d --scale worker-$(QUEUE)=$(COUNT)

test: ## Run tests
	docker-compose exec api python -m pytest

health: ## Check service health
	docker-compose ps

stats: ## Show container resource usage
	docker stats

backup-db: ## Backup PostgreSQL database
	docker-compose exec postgres pg_dump -U rice_user rice_monitoring > backup_$(shell date +%Y%m%d_%H%M%S).sql

backup-redis: ## Backup Redis data
	docker-compose exec redis redis-cli SAVE
	docker cp monitoring-rice-redis:/data/dump.rdb ./redis_backup_$(shell date +%Y%m%d_%H%M%S).rdb



