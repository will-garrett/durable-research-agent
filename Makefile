.PHONY: install fixtures restate worker gateway demo test lint ci-local clean

PYTHON ?= python3
export DRA_MODE ?= fixture
export DRA_DATA_DIR ?= $(CURDIR)/.data
export DRA_SEARXNG_URL ?= http://127.0.0.1:8100
export DRA_CRAWL_URL ?= http://127.0.0.1:8101
export DRA_RESTATE_INGRESS ?= http://127.0.0.1:8080
export DRA_RESTATE_ADMIN ?= http://127.0.0.1:9070
export DRA_WORKER_PORT ?= 9080
export DRA_GATEWAY_PORT ?= 8000

install:
	$(PYTHON) -m pip install -e ".[dev]"

fixtures:
	$(PYTHON) -m agent.fixtures

restate:
	./scripts/start_restate.sh

worker:
	$(PYTHON) -m agent.worker

gateway:
	$(PYTHON) -m agent.app

demo:
	./scripts/demo_crash.sh

test:
	$(PYTHON) -m pytest -q

ci-local: install test demo

clean:
	rm -rf .data .pytest_cache **/__pycache__ .demo-pids
