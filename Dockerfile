FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ARCHITECTURE.md LICENSE DISCLAIMER.md ./
COPY src ./src
COPY agent_pack ./agent_pack

RUN pip install --no-cache-dir --no-deps .

ENV DDESK_VAULT=/vault
EXPOSE 8765

# Mount your vault at /vault; set DDESK_AUTH_TOKEN and auth_mode = "bearer_env" in desk.toml for remote access.
CMD ["ddesk", "board", "--vault", "/vault", "--host", "0.0.0.0", "--port", "8765"]
