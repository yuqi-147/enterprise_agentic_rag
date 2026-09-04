ARG BASE_IMAGE=enterprise-rag-backend:base
FROM ${BASE_IMAGE}

USER root

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 当前服务器已有可用基础镜像。使用随包提供的 Linux wheel 离线安装本次新增
# 依赖，避免服务器网络和旧的全量冻结 requirements 影响构建。
COPY wheelhouse /wheelhouse
RUN pip install --no-index --no-deps --find-links=/wheelhouse \
    minio==7.2.20 pycryptodome==3.23.0 pymupdf==1.27.2

# 镜像不包含真实配置、上传文件或本地数据库；这些由运行时环境提供。
COPY --chown=app:app app ./app
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app alembic.ini ./

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

# Worker 复用该镜像，在 Compose 中覆盖为 celery 启动命令。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
