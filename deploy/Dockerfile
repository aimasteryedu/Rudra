FROM node:24-bookworm-slim AS eye
WORKDIR /app
COPY . .
RUN mkdir -p rudra-eye && if [ -f rudra-eye/package.json ]; then \
    cd rudra-eye && npm ci --engine-strict=false --no-audit --no-fund && npm run build; fi

FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git libstdc++6 \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 rudra
COPY --from=eye /usr/local/bin/node /usr/local/bin/node
WORKDIR /opt/rudra-ai
RUN pip install --no-cache-dir pillow qrcode && mkdir /data && chown rudra:rudra /data
COPY --from=eye /app/rudra-eye ./rudra-eye
COPY rudra_server.py rudra_app.py rudra_workspace.py rudra_agent_node.py generate_rudra_icon.py ./
COPY ui/ ./ui/
RUN python generate_rudra_icon.py
USER rudra
ENV RUDRA_HEADLESS=1 RUDRA_BIND_HOST=0.0.0.0 RUDRA_PORT=8780 RUDRA_EYE_HOST=127.0.0.1 RUDRA_DATA_DIR=/data
EXPOSE 8780
CMD ["python", "rudra_app.py", "--headless"]
