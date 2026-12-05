FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m bot && chown -R bot /app
USER bot
CMD ["python", "main.py", "run", "-c", "config.yaml"]
