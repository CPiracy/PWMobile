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

acceptance_runs = acceptance-direct acceptance-restart acceptance-activities
.PHONY: acceptance acceptance-coverage $(acceptance_runs)

acceptance:
	@set -e; : "$${PWM_ACCEPTANCE_PROFILE:?Select the mounted profile first}"; \
	mkdir -p "$(REPORTS)"; out=$$(mktemp -d "$(REPORTS)/acceptance.XXXXXXXX"); \
	echo "Acceptance reports in $$out"; \
	$(MAKE) --no-print-directory acceptance-coverage REPORTS="$$out"

acceptance-direct: selection = 'tests/game/acceptance_starts.py::test_starter_routes_after_restart[direct]' \
    tests/game/acceptance_recovery_paths.py tests/game/acceptance_groups.py
ifeq ($(EXTRA_SHOPS),1)
acceptance-direct: selection += tests/game/acceptance_extended_shops.py tests/game/acceptance_stone_exchanges.py
endif
acceptance-restart: selection = 'tests/game/acceptance_starts.py::test_starter_routes_after_restart[restart_at_guide]'
acceptance-activities: selection = $(addprefix tests/game/acceptance_,$(addsuffix .py,\
    mounted_groups calendar trade forger fate practice progression market currency))

$(acceptance_runs):
	@uv run --locked python -m pytest -qs $(selection) --junitxml="$(REPORTS)/$@.xml" \
	    > "$(REPORTS)/$@.log" 2>&1 || { tail -n 25 "$(REPORTS)/$@.log"; exit 1; }
	@printf '%s ' "$@"; tail -n 1 "$(REPORTS)/$@.log"

acceptance-coverage: $(acceptance_runs)
	@PWM_ACCEPTANCE_LOGS="$(REPORTS)/acceptance-direct.log:$(REPORTS)/acceptance-restart.log:$(REPORTS)/acceptance-activities.log" \
	    uv run --locked python -m pytest -qs tests/game/acceptance_turn_ins.py --junitxml="$(REPORTS)/$@.xml"
