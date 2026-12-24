FROM python:3.12-slim
RUN pip install --no-cache-dir ruff pytest
COPY run.py /run.py
WORKDIR /work
USER 65534
ENTRYPOINT ["python","-I","/run.py"]
