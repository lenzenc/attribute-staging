.PHONY: reset seed

# Set SEED=0 to skip loading the demo data after a reset.
SEED ?= 1

# Tear down containers and volumes (all data is lost), then rebuild and start the app.
# Postgres and S3 run detached; the UI and APIs run in the foreground so Ctrl-C stops them.
# Unless SEED=0, a background job waits for ingest and the simulator, then loads the demo data.
reset:
	docker compose down -v --remove-orphans
	docker compose up -d s3 postgres
	@echo ""
	@echo "UI:         http://localhost:8080"
	@echo "Ingest API: http://localhost:8000/docs"
	@echo "SoT API:    http://localhost:8001/docs"
	@echo "Simulator:  http://localhost:8002/docs"
	@echo "Ctrl-C stops the UI and APIs; Postgres and S3 keep running."
	@echo ""
	@if [ "$(SEED)" = "1" ]; then ( \
		for i in $$(seq 150); do \
			curl -fs localhost:8000/health >/dev/null 2>&1 && curl -fs localhost:8002/health >/dev/null 2>&1 && break; sleep 2; \
		done; \
		echo "Loading demo data..."; $(MAKE) --no-print-directory seed ) & fi
	docker compose up --build sot-api ingest simulator ui

# Load the deterministic demo history (about 1,200 events). Needs the stack running; `make reset` runs it for you.
seed:
	curl -fsS -X POST localhost:8002/simulate/scenarios
	@echo ""
