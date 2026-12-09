.DEFAULT_GOAL := help
SHELL := /bin/bash

.PHONY: help check check-repo

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# `check` is the single gate for every subphase. Until 1K adds backend and
# frontend lint/test/build, it runs repository hygiene checks only.
check: check-repo ## Run all checks

check-repo: ## Layout present, no secrets or build artifacts tracked
	@for d in backend frontend infra docs knowledge; do \
		test -d $$d || { echo "missing directory: $$d"; exit 1; }; \
	done
	@for f in docs/IMPLEMENTATION_ROADMAP.md docs/IMPLEMENTATION_TRACKER.md docs/REPO_AUDIT.md docs/ARCHITECTURE.md; do \
		test -f $$f || { echo "missing file: $$f"; exit 1; }; \
	done
	@bad=$$(git ls-files | grep -E '(^|/)(\.env(\..*)?|node_modules/|\.next/|__pycache__/|\.venv/|venv/)' | grep -v '\.env\.example$$' || true); \
	if [ -n "$$bad" ]; then echo "tracked files that must not be committed:"; echo "$$bad"; exit 1; fi
	@echo "check-repo: ok"
