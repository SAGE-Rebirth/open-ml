# ============================================================================
# OpenML — MinIO (server + mc client), built from source.
#
# Why: MinIO stopped publishing community images — `minio/minio` and
# `minio/mc` are gone from Docker Hub and quay.io (pull access denied), and the
# upstream repos are archived. The source for each release tag is still on
# GitHub, so we build the SAME pinned server release the platform ran before
# (no behaviour change, no third-party image to trust) — native arm64.
#
# One image serves both `minio` (server; `mc ready local` healthcheck) and
# `minio-init` (bucket provisioning via `mc` + /bin/sh).
# ============================================================================
ARG GO_VERSION=1.24
ARG ALPINE_VERSION=3.21

FROM golang:${GO_VERSION}-alpine AS build
ARG MINIO_RELEASE=RELEASE.2025-09-07T16-13-09Z
ARG MC_RELEASE=RELEASE.2025-08-13T08-35-41Z
RUN apk add --no-cache git
ENV CGO_ENABLED=0 GOFLAGS=-trimpath
WORKDIR /src

# server — upstream's own build recipe (Makefile `build` target)
RUN git clone --depth 1 --branch "${MINIO_RELEASE}" https://github.com/minio/minio.git minio
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    cd minio && go build -tags kqueue \
      -ldflags "$(go run buildscripts/gen-ldflags.go)" -o /out/minio .

# client
RUN git clone --depth 1 --branch "${MC_RELEASE}" https://github.com/minio/mc.git mc
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    cd mc && go build -tags kqueue \
      -ldflags "$(go run buildscripts/gen-ldflags.go)" -o /out/mc .

FROM alpine:${ALPINE_VERSION}
RUN apk add --no-cache ca-certificates
COPY --from=build /out/minio /out/mc /usr/bin/
# entrypoint=minio, data at /data (compose mounts the `miniodata` volume there).
# NO `VOLUME` instruction on purpose: minio-init reuses this image without a
# /data mount, and an image-declared VOLUME would leave an orphan anonymous
# volume on every (re)create — the gotcha documented in CLAUDE.md.
EXPOSE 9000 9001
ENTRYPOINT ["/usr/bin/minio"]
CMD ["server", "/data"]
