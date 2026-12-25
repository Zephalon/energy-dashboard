# MQTT bridge only (manage.py bridge), the web app runs on Passenger without Docker
FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt requirements-bridge.txt ./
RUN pip install --no-cache-dir -r requirements-bridge.txt
COPY manage.py ./
COPY app ./app
CMD ["python", "manage.py", "bridge"]
