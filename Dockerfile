FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV UFQ_HOST=0.0.0.0 UFQ_DB=/data/ufq.db UFQ_NO_DOTENV=1
VOLUME /data
EXPOSE 8000
CMD ["python", "run.py"]
