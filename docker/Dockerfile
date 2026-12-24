FROM python:3.11-slim-trixie

# Install system dependencies
# libmediainfo0v5 provides runtime MediaInfo library support.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmediainfo0v5 \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Create required directories and set permissions
RUN mkdir -p /media /config /cache /logs

# Create a non-root user and group
RUN groupadd -g 1000 appgroup && \
    useradd -u 1000 -g appgroup -s /bin/sh -m appuser

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Subsyncer 0.2.1 requires glibc >= 2.38. The pinned CPU build includes its model.
COPY docker/install_subsyncer.py ./docker/
RUN python docker/install_subsyncer.py

# Copy application code
COPY backend/ ./backend/
COPY execution/ ./execution/
COPY frontend/ ./frontend/
COPY CHANGELOG.md LICENSE ./
COPY docs/ABOUT.md ./docs/ABOUT.md

# Set environment variables for config/cache/logs defaults
ENV CONFIG_DIR=/config
ENV CACHE_DIR=/cache
ENV LOGS_DIR=/logs
ENV HOST=0.0.0.0
ENV PORT=8000

# Probe the API with Python's standard library; no curl package is required.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["python", "-c", "import os, urllib.request; url = 'http://127.0.0.1:' + str(int(os.environ.get('PORT', '8000'))) + '/api/status'; urllib.request.urlopen(url, timeout=3).read()"]

# Set ownership to non-root user
RUN chown -R appuser:appgroup /app /media /config /cache /logs

# Switch to non-root user
USER appuser

# Expose the API port
EXPOSE 8000

LABEL org.opencontainers.image.description="Scan movies and TV shows, search subtitle providers and manage subtitles in a self-hosted web app."

# Command to run the application
# We use -u for unbuffered output to ensure logs appear in Docker logs immediately
CMD ["python", "-u", "-m", "backend.main"]
