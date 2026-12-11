.PHONY: verify api-test contracts docs openapi frontend-build diagrams lint lint-changed lint-test
verify: lint lint-test api-test contracts docs openapi
lint:
	python scripts/lint.py
lint-changed:
	python scripts/lint.py --changed $(if $(BASE),--base "$(BASE)",)
lint-test:
	python -m pytest scripts/test_lint_selection.py scripts/test_comment_policy.py -q
	python scripts/test_shell_safety.py
	node --test tools/lint/rules.test.mjs
api-test:
	cd services/api && python -m pytest -q
contracts:
	python scripts/validate_contracts.py
diagrams:
	node scripts/render_diagrams.mjs
docs: diagrams
	python scripts/check_docs.py
	python -m pytest scripts/test_docs_checker.py -q
	python -m pytest scripts/test_refresh_dev_data.py -q
	python scripts/test_release_backup_gates.py
	python scripts/test_local_restore_gates.py
	python scripts/test_web_artifact_provenance.py
openapi:
	python scripts/check_openapi.py
frontend-build:
	cd apps/web && npm run build
