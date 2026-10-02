# Smart Frame

ESP32-S3에 연결한 7.3인치 컬러 E-Paper 액자(GooDisplay GDEP073E01, Spectra 6)에 보여줄 사진을 관리하고, **패널의 6색에 맞게 디더링한 이미지**를 URL로 내려주는 FastAPI 서버입니다.

- 웹 관리 페이지에서 사진을 올리고(아이폰 HEIC 포함), 크롭·보정을 하고, 6색 결과를 미리 봅니다.
- 서버가 리사이즈·보정·디더링·회전·패킹을 모두 처리합니다. ESP32는 받은 192,000바이트를 그대로 패널에 쓰면 됩니다.
- 액자는 정해진 시각에 스스로 깨어나 URL을 호출합니다. 서버는 다음 사진을 고르고(랜덤, 한 바퀴 돌 때까지 중복 없음), 다음에 깨어날 시각을 헤더로 알려줍니다.
- ESP32 펌웨어는 **별도 프로젝트**입니다. 이 저장소는 서버와 그 HTTP 계약만 다룹니다.

```
 관리자 ──HTTPS──▶ NPM ──▶ ┌────────────────────────┐
                           │  FastAPI (이 저장소)    │   SQLite + 사진 파일
 ESP32 ───HTTP(LAN)──────▶ │  웹 관리 페이지 / API    │
   GET /api/v1/device/frame└────────────────────────┘
```

## 빠른 시작 (개발 PC)

Python 3.14에서 개발했습니다. 아래는 bash(Git Bash) 기준입니다.

```bash
# 1. 가상환경과 패키지
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m pip install pytest          # 테스트용

# 2. 설정 파일
cp .env.example .env
.venv/Scripts/python.exe -m app.cli hash-password       # 출력된 ADMIN_PASSWORD_HASH='…' 한 줄을 .env 에 붙여넣기
#    SESSION_SECRET 도 임의의 긴 문자열로 바꾸세요

# 3. 실행
.venv/Scripts/fastapi.exe dev
```

브라우저에서 `http://localhost:8000`을 열고 비밀번호로 로그인합니다. 개발 모드에서는 `http://localhost:8000/docs`에서 API 문서도 볼 수 있습니다.

1. **사진** 화면에서 사진을 올립니다. 한 장이면 바로 편집 화면으로 넘어갑니다.
2. 크롭 박스와 슬라이더를 조절해 오른쪽의 6색 미리보기를 확인하고 **저장**합니다.
3. **액자** 화면에서 액자를 등록하면 토큰이 한 번만 표시됩니다. 복사해 두세요.
4. 같은 화면의 "6색 줄무늬 보내기"를 켜면 사진 대신 컬러바를 내려줍니다. 실제 패널에 연결해서 색과 방향이 맞는지 확인할 때 씁니다.

디바이스 호출을 PC에서 흉내 내 보려면:

```bash
curl -H "Authorization: Bearer <토큰>" -o frame.bin -D - http://localhost:8000/api/v1/device/frame
ls -l frame.bin     # 192000 바이트면 정상 (사진이 없으면 204)
```

> 같은 사진이 계속 나온다면 정상입니다. 10분 안의 재호출은 같은 사진을 돌려줍니다(재시도 가드). 호출마다 바꿔 보려면 `.env`에 `MIN_ADVANCE_SEC=0`을 넣으세요.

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

세부 규격은 [docs/TRD.md](docs/TRD.md)의 §5.5와 §7을 보세요.

## 설정

`.env` 또는 환경변수로 설정합니다 (환경변수가 우선). 자주 쓰는 값:

| 키 | 설명 |
|---|---|
| `ADMIN_PASSWORD_HASH` | 관리자 비밀번호의 argon2 해시. `$`가 많아서 **작은따옴표로 감쌉니다** |
| `SESSION_SECRET` | 로그인 세션 서명 키 |
| `PUBLIC_BASE_URL` | 외부에서 접속하는 HTTPS 주소 |
| `ROTATION` | 패널 방향 `90` 또는 `270`. 바꾸면 저장된 사진을 다시 저장(렌더)해야 반영됨 |
| `DITHER_PALETTE` | 패널 실측 팔레트 `r,g,b;…` 6개. 비우면 기본값 |
| `MIN_ADVANCE_SEC` | 재시도 가드 시간(초, 기본 600) |
| `SESSION_COOKIE_SECURE` | 로그인 쿠키 `Secure` 속성. 비우면(기본) 요청별로 정해서, **HTTPS(NPM)로 들어오면 `Secure`, 내부망 `http://<NAS IP>:8800` 직접 접속이면 없음**이라 둘 다 로그인됨 |

전체 목록은 `.env.example`과 `app/config.py`를 보세요.

## 배포 (NAS Docker)

UGREEN DXP2800(Intel N100) NAS에 Docker로 올리고, HTTPS는 Nginx Proxy Manager가 맡는 구성입니다. 포트는 **8800으로 고정**입니다.

```bash
# 개발 PC에서 이미지 빌드 후 업로드 (소스가 들어 있으니 비공개 저장소 권장)
docker build -t parktaeyoul/smart-frame:latest .
docker push parktaeyoul/smart-frame:latest

# NAS 에서 (docker-compose.yml 과 .env 를 /volume1/docker/smart_frame/ 에 둔다)
docker compose pull && docker compose up -d
```

- NAS에 `/volume1/docker/smart_frame/.env`(비밀 값)와 `data` 폴더를 만들어 둡니다. `.env.example`을 참고하세요.
- NPM은 `<NAS IP>:8800`으로 프록시하고 Advanced에 `client_max_body_size 35m;`를 넣습니다.
- ESP32는 LAN에서 `http://<NAS IP>:8800/api/v1/device/frame`으로 접속합니다. 공유기에서 8800은 포워딩하지 않습니다.
- 프록시를 거친 디바이스 API 요청은 올바른 토큰이어도 404로 숨깁니다 (`DEVICE_LAN_ONLY`).
- 메모리 제한은 1G입니다. 48MP 아이폰 HEIC가 512M에서 메모리 부족으로 죽는 것을 실측으로 확인했습니다.

자세한 절차와 검증 결과는 [docs/TRD.md](docs/TRD.md)의 §8을 보세요.

## 프로젝트 구조

```
app/
├─ main.py            앱 생성, 미들웨어, 라우터 등록
├─ config.py          설정 (환경변수 / .env)
├─ routers/           auth, photos, devices, device(ESP32용), pages(웹 화면)
├─ services/          imaging(크롭·보정·디더링·패킹), photos, picker(사진 선택), schedule, palette, storage
├─ templates/ static/ Jinja2 템플릿, 바닐라 JS, Cropper.js (빌드 도구 없음)
└─ cli.py             hash-password, create-device
docs/TRD.md           기술 요구사항·설계 문서
tests/                pytest
Dockerfile, docker-compose.yml   NAS 배포용
```

## 알아둘 점

- **패널 색상 코드와 방향은 아직 실물에서 검증하지 못했습니다.** 처음 패널을 연결하면 위의 "6색 줄무늬"로 색과 방향을 확인하세요. 방향이 반대면 `ROTATION=270`으로 바꿉니다.
- 디더링 팔레트는 근사 실측값이라 실제 패널과 색이 다를 수 있습니다. 패널을 측정하면 `DITHER_PALETTE`로 교체하세요.
- 로그인 제한이 메모리 기반이라 **워커는 1개**로 실행해야 합니다.
- 내부망에서 `http://<NAS IP>:8800`으로 관리 화면에 로그인할 수 있습니다. 다만 HTTP라서 비밀번호가 평문으로 오가니, 신뢰하지 않는 기기가 있는 LAN이면 HTTPS 도메인으로만 접속하세요.

## 문서

- [docs/TRD.md](docs/TRD.md) — 요구사항, 설계, API 명세, 보안, 배포, 테스트, 리스크, 미결 사항
- [docs/esp32 개발 참고사항.md](<docs/esp32 개발 참고사항.md>) — ESP32 펌웨어 개발용: URL, 요청·응답 규격, 데이터 포맷, 시간·슬립, 오류 처리, 테스트 방법
- [CLAUDE.md](CLAUDE.md) — 이 저장소에서 Claude Code로 작업할 때의 안내
