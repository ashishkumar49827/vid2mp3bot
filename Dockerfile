# ---- stage 1: build tinyasr (Rust, C API) and the CLI that uses it
FROM rust:1-bookworm AS asrbuild
RUN apt-get update && apt-get install -y --no-install-recommends \
        git ca-certificates gcc libc6-dev && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 https://github.com/dkaraush/tinyasr /src
WORKDIR /src
RUN cargo build --release --features c-api
COPY tinyasr_cli.c /tmp/tinyasr_cli.c
RUN gcc -O2 -o /tinyasr_cli /tmp/tinyasr_cli.c -I/src/include \
        /src/target/release/libtinyasr.a -lm -lpthread -ldl

# ---- stage 2: the bot
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg curl ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=asrbuild /tinyasr_cli /usr/local/bin/tinyasr_cli
RUN mkdir -p /app/models && cd /app/models \
 && curl -fsSL -o hi.tzf.gz https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/hi-mr-ur.tzf.gz \
 && curl -fsSL -o en.tzf.gz https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/en-es-it-pt.tzf.gz \
 && curl -fsSL -o vad.onnx.gz https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/silero_vad.onnx.gz \
 && gunzip -f hi.tzf.gz en.tzf.gz vad.onnx.gz
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
ENV PORT=8080
ENV ASR_DIR=/app/models
CMD ["python", "bot.py"]
