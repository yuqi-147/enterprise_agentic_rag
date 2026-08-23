FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 依赖层独立复制，业务代码变化时可复用 Docker 缓存。
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 镜像不包含真实配置、上传文件或本地数据库；这些由运行时环境提供。
RUN groupadd --system app && useradd --system --gid app --create-home app
COPY --chown=app:app app ./app
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app alembic.ini ./

RUN mkdir -p /app/data/uploads && chown -R app:app /app/data

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

# Worker 复用该镜像，在 Compose 中覆盖为 celery 启动命令。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
