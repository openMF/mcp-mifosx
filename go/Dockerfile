# Build stage (runs natively on $BUILDPLATFORM; no emulation needed for multi-arch)
FROM --platform=$BUILDPLATFORM golang:1.27.4-alpine AS builder

ARG TARGETOS=linux
ARG TARGETARCH

ENV GOTOOLCHAIN=local

WORKDIR /app

# Install arch-independent CA certs and tzdata on the build platform so the
# target-platform runtime stage needs no RUN steps (single-builder multi-arch).
RUN apk add --no-cache ca-certificates tzdata

# Copy go mod and sum files first to maximize dependency layer caching
COPY go.mod go.sum ./
RUN go mod download

# Copy only the Go source packages (excludes .env, docs, and benches)
COPY *.go ./
COPY adapter ./adapter
COPY server ./server
COPY tools ./tools

# Build a statically linked, stripped binary for the target platform
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} \
    go build -trimpath -ldflags="-s -w" -o /app/mcp-server .

# Final stage
# Multi-arch procedure: single-builder cross-build without QEMU emulation.
# Do NOT add RUN instructions here; all data files are copied from builder so
# building linux/amd64 and linux/arm64 never executes target-platform binaries.
FROM alpine:latest

LABEL org.opencontainers.image.title="mcp-go-mifosx" \
      org.opencontainers.image.description="High-performance Go MCP server for Apache Fineract / Mifos X — 102 typed tools over stdio and HTTP/SSE transport" \
      org.opencontainers.image.source="https://github.com/openMF/mcp-mifosx" \
      org.opencontainers.image.licenses="MPL-2.0" \
      org.opencontainers.image.vendor="Mifos Initiative"

WORKDIR /app

# Copy arch-independent CA certificates, timezone data, and the static binary
COPY --from=builder /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=builder /usr/share/zoneinfo /usr/share/zoneinfo
COPY --from=builder --chown=10001:10001 --chmod=0555 /app/mcp-server /app/mcp-server

# Run as numeric non-root UID (no /etc/passwd edit or RUN adduser required)
USER 10001:10001

# Default HTTP/SSE port when PORT is set; unset runs in stdio mode
EXPOSE 8080

# Probe /health when running in HTTP/SSE mode; stdio mode has no HTTP listener
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD /bin/sh -c 'if [ -z "${PORT:-}" ]; then exit 0; fi; wget -q -T 3 -O /dev/null "http://127.0.0.1:${PORT}/health"'

ENTRYPOINT ["./mcp-server"]
