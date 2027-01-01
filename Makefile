# Keep all behavior in the helpers so Make and direct callers use the same code.
.DEFAULT_GOAL := help
.PHONY: help install clean setup build data finalize start stop status check reset verify verify-image verify-native verify-caller test
export DATA_ACTION EVIDENCE VS30_SOURCE TOPO_SOURCE NO_DOWNLOAD NO_CACHE SHAKEMAP_URL

help:
	@printf '%s\n' \
	  '================================================================' \
	  '  PYFINDER DEPLOYMENT' \
	  '================================================================' \
	  'FIRST INSTALLATION' \
	  '  make install   Confirm with INSTALL to build both images, start' \
	  '                 ShakeMap and check PyFinder. PyFinder stays offline.' \
	  '  make start     Review pending work. Confirm with START to go live.' \
	  '' \
	  'EVERYDAY COMMANDS' \
	  '  make status    See which containers are running or stopped.' \
	  '  make check     Inspect settings and service. Skips an active queue.' \
	  '  make verify    Check running containers, mounts and settings. Read only.' \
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
	  'COMPONENT COMMANDS   See scripts/README.md for all options.' \
	  '  Component start skips approval. Component stop acts by Docker name' \
	  '  without checking this checkout or waiting for the queue.' \
	  '  make setup     Optional blank settings before make install.' \
	  '  make build COMPONENT=pyfinder' \
	  '  make build COMPONENT=shakemap' \
	  '  make data COMPONENT=shakemap DATA_ACTION=provision' \
	  '  make finalize COMPONENT=shakemap' \
	  '  make verify-image' \
	  '  make verify-caller' \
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

data:
	@./scripts/deploy --workspace data --component "$${COMPONENT}" --data-action "$${DATA_ACTION}"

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
