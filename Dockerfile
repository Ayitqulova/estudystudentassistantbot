FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Tashkent

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Root bo'lmagan foydalanuvchi; data/ va logs/ docker-compose'da tashqi papkaga ulanadi
RUN useradd --create-home --uid 1000 bot && mkdir -p data logs && chown -R bot:bot /app
USER bot

CMD ["python", "main.py"]
