# syntax=docker/dockerfile:1
# Flock's S3 proxy in Rust. Build with the repository root as the context, so the build sees the
# migrations whose highest number the proxy registers as known (D147):
#   docker build -f app/s3-proxy/Dockerfile -t flock-s3 .

FROM rust:1-slim-bookworm AS build
WORKDIR /src/app/s3-proxy
COPY app/api/src/db/migrations /src/app/api/src/db/migrations
COPY app/s3-proxy/Cargo.toml app/s3-proxy/Cargo.lock app/s3-proxy/build.rs ./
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
EXPOSE 8090
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s \
    CMD ["/usr/local/bin/flock-s3-proxy", "healthcheck"]
ENTRYPOINT ["/usr/local/bin/flock-s3-proxy"]
