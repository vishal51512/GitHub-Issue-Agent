FROM python:3.12-slim
RUN pip install --no-cache-dir ruff pytest
COPY --chown=65534:65534 run.py /run.py
WORKDIR /work
USER 65534
ENTRYPOINT ["python","-I","/run.py"]
