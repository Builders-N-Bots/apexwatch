FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE config.example.yaml ./
COPY apexwatch ./apexwatch
RUN pip install --no-cache-dir .
VOLUME ["/config", "/recordings"]
ENV APEXWATCH_CONFIG=/config/config.yaml
EXPOSE 8080/tcp 2224/udp
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health').status==200 else 1)" || exit 1
CMD ["apexwatch", "run", "-c", "/config/config.yaml"]
