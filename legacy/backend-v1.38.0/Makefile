SHELL := /bin/bash
PYTHON ?= python3

.PHONY: test lint architecture doctor package

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

lint:
	ruff check src tests

architecture:
	PYTHONPATH=src $(PYTHON) -m unittest tests.test_architecture -v

doctor:
	PYTHONPATH=src $(PYTHON) -m ambient_transcriber doctor

package:
	./scripts/package_release.sh
