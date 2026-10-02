FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    NUMBA_CACHE_DIR=/tmp/numba \
    DATA_DIR=/data \
    ENV=production

WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
RUN mkdir -p /data

# 사진·DB 는 /data 볼륨에만 쓴다. 비루트 사용자로 돌리려면 compose 의 `user:` 로 지정한다.
VOLUME /data
EXPOSE 8800

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8800/healthz', timeout=3)"

# 포트는 8800 으로 고정 (ESP32 와 NPM 이 같은 포트를 쓴다).
# 워커는 1개 (SQLite, 메모리 로그인 제한이 단일 프로세스를 전제로 한다).
# 프록시 뒤의 실제 클라이언트 IP 는 FORWARDED_ALLOW_IPS(환경변수)에 적은 주소에서 온 요청만 신뢰한다.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8800", "--proxy-headers"]
