#!/usr/bin/env bash
# Compatibility entry point for callers using the original command.
exec "$(dirname "${BASH_SOURCE[0]}")/deploy" verify-caller "$@"
