FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY gameops ./gameops
RUN pip install --no-cache-dir . && useradd --create-home --uid 10001 gameops && mkdir /data && chown gameops /data
USER gameops
WORKDIR /data
CMD ["python", "-m", "gameops"]
