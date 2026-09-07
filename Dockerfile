# QarzSaathi — Production Container
# Builds a single image that serves the FastAPI backend and the static dashboard/chat UI.
#
# Build:  docker build -t qarzsaathi .
# Run:    docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... qarzsaathi

FROM python:3.11-slim

# Install system dependencies for Tesseract OCR and Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    libtesseract-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy dependency list first for better Docker layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the entire application
COPY . .

# Set environment defaults (override at runtime)
ENV PYTHONUNBUFFERED=1
ENV PORT=8000

# Expose the FastAPI port
EXPOSE 8000

# Start the FastAPI backend + static file serving via uvicorn.
# The dashboard/chat HTML files are served from ./dashboard by FastAPI's StaticFiles mount.
CMD ["uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
