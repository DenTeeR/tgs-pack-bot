FROM python:3.13-slim
RUN pip install --no-cache-dir "uv==0.11.*"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY packbot packbot
RUN useradd --system bot && install -d -o bot data
USER bot
CMD [".venv/bin/python", "-m", "packbot"]
