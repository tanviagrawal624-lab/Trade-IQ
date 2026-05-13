FROM python:3.11-slim

WORKDIR /app

# Install system dependencies required by pdfplumber and pytesseract
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    tesseract-ocr \
    libtesseract-dev \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt

# Upgrade pip and install Python dependencies
RUN pip install --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy the entire backend into /app
COPY backend/ .

# Ensure Python finds the modules in the current directory
ENV PYTHONPATH=/app

EXPOSE 8000

# Render will automatically override the exposed port but we fall back to 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
