#!/bin/bash
# Double-click me on a Mac.
exec bash "$(cd "$(dirname "$0")" && pwd -P)/desktop/macOS.command" open
