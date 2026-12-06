# syntax=docker/dockerfile:1
ARG BUILD_TARGET=dev

# ============================================================
# Stage 1: build dependencies (common for both targets)
# ============================================================
FROM python:3.13-slim AS builder

ARG BUILD_TARGET

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv

# gettext — компилятор .po -> .mo (только в builder, в финальный образ не попадает)
RUN apt-get update \
    && apt-get install -y --no-install-recommends gettext \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy dependency files
COPY pyproject.toml uv.lock ./

# Install dependencies based on target
RUN if [ "$BUILD_TARGET" = "dev" ]; then \
    uv sync --frozen --no-install-project --group dev; \
    else \
    uv sync --frozen --no-install-project; \
    fi

# Copy source code to app/
COPY src/ ./app/
COPY src/manage.py ./

# Copy version file
COPY version.txt ./

# Install the project itself
RUN uv sync --frozen --no-editable

# Компиляция .po -> .mo для всех каталогов локализации (ru и любые другие).
# msgfmt вызывается с явным -o: выходной .mo создаётся рядом с входным .po,
# в текущем каталоге (WORKDIR /app) ничего не создаётся. В финальный образ gettext
# не попадает (установлен только в builder). Ошибка компиляции — только для
# повреждённого .po (синтаксис, отсутствие заголовка); предупреждения msgfmt
# (дубли, синтаксис Python) не прерывают сборку — так же, как и в Django compilemessages.
# Файлы из site-packages (.venv) не трогаем — в них уже есть скомпилированные .mo.
# if ! ... — если msgfmt вернёт ненулевой код, RUN завершится с ошибкой и сборка прервётся.
RUN for po in $(find /app/app -name "*.po" -not -path "*/.venv/*" | sort); do \
        echo "Compiling $po"; \
        if ! msgfmt --check-format -o "${po%.po}.mo" "$po"; then \
            echo "ERROR: msgfmt failed for $po" >&2; \
            exit 1; \
        fi; \
    done

# ============================================================
# Stage 2: final image (production)
# ============================================================
FROM python:3.13-slim AS final-prod

ARG BUILD_TARGET

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/app"

WORKDIR /app

# Copy virtual environment and source from builder
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app
COPY --from=builder /app/manage.py /app/
COPY --from=builder /app/version.txt /app/

# Copy scripts
COPY scripts/ /app/scripts/

EXPOSE 8008

CMD ["./scripts/docker_entrypoint.sh"]

# ============================================================
# Stage 3: development image (default target)
# ============================================================
FROM python:3.13-slim AS final-dev

ARG BUILD_TARGET

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/app"

WORKDIR /app

# Copy virtual environment and source from builder
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app
COPY --from=builder /app/manage.py /app/
COPY --from=builder /app/version.txt /app/

# Copy scripts
COPY scripts/ /app/scripts/

EXPOSE 8008

CMD ["./scripts/docker_entrypoint.sh"]
