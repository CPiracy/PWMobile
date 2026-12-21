WORKERS ?= 2
REPORTS ?= ../out/tests
TESTS ?= tests/game tests/api tests/db tests/cdn

.PHONY: quick integration full load

quick: selection = tests/protocol tests/test_config_cli.py tests/test_acceptance_profile.py tests/game/test_acceptance_clock.py
integration: selection = -n $(WORKERS) $(TESTS)
full: selection = -n $(WORKERS)
load: selection = tests/game/test_catalog_progression.py

quick integration full load:
	@mkdir -p "$(REPORTS)"
	@set -e; result="$(REPORTS)/$@.xml"; \
	rm -f "$$result" "$(REPORTS)/$@.json"; status=0; \
	uv run --locked python -m pytest -q -ra $(selection) --junitxml="$$result" || status=$$?; \
	if test -s "$$result"; then \
	    if summary=$$(uv run --locked python ../experiments/pytest_timings.py "$$result"); then \
	        printf '%s\n' "$$summary" | tee "$(REPORTS)/$@.json"; \
	    elif test "$$status" = 0; then status=1; fi; \
	fi; exit "$$status"
