.PHONY: help build up notebook down logs restart clean init-db test geoserver-webxml recreate-geoserver reload-nginx

help: ## Show this help message
	@echo 'Usage: make [target]'
	@echo ''
	@echo 'Available targets:'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-15s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

build: ## Build all Docker images
	docker-compose build

up: geoserver-webxml ## Start all services
	docker-compose up -d

notebook: ## Start notebook service (docker-compose.notebook.yaml)
	docker-compose -f docker-compose.notebook.yaml up -d --build

geoserver-webxml: ## Render deploy/geoserver/web.xml from DOMAIN_NAME
	python3 scripts/render_geoserver_webxml.py

recreate-geoserver: geoserver-webxml ## Recreate geoserver with refreshed web.xml
	docker-compose up -d --force-recreate geoserver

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

reload-nginx: ## Reload nginx config in running container
	docker-compose exec nginx nginx -s reload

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
	docker-compose exec postgres psql -U rice_admin -d rice_monitoring

scale-workers: ## Scale workers (usage: make scale-workers QUEUE=sentinel_download COUNT=3)
	docker-compose up -d --scale worker-$(QUEUE)=$(COUNT)

test: ## Run tests
	docker-compose exec api python -m pytest

health: ## Check service health
	docker-compose ps

stats: ## Show container resource usage
	docker stats

backup-db: ## Backup PostgreSQL database
	docker-compose exec postgres pg_dump -U rice_admin rice_monitoring > backup_$(shell date +%Y%m%d_%H%M%S).sql

backup-redis: ## Backup Redis data
	docker-compose exec redis redis-cli SAVE
	docker cp monitoring-rice-redis:/data/dump.rdb ./redis_backup_$(shell date +%Y%m%d_%H%M%S).rdb

# ============================================================================
# RQ Dashboard and Workers (separate docker-compose file)
# ============================================================================

build-rq: ## Build RQ dashboard and worker images
	docker-compose -f docker-compose.rq.yaml build

up-rq: ## Start RQ dashboard and all workers
	docker-compose -f docker-compose.rq.yaml up -d

down-rq: ## Stop RQ dashboard and all workers
	docker-compose -f docker-compose.rq.yaml down

logs-rq: ## View logs from all RQ services
	docker-compose -f docker-compose.rq.yaml logs -f

logs-rq-dashboard: ## View RQ dashboard logs
	docker-compose -f docker-compose.rq.yaml logs -f rq-dashboard

logs-rq-workers: ## View all RQ worker logs
	docker-compose -f docker-compose.rq.yaml logs -f worker-default worker-sentinel worker-rs-preprocessing worker-rice-training worker-rice-inference

logs-rq-worker: ## View specific worker logs (usage: make logs-rq-worker QUEUE=sentinel)
	docker-compose -f docker-compose.rq.yaml logs -f worker-$(QUEUE)

restart-rq: ## Restart all RQ services
	docker-compose -f docker-compose.rq.yaml restart

restart-rq-dashboard: ## Restart RQ dashboard
	docker-compose -f docker-compose.rq.yaml restart rq-dashboard

restart-rq-workers: ## Restart all RQ workers
	docker-compose -f docker-compose.rq.yaml restart worker-default worker-sentinel worker-rs-preprocessing worker-rice-training worker-rice-inference

restart-rq-worker: ## Restart specific worker (usage: make restart-rq-worker QUEUE=sentinel)
	docker-compose -f docker-compose.rq.yaml restart worker-$(QUEUE)

ps-rq: ## Show running RQ containers
	docker-compose -f docker-compose.rq.yaml ps

scale-rq-worker: ## Scale specific RQ worker (usage: make scale-rq-worker QUEUE=sentinel COUNT=3)
	docker-compose -f docker-compose.rq.yaml up -d --scale worker-$(QUEUE)=$(COUNT)

shell-rq-worker: ## Access RQ worker container shell (usage: make shell-rq-worker QUEUE=sentinel)
	docker-compose -f docker-compose.rq.yaml exec worker-$(QUEUE) bash

rq-dashboard: ## Open RQ dashboard in browser (prints URL)
	@echo "RQ Dashboard available at: http://localhost:$${RQ_DASHBOARD_PORT:-9181}"



