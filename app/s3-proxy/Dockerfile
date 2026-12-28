# syntax=docker/dockerfile:1
# Flock's S3 proxy and its admin API (047), one binary. It only needs app/s3-proxy, but the context
# is the repository root, as for the other images:
#   docker build -f app/s3-proxy/Dockerfile -t flock-s3 .

FROM rust:1-slim-bookworm AS build
WORKDIR /src/app/s3-proxy
COPY app/s3-proxy/Cargo.toml app/s3-proxy/Cargo.lock ./
COPY app/s3-proxy/migrations ./migrations
COPY app/s3-proxy/src ./src
# The commit the proxy logs as its version at startup (CI passes it).
ARG FLOCK_COMMIT
ENV FLOCK_COMMIT=${FLOCK_COMMIT}
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/app/s3-proxy/target \
    cargo build --release --locked --bin flock-s3-proxy \
    && cp target/release/flock-s3-proxy /flock-s3-proxy

# glibc and libgcc only: TLS is rustls, with its own root certificates.
FROM gcr.io/distroless/cc-debian12:nonroot
COPY --from=build /flock-s3-proxy /usr/local/bin/flock-s3-proxy
EXPOSE 8090 8091
# For the proxy; the admin service checks with `healthcheck --admin` instead.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s \
    CMD ["/usr/local/bin/flock-s3-proxy", "healthcheck"]
ENTRYPOINT ["/usr/local/bin/flock-s3-proxy"]
