FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
ENV WX_HOST=0.0.0.0 \
    WX_UPLOAD_DIR=/app/data/uploads
EXPOSE 8000
CMD ["python", "main.py"]
