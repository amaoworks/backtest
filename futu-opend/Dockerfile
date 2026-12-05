# syntax=docker/dockerfile:1
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=Asia/Hong_Kong

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libcurl4 \
    libstdc++6 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10002 futu \
    && useradd --uid 10002 --gid futu --create-home futu \
    && mkdir -p /opt/FutuOpenD /home/futu/.com.futunn.FutuOpenD \
    && chown -R futu:futu /opt/FutuOpenD /home/futu/.com.futunn.FutuOpenD

COPY --chmod=755 entrypoint.sh /entrypoint.sh

EXPOSE 11111 22222

ENTRYPOINT ["/entrypoint.sh"]
