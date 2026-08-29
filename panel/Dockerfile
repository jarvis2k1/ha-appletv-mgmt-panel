ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base:3.20
FROM ${BUILD_FROM}

RUN apk add --no-cache \
    python3 \
    py3-pip

COPY requirements/base.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages \
    -r /tmp/requirements.txt

COPY rootfs /
COPY app /opt/app

WORKDIR /opt
