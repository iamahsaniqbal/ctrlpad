# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the Linux program against the oldest libraries it should run with. See build-linux.sh.
FROM rust:1.95-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends pkg-config libfontconfig-dev
COPY . /src
WORKDIR /src
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo build --release --locked && cp target/release/ctrlpad /ctrlpad && ./licences.sh > /THIRD-PARTY.txt
FROM scratch
COPY --from=build /ctrlpad /THIRD-PARTY.txt /
