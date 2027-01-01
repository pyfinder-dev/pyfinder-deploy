# Keep all behavior in the helpers so Make and direct callers use the same code.
.DEFAULT_GOAL := help
.PHONY: help install clean setup build data finalize start stop status check reset verify verify-image verify-native verify-caller test
# Keep dollar signs in grid paths literal when Make exports command-line values.
override VS30_SOURCE := $(value VS30_SOURCE)
override TOPO_SOURCE := $(value TOPO_SOURCE)
export EVIDENCE VS30_SOURCE TOPO_SOURCE NO_CACHE SHAKEMAP_URL

help:
	@printf '%s\n' \
	  '================================================================' \
	  '  PYFINDER DEPLOYMENT' \
	  '================================================================' \
	  'FIRST INSTALLATION' \
	  '  make install   Review the grids before confirming with INSTALL.' \
	  '                 Build both images, get the grids and test ShakeMap.' \
	  '                 Check PyFinder and leave it offline.' \
	  '  Already have the global grids (610 MB + 250 MB)? Use' \
	  '  make install VS30_SOURCE="/path/to/global_vs30.grd" TOPO_SOURCE="/path/to/topo_30sec.grd"' \
	  '  With one path, a missing second grid downloads automatically.' \
	  '  See docs/data-preparation.md for grid checks and replacements.' \
	  '  make start     Check your regions and pending work before START.' \
	  '' \
	  'EVERYDAY COMMANDS' \
	  '  make status    See which containers are running or stopped.' \
	  '  make check     Inspect settings and service. Skips an active queue.' \
	  '  make verify    Check running containers and the PyFinder connection.' \
	  '  make stop      Stop PyFinder first, then wait for ShakeMap jobs.' \
	  '                 Let active work finish first. Stopping can interrupt' \
	  '                 local runs and send pending email if enabled.' \
	  '  make start     Resume a stopped installation.' \
	  '' \
	  'MAINTENANCE' \
	  '  make clean     Preview removal of stopped containers and image tags.' \
	  '                 Keeps settings and runtime/. Confirming loses files' \
	  '                 stored only in containers and their Docker logs.' \
	  '  make reset     Permanently delete scheduled work and scheduler' \
	  '                 history without asking for confirmation.' \
	  '  make test      Run the offline deployment tests.' \
	  '' \
	  'MANUAL INSTALLATION   Skip these steps if you use make install.' \
	  '  Install the host tools first. See scripts/README.md.' \
	  '  make setup     Fill in deployment.env before building.' \
	  '  1. Build PyFinder and ShakeMap.' \
	  '  make build COMPONENT=pyfinder' \
	  '  make build COMPONENT=shakemap' \
	  '  2. Check existing grids and download any missing files.' \
	  '  make data' \
	  '  You can also add VS30_SOURCE and TOPO_SOURCE as shown above.' \
	  '  3. Run the global test and start ShakeMap.' \
	  '  make finalize COMPONENT=shakemap' \
	  '  Check PyFinder before running make start.' \
	  '  make verify-image' \
	  '  make verify-caller' \
	  '  make check' \
	  '' \
	  'COMPONENT COMMANDS   See scripts/README.md for all options.' \
	  '  Component start skips approval. Component stop acts by Docker name' \
	  '  without checking this checkout or waiting for the queue.' \
	  '  make start COMPONENT=pyfinder' \
	  '  make stop COMPONENT=pyfinder' \
	  '  make verify-native   Runs a calculation. A failure can stop ShakeMap.' \
	  '' \
	  'Installation guide    README.md' \
	  'Recovery guide        docs/installation-and-operations.md'

install clean setup status check reset verify test:
	@./scripts/deploy --workspace $@

build finalize:
	@./scripts/deploy --workspace $@ --component "$${COMPONENT}"

# Use shell defaults only for omitted options. Empty values still fail validation.
data:
	@if [ "$${DATA_ACTION}" = stage ] && [ "$(origin DATA_ACTION)" != "command line" ]; then \
	  echo '[ERROR] Run unset DATA_ACTION and repeat your command. To prepare replacements, add DATA_ACTION=stage to that command.' >&2; exit 2; \
	fi
	@./scripts/deploy --workspace data --component "$${COMPONENT-shakemap}" --data-action "$${DATA_ACTION-provision}"

# An inherited selector must never bypass guided approval or queue draining.
ifeq ($(origin COMPONENT),command line)
export COMPONENT
start stop:
	@./scripts/deploy --workspace $@ --component "$${COMPONENT}"
else ifeq ($(origin COMPONENT),undefined)
start:
	@./scripts/deploy --workspace up
stop:
	@./scripts/deploy --workspace down
else
start stop:
	@echo '[ERROR] Unset COMPONENT or specify it on the make command line.' >&2
	@exit 2
endif

verify-image:
	@./scripts/deploy --workspace verify --live --component pyfinder
verify-native:
	@./scripts/deploy --workspace verify --live --component shakemap
verify-caller:
	@./scripts/deploy --workspace verify-caller --evidence "$${EVIDENCE}"
