.PHONY: backend-test backend-lint frontend-test frontend-build up
backend-test:
	cd backend && python -m pytest
backend-lint:
	cd backend && ruff check src tests && mypy
frontend-test:
	cd frontend && npm test
frontend-build:
	cd frontend && npm run build
up:
	docker compose up --build
