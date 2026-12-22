APP_DATA ?= $(HOME)/Library/Application Support/FrameFlow
TARGET ?= aarch64-apple-darwin
CONFIG ?= packaging/build-config.toml
.PHONY: packaging-test fetch-pins engine-test engine-lint engine-format engine-typecheck doctor migrate ui-dev ui-typecheck ui-test ui-lint ui-build api-types rust-test check
engine-test:
	uv run --extra dev pytest
engine-lint:
	uv run --extra dev ruff check engine tests/engine
engine-format:
	uv run --extra dev ruff format engine tests/engine
engine-typecheck:
	uv run --extra dev mypy
doctor:
	uv run python -m frameflow doctor
migrate:
	uv run python -m frameflow migrate --app-data "$(APP_DATA)"
ui-dev:
	pnpm --filter desktop dev
ui-typecheck:
	pnpm --filter desktop typecheck
ui-test:
	pnpm --filter desktop test
ui-lint:
	pnpm --filter desktop lint
ui-build:
	pnpm --filter desktop build
api-types:
	pnpm --filter desktop api:types
api-types-check:
	$(MAKE) api-types
	git diff --exit-code -- apps/desktop/src/lib/api/openapi.json apps/desktop/src/lib/api/schema.d.ts
rust-test:
	cd apps/desktop/src-tauri && FRAMEFLOW_SIDECAR_CMD='["uv","run","--project","../../..","python","-m","frameflow.sidecar"]' cargo test
check: engine-lint engine-typecheck engine-test packaging-test api-types-check ui-typecheck ui-lint ui-test rust-test
packaging-test:
	uv run --extra dev pytest tests/packaging
fetch-pins:
	uv run python packaging/scripts/fetch_pinned.py --target $(TARGET)

MECHANISM = $(shell uv run python -c 'import tomllib; print(tomllib.load(open("$(CONFIG)", "rb"))["runtime"]["mechanism"])')
.PHONY: bundle-runtime bundle verify-bundle
bundle-runtime:
	uv run python -c 'import sys; sys.path.insert(0,"packaging/scripts"); from pathlib import Path; from build_runtime import load_build_config; load_build_config(Path("$(CONFIG)"))'
	uv run python packaging/scripts/fetch_pinned.py --target $(TARGET) $(if $(filter pbs-uv,$(MECHANISM)),--with-python)
	uv run python packaging/scripts/build_runtime.py --target $(TARGET) --config $(CONFIG)
bundle: bundle-runtime
	pnpm --filter desktop tauri build --target $(TARGET) --config src-tauri/tauri.bundle.conf.json
verify-bundle:
	uv run python packaging/scripts/verify_bundle.py --target $(TARGET) --resources "$(RESOURCES)" --pins packaging/pins
