# 在你自己的电脑上，从原作者的仓库下载 Go-Ai-Studio 源码来构建，并装上 FFmpeg（导出合并视频要用）。
FROM alpine/git:latest AS src
ARG COMMIT=193d12704d50b7a851870dc62dec90cadc30ac3e
RUN git clone https://github.com/yunper-wang/Go-Ai-Studio.git /src && git -C /src checkout -q "$COMMIT"

FROM node:22-bookworm-slim AS web
COPY --from=src /src/frontend /web
WORKDIR /web
RUN npm ci && npm run build

FROM golang:1.25-bookworm AS app
COPY --from=src /src /src
COPY --from=web /web/dist /src/frontend/dist
WORKDIR /src
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/Go-Ai-Studio .

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=app /out/Go-Ai-Studio /app/
COPY --from=src /src/workflows /app/workflows
EXPOSE 8389
ENTRYPOINT ["/app/Go-Ai-Studio"]
