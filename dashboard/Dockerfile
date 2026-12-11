# syntax=docker/dockerfile:1

# 1. The pages: a static Next.js export in web/out.
FROM node:22-bookworm-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY catalog /src/catalog
COPY web ./
RUN npm run build

# 2. The server, with the pages embedded in the binary.
FROM rust:1-bookworm AS server
WORKDIR /src
COPY Cargo.toml Cargo.lock build.rs ./
COPY catalog catalog
COPY src src
COPY --from=web /src/web/out web/out
RUN cargo build --release --locked

# 3. A small runtime image: one binary. TLS root certificates are built
#    into it (rustls + webpki-roots), so no system packages are needed.
FROM debian:bookworm-slim
COPY --from=server /src/target/release/emjiem-hub /usr/local/bin/emjiem-hub
USER 65534:65534
ENV PORT=3000
EXPOSE 3000
CMD ["emjiem-hub"]
