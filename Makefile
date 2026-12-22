# Every target delegates to one responsibility-specific helper.
.DEFAULT_GOAL := help
.PHONY: help setup build data finalize start stop status check reset verify verify-image verify-native verify-caller test
COMPONENT ?=
EVIDENCE ?=
DATA_ACTION ?=
export COMPONENT DATA_ACTION EVIDENCE

help:
	@echo 'First installation'
	@echo '  1. Install the host tools as shown in README.md and run make setup.'
	@echo '  2. Set the two repository paths and ShakeMap URL in deployment.env. Keep integration disabled.'
	@echo '  3. Run make build COMPONENT=pyfinder and make build COMPONENT=shakemap.'
	@echo '     Run make data COMPONENT=shakemap DATA_ACTION=provision for the global grids'
	@echo '     or import local copies as shown in docs/data-preparation.md.'
	@echo '     Run make finalize COMPONENT=shakemap to start and test ShakeMap.'
	@echo '  4. Run make verify-image before creating the PyFinder container.'
	@echo '     Use a new report folder name for the connection check.'
	@echo '     make verify-caller EVIDENCE="$$(cd .. && pwd -P)/probe-001"'
	@echo '     Run make check. Expect BLOCKED and a nonzero exit because PyFinder is absent'
	@echo '     and integration is disabled. Investigate any other findings.'
	@echo '     See docs/verification.md for required fixes and optional regional checks.'
	@echo '  5. Set PYFINDER_SHAKEMAP_ENABLED=true when ready for live processing.'
	@echo '     Run make start COMPONENT=pyfinder, then make verify.'
	@echo ''
	@echo 'Other commands'
	@echo '  make status shows container state. See README.md for safe stop and restart.'
	@echo '  make data COMPONENT=shakemap DATA_ACTION=inspect shows grid locations and status.'
	@echo '  make data COMPONENT=shakemap DATA_ACTION=validate checks manually placed grids.'
	@echo '  make data COMPONENT=shakemap DATA_ACTION=stage prepares replacement grids.'
	@echo '  Review them before finalizing again. See docs/data-preparation.md.'
	@echo '  make test and make verify-native need extra dependencies. See docs/verification.md.'
	@echo '  Finalization and make verify-native replace results for shakemap-docker-verification'
	@echo '  and can stop ShakeMap on failure.'
	@echo '  make reset permanently deletes all scheduler rows. See docs/installation-and-operations.md.'

setup:
	./scripts/setup-deployment.sh
build:
	./scripts/build-deployment.sh --component "$${COMPONENT}"
data:
	./scripts/data-deployment.sh --component "$${COMPONENT}" --data-action "$${DATA_ACTION}"
finalize:
	./scripts/finalize-deployment.sh --component "$${COMPONENT}"
start:
	./scripts/start-deployment.sh --component "$${COMPONENT}"
stop:
	./scripts/stop-deployment.sh --component "$${COMPONENT}"
status:
	./scripts/status-deployment.sh
check:
	./scripts/check-deployment.sh
reset:
	./scripts/reset-deployment.sh
verify:
	./scripts/verify-deployment.sh
verify-image:
	./scripts/verify-deployment.sh --live --component pyfinder
verify-native:
	./scripts/verify-deployment.sh --live --component shakemap
verify-caller:
	./scripts/verify-caller-deployment.sh --evidence "$${EVIDENCE}"
test:
	./scripts/test-deployment.sh
