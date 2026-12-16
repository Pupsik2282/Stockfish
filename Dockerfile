FROM python:3.11-slim

# Устанавливаем Stockfish в систему
RUN apt-get update && apt-get install -y stockfish && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Копируем и устанавливаем Python-зависимости
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копируем код вашего API
COPY . .

# Открываем порт (Fly.io по умолчанию ожидает порт, указанный в fly.toml)
EXPOSE 8080

# Команда для запуска сервера. Важно: --host 0.0.0.0
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
