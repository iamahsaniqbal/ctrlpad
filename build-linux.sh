#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds dist/ctrlpad for this computer's processor, and dist/THIRD-PARTY.txt with the licences of what is in it.
# It runs on Debian 12, Ubuntu 24.04 and everything newer. Needs Docker.
set -eu
cd "$(dirname "$0")"
docker build --file packaging/linux.Dockerfile --output dist rust
