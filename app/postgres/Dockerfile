# Keep the Debian locale, postgres user and PGDATA used by existing Flock volumes.
FROM postgres:18.7-trixie AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake libicu-dev libssl-dev postgresql-server-dev-18 ca-certificates curl
WORKDIR /src
RUN curl -fsSL https://codeload.github.com/timescale/timescaledb/tar.gz/refs/tags/2.32.1 -o timescale.tar.gz \
    && echo 'c49c9615b2b6623f1c3ad2813b850d4c577d6c65c43bb8eee4b255e1e1af4a9f  timescale.tar.gz' | sha256sum -c - \
    && tar -xzf timescale.tar.gz --strip-components=1 \
    && cmake -S . -B build -DREGRESS_CHECKS=OFF -DTAP_CHECKS=OFF -DWARNINGS_AS_ERRORS=OFF -DLINTER=OFF \
    && cmake --build build --parallel 4 \
    && DESTDIR=/extension cmake --install build

FROM postgres:18.7-trixie
COPY --from=build /extension/ /
CMD ["postgres", "-c", "shared_preload_libraries=timescaledb"]
