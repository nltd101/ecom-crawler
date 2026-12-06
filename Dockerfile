FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
# Chromium for Playwright, with the system libraries it needs
# xvfb: a virtual screen, because the browser runs with a window (headless is easy for Lazada to spot)
RUN pip install --no-cache-dir . && playwright install --with-deps chromium && rm -rf /root/.cache/pip \
    && apt-get update && apt-get install -y --no-install-recommends xvfb && rm -rf /var/lib/apt/lists/*

ENV TZ=Asia/Ho_Chi_Minh PYTHONUNBUFFERED=1
VOLUME ["/app/data"]
# pass .env with --env-file (sheet links and Telegram settings)
CMD ["xvfb-run", "-a", "ecom-crawler", "start"]
