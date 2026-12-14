# Smart Frame

ESP32-S3와 7.3인치 6색 전자종이(GooDisplay GDEP073E01, E Ink Spectra 6)로 만든 사진 액자입니다. 이 저장소에는 **사진 서버(FastAPI)와 ESP32 펌웨어(Arduino)**가 함께 들어 있습니다.

- 휴대폰으로 웹 관리 화면에 사진을 올리고(아이폰 HEIC 포함), 크롭하고, 6색으로 어떻게 보일지 미리 본 뒤 저장합니다.
- 서버가 리사이즈·보정·**6색 디더링**·회전·패킹을 모두 처리합니다. ESP32는 받은 192,000바이트를 그대로 패널에 보내기만 합니다.
- 액자는 정해진 시각(기본 07:00, 18:00)에 스스로 깨어나 다음 사진을 받고 다시 잠듭니다. 사진은 무작위로, 한 바퀴 다 돌 때까지 중복 없이 나옵니다.
- 사진 아래에 날씨·미세먼지 띠를 붙입니다 (Open-Meteo, 또는 공공데이터포털 키가 있으면 기상청·에어코리아).

```
 관리자(휴대폰) ──HTTPS──▶ 리버스 프록시 ──▶ ┌────────────────────────┐
                                           │  FastAPI 서버           │   SQLite + 사진 파일
 ESP32 액자 ───HTTP(집 안 LAN)───────────▶ │  웹 관리 페이지 / API    │
   GET /api/v1/device/frame                └────────────────────────┘
```

## 준비물

| 부품 | 메모 |
|---|---|
| GooDisplay GDEP073E01 | 7.3", 800×480, 6색(검정·흰색·노랑·빨강·파랑·초록), 50핀 FPC, SPI |
| 패널 연결(FPC 어댑터) 보드 | SPI 핀을 꺼낼 수 있는 것 |
| ESP32-S3 **N16R8** | 화면 한 장(192KB) 버퍼를 PSRAM에 둡니다 |
| 3핀 버튼 모듈 (선택) | 자고 있는 액자를 깨워 바로 다음 사진으로 |
| 서버 | Python이 도는 PC 또는 Docker가 되는 NAS |

## 빠른 시작: 서버 (개발 PC)

Python 3.14에서 개발했습니다. 아래는 bash(Windows는 Git Bash) 기준입니다.

```bash
# 1. 가상환경과 패키지
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt     # macOS/Linux: .venv/bin/python
.venv/Scripts/python.exe -m pip install pytest                   # 테스트용

# 2. 설정 파일
cp .env.example .env
.venv/Scripts/python.exe -m app.cli hash-password   # 출력된 .env 용 ADMIN_PASSWORD_HASH='…' 줄을 .env 에 붙여넣기
#    SESSION_SECRET 도 임의의 긴 문자열로 바꾸세요

# 3. 실행
.venv/Scripts/fastapi.exe dev
```

브라우저에서 `http://localhost:8000`을 열고 비밀번호로 로그인합니다. 개발 모드에서는 `http://localhost:8000/docs`에서 API 문서도 볼 수 있습니다.

1. **사진** 화면에서 사진을 올립니다. 한 장이면 바로 편집 화면으로 넘어갑니다.
2. 크롭 박스와 슬라이더를 조절해 오른쪽의 6색 미리보기를 확인하고 **저장**합니다.
3. **액자** 화면에서 액자를 등록하면 토큰이 한 번만 표시됩니다. 복사해 두세요 (펌웨어 설정에 씁니다).
4. 같은 화면의 "6색 줄무늬 보내기"를 켜면 사진 대신 컬러바를 내려줍니다. 패널을 처음 연결했을 때 색과 방향을 확인하는 용도입니다.

ESP32 없이 PC에서 액자 호출을 흉내 내 보려면:

```bash
curl -H "Authorization: Bearer <토큰>" -o frame.bin -D - http://localhost:8000/api/v1/device/frame
ls -l frame.bin     # 192000 바이트면 정상 (사진이 없으면 204)
```

> 같은 사진이 계속 나온다면 정상입니다. 10분 안의 재호출은 같은 사진을 돌려줍니다(재시도 가드). 호출마다 바꿔 보려면 `.env`에 `MIN_ADVANCE_SEC=0`을 넣으세요.

## 빠른 시작: 펌웨어

자세한 내용은 [esp32/README.md](esp32/README.md)를 보세요. 요약하면:

1. Arduino IDE 2.x + Boards Manager의 `esp32`(Espressif) 3.x. 추가 라이브러리는 없습니다.
2. 보드 `ESP32S3 Dev Module`, Flash `16MB`, PSRAM **`OPI PSRAM`**.
3. 배선 (기본값, `esp32/smart_frame/config.h`에서 변경):

   | 패널 | SCK | MOSI | CS | DC | RST | BUSY | 깨우기 버튼 OUT |
   |---|---|---|---|---|---|---|---|
   | GPIO | 12 | 11 | 10 | 9 | 8 | 7 | 21 |

4. 업로드하면 설정 모드가 됩니다. 휴대폰으로 Wi-Fi `SmartFrame-Setup`(비밀번호 `smartframe`)에 붙어서 Wi-Fi, 서버 주소(`http://<서버 IP>:8800/api/v1/device/frame`), 액자 토큰을 입력합니다. 비밀 값은 소스가 아니라 ESP32의 NVS에 저장됩니다.

## 테스트

```bash
.venv/Scripts/python.exe -m pytest -q                                          # 전체
.venv/Scripts/python.exe -m pytest tests/test_photos.py::test_render_saves_frame -q   # 하나만
```

## 디바이스 API 요약

`GET /api/v1/device/frame` (LAN 직접 접속 전용)

| | |
|---|---|
| 인증 | `Authorization: Bearer <토큰>` |
| 응답 | `200` 192,000바이트(패널 네이티브 800×480, 4bpp) · `304` 표시 중인 것과 같음 · `204` 보여줄 사진 없음 |
| 변경 감지 | 응답의 `ETag`를 저장했다가 다음 호출에 `If-None-Match`로 보내면 같을 때 `304` |
| 시간 안내 | `X-Server-Time`(epoch 초), `X-Sleep-Seconds`(다음 갱신 시각까지 권장 대기 초) |
| 선택 헤더 | `X-Battery-Mv`, `X-Rssi`, `X-Fw-Version` (관리 화면에 표시) |

세부 규격은 [docs/TRD.md](docs/TRD.md)의 §5.5와 §7, 펌웨어 쪽 설명은 [docs/esp32 개발 참고사항.md](<docs/esp32 개발 참고사항.md>)를 보세요.

## 설정

`.env` 또는 환경변수로 설정합니다 (환경변수가 우선). 자주 쓰는 값:

| 키 | 설명 |
|---|---|
| `ADMIN_PASSWORD_HASH` | 관리자 비밀번호의 argon2 해시. `$`가 많아서 `.env`에서는 **작은따옴표로 감싸고**, docker-compose 에서는 **`$`를 `$$`로** 씁니다 (`hash-password`가 두 형식을 모두 출력) |
| `SESSION_SECRET` | 로그인 세션 서명 키 |
| `PUBLIC_BASE_URL` | 외부에서 접속하는 HTTPS 주소 |
| `ROTATION` | 패널 방향 `90` 또는 `270`. 바꾸면 저장된 사진을 다시 저장(렌더)해야 반영됨 |
| `FRAME_MM`, `MAT_MM` | 액자 크기와 매트 폭(mm). 매트가 가리는 영역을 비우고 그 안에 사진을 배치. `FRAME_MM`을 비우면 패널 전체 |
| `WEATHER_ENABLED`, `WEATHER_LAT`, `WEATHER_LON` | 날씨 띠 사용 여부와 위치 |
| `DATA_GO_KR_KEY` | 공공데이터포털 서비스 키. 있으면 기상청·에어코리아, 없으면 Open-Meteo |
| `DITHER_PALETTE` | 패널 실측 팔레트 `r,g,b;…` 6개. 비우면 기본값 |
| `MIN_ADVANCE_SEC` | 재시도 가드 시간(초, 기본 600) |
| `SESSION_COOKIE_SECURE` | 비우면(기본) 요청별로 정해서, HTTPS(프록시)로 들어오면 `Secure`, 내부망 `http://<IP>:8800` 직접 접속이면 없음이라 둘 다 로그인됨 |

전체 목록은 `.env.example`과 `app/config.py`를 보세요.

## 배포 (Docker, Portainer)

NAS(UGREEN DXP2800, Intel N100)의 Portainer 스택으로 운영하고, HTTPS는 Nginx Proxy Manager(NPM)가 맡는 구성입니다. 포트는 **8800으로 고정**입니다.

```bash
# 이미지 빌드 후 업로드 (x86-64 NAS 기준. ARM 장비면 그 아키텍처로 빌드)
docker build -t your-dockerhub-id/smart-frame:latest .
docker push your-dockerhub-id/smart-frame:latest
```

1. `docker-compose.yml`의 `image:`를 위에서 올린 이름으로 바꿉니다.
2. Portainer → Stacks → Add stack → Web editor에 붙여넣고, `environment:`의 `<...>` 값을 채워 Deploy합니다.
   - 비밀 값은 `env_file` 대신 `environment:`에 직접 씁니다. Portainer는 `env_file` 경로를 자기 컨테이너 안에서 찾고, 화면의 "Environment variables" 칸은 `${VAR}` 치환에만 쓰입니다.
   - compose는 값 안의 `$`를 변수로 치환하므로 **`$`는 `$$`로** 씁니다. `ADMIN_PASSWORD_HASH`는 `hash-password`의 compose 용 출력을 그대로 붙여넣으세요. 확인: `docker exec smart-frame printenv ADMIN_PASSWORD_HASH`
   - 값을 채운 compose 파일은 저장소에 커밋하지 마세요.
3. 호스트에 데이터 폴더를 만들고, compose의 `/path/to/smart_frame/data`를 그 절대 경로로 바꿉니다 (예: `/volume1/docker/smart_frame/data`).

- NPM은 `<NAS IP>:8800`으로 프록시하고 Advanced에 `client_max_body_size 35m;`를 넣습니다.
- 처음 NPM으로 접속한 뒤 `docker logs smart-frame`에 내 공인 IP가 찍히는지 확인합니다. 사설 IP(172.x 등)가 찍히면 그 대역을 `FORWARDED_ALLOW_IPS`에 추가합니다.
- ESP32는 LAN에서 `http://<NAS IP>:8800/api/v1/device/frame`으로 접속합니다. 공유기에서 8800은 포워딩하지 않습니다.
- 프록시를 거친 디바이스 API 요청은 올바른 토큰이어도 404로 숨깁니다 (`DEVICE_LAN_ONLY`).
- 메모리 제한은 1G입니다. 48MP 아이폰 HEIC가 512M에서 메모리 부족으로 죽는 것을 실측으로 확인했습니다.

Docker 없이 PC에서 계속 돌려도 됩니다. 그때는 `fastapi run --port 8800`처럼 워커 1개로 실행하세요.

## 프로젝트 구조

```
app/
├─ main.py            앱 생성, 미들웨어, 라우터 등록
├─ config.py          설정 (환경변수 / .env)
├─ routers/           auth, photos, devices, device(ESP32용), pages(웹 화면)
├─ services/          imaging(크롭·보정·디더링·패킹), photos, picker(사진 선택), schedule,
│                     palette, layout(매트 창 배치), weather·weatherstrip·publicdata(날씨 띠), storage
├─ templates/ static/ Jinja2 템플릿, 바닐라 JS, Cropper.js (빌드 도구 없음)
├─ assets/fonts/      Pretendard (날씨 띠 글꼴)
└─ cli.py             hash-password, create-device
esp32/smart_frame/    Arduino 펌웨어 (패널 드라이버, 설정 포털)
docs/                 TRD(설계 문서), ESP32 개발 참고사항
tests/                pytest
Dockerfile, docker-compose.yml
```

## 알아둘 점

- 처음 패널을 연결하면 "6색 줄무늬"로 색과 방향을 확인하세요. 방향이 반대면 `ROTATION=270`으로 바꿉니다.
- 디더링 팔레트는 근사값이라 패널마다 색이 다를 수 있습니다. 패널을 측정하면 `DITHER_PALETTE`로 교체하세요.
- 로그인 제한이 메모리 기반이라 **워커는 1개**로 실행해야 합니다.
- 내부망 `http://<NAS IP>:8800`으로도 관리 화면에 로그인할 수 있지만 HTTP라서 비밀번호가 평문으로 오갑니다. 신뢰하지 않는 기기가 있는 LAN이면 HTTPS 도메인으로만 접속하세요.
- ESP32의 Wi-Fi 비밀번호와 토큰은 NVS에 암호화 없이 저장됩니다. 기기를 잃어버리면 관리 화면에서 토큰을 재발급하세요.

## 문서

- [docs/TRD.md](docs/TRD.md) — 요구사항, 설계, API 명세, 보안, 배포, 테스트, 리스크, 미결 사항
- [docs/esp32 개발 참고사항.md](<docs/esp32 개발 참고사항.md>) — 펌웨어 개발용: URL, 요청·응답 규격, 데이터 포맷, 시간·슬립, 오류 처리, 패널 구동
- [esp32/README.md](esp32/README.md) — 펌웨어 빌드·배선·설정 모드
- [CLAUDE.md](CLAUDE.md) — 이 저장소에서 Claude Code로 작업할 때의 안내

## 라이선스

이 저장소의 코드는 [MIT 라이선스](LICENSE)입니다. 함께 들어 있는 외부 자료는 각자의 라이선스를 따릅니다.

- 날씨 띠 글꼴 Pretendard는 SIL Open Font License 1.1입니다 ([app/assets/fonts/LICENSE.txt](app/assets/fonts/LICENSE.txt)).
- Cropper.js는 MIT 라이선스입니다 (`app/static/` 에 포함).
