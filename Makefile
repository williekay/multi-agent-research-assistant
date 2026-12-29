.PHONY: test demo serve docker-build docker-up lint
PYTHON ?= python3
export PYTHONPATH := src

test:
	$(PYTHON) -m unittest discover -s tests -v

demo:
	python3 scripts/demo.py

serve:
	$(PYTHON) -m research_assistant serve

lint:
	$(PYTHON) -m compileall -q src tests scripts

docker-build:
	docker build -t multi-agent-research-assistant .

docker-up:
	docker compose up --build
