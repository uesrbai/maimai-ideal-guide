# maiig 容器镜像：默认启动网页界面；换参数就是数据包接收服务（见 docs/contrib_server.md、docs/stackenigma.md）
#   docker run -p 8765:8765 -v maiig:/data -e MAIIG_TOKEN=口令 ghcr.io/uesrbai/maimai-ideal-guide
#   docker run -p 8780:8780 -v inbox:/data -e MAIIG_CONTRIB_KEY=… -e MAIIG_ADMIN_TOKEN=… ghcr.io/uesrbai/maimai-ideal-guide contrib-server --dir /data --host 0.0.0.0
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY maimai_rectify ./maimai_rectify
COPY tools ./tools
RUN pip install --no-cache-dir . yt-dlp \
    && pip uninstall -y maimai-ideal-guide \
    && python -c "import cv2, numpy, scipy; print('cv2', cv2.__version__)"
# 贡献包审查用的人脸检测模型（OpenCV 5 没有自带的 Haar 检测器）
RUN mkdir -p /app/models && curl -fsSL -o /app/models/face_detection_yunet_2023mar.onnx \
    https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
    && test "$(stat -c %s /app/models/face_detection_yunet_2023mar.onnx)" -gt 100000

ENV PYTHONUNBUFFERED=1 \
    HOME=/data/home \
    MAIIG_OUT=/data/maiig_out \
    MAIIG_AUTO_UPDATE=off \
    MAIIG_TELEMETRY=off \
    CONTRIB_FACE_MODEL=/app/models/face_detection_yunet_2023mar.onnx
VOLUME /data
EXPOSE 8765 8780
# 从 /app 运行（不装成包）：接收服务要用仓库里的 tools/contrib_review.py
ENTRYPOINT ["python", "-m", "maimai_rectify.cli"]
CMD ["web", "--host", "0.0.0.0", "--port", "8765", "--no-browser"]
