FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN --mount=type=secret,id=ca,target=/etc/ssl/certs/ca-certificates.crt pip install --no-cache-dir -r requirements.txt
RUN --mount=type=secret,id=ca,target=/etc/ssl/certs/ca-certificates.crt curl -fsSL https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip -o speech.zip && echo '30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498  speech.zip' | sha256sum -c - && unzip -q speech.zip && mv vosk-model-small-en-us-0.15 model && rm speech.zip
COPY app.py source.py login.html index.html ./
RUN useradd -m worker && mkdir media && chown worker media
USER worker
ENV PORT=3000
CMD ["sh","-c","test -n \"$BACCHI_PASSWORD\" && exec gunicorn -w 1 --threads 6 --timeout 300 -b 0.0.0.0:$PORT app:app"]
