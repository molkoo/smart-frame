# TRD: Smart Frame 이미지 서버 (FastAPI) + ESP32-S3 E-Paper 디지털 액자

| 항목 | 내용 |
|---|---|
| 문서 버전 | v1.2 |
| 작성일 | 2026-10-02 |
| 범위 | FastAPI 백엔드 + 웹 관리 페이지 (사진 업로드·관리, 서버 디더링, 디바이스용 이미지 URL). **ESP32-S3 펌웨어는 별도 프로젝트**이며 이 문서는 서버가 제공하는 HTTP 계약(§7)까지만 다룬다 |
| 상태 | **M1~M4 구현 완료** (이미지 처리, DB·인증, 사진/디바이스 API, 웹 UI, 디바이스 응답). **M5(NAS 배포)는 앱 컨테이너(Dockerfile·compose·프록시 대응 코드)를 개발 PC의 Docker에서 빌드·실행 검증까지 완료**, NAS 실배포와 NPM·인증서 설정은 아직. 패널 색 코드·방향은 실물에서 확인함 (§12 O1·O2 해소) |

> 이 문서는 v0.3에서 현재 구현에 맞춰 아홉 차례(v0.4 구현 반영, v0.5 NPM 전제, v0.6 NAS 기종·Docker 검증, v0.7 호스트 포트 설정, v0.8 NPM 네트워크 연결, v0.9 NAS용 compose 단일화·포트 8800 고정, v1.0 기존 compose 형식 적용·메모리 실측, v1.1 로그인 쿠키 Secure 설정, v1.2 쿠키 Secure 요청별 자동 결정) 갱신했다. 요구사항 표에서 **"(미구현)"** 표시가 없는 항목은 구현되어 있다. 바뀐 내용은 부록 A에 정리했다.

---

## 0. 확정된 결정 사항

| # | 항목 | 결정 |
|---|---|---|
| D1 | 디스플레이 | GooDisplay **GDEP073E01** — 7.3" E Ink Spectra 6 (E6), 800×480, 6색 |
| D2 | MCU / 펌웨어 | ESP32-S3, ESP-IDF — **별도 프로젝트에서 개발 (이 프로젝트 범위 밖)** |
| D3 | 거치 방향 | **세로 고정 (논리 해상도 480×800)**. 서버가 90°(또는 270°) 회전해 패널 네이티브(800×480)로 전송. 회전 방향은 **전역 설정 `ROTATION`** (디바이스별 아님) |
| D4 | 액자 위치 | 서버와 **같은 집 LAN** → 디바이스는 내부 IP로 HTTP 접속 |
| D5 | 서버 장비 | **UGREEN DXP2800** (Intel N100, **x86-64**) NAS의 Docker |
| D6 | 외부 접속 | **포트포워딩 + DDNS + Nginx Proxy Manager(NPM)** — HTTPS·도메인은 이미 운영 중인 NPM이 맡고, 이 프로젝트는 앱 컨테이너만 제공한다. 관리자(사진 업로드) 용도로만 외부 노출 |
| D7 | 기상 방식 | 디바이스가 **RTC 타이머로 스스로 깨어나** 서버를 호출한다 (deep sleep 중에는 Wi-Fi가 꺼지므로 서버가 깨울 수 없음). 전원·sleep·재시도 처리는 펌웨어 소관 |
| D8 | 갱신 | 하루 1~2회. 갱신 시각 목록을 **웹에서 설정** (기본 `07:00`, `18:00`, KST)하고, 서버는 이를 **응답 헤더로 안내만** 한다 (`X-Server-Time`, `X-Sleep-Seconds`). 실제 기상 시각은 펌웨어가 결정 |
| D9 | 순환 | **랜덤 + 중복 회피** (모든 사진이 한 번씩 나올 때까지 반복 없음) |
| D10 | 사진 입력 | **웹 관리 페이지 업로드** (스마트폰 브라우저 포함, 아이폰 HEIC 지원) |
| D11 | 가로 사진 처리 | 웹에서 **3:5 크롭 영역 직접 지정** (기본값 중앙 크롭) |
| D12 | 보정 | **사진별** 밝기·대비·채도·감마·입체감·선명도·디더링 방식 조절 + **6색 결과 미리보기** 후 저장 |
| D13 | 관리자 인증 | **단일 관리자 비밀번호** + 세션 쿠키 + 로그인 시도 제한 |
| D14 | 액자 수 | 1대. 데이터 모델은 여러 대를 허용하되 UI는 첫 번째 디바이스만 표시 |
| D15 | 디더링 | **순수 RGB 6색 표준 Floyd–Steinberg(`rgb_fs`)** (Numba), 사용자 샘플 결과를 분석해 재현. 이전 Lab 방식은 `floyd_steinberg`로 유지. Atkinson은 채택하지 않음 (§5.3) |

---

## 1. 개요

### 1.1 목적
이 서버가 하는 일은 세 가지다.
1. **사진 업로드·관리** — 웹 관리 페이지에서 올리고, 크롭·보정하고, 켜고 끄고, 지운다.
2. **서버 디더링** — 사진을 패널(6색, 세로 480×800)에 맞춰 디더링하고 패널 네이티브 포맷으로 패킹해 둔다.
3. **이미지 URL 제공** — ESP32가 고정 URL을 호출하면 디더링된 이미지를 그대로 내려준다.

### 1.2 설계 원칙
1. **무거운 연산은 서버에서** — 디코딩, 크롭, 리사이즈, 보정, 디더링, 회전, 패킹은 모두 서버. 디바이스는 받은 바이트를 그대로 패널에 전송하면 된다.
2. **URL 호출 1회 = 이미지 1장** — 메타 조회 없이 GET 한 번으로 이미지 본문을 받는다. 표시 중인 것과 같으면 `304`.
3. **서버는 응답만 한다** — 서버는 디바이스를 깨우거나 푸시하지 않는다. 언제 호출할지는 펌웨어가 정하고, 서버는 현재 시각과 권장 대기 시간을 헤더로 알려줄 뿐이다.
4. **재시도에 안전** — 짧은 간격의 반복 호출은 같은 사진을 받는다 (§5.6).
5. **단순한 운영** — 단일 컨테이너(FastAPI) + SQLite + 파일시스템. HTTPS는 기존 NPM을 쓴다.

### 1.3 범위 밖
- **ESP32-S3 펌웨어 전체** (Wi-Fi, 패널 드라이버, deep sleep, 재시도, 배터리 관리) — 별도 프로젝트.
- 향후 검토: 폴더 감시/구글 포토 연동, 다중 사용자 계정, 액자별 앨범, 얼굴 인식 자동 크롭, 원격지(다른 네트워크) 액자, 디바이스별 회전·해상도.

---

## 2. 시스템 구성

```
        인터넷                                  집 LAN
┌──────────────┐  HTTPS 443   ┌────────┐   ┌───────────────── NAS (Docker) ─────────────────┐
│ 관리자 폰/PC  │ ───────────▶ │ 공유기  │──▶│ NPM ─────────▶ FastAPI app :8800               │
└──────────────┘  DDNS 도메인  │ 포트포워딩│   │  (TLS 종료,      ├ 웹 관리 페이지 (Jinja2)       │
                              └────────┘   │   device 차단)    ├ 관리 API / 이미지 처리(Pillow) │
                                           │                  └ SQLite + /data 볼륨          │
┌──────────────────┐  HTTP (내부 IP:8800)   │                         ▲                      │
│ ESP32-S3 + E6 패널│ ──────────────────────┼─────────────────────────┘                      │
└──────────────────┘  GET /api/v1/device/frame                                               │
                                           └────────────────────────────────────────────────┘
```

> 그림의 NPM·공유기·NAS 구성은 M5 목표 구조다. NPM과 인증서는 사용자가 관리하고, 이 저장소는 앱 컨테이너(`Dockerfile`, `docker-compose.yml`)를 제공한다.

- **디바이스 경로**: `http://<NAS 내부 IP>:8800/api/v1/device/frame` — LAN 전용, 평문 HTTP + 디바이스 토큰. NAS에서는 포트를 **8800으로 고정**한다 (NAS에 8000을 쓰는 서비스가 이미 있음).
- **관리자 경로**: `https://<DDNS 도메인>/` — NPM이 TLS 종료 후 app 컨테이너로 프록시. 디바이스 API는 외부에서 도달할 수 없어야 한다 (NPM 설정 + 앱의 `DEVICE_LAN_ONLY` 이중 차단, §6.1).

### 2.1 하드웨어 사양

| 항목 | 값 | 비고 |
|---|---|---|
| 패널 | GooDisplay GDEP073E01 (Spectra 6) | |
| 네이티브 해상도 | 800 × 480 | 논리 해상도(세로 거치) 480 × 800 |
| 색상 | Black, White, Yellow, Red, Blue, Green | 6색 |
| 픽셀 포맷 | 4bpp, 1바이트 = 2픽셀 | 프레임 1장 = 800×480/2 = **192,000 바이트** |
| 전체 갱신 시간 | **15~22초**(공식 제품 페이지), 갱신 중 깜빡임 | 부분 갱신 없음(서버는 전체 프레임만 전송). 공식 샘플은 전체 갱신마다 재초기화를 요구 |
| 동작 온도 | **0~50℃** (보관 -25~60℃, 공식 제품 페이지) | 추운 곳·온도 변화가 큰 곳에서는 표시가 불안정할 수 있음. 동작 전압 3.3V, 소비전력은 공식 페이지에 TBD |
| MCU | ESP32-S3 (N16R8) | 펌웨어는 별도 프로젝트. 서버와의 계약은 §7 |

**색상 코드 (패널에 보내는 니블 값)** — **GooDisplay 공식 ESP32 샘플 코드와 일치한다** (공식 `Display_EPD_W21.h`의 4비트 정의와 `Color_get()` 매핑, 샘플 2종 확인). 공식 제품 페이지도 이 패널을 6색(E Ink Spectra 6)으로 소개한다. **실물 패널에서도 색 순서가 맞게 나오는 것을 확인했다 (O1 해소).** 새로 조립했을 때는 관리 페이지의 "6색 줄무늬 보내기"(테스트 패턴)로 확인한다. 자세한 대조 내용은 `docs/esp32 개발 참고사항.md` §5.2, §9.5, §15.

| 코드 | 색 | 디더링 RGB (근사 실측값) |
|---|---|---|
| `0x0` | Black | (25, 30, 33) |
| `0x1` | White | (232, 232, 232) |
| `0x2` | Yellow | (239, 222, 68) |
| `0x3` | Red | (178, 19, 24) |
| `0x5` | Blue | (33, 87, 186) |
| `0x6` | Green | (18, 95, 32) |

> `0x4`는 보내지 않는다. 공식 샘플에도 `0x4`는 없다 (코드가 연속이 아님에 주의: 0,1,2,3,5,6). 서드파티 Rust 드라이버(`gdep073e01`)는 7색 변형으로 `Orange = 0x04`를 정의하지만 공식 샘플·제품 페이지와 맞지 않아 따르지 않았다. 공식 헤더에는 `Clean`(`0x07`)도 있으나 샘플에서 주석 처리된 호출에만 나오며 서버는 보내지 않는다.
> RGB는 E Ink Spectra 6의 일반적인 근사 실측값이다. 순수 RGB(255,0,0 등)보다 실제 패널 색에 가깝다. 사용하는 패널을 직접 측정하면 `DITHER_PALETTE`로 교체한다 (O3).

---

## 3. 기능 요구사항

### 3.1 디바이스 연동
| ID | 요구사항 | 우선순위 |
|---|---|---|
| FR-D1 | 디바이스는 고정 URL에 GET 1회로 패널 네이티브 포맷(4bpp raw, 192,000B) 이미지를 받는다 | Must |
| FR-D2 | 표시 중인 이미지와 같으면 `304 Not Modified`를 반환해 다운로드·패널 갱신을 생략한다 (`ETag` / `If-None-Match`) | Must |
| FR-D3 | 모든 응답에 서버 현재 시각(`X-Server-Time`)과 다음 갱신 시각까지의 권장 대기 시간(`X-Sleep-Seconds`)을 포함한다. 펌웨어는 둘 중 편한 쪽을 쓰거나 무시할 수 있다 | Must |
| FR-D4 | 디바이스별 Bearer 토큰으로 인증한다 | Must |
| FR-D5 | 호출할 때마다 다음 사진으로 넘어가되, 짧은 간격(기본 10분) 안의 재호출은 같은 사진을 반환한다 | Must |
| FR-D6 | 요청 헤더로 배터리 전압·RSSI·펌웨어 버전을 보내면 기록해 관리 페이지에 표시한다 (선택 헤더, 없어도 동작) | Could |
| FR-D7 | 테스트 패턴 모드: 관리 페이지에서 켜면 사진 대신 6색 컬러바를 반환 | Must (하드웨어 검증용) |

### 3.2 사진 관리 (웹)
| ID | 요구사항 | 우선순위 |
|---|---|---|
| FR-P1 | 사진 업로드 (JPEG/PNG/WebP/HEIC, 다중 선택, 끌어다 놓기) | Must |
| FR-P2 | 3:5 고정 비율 크롭 박스로 표시 영역 지정 (기본 중앙 크롭) | Must |
| FR-P3 | 밝기·대비·채도·감마·입체감(국소 대비)·선명도·디더링 방식을 사진별로 조절 | Must |
| FR-P4 | 조절값을 바꿀 때마다 6색 디더링 결과를 미리보기 (480×800) | Must |
| FR-P5 | 저장 시 최종 렌더(`.bin` + 미리보기 `.png`) 생성 | Must |
| FR-P6 | 갤러리: 썸네일 목록, 활성/비활성 전환, 재편집, 삭제 | Must |
| FR-P7 | HEIC 업로드 지원 (아이폰) | Should |
| FR-P8 | "다음 갱신에 이 사진 표시" (수동 지정) — **(미구현)** `Device.pinned_photo_id` 컬럼만 있고 읽고 쓰는 코드는 없다 | Could |
| FR-P9 | 여러 장 업로드 시 기본값으로 일괄 저장 (`auto_render`) | Should |

### 3.3 액자 설정 (웹)
| ID | 요구사항 | 우선순위 |
|---|---|---|
| FR-S1 | 갱신 시각 목록 편집 (`HH:MM` 1~N개, 기본 `07:00`, `18:00`) | Must |
| FR-S2 | 디바이스 등록 및 토큰 발급(1회 표시)·재발급 | Must |
| FR-S3 | 상태 표시: 마지막 접속 시각, (보고된 경우) 배터리 전압·RSSI·펌웨어 버전. "현재 표시 중인 사진"은 `displayed_etag`를 저장하지만 화면에는 표시하지 않는다 | Should |
| FR-S4 | 테스트 패턴 on/off. 회전 방향은 웹 설정이 아니라 환경변수 `ROTATION` (전역) | Must |
| FR-S5 | 표시 이력 조회 (언제 어떤 사진) — **(미구현)** `ServeLog`에 기록은 쌓이지만 조회 API·화면은 없다 | Could |

### 3.4 인증
| ID | 요구사항 | 우선순위 |
|---|---|---|
| FR-A1 | 단일 관리자 비밀번호 로그인, 세션 쿠키 | Must |
| FR-A2 | 로그인 실패 제한 (IP당 5회 실패 시 15분 잠금) | Must |
| FR-A3 | 로그아웃, 세션 만료(기본 30일) | Must |

---

## 4. 비기능 요구사항

| ID | 항목 | 목표 | 측정 |
|---|---|---|---|
| NFR-1 | 디바이스 응답 | `/device/frame` 서버 처리 < 100ms (사전 렌더된 파일 서빙) | 미측정 (개발 PC에서 체감상 충족) |
| NFR-2 | 디바이스 통신량 | 기상 1회당 HTTP 요청 1회, 응답 본문 최대 192,000B | 구현으로 보장 |
| NFR-3 | 미리보기 응답 | < 1초 → 편집용 축소본 사용 (§5.3) | 개발 PC: 첫 요청 약 0.75초(Numba 컴파일 포함), 이후 약 0.2초. **NAS에서는 재측정 필요** |
| NFR-4 | 최종 렌더 | < 3초/장 | 개발 PC: 약 0.25초 |
| NFR-5 | 업로드 한도 | 파일당 30MB, 최대 픽셀 수 6천만 | 구현됨 |
| NFR-6 | 보안 | 외부 노출 표면은 NPM의 HTTPS 포트 하나. 관리 기능 전부 로그인 필수 | 로그인 필수·디바이스 API 프록시 차단은 구현됨, NPM 설정은 사용자 |
| NFR-7 | 데이터 보존 | `/data` 볼륨 하나에 DB·이미지 전부 → 폴더 백업만으로 복구 | 구현됨 (`DATA_DIR`) |
| NFR-8 | 이식성 | Docker 이미지 `linux/amd64` (DXP2800이 x86-64) | 개발 PC(amd64)에서 빌드·실행 확인됨. arm64는 대상이 아니라 시험하지 않음 |
| NFR-9 | 시간대 | `Asia/Seoul` (설정 가능). DB는 UTC 저장 | 구현됨. Windows·slim Docker에서는 `tzdata` 패키지 필요 |

---

## 5. 서버 상세 설계

### 5.1 기술 스택

| 영역 | 선택 | 비고 |
|---|---|---|
| 런타임 | Python 3.14 (개발 환경) | Docker 이미지 버전은 M5에서 Numba·pillow-heif wheel 지원 여부로 확정 |
| 웹 | FastAPI + Uvicorn (worker 1개) | SQLite·세션·로그인 제한(메모리)을 단순화하려는 단일 워커 전제 |
| 템플릿/UI | Jinja2 + 바닐라 JS + Cropper.js | 빌드 도구 없음. JS/CSS/Cropper는 `app/static/`에 포함(CDN 미사용), 인라인 스크립트 없음 |
| 이미지 | Pillow, NumPy, **Numba**, `pillow-heif` | Numba로 Lab 디더링을 컴파일 (첫 호출만 JIT 비용) |
| DB | SQLite (WAL) + SQLAlchemy 2.x | |
| 설정 | pydantic-settings (`.env`) | 환경변수가 `.env`보다 우선 |
| 비밀번호/토큰 | argon2-cffi(관리자 비밀번호), SHA-256(디바이스 토큰) | |
| 세션 | Starlette `SessionMiddleware` (서명 쿠키, `itsdangerous`) | |
| 시간대 | `zoneinfo` + `tzdata` | |
| 업로드 | python-multipart | `fastapi[standard]`에 포함 |
| 테스트 | pytest, httpx (62건) | UI 확인은 Playwright(Edge)로 수동 수행, 저장소에는 미포함 |
| 배포 | Docker Compose (app 1개) + 기존 Nginx Proxy Manager | `Dockerfile`·`docker-compose.yml` 작성, amd64 빌드·실행 확인 |

`requirements.txt`는 전체 freeze가 아니라 직접 의존성만 적은 목록이다 (`fastapi[standard]`, `pillow-heif` 등).

### 5.2 프로젝트 구조

```
smart_frame/
├─ app/
│  ├─ main.py              # 앱 생성, 미들웨어, 라우터·정적 파일 등록, lifespan(DB 초기화)
│  ├─ config.py            # Settings
│  ├─ db.py                # 엔진/세션 (WAL)
│  ├─ models.py            # Photo, Device, ServeLog
│  ├─ schemas.py           # Pydantic 요청/응답 (RenderIn 의 값 범위가 편집 슬라이더와 일치해야 함)
│  ├─ errors.py            # ApiError → {"error": {code, message}}
│  ├─ security.py          # 비밀번호, 로그인 제한, 세션/Origin 검사, 디바이스 토큰
│  ├─ session.py           # 요청별 Secure 쿠키 세션 미들웨어
│  ├─ cli.py               # hash-password, create-device
│  ├─ routers/
│  │  ├─ auth.py           # /api/v1/auth/*
│  │  ├─ device.py         # GET /api/v1/device/frame
│  │  ├─ photos.py         # /api/v1/photos/*
│  │  ├─ devices.py        # /api/v1/devices/*
│  │  └─ pages.py          # 로그인, 갤러리, 편집, 액자 설정 (HTML)
│  ├─ services/
│  │  ├─ imaging.py        # 크롭·리사이즈·보정·디더링·회전·패킹
│  │  ├─ palette.py        # Spectra 6 팔레트 / 색상 코드
│  │  ├─ photos.py         # 업로드 수집(ingest), 렌더 저장
│  │  ├─ schedule.py       # 다음 갱신 시각 / X-Sleep-Seconds 계산
│  │  ├─ picker.py         # 랜덤(중복 회피) 선택, 재시도 가드
│  │  └─ storage.py        # 파일 경로/저장/삭제
│  ├─ templates/           # base, login, gallery, edit, device
│  └─ static/              # css/, js/, vendor/(cropper)
├─ tests/
├─ samples/                # 디더링 결과 샘플
├─ Dockerfile              # 앱 이미지 (uvicorn, 워커 1개, --proxy-headers)
├─ docker-compose.yml      # NAS용: app 서비스 하나, 포트 8800 고정, NPM 네트워크에 연결
├─ .dockerignore
├─ .env.example
├─ requirements.txt
├─ README.md
├─ CLAUDE.md
└─ docs/
   └─ TRD.md
```

데이터 볼륨:
```
/data/
├─ smart_frame.db
├─ originals/{photo_id}.{ext}   # 원본 (KEEP_ORIGINALS=true 일 때)
├─ work/{photo_id}.jpg          # 편집용 축소본 (EXIF 회전 적용·메타데이터 제거, 긴 변 2000px)
├─ thumbs/{photo_id}.jpg        # 갤러리 썸네일 (긴 변 360px)
└─ rendered/{photo_id}.bin|.png # 최종 렌더 / 미리보기
```
`photo_id`는 서버가 만든 `uuid7` hex(32자)이며, 사용자 파일명은 경로에 쓰지 않는다.

### 5.3 이미지 처리 파이프라인

**업로드 시 (1회, `services/photos.py: ingest`)**
1. Pillow가 판별한 포맷으로 검증한다 (확장자 무시). 허용: `JPEG`, `MPO`(아이폰 JPEG), `PNG`, `WEBP`, `HEIF`(HEIC). 그 외 `415`. 픽셀 수가 한도를 넘으면 `413`.
2. 디코딩 → `ImageOps.exif_transpose` → RGB 변환 (투명 PNG는 흰 배경에 합성). HEIC는 `pillow-heif`가 디코딩할 때 EXIF 회전을 이미 적용하므로 이중 회전되지 않는다.
3. 편집용 축소본(`work/`, 긴 변 2000px, JPEG q90, EXIF 미포함)과 썸네일 생성. 이후 모든 미리보기·렌더는 **축소본에서** 수행한다.
   - **메모리 절감**: JPEG/MPO는 긴 변이 `WORK_MAX_EDGE`보다 클 때 `draft`로 처음부터 줄여서 디코딩하고(DCT 스케일링), 풀 해상도 중간 복사본을 만들지 않는다. 이 처리가 없던 때는 50MP JPEG 업로드가 512MB 한도에서 메모리 부족으로 죽었다. HEIC·PNG·WebP는 `draft`를 쓸 수 없어 풀 해상도로 디코딩한다 (§8.1의 메모리 실측 참고).
4. 사진 영역 비율(매트·날씨 없으면 3:5, 아래 "화면 배치")의 중앙 크롭과 전역 기본 보정값으로 `Photo(status=draft)` 생성 → 편집 화면으로 이동. `auto_render=true`면 바로 `ready`로 저장한다.
5. 여러 장 업로드 중 하나라도 거부되면 이번 요청의 사진을 모두 만들지 않는다.

**화면 배치 (`services/layout.py`)**
- 논리 480×800 픽셀, 1px = 0.204mm (패널 97.92×163.2mm). 매트 개구부(보이는 창) = `FRAME_MM` − 2×`MAT_MM`, 화면 정중앙. 5x7 inch(127×177.8mm) + 매트 20mm면 86.9×137.7mm (426×675px). `FRAME_MM`을 비우면 창이 패널 전체다.
- `WEATHER_ENABLED`이면 창 아래쪽 `WEATHER_AREA_MM`(25mm = 123px)이 날씨 띠, 그 위에 10px 여백, 나머지가 사진이다. 사진은 가로:세로 3:4이고(창보다 좁으면 가운데, 좌우는 흰색) 편집 화면의 크롭 박스 비율이 이것이다 (`PhotoOut.crop_ratio`). 사진이 200px보다 작아질 만큼 띠가 크면 날씨를 끈다.
- 창 밖(매트 아래)은 모두 흰색이다. 이전에 저장한 사진은 크롭이 3:5로 저장돼 있으므로 다시 저장해야 새 배치에 맞는다.

**날씨 띠 (`services/weather.py`, `weatherstrip.py`)**
- `DATA_GO_KR_KEY`(공공데이터포털 서비스 키)가 있으면 기상청 단기예보(초단기실황 현재 기온·강수, 초단기예보 하늘 상태·낙뢰, 단기예보 오늘 최저/최고)와 에어코리아 대기오염정보(측정소 실시간 PM10·PM2.5)를 쓴다 (`services/publicdata.py`, 위경도는 기상청 격자로 변환, 요청 병렬). 측정소는 `AIR_STATION` 이름으로 고르고, 비우면 `WEATHER_LAT/LON`에서 가장 가까운 곳을 측정소정보 서비스에서 찾는다 (해당 서비스도 활용 신청 필요). 미세먼지만 실패해도 날씨는 나온다. 키가 없으면 아래처럼 Open-Meteo(키 불필요)를 쓴다.
- Open-Meteo(키 불필요)에서 현재 기온·날씨 코드·오늘 최저/최고와 PM10·PM2.5를 받는다. 미세먼지는 관측소 실측이 아니라 대기질 모델 값이다. 등급은 환경부 기준 (PM10 30/80/150, PM2.5 15/35/75).
- 서버 메모리에 `WEATHER_REFRESH_MIN`(30분) 동안 캐시한다. 요청 시간 제한 4초, 실패하면 5분간 재시도하지 않고 이전 값을 쓰며, 6시간이 넘으면 값을 버린다.
- 띠는 디더링하지 않고 6색으로 직접 그린다. 글자는 Pretendard(SIL OFL, `app/assets/fonts`) 1비트(안티앨리어싱 없음). 미세먼지는 테두리 없이 등급 색 글자 + 4칸 게이지.
- 저장 시 사진 층(띠 자리는 흰색)을 `rendered/{id}.idx.npz`에 따로 두고, 기기가 호출할 때 그 위에 지금 날씨로 띠를 그려 내려준다 (그리기 약 25ms). ETag = sha256(사진 etag + 날씨 값)이라 날씨가 바뀌면 화면이 다시 그려지고 같으면 304다. 날씨를 못 받으면 저장 시점에 만든 `.bin`을 그대로 내려준다. `.idx.npz`가 없는 사진(이전에 저장한 것)은 `.bin` 그대로다.

**렌더 (미리보기·저장 공통, `imaging.render_indices`)**
```
축소본
 → 크롭 (정규화 좌표 x,y,w,h ∈ [0,1], 비율은 사진 영역 비율 ±0.02 강제. 매트·날씨 없으면 3:5)
 → 리사이즈 사진 영역 크기 (LANCZOS). 영역 밖은 흰색
 → 보정: 밝기 → 대비 → 채도 → 감마
 → 입체감(clarity): 반경 25px 큰 unsharp  → 선명도(sharpen): 반경 1.2px, threshold 2 unsharp
 → 6색 팔레트 양자화 + 디더링 (기본 rgb_fs: 순수 RGB 공간)  ← 미리보기는 여기서 PNG 반환
 → 회전 (세로 480×800 → 네이티브 800×480, 90° 또는 270°)
 → 색 인덱스 → 패널 코드(0,1,2,3,5,6) 매핑
 → 4bpp 패킹 (192,000B)
```

**디더링 기본값 `rgb_fs` (`imaging._diffuse_rgb`, Numba)** — 사용자가 원하는 결과 샘플(원본 ↔ 디더링 결과 쌍)을 분석해 재현한 방식
- 순수 RGB 6색(검정·흰색·노랑·빨강·파랑·초록, `palette.PURE_RGB`)을 판정 팔레트로 쓰고, 가중치 없는 sRGB 유클리드 거리로 가장 가까운 색을 고른다.
- 표준 Floyd–Steinberg(7/16, 3/16, 5/16, 1/16), **모든 행을 왼쪽→오른쪽**(서펜타인 아님). 현재 픽셀 값만 0~255로 자르고 오차는 그대로 누적한다.
- 입력 전처리: 채널값이 `RGB_FS_DEADZONE = 12` 미만이면 0으로 만든다 (어두운 빨강 영역에 흰/노랑/초록 점이 튀는 것을 줄임).
- 기본 보정: 채도 ×1.2만 적용 (대비 1.0, 입체감 0, 선명도 0).
- 샘플 대비 색 비율 오차(L1) 0.013, 영역별 1.1~2.6%p. 확산 알고리즘은 입력의 작은 변화에도 픽셀이 달라지는 혼돈계라 픽셀 단위 일치는 불가능해 통계(색 비율, 이웃 동일색 확률, 대각 비대칭)로 비교했다.
- 한계: 데드존 12와 채도 1.2는 사진 한 장에서 맞춘 값이다. 미리보기 PNG도 순수 RGB로 그려져 실제 패널 색(근사 팔레트)과 다르다.

**디더링 `commercial` (상용 액자식 5단계, `imaging.commercial_prepare` + `_diffuse_commercial`)**
- 외부에서 가져온 "상용 E-Ink 액자 화질 파이프라인"의 단계 구성만 참고하고, 코드는 따르지 않고 직접 구현했다. 상용 제품의 실제 내부 방식은 확인하지 못했다. 단계별 변형을 샘플 사진 한 장으로 비교해 값을 정했다.
- 전처리 (편집 화면의 보정 슬라이더는 **무시**):
  1. 명도 히스토그램 양끝 1% 클리핑 (채널 비율 유지)
  2. 암부 올림(명도 지수 0.92) + 중간톤 S 커브(0.35), 명도에만 적용
  3. 바이브런스 채도: 채도가 낮을수록 더 올림 (최대 ×1.6, 이미 진한 색은 거의 그대로)
  4. 평탄한 영역만 σ0.8 스무딩(기울기 14 이상은 윤곽선으로 보고 제외) → 언샤프 마스크(반경 1.6, 120%)
  5. 색역 매핑: Lab 명도를 팔레트의 검정~흰색((25,25,30)~(255,255,255)) 범위로 압축, 색상·채도는 유지
- 판정: 화이트 앵커링한 스케일업 팔레트(`palette.CALIBRATED_RGB` = (25,25,30), (255,255,255), (245,235,40), (185,45,40), (45,85,195), (65,135,75). 실제 패널 보정 색의 흰색 185 → 255 등으로 올림, `DITHER_PALETTE`로 바꾸지 않은 경우)에 대해 Redmean 지각 색차(가중치 `2+r̄/256`, 4, `2+(255−r̄)/256`).
- 확산: Atkinson 6칸에 오차 × 1.2/8 씩 (전체 0.9). 채널별 오차는 ±100으로 제한. 모든 행을 왼쪽→오른쪽으로 처리한다 (서펜타인은 비교에서 차이가 없어 쓰지 않았다).
- 비교에서 확인한 것: 같은 보정 팔레트·목표에서 시청 거리 블러 기준 지각 오차(ΔE)는 FS 0.85~0.9가 12.7 정도로 가장 낮고 Atkinson(1.2)은 12.8로 비슷하지만, 홀로 박힌 점(상하좌우와 모두 다른 픽셀)은 FS 약 31%, Atkinson 약 16%였다. 오차 제한(50~100)은 오차를 줄이지 못해 폭주 방지용으로만 둔다. 색 매칭은 Redmean이 sRGB 유클리드·Lab보다 근소하게 낫거나 같았다.
- 미리보기 PNG도 이 팔레트 색으로 그리므로 실제 패널보다 밝고 선명하게 보인다. 한 장 약 0.8초 (NumPy 전처리가 대부분, 첫 호출은 컴파일로 +0.4초).

**디더링 `floyd_steinberg` (이전 방식, `imaging._diffuse`, Numba)**
- Lab 색공간에서 가장 가까운 팔레트 색을 고르고, 오차를 Floyd–Steinberg 가중치(7/16, 3/16, 5/16, 1/16)로 퍼뜨린다. 서펜타인(행마다 방향 교대).
- 튜닝값 (샘플 사진 비교로 선택, `imaging.py` 상수):
  - `DIFFUSE_STRENGTH = 0.9` — 전체 확산 비율. 낮추면 노이즈↓ 계조↓.
  - `DIFFUSE_CHROMA = 0.5` — a·b(색 성분) 오차 배율. 낮추면 색 점 노이즈↓, 대신 베이지 벽이 회녹색으로 치우칠 수 있다.
  - `DIFFUSE_CLAMP = 50` — 한 픽셀이 넘기는 오차 상한. 누적 값도 Lab 범위로 되돌린다 (없으면 팔레트 밖 색에서 노이즈가 폭주).
- 선택지: `commercial`(기본) / `rgb_fs`(샘플 재현용) / `floyd_steinberg`(Lab, 이전 방식) / `none`(오차 확산 없이 가장 가까운 색).
- 검토 후 **채택하지 않은 방식**: Pillow `quantize`(평평한 영역에 덩어리 무늬), sRGB·선형 RGB 공간 확산(색 점 노이즈·색 쏠림), Atkinson(밝은 영역이 완전히 흰색으로 날아가고 피부가 붉게 쏠림).
- 성능 (개발 PC): 480×800 한 장 디더링 약 0.1초. 프로세스 시작 후 첫 호출은 Numba 컴파일로 약 0.5초 더 걸린다.

**팔레트 (`palette.py`)**
- 디더링과 미리보기 PNG가 **같은 RGB**를 쓴다. `rgb_fs`는 `palette.PURE_RGB`(순수 RGB), 그 외 모드는 `palette.DEFAULT_RGB`(근사 실측, 환경변수 `DITHER_PALETTE`로 교체). 선택은 `imaging.display_palette`. 별도의 `PREVIEW_PALETTE`는 만들지 않았다.

**패킹 규격**
- 네이티브 800×480, 행 우선(위→아래, 왼쪽→오른쪽).
- 1바이트 = 2픽셀, **상위 니블 = 왼쪽 픽셀**. `byte = (code[x] << 4) | code[x+1]`.
- 헤더 없음. 파일 크기는 항상 192,000B.
- `ETag` = `sha256(bin)` 앞 16 hex.
- **`.bin`은 렌더 시점의 `ROTATION`으로 패킹된다.** `ROTATION`을 바꾸면 저장된 사진을 모두 다시 렌더해야 한다.

**보정 파라미터 범위** (`schemas.RenderIn`, 편집 화면 슬라이더와 일치해야 함)

| 파라미터 | 범위 | 기본 | 화면 이름 |
|---|---|---|---|
| brightness | 0.5 ~ 1.5 | 1.0 | 밝기 |
| contrast | 0.5 ~ 2.0 | 1.0 | 대비 |
| saturation | 0.0 ~ 2.5 | 1.2 | 채도 |
| gamma | 0.5 ~ 2.0 | 1.0 | 감마 |
| clarity | 0 ~ 200 | 0 | 입체감 |
| sharpen | 0 ~ 300 | 0 | 선명도 |
| dither | `commercial` / `rgb_fs` / `floyd_steinberg` / `none` | `commercial` | 디더링 방식 (`commercial`은 위 슬라이더 값을 무시) |

> 기본값은 샘플 사진 한 장으로 정한 임시값이다. 실제 패널에서 보며 조정한다 (O3).

### 5.4 데이터 모델

**Photo**
| 필드 | 타입 | 설명 |
|---|---|---|
| id | str (uuid7 hex) | PK, 파일명으로도 사용 |
| original_filename | str | 표시용 (경로에 사용 금지) |
| src_width, src_height | int | 축소본 크기 |
| crop_x, crop_y, crop_w, crop_h | float | 정규화 크롭 영역 |
| brightness, contrast, saturation, gamma, clarity, sharpen | float | |
| dither | str | |
| status | str | `draft`(업로드만) / `ready`(렌더 완료). `failed`는 쓰지 않는다 |
| enabled | bool | 순환 포함 여부 (`ready`만 대상) |
| etag | str? | 렌더 결과 해시 (`ready`일 때) |
| created_at, updated_at | datetime(UTC, naive) | |

**Device**
| 필드 | 타입 | 설명 |
|---|---|---|
| id | str | PK |
| name | str | 예: "거실 액자" |
| token_hash | str | SHA-256(토큰), 유일·인덱스 |
| refresh_times | JSON | `["07:00","18:00"]` — `X-Sleep-Seconds` 계산용 |
| test_pattern | bool | 컬러바 모드 |
| cycle_started_at | datetime? | 현재 셔플 사이클 시작 |
| pinned_photo_id | str? | **(미사용)** FR-P8용 컬럼 |
| last_seen_at | datetime? | |
| displayed_etag | str? | 디바이스가 마지막으로 보낸 `If-None-Match` = 실제 표시 중인 이미지 |
| battery_mv, rssi, fw_version | | 최근 보고값 (선택) |

**ServeLog** — 사진 제공 기록 (중복 회피 + 재시도 가드. 이력 조회는 미구현)
| 필드 | 타입 | 설명 |
|---|---|---|
| id | int | PK |
| device_id | str | FK (삭제 시 CASCADE) |
| photo_id | str | FK (삭제 시 CASCADE) |
| served_at | datetime(UTC) | 이 사진으로 넘어간 시각 |

> 렌더 결과는 "전역 표시 프로필 1개(480×800, 전역 `ROTATION`)"로 저장한다. 디바이스별 회전이나 해상도가 다른 액자를 지원하려면 `(photo_id, profile)` 단위 렌더로 확장해야 한다.

### 5.5 API 명세

#### (A) 디바이스 API — LAN 전용

**`GET /api/v1/device/frame`**

요청 헤더
| 헤더 | 필수 | 설명 |
|---|---|---|
| `Authorization: Bearer <token>` | ✔ | 디바이스 토큰 |
| `If-None-Match: "<etag>"` | | 현재 패널에 표시 중인 이미지의 ETag (NVS에 저장한 값). 따옴표·`W/` 유무와 관계없이 인식 |
| `X-Battery-Mv` `X-Rssi` `X-Fw-Version` | | 선택. 보내면 기록해 관리 페이지에 표시 |

응답
| 상태 | 본문 | 의미 |
|---|---|---|
| `200` | 192,000B (`application/octet-stream`) | 새 이미지. 패널에 쓰고 ETag 저장 |
| `304` | 없음 | 표시 중인 이미지와 동일. 패널 갱신 생략 |
| `204` | 없음 | 표시할 사진 없음. 화면 유지 |
| `401` | JSON | 토큰 오류 |
| `500` | JSON | 렌더 파일이 없음 (`FRAME_MISSING`) |

공통 응답 헤더 (200/304/204 모두)
| 헤더 | 설명 |
|---|---|
| `ETag: "<etag>"` | 200/304 |
| `X-Server-Time` | 서버 현재 시각 (Unix epoch 초, UTC). 디바이스가 NTP 없이 시계를 맞추는 데 쓸 수 있다 |
| `X-Sleep-Seconds` | 다음 갱신 시각까지의 권장 대기 초 (§5.6). 그대로 deep sleep 타이머에 넣으면 된다 |
| `X-Photo-Id` | 내려준 사진 ID. 테스트 패턴이면 `test-pattern` (디버그용, 204에는 없음) |
| `Content-Length` | 200일 때 항상 192000 |

서버 처리 순서
1. 토큰 검증 → Device 조회, `last_seen_at`·`displayed_etag`(`If-None-Match`가 있을 때)·(있으면) 텔레메트리 갱신.
2. `X-Server-Time`, `X-Sleep-Seconds` 계산.
3. `test_pattern`이면 컬러바를 만들고 ETag는 본문의 해시로 한다.
4. 아니면 내려줄 사진 결정 — 재시도 가드 안이면 직전 사진, 아니면 새로 선택 후 `ServeLog` 기록 (§5.6). 사진이 없으면 `204`.
5. `If-None-Match`가 ETag와 같으면 `304`, 아니면 `200` + 저장된 `.bin` 전체.

호출 예
```
curl -H "Authorization: Bearer <token>" -o frame.bin -D - http://<NAS IP>:8800/api/v1/device/frame
```

#### (B) 관리 API — 세션 쿠키 필수 (인증 API 제외)

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/api/v1/auth/login` | `{"password"}` → 세션 쿠키 설정 |
| POST | `/api/v1/auth/logout` | 세션 삭제 |
| GET | `/api/v1/auth/me` | 로그인 여부 확인 |
| POST | `/api/v1/photos` | 업로드(multipart `files[]`, 선택 `auto_render=true`) → `201`, Photo 목록 |
| GET | `/api/v1/photos` | 목록 (`?status=draft\|ready&enabled=&page=&page_size=`) → `{items,total,page,page_size}` |
| GET | `/api/v1/photos/{id}` | 상세 (크롭·보정값 포함) |
| POST | `/api/v1/photos/{id}/preview` | 본문의 크롭·보정값으로 렌더한 **480×800 PNG** 반환 (저장 안 함) |
| PUT | `/api/v1/photos/{id}/render` | 크롭·보정값 저장 + 최종 렌더 → `ready` |
| PATCH | `/api/v1/photos/{id}` | `enabled` 변경 |
| DELETE | `/api/v1/photos/{id}` | 삭제 (파일 포함) → `204` |
| GET | `/api/v1/photos/{id}/work.jpg` `thumb.jpg` `preview.png` `frame.bin` | 이미지 파일 (렌더 전에는 `preview.png`·`frame.bin`이 404) |
| GET | `/api/v1/devices` | 디바이스 목록 + 상태 |
| POST | `/api/v1/devices` | 등록 → 토큰 1회 반환 |
| PATCH | `/api/v1/devices/{id}` | `name`, `refresh_times`(HH:MM, 정렬·중복 제거), `test_pattern` |
| POST | `/api/v1/devices/{id}/token` | 토큰 재발급 (이전 토큰 즉시 무효) |
| GET | `/healthz` | 헬스체크 (인증 없음, 정보 노출 없음) |
| — | ~~`/api/v1/devices/{id}/history`~~ | **(미구현)** FR-S5 |

preview/render 요청 본문 (모든 필드 선택, 생략하면 기본값. `crop`을 생략하면 중앙 3:5)
```json
{
  "crop": {"x": 0.12, "y": 0.0, "w": 0.6, "h": 1.0},
  "brightness": 1.0, "contrast": 1.0, "saturation": 1.2, "gamma": 1.0,
  "clarity": 0, "sharpen": 0,
  "dither": "floyd_steinberg"
}
```

에러 형식
```json
{ "error": { "code": "INVALID_CROP", "message": "crop ratio must be 3:5" } }
```

| 상태 | 코드 |
|---|---|
| `400` | `INVALID_CROP` |
| `401` | `UNAUTHORIZED`, `INVALID_CREDENTIALS` |
| `403` | `BAD_ORIGIN` (다른 출처에서 온 상태 변경 요청) |
| `404` | `NOT_FOUND` |
| `413` | `FILE_TOO_LARGE`, `IMAGE_TOO_LARGE` |
| `415` | `UNSUPPORTED_FORMAT` |
| `422` | 값 범위 검증 실패 (FastAPI 기본 형식) |
| `429` | `TOO_MANY_ATTEMPTS` (`Retry-After` 헤더 포함) |
| `500` | `FRAME_MISSING` |
| `503` | `LOGIN_DISABLED` (`ADMIN_PASSWORD_HASH` 미설정) |

#### (C) 웹 페이지

| 경로 | 화면 |
|---|---|
| `/login` | 비밀번호 입력 |
| `/` | 갤러리: 3:5 타일에 6색 미리보기(편집 전에는 썸네일), 상태 색 띠(초록=표시 중, 노랑=편집 필요, 회색=숨김), 숨기기·편집·삭제, 사진 추가(끌어다 놓기) |
| `/photos/{id}/edit` | 편집: Cropper.js 3:5 크롭(왼쪽) + 6색 결과(오른쪽) 나란히, 슬라이더 6개 + 디더링 선택, 기본값 되돌리기, 저장 |
| `/device` | 액자 설정: 등록, 갱신 시각, 테스트 패턴, 상태(마지막 접속·배터리·신호·펌웨어), 토큰 재발급, 디바이스용 URL 안내 |

- 로그인하지 않으면 모든 페이지가 `/login`으로 이동한다.
- 모바일 우선 레이아웃 (스마트폰에서 업로드·크롭이 주 사용 경로). 상단 바는 520px 이하에서 앱 이름을 숨긴다.
- 미리보기는 크롭·슬라이더 변경 후 250ms 디바운스로 `POST …/preview`를 호출하고, 응답이 뒤섞이면 가장 최근 요청만 반영한다.
- 색은 패널의 6색에서 가져와 의미를 고정했다: 파랑=주요 동작, 초록=표시 중, 노랑=편집 필요, 빨강=삭제. 다크 모드 지원.

### 5.6 사진 선택과 시간 안내

사진 선택과 갱신 시각은 **서로 독립**이다. 언제 호출하든 서버는 사진을 내려주고, 갱신 시각 설정은 헤더 값 계산에만 쓰인다.

**어떤 사진을 내려줄지 — 호출 1회 = 다음 사진** (`picker.serve_next`)
```
last = 이 디바이스의 가장 최근 ServeLog
if last 있음 and now - last.served_at < MIN_ADVANCE_SEC(기본 600) and last.photo 가 여전히 enabled·ready:
    photo = last.photo                      # 재시도 가드: 같은 사진, 기록 추가 없음
else:
    photo = pick()
    ServeLog 추가
```
- **재시도 가드**: 다운로드 실패 후 재시도처럼 10분 안에 다시 호출하면 같은 사진을 받는다. 그 뒤의 호출은 새 사진으로 넘어간다. `MIN_ADVANCE_SEC=0`이면 호출마다 새 사진이 나간다 (손으로 순환을 시험할 때 유용).
- 직전 사진을 재편집하면 ETag가 바뀌므로 같은 사진이라도 `200`으로 다시 내려간다.
- 직전 사진이 숨김 처리·삭제되었으면 가드 시간 안이어도 새로 고른다.

**pick() — 랜덤 + 중복 회피 (셔플 사이클)**
```
후보 = enabled & ready 사진 중, cycle_started_at 이후 이 디바이스 ServeLog에 없는 것
후보가 비면: cycle_started_at = now, 후보 = 전체 (직전 사진 제외, 사진이 1장뿐이면 그대로)
선택 = random.choice(후보)
```
- 모든 사진이 한 번씩 나온 뒤에야 다시 섞는다. 새로 올린 사진은 진행 중인 사이클에 자연스럽게 포함된다.
- 사진이 1장뿐이면 항상 같은 ETag → 디바이스는 `304`를 받는다.
- 디바이스마다 사이클이 독립이다.

**시간 안내 헤더** (`schedule.next_sleep_seconds`)
- `X-Server-Time`: 서버 현재 시각(epoch 초).
- `X-Sleep-Seconds`: 웹에서 설정한 갱신 시각 목록 기준, 다음 갱신 시각까지 남은 초. 시각 계산은 `TZ`(기본 `Asia/Seoul`) 기준.
```
target = now 이후 가장 가까운 갱신 시각
if target - now <= EARLY_TOLERANCE_SEC(기본 1200):   # 타이머 오차로 조금 일찍 깬 경우
    target = 그 다음 갱신 시각
sleep = max((target - now) + WAKE_MARGIN_SEC(기본 60), MIN_SLEEP_SEC(기본 60))
```
- 예 1) 07:00:40 호출 → 18:00까지 → `39,620`.
- 예 2) 17:50 호출(10분 일찍) → 18:00은 건너뛰고 다음날 07:00까지 → `47,460`.
- 갱신 시각이 1개면 매일 그 시각 기준. 사진이 없는 `204`에도 같은 헤더가 붙는다.
- 이 값은 **권장값**이다. 펌웨어가 자체 스케줄을 쓰면 무시해도 서버 동작에는 영향이 없다.

---

## 6. 보안

### 6.1 노출 구조
- 공유기 포트포워딩: **외부 HTTPS 포트 → NPM** 하나만. app 컨테이너가 NAS에 여는 포트(8800)는 LAN에만 공개하고 포트포워딩하지 않는다.
- 디바이스 API(`/api/v1/device/*`)는 외부에서 도달할 수 없어야 하며, **두 겹으로 막는다**.
  1. **앱(구현됨)**: 프록시를 거쳐 온 요청(`X-Forwarded-For` 헤더가 붙음)은 올바른 토큰이어도 `404`로 숨긴다 (`DEVICE_LAN_ONLY=true`, 기본값). ESP32가 LAN에서 8800번으로 직접 호출할 때는 이 헤더가 없다. NPM은 항상 이 헤더를 붙이므로 우회할 수 없다.
  2. **NPM(사용자 설정, 권장)**: 프록시 호스트의 Advanced에 `location /api/v1/device/ { return 404; }`.
- 관리 페이지에서 보이는 디바이스용 주소는 안내 문구일 뿐이며(`LAN_BASE_URL`), 실제 접속은 LAN의 `http://<NAS IP>:8800`이다.

### 6.2 관리자 인증
- 비밀번호는 argon2 해시를 `.env`의 `ADMIN_PASSWORD_HASH`에 저장한다. 해시는 `python -m app.cli hash-password`로 만들고, 값에 `$`가 들어 있으므로 `.env`에서 **작은따옴표로 감싼다**. 비어 있으면 로그인이 `503`으로 막힌다.
- 세션 쿠키: 서명, `HttpOnly`, `SameSite=Lax`, 만료 30일. **`Secure`는 요청별로 정한다** (`app/session.py`, `SESSION_COOKIE_SECURE`가 비어 있을 때의 기본 동작).
  - NPM을 거친 HTTPS 요청(`X-Forwarded-Proto: https`)에는 `Secure`를 붙이고, 내부망에서 `http://<NAS IP>:8800`으로 직접 들어온 요청에는 붙이지 않는다. 그래서 외부(HTTPS)와 내부망(HTTP) 양쪽에서 로그인이 된다.
  - `Secure` 쿠키는 HTTP에서는 브라우저가 저장하지 않는다. 예전에는 운영 모드에서 항상 `Secure`라서 NAS의 HTTP 주소로 로그인하면 성공해도 다시 로그인 화면으로 돌아왔다. 이를 이 방식으로 해결했다.
  - 구현: 같은 키·만료로 설정한 Starlette `SessionMiddleware`를 Secure 있음/없음 두 개 두고 요청에 따라 고른다. 서명 방식이 같아서 어느 쪽이 발급한 쿠키든 읽을 수 있다 (두 경로를 섞어 써도 로그인이 유지된다).
  - HTTPS 판정은 프록시 신뢰 설정(`FORWARDED_ALLOW_IPS`)과 무관하게 `X-Forwarded-Proto` 헤더를 직접 본다. 이 값은 자기 쿠키의 속성만 정하므로 위조해도 보안상 영향이 없다. NPM은 이 헤더를 기본으로 붙인다.
  - `SESSION_COOKIE_SECURE=true`면 항상 `Secure`(HTTP 로그인 불가), `false`면 항상 끈다(HTTPS에서도 `Secure`가 없어 비권장).
  - **내부망 HTTP 접속에서는 비밀번호와 세션 쿠키가 평문으로 오간다.** 8800 포트는 공유기에서 포워딩하지 않으므로 같은 LAN 안에서만 노출되지만, 신뢰하지 않는 기기가 LAN에 있다면 외부 도메인(HTTPS)으로만 관리하는 편이 안전하다.
  - `localhost`·`127.0.0.1`은 Chrome/Edge가 보안 출처로 취급해 HTTP에서도 `Secure` 쿠키를 저장한다. 개발 PC에서 이 문제가 재현되지 않던 이유다.
  - 로그인 화면은 로그인 직후 `/api/v1/auth/me`로 쿠키가 실제 저장됐는지 확인하고, 안 됐으면 원인(쿠키 강제·쿠키 차단)을 안내한다.
- CSRF: 상태 변경 요청(POST/PUT/PATCH/DELETE)에 `Origin` 또는 `Referer`가 있으면 그 **호스트 이름**이 요청의 `Host` 헤더 또는 `PUBLIC_BASE_URL`의 호스트와 같아야 한다. 다르면 `403 BAD_ORIGIN`. 로그인·로그아웃 요청에도 적용된다.
  - **포트는 비교하지 않는다.** nginx는 `Host`에서 포트를 빼는데 브라우저의 `Origin`에는 비표준 외부 포트(예: `:8443`)가 붙으므로, 포트까지 비교하면 정상 요청이 모두 403이 된다. 호스트 이름이 다르면(하위 도메인·접미사 속임수 포함) 포트가 같아도 거부한다.
- 로그인 제한: IP당 5회 실패 → 15분 잠금 (메모리 카운터, 잠금 중에는 올바른 비밀번호도 거부, `Retry-After` 반환). 실패 응답에 0.5초 지연 (`LOGIN_FAIL_DELAY_SEC`).
- 클라이언트 IP는 uvicorn `--proxy-headers`(Dockerfile에 설정됨)가 `X-Forwarded-For`로 바꿔 준다. 신뢰할 프록시 주소는 환경변수 `FORWARDED_ALLOW_IPS`(compose에서 지정, NAS용은 도커 브리지 기본 대역 `172.16.0.0/12`)에 적는다. NPM이 NAS 호스트 포트(`<NAS IP>:8800`)로 접속하면 앱에는 NPM이 아니라 앱 네트워크의 게이트웨이 주소(도커 대역)로 보이므로 이 대역을 신뢰한다. **맞지 않으면 로그인 실패 제한이 모든 사용자를 같은 IP(프록시)로 보고 한꺼번에 잠근다.** `*`로 두면 LAN의 누구나 IP를 위조해 잠금을 피할 수 있으므로 쓰지 않는다. 실제로 맞는지는 NPM 도메인으로 한 번 접속한 뒤 `docker logs smart-frame`의 접속 로그에 공인 IP가 찍히는지로 확인한다.
- `ENV`가 `development`가 아니면 `/docs`, `/redoc`, `/openapi.json`을 비활성화한다.

### 6.3 디바이스 인증
- 토큰: `secrets.token_urlsafe(32)`, 발급 시 1회만 표시, DB에는 SHA-256 해시만 저장하고 해시로 조회한다.
- 재발급하면 이전 토큰은 즉시 무효가 된다.
- 펌웨어에서는 NVS에 저장 (소스에 하드코딩·커밋 금지).
- LAN 평문 HTTP이므로 토큰이 유출되어도 얻는 것은 디더링된 사진뿐이며, 외부에서는 경로 자체가 차단된다 (M5).

### 6.4 업로드/파일
| 위험 | 대책 | 상태 |
|---|---|---|
| 과대 파일 / 압축 폭탄 | app에서 파일당 30MB(+1바이트까지만 읽음), 열자마자 픽셀 수 6천만 한도 확인, `Image.MAX_IMAGE_PIXELS` 설정. NPM의 `client_max_body_size`는 35m로 설정 (nginx 기본 1MB면 사진 업로드가 413) | app 구현됨, NPM은 사용자 설정 |
| 위장 파일 | 확장자가 아닌 Pillow의 포맷 판별 + 디코딩 성공 여부로 판정, 저장은 재인코딩한 축소본 | 구현됨 |
| 경로 탐색 | 사용자 파일명은 DB 표시용으로만. 저장 경로는 서버가 만든 uuid7 | 구현됨 |
| 메타데이터 | 축소본·썸네일·렌더 결과에서 EXIF(GPS 등) 제거. **단, `KEEP_ORIGINALS=true`면 원본 파일은 EXIF 그대로 보관된다** | 구현됨 |
| 이미지 열람 | 모든 이미지 경로는 세션 필수 (디바이스 `frame`만 토큰) | 구현됨 |

### 6.5 응답 헤더 (NPM 프록시 호스트 Advanced에 `add_header`로 설정, 선택)
`Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Content-Security-Policy: default-src 'self'; img-src 'self' blob: data:`.
> 프런트엔드는 인라인 스크립트 없이 `'self'` 스크립트만 쓰도록 만들어 두었다. 다만 파비콘이 `data:` URI이고 일부 인라인 `style` 속성이 있어, CSP를 적용할 때 `style-src`에 `'unsafe-inline'`이 필요한지 적용 시 확인한다.

---

## 7. 디바이스 연동 계약 (펌웨어 프로젝트에 전달할 내용)

펌웨어는 별도 프로젝트다. 여기에는 **서버가 보장하는 것**만 적는다. Wi-Fi 연결, 패널 구동, deep sleep, 재시도, 배터리 관리는 펌웨어가 정한다.

| 항목 | 계약 |
|---|---|
| URL | `GET http://<NAS 내부 IP>:8800/api/v1/device/frame` (고정. 관리 화면 "접속 정보"에도 표시됨) |
| 인증 | `Authorization: Bearer <token>` — 관리 페이지(또는 `python -m app.cli create-device`)에서 발급 |
| 200 본문 | 정확히 192,000B. 패널 네이티브 800×480, 4bpp, 행 우선, 상위 니블 = 왼쪽 픽셀, 니블 값 = 패널 색상 코드(§2.1). 헤더·압축 없음 → 패널 데이터 전송 명령 뒤에 그대로 흘려보내면 된다 |
| 방향 | 세로 거치용으로 서버가 이미 회전해 둠. 디바이스는 회전하지 않는다 |
| 변경 감지 | 응답의 `ETag`를 저장했다가 다음 호출에 `If-None-Match`로 보내면, 같을 때 `304`(본문 없음) → 패널 갱신 생략 가능. 보내지 않으면 항상 `200` |
| 사진 없음 | `204` (본문 없음) |
| 시간 | `X-Server-Time`(epoch 초), `X-Sleep-Seconds`(다음 갱신 시각까지 권장 대기 초) — 사용은 선택. 모든 응답(200/304/204)에 포함 |
| 재시도 | 10분 안에 다시 호출하면 같은 사진. 그 이후 호출은 다음 사진 |
| 무결성 | `Content-Length`는 항상 192000. 수신 바이트가 다르면 전송이 끊긴 것 |
| 오류 | `401` 토큰 오류, `500` 서버의 렌더 파일 누락. 본문은 JSON |
| 선택 헤더 | `X-Battery-Mv`, `X-Rssi`, `X-Fw-Version` — 보내면 관리 페이지에 표시 |
| 하드웨어 검증 | 관리 페이지에서 테스트 패턴을 켜면 같은 URL이 6색 컬러바를 반환 (첫 줄이 검정이고 좌상단에 흰 정사각형 마커가 있어 방향 확인 가능). 방향이 반대면 서버의 `ROTATION`을 `270`으로 바꾼다 |

서버는 디바이스로 먼저 연결하지 않는다. 사진을 바꾸거나 설정을 바꿔도 **디바이스가 다음에 호출할 때** 반영된다.

---

## 8. 배포 (NAS Docker + Nginx Proxy Manager)

앱은 컨테이너 하나이고, HTTPS·도메인·인증서는 이미 운영 중인 Nginx Proxy Manager(NPM)가 맡는다. NPM 설정은 사용자가 직접 한다. `docker-compose.yml`은 사용자가 NAS에서 이미 쓰는 다른 compose와 **같은 형식**(Docker Hub 이미지, `container_name`, 절대 경로, 자체 `app-network` 브리지, `healthcheck`·`logging`·`deploy` 메모리 제한)으로 만들었다. 개발 PC(Docker Desktop, linux/x86_64)에서 이 compose로 컨테이너 실행을 확인했고, **NAS(UGREEN DXP2800)에서의 실행과 실제 NPM 연동은 아직 확인하지 못했다.**

### 8.1 구성
`Dockerfile`과 `docker-compose.yml`(둘 다 저장소 루트)을 쓴다. `docker-compose.yml`은 NAS 전용이다 (개발 PC에서는 `fastapi dev`로 직접 실행한다).
- **이미지**: 개발 PC에서 빌드해 Docker Hub에 올리고 NAS는 받아서 쓴다 (`image: parktaeyoul/smart-frame:latest`). 대상 NAS가 x86-64라 개발 PC에서 빌드한 이미지를 그대로 쓸 수 있다.
  ```
  docker build -t parktaeyoul/smart-frame:latest .
  docker push parktaeyoul/smart-frame:latest      # 소스가 들어 있으니 비공개 저장소 권장 (.env 는 이미지에 포함되지 않는다)
  # NAS: docker compose pull && docker compose up -d
  ```
- **포트는 8800으로 고정**: 컨테이너 안도 8800이고 NAS에도 `8800:8800`으로 연다. ESP32(LAN)와 NPM이 같은 8800을 쓴다. 공유기에서는 8800을 포워딩하지 않는다. 시작 명령은 `uvicorn app.main:app --host 0.0.0.0 --port 8800 --proxy-headers` (워커 1개).
- **네트워크**: 다른 compose와 같은 방식으로 자체 `app-network`(bridge)를 만든다. 실제 이름은 `<프로젝트(폴더)이름>_app-network`다. NPM은 이 네트워크에 없으므로 **NAS 호스트 포트**(`<NAS IP>:8800`)로 접속한다.
- **경로** (NAS): 비밀 값 `/volume1/docker/smart_frame/.env`(`SESSION_SECRET`, `ADMIN_PASSWORD_HASH`, `PUBLIC_BASE_URL` 등, `.env.example` 참고), 데이터 `/volume1/docker/smart_frame/data`(`/data`에 마운트, DB·사진 전부). 환경별로 고정된 값(`ENV`, `DATA_DIR`)은 compose의 `environment`에 둔다.
- **사용자**: 다른 compose처럼 `user:`를 지정하지 않아 root로 실행된다. 바인드 마운트 폴더의 소유자 문제는 없지만 컨테이너가 root라는 점은 감수한다.
- **헬스체크**: 이미지에 `curl`이 없어 `python -c "urllib.request.urlopen('http://127.0.0.1:8800/healthz')"`를 쓴다.
- **로그**: `json-file`, 파일당 10MB·3개 회전.
- **메모리 제한 1G** (다른 compose는 512M): 실측으로 정했다 (아래).
- Numba 캐시는 `/tmp/numba`라서 컨테이너를 다시 시작하면 첫 렌더가 약 0.5초 느리다.

**compose에서 확인·수정할 값**
| 항목 | 설명 | 틀리면 |
|---|---|---|
| `LAN_BASE_URL` | NAS의 LAN IP (`http://192.168.0.10:8800`). 관리 화면이 "펌웨어에 넣을 주소"로 보여준다 | 안내 문구만 틀림 (동작 영향 없음) |
| `FORWARDED_ALLOW_IPS` | 기본 `172.16.0.0/12`(도커 브리지 기본 대역). NPM 접속 후 `docker logs smart-frame`에서 접속자 IP가 공인 IP로 찍히는지 확인하고, 사설 IP가 찍히면 그 대역을 추가한다 | 로그인 실패 제한이 모든 사용자를 같은 IP로 보고 한꺼번에 잠근다 |
| 경로 `/volume1/docker/smart_frame` | NAS에서 실제로 만든 폴더. `.env` 파일과 `data` 폴더가 있어야 한다 | `docker compose up`이 env 파일을 못 찾아 멈춤 |

**메모리 실측 (개발 PC Docker, 컨테이너 한도별로 업로드+렌더)**
| 사진 | 512M | 384M | 256M | 768M |
|---|---|---|---|---|
| JPEG 12MP (일반 폰) | 통과 | 통과 | 통과 | — |
| JPEG 50MP | 통과 | 통과 | **죽음** | — |
| JPEG 56MP (한도 6천만 근처) | 통과 | 통과 | — | — |
| HEIC 48MP (아이폰 HEIF Max) | **죽음** | — | — | 통과 |

- JPEG는 `draft` 축소 디코딩을 넣은 뒤의 값이다 (넣기 전에는 50MP가 512M에서 죽었다).
- HEIC는 축소 디코딩이 안 되어 풀 해상도로 풀리므로 더 많이 쓴다. 그래서 필요한 최소가 768M이고, 여유를 두어 **1G**로 정했다. PNG·WebP 대용량은 측정하지 않았다 (HEIC와 비슷하게 풀 해상도 디코딩).
- 여러 장을 동시에 올리거나 큰 사진을 연달아 올리면 더 쓸 수 있다.

**검증 결과 (개발 PC, 저장소의 compose에서 경로만 임시 폴더로 바꿔 사용)**
- 컨테이너 기동, 헬스체크 `healthy`. 메모리 한도 1024MB, 로그 설정 `json-file 10m×3`, 네트워크 `<프로젝트>_app-network`, 호스트 포트 8800만 열림, root로 실행.
- `.env`의 작은따옴표로 감싼 `ADMIN_PASSWORD_HASH`가 `env_file`을 통과해 로그인이 된다. 운영 모드 쿠키는 `Secure`.
- 디바이스 API: LAN 직접 호출 200(192,000B), `X-Forwarded-For`가 붙은 호출은 올바른 토큰이어도 404. 관리 요청은 `Host`(포트 없음)·`Origin`(포트 있음) 조합에서도 성공.
- 업로드+렌더 첫 요청 약 1.9초(Numba JIT 포함), 이후 재렌더 약 0.3초. `/data`에 DB·사진 생성.
- **확인하지 못한 것**: NAS(UGOS)에서의 실행, 실제 NPM이 호스트 포트로 접속할 때 앱이 보는 출발지 주소(`FORWARDED_ALLOW_IPS`가 맞는지), Docker Hub push/pull 흐름.

### 8.2 네트워크·NPM 설정 (사용자 작업)
| 항목 | 설정 |
|---|---|
| NAS 내부 IP | 공유기에서 **고정 할당** (ESP32가 IP로 접속, NPM도 이 IP로 접속) |
| DDNS | 이미 쓰는 DDNS(DuckDNS 등) 도메인 → `PUBLIC_BASE_URL` |
| 포트포워딩 | 외부 HTTPS 포트 → NPM. 외부 443을 열기 부담스러우면 다른 외부 포트로 열어도 된다 (Origin 검사가 포트를 비교하지 않으므로 동작함). **8800은 포워딩하지 않는다** |
| NPM 프록시 호스트 | Forward Hostname/IP `<NAS IP>`, Forward Port **`8800`**, Scheme `http`, SSL 인증서·Force SSL 사용 |
| NPM Advanced | `client_max_body_size 35m;` (필수. 기본 1MB면 업로드가 413) 및 `location /api/v1/device/ { return 404; }` (권장, 앱도 막지만 이중 방어) |
| 집 안에서 도메인 접속 | 공유기가 NAT 루프백을 지원하지 않으면 내부 DNS에 도메인 → NAS IP 등록 |
| 인증서 | NPM의 Let's Encrypt. 80 포트가 통신사에서 막혀 있으면 DNS 챌린지 사용 |

> 헤더: NPM은 `Host`(포트 없음)·`X-Forwarded-For`·`X-Forwarded-Proto`를 넘긴다. 앱은 `X-Forwarded-For`가 있으면 프록시 경유로 판단해 디바이스 API를 숨긴다.

### 8.3 설정 (`.env`) — 현재 `app/config.py`가 읽는 값
```env
ENV=production                 # development 가 아니면 /docs 비활성, Secure 쿠키 (Docker에서는 compose가 지정)
TZ=Asia/Seoul
DATA_DIR=/data
PUBLIC_BASE_URL=https://frame.example.synology.me
SESSION_SECRET=<랜덤 32바이트 이상>
ADMIN_PASSWORD_HASH='<argon2 해시, 작은따옴표 필수>'
SESSION_MAX_AGE_DAYS=30
LOGIN_MAX_FAILURES=5
LOGIN_LOCK_MINUTES=15
LOGIN_FAIL_DELAY_SEC=0.5

DEVICE_LAN_ONLY=true           # 프록시(X-Forwarded-For)를 거친 디바이스 API 요청은 404

SESSION_COOKIE_SECURE=         # 비움(기본)=요청별 자동(HTTPS 요청에만 Secure). true=항상, false=항상 끔 (§6.2)

ROTATION=90                    # 90 또는 270. 바꾸면 저장된 사진을 모두 다시 렌더해야 한다
DITHER_PALETTE=                # 'r,g,b;r,g,b;…' 6개. 비우면 근사 실측 팔레트(§2.1)
# 액자(매트 포함) 바깥 크기(mm)와 매트가 사방에서 가리는 폭. 보이는 창 = 액자 - 2 x 매트, 화면 정중앙. 5x7 inch = 127x177.8. FRAME_MM 을 비우면 매트 없음(패널 전체)
FRAME_MM=127x177.8
MAT_MM=20
# 보이는 창 아래에 날씨·미세먼지 띠를 붙인다 (Open-Meteo, API 키 불필요, NAS 가 인터넷에 나갈 수 있어야 한다)
WEATHER_ENABLED=true
WEATHER_AREA_MM=25
WEATHER_LAT=37.5665
WEATHER_LON=126.9780
WEATHER_REFRESH_MIN=30

DEFAULT_REFRESH_TIMES=07:00,18:00
MIN_ADVANCE_SEC=600            # 이 시간 안의 재호출은 같은 사진 (0이면 호출마다 새 사진)
EARLY_TOLERANCE_SEC=1200
WAKE_MARGIN_SEC=60
MIN_SLEEP_SEC=60

MAX_UPLOAD_MB=30
MAX_IMAGE_PIXELS=60000000
KEEP_ORIGINALS=true
WORK_MAX_EDGE=2000
```
- `DISPLAY_WIDTH/HEIGHT`, `DEFAULT_BRIGHTNESS/CONTRAST/SATURATION/GAMMA`, `PREVIEW_PALETTE`는 만들지 않았다. 해상도는 `imaging.py` 상수이고 보정 기본값은 `schemas.RenderIn`과 `models.Photo`에 있다.
- `.env`는 BOM 없는 UTF-8이어야 한다 (BOM이 있으면 첫 줄 키가 읽히지 않는다).
- 환경변수가 `.env`보다 우선한다.
- Docker에서는 `ENV`, `DATA_DIR`, `LAN_BASE_URL`, `FORWARDED_ALLOW_IPS`(uvicorn이 읽음, 신뢰할 프록시 대역)를 `docker-compose.yml`의 `environment`에 적는다 (§8.1). `.env`에는 비밀 값과 설치별 값만 둔다. `LAN_BASE_URL`(관리 화면 안내용, 기본 `http://<NAS의 IP>:8000`)은 앱이 읽는 설정이다.
- `ADMIN_PASSWORD_HASH`는 `$`가 많아서 compose의 `env_file`에서도 **작은따옴표로 감싸야** 변수 치환이 일어나지 않는다.

### 8.4 운영
- 백업: 데이터 폴더(`./data`)를 NAS의 백업 기능이나 다른 디스크로 정기 복사 (DB + 이미지 전부 포함). SQLite는 WAL 모드라 `smart_frame.db`, `-wal`, `-shm` 세 파일을 함께 복사하거나 컨테이너를 멈춘 뒤 복사한다.
- SQLite는 NAS 로컬 볼륨에 둔다 (네트워크 공유 경로 금지, WAL 모드).
- CPU를 쓰는 엔드포인트(업로드·미리보기·렌더)는 `async def`가 아닌 일반 `def`로 두어 FastAPI가 스레드풀에서 실행하게 한다 (이벤트 루프를 막지 않음).
- 로그: 디바이스 요청별 한 줄(`device, status, etag, sleep, battery_mv, rssi`)은 **(미구현)**. 현재는 uvicorn 기본 접근 로그만 있다.
- 업데이트: 소스를 갱신한 뒤 `docker compose up -d --build`. `data/`는 이미지와 별개라 유지된다.
- 개발 환경: `.venv\Scripts\fastapi.exe dev`, `ENV=development`에서는 `Secure` 쿠키 해제·`/docs` 활성.
  - Windows에서 `fastapi dev`를 닫을 때 자식 워커가 남아 8000번 포트를 계속 잡는 경우가 있다. 서버를 다시 띄우기 전에 `netstat -ano | findstr :8000`으로 확인한다 (예전 코드가 응답해 `{"detail":"Not Found"}`가 나올 수 있음).

---

## 9. 테스트

85건 (`.venv\Scripts\python.exe -m pytest -q`). 랜덤 선택이 있는 테스트는 반복 실행해도 안정적인지 확인했다.

| 구분 | 항목 |
|---|---|
| 단위 — imaging | 출력 크기 192,000B · 모든 니블 ∈ {0,1,2,3,5,6} · 단색 입력 → 단일 인덱스 · 상위 니블=왼쪽 픽셀 · 회전 90/270 차이 · 크롭 비율 검증 · 같은 입력 → 같은 결과 · 디더링 방식별 유효성 |
| 단위 — schedule | TRD 예시 2건(39,620 / 47,460), 이른 호출 허용 경계, 자정 넘김, 갱신 시각 1개, 정렬 안 된 입력·UTC 입력, 최소 sleep |
| 단위 — picker | 한 바퀴에 전부 한 번씩, 새 사이클 연속 중복 없음, 사진 0장/1장, 초안·숨김 제외, 사이클 중 추가된 사진 편입, 재시도 가드(기록 미추가), 가드 중 직전 사진 숨김, 디바이스별 독립 |
| API — device | 토큰 오류 401 · 204 · 200 헤더·본문 일치 · 304(따옴표/`W/` 변형 포함) · 재시도 가드 후 순환 · 숨김·삭제 사진 건너뜀 · 재편집 시 새 ETag · 테스트 패턴과 304 · 텔레메트리 기록 · 렌더 파일 누락 500 · 프록시 경유(`X-Forwarded-For`) 요청 404와 `DEVICE_LAN_ONLY` 해제 |
| API — admin | 미로그인 차단 · 로그인 제한 429 · 로그인 비활성 503 · Origin 검증(외부 포트 차이 허용, 호스트 위조 거부, `PUBLIC_BASE_URL` 호스트 허용) · 업로드 검증(413/415, 일괄 실패 시 아무것도 생성 안 함) · HEIC 방향·MPO · preview/render · 크롭 검증 · 삭제 시 파일 제거 · 목록 필터/페이지 |
| 페이지 | 비로그인 리다이렉트 · 로그인 후 렌더 · 정적 파일 제공 · 액자 화면의 디바이스 주소(`LAN_BASE_URL`) |
| 설정 | `.env.example`을 그대로 복사해도 앱 설정이 읽힘(빈 값 줄 포함) · `SESSION_COOKIE_SECURE` 빈 값·불리언 해석 |
| 세션 쿠키 | HTTP 로그인엔 `Secure` 없음 · `X-Forwarded-Proto: https`(여러 값 포함)엔 있음 · 서로 발급한 쿠키를 교차해서 읽음, 위조 쿠키 거부 · 로그아웃 쿠키도 같은 규칙 · true/false/자동 모드 · 헤더 위조는 무해 |
| UI (수동, Playwright+Edge) | 로그인→업로드→편집→저장→액자 등록 흐름, 데스크톱/모바일 레이아웃, 미리보기 비율(1.67) 확인 |
| 하드웨어 (펌웨어 프로젝트와 함께, **미실시**) | ① 컬러바로 색상 코드·니블 순서·회전 방향 확인 ② 실제 사진으로 보정 기본값 튜닝 |

---

## 10. 마일스톤

| 단계 | 내용 | 상태 |
|---|---|---|
| M1 | 골격·설정·`imaging`/`palette` + 단위 테스트, 컬러바 생성 | ✅ 구현. **실제 패널에서 색·방향 확인은 아직** |
| M2 | DB 모델, 업로드, preview/render API, 로그인 (HEIC 포함) | ✅ |
| M3 | 웹 UI: 갤러리, 편집(크롭·슬라이더·미리보기), 액자 설정 | ✅ |
| M4 | 랜덤 선택(중복 회피) + 재시도 가드 + ETag/304 + 시간 안내 헤더 | ✅ 실제 uvicorn에 HTTP로 붙어 순환·304·헤더 확인. 실제 액자에서의 팔레트·보정 기본값 확정은 아직 |
| M5 | NAS 배포: Docker, NPM 연동, DDNS, 포트포워딩 | 🔶 이미지 빌드·컨테이너 실행·프록시 시나리오는 개발 PC에서 확인. **NAS 실배포, NPM 설정, 바인드 마운트 권한, 실제 외부 접속은 미확인** |
| M6 | (선택) 수동 지정(FR-P8), 표시 이력(FR-S5), 디바이스 요청 로그, 디바이스별 회전, 표시 중인 사진 화면 표시 | ⏳ 미착수 |

---

## 11. 리스크

| # | 리스크 | 영향 | 대응 |
|---|---|---|---|
| R1 | 색상 코드·니블 순서·회전 방향이 가정과 다름 | 색/화면이 뒤틀림 | 테스트 패턴으로 검증, `ROTATION`은 설정값, 색상 코드는 `palette.py` 한 곳 |
| R2 | 근사 팔레트와 실제 패널 색이 다름 | 탁하거나 과한 색, 벽 색 쏠림 | `DITHER_PALETTE`에 실측값 적용, 사진별 보정 + 미리보기. 디더링 상수는 실측 후 재튜닝 |
| R3 | NAS CPU가 느려 미리보기가 답답함 | 편집 UX 저하 | 축소본 사용, Numba 컴파일 디더링, 디바운스. **NAS에서 실측 필요** |
| R4 | 펌웨어가 짧은 주기로 반복 호출 | 사진이 예상보다 빨리 넘어감 | 재시도 가드(10분), "호출 1회 = 다음 사진" 계약을 펌웨어 프로젝트에 명시 |
| R5 | 인터넷 직접 노출 (포트포워딩) | 무차별 대입·취약점 스캔 | 로그인 제한, 강한 비밀번호, 노출 경로 최소화, `/docs` 비활성, 이미지 정기 업데이트 |
| R6 | 통신사 80/443 인바운드 차단 | 인증서 발급·접속 실패 | NPM의 DNS 챌린지, 필요 시 다른 외부 포트 |
| R7 | NAS IP 변경 | 디바이스 접속 불가 | 공유기에서 IP 고정 |
| R8 | ~~Numba·pillow-heif가 NAS CPU에서 설치 안 됨~~ | — | **해소**: DXP2800은 x86-64이고 `python:3.14-slim`에서 설치·실행 확인. NAS를 ARM 기종으로 바꿀 때만 재확인 |
| R13 | NAS(Intel N100)의 CPU가 개발 PC보다 느려 미리보기·렌더가 더 걸림 | 편집 반응 지연 | NAS에서 실측 (개발 PC 기준 렌더 0.3초, 목표 3초). Numba 캐시는 컨테이너 재시작마다 다시 컴파일되어 첫 렌더만 느림 |
| R9 | `ROTATION`을 바꿔도 이미 렌더된 `.bin`은 이전 방향 | 일부 사진만 뒤집혀 보임 | 변경 시 전체 재렌더 필요 (재렌더 일괄 기능은 없음) |
| R11 | NPM의 `client_max_body_size` 기본값(1MB)을 그대로 둠 | 사진 업로드가 모두 413 | NPM Advanced에 `client_max_body_size 35m;` (§8.2) |
| R12 | `FORWARDED_ALLOW_IPS`가 NPM 접속 경로의 출발지와 맞지 않음 | 로그인 실패 제한이 전체 사용자에게 동시에 걸림 | 접속 로그로 확인 후 대역 조정 (§6.2, §8.1) |
| R14 | 컨테이너 메모리 한도(다른 compose의 512M)를 그대로 쓰거나 대용량 HEIC·PNG를 연달아 업로드 | 48MP HEIC에서 컨테이너가 메모리 부족으로 죽음 | 한도를 1G로 설정 (§8.1 실측). 더 줄이려면 HEIC/PNG도 단계적으로 축소 디코딩하는 방법을 검토 |
| R10 | 아이폰 사진의 Display P3 색 프로파일을 변환하지 않고 sRGB로 간주 | 색이 약간 달라질 수 있음 | 6색 패널에서는 영향이 작을 것으로 보나 실사진으로 확인 |

---

## 12. 미결 사항 (하드웨어·환경 확인 후 확정)

| # | 항목 | 확정 시점 |
|---|---|---|
| O1 | ~~GDEP073E01 색상 코드·니블 순서 실물 검증~~ → **해소** (공식 샘플·실물 모두 일치) | 완료 |
| O2 | ~~회전 방향 (90° / 270°)~~ → **해소** (현재 거치 방향에서 `ROTATION=90`) | 완료 |
| O3 | 패널 실측 팔레트 RGB, 보정·디더링 기본값 (현재는 근사 팔레트와 샘플 사진 한 장 기준) | 패널 연결 후 |
| O4 | ~~NAS 모델·CPU 아키텍처, Numba·pillow-heif 설치 가능 여부~~ → **해소** (DXP2800 = x86-64, 빌드 확인) | 완료 |
| O5 | DDNS 도메인, 외부 포트, NPM과 앱 컨테이너의 네트워크 구성(같은 도커 네트워크인지), NPM의 IP | M5 |
| O6 | 원본 사진 보관 여부 (`KEEP_ORIGINALS`) — NAS 용량과 원본 EXIF(GPS) 보관 문제 | M5 |
| O7 | `floyd_steinberg`(Lab) 모드에서 베이지 벽이 회녹색으로 치우치는 현상 (`DIFFUSE_CHROMA` 조정). 기본 `commercial`·`rgb_fs`에는 해당 없음 | 패널 연결 후 |

---

## 부록 A. v0.3 → v1.2 변경 사항 (설계와 구현이 달라진 곳)

| 항목 | v0.3 문서 | 현재 구현 |
|---|---|---|
| 디더링 | Pillow `quantize` + Floyd–Steinberg, 커스텀은 향후 | Lab 공간 Floyd–Steinberg(Numba), `DIFFUSE_*` 3개 상수. Atkinson 시험 후 제외 |
| 팔레트 | 순수 RGB 명목값, 디더링용/미리보기용 두 벌 | 근사 실측 RGB 한 벌을 둘 다에 사용 |
| 보정 | 4종(밝기·대비·채도·감마), 대비 1.1·채도 1.4 | 6종(+입체감·선명도), 대비 1.05·채도 1.1 |
| 회전 | 디바이스별 `rotation` 컬럼, 웹에서 설정 | 전역 `ROTATION` 환경변수. `.bin`은 렌더 시점 방향으로 저장 |
| 디더링 기본값 (이후 변경) | Lab 공간 Floyd–Steinberg, 대비 1.05·채도 1.1·입체감 60·선명도 150 | `rgb_fs`: 순수 RGB 래스터 Floyd–Steinberg, 데드존 12, 채도 1.2, 입체감·선명도 0. Lab 방식은 `floyd_steinberg`로 선택 가능 |
| 사진 ID | ULID | uuid7 hex |
| 디바이스 토큰 | `hmac.compare_digest` 비교 | SHA-256 해시로 DB 조회 |
| CSRF | `Origin`이 `PUBLIC_BASE_URL`과 일치 | `Origin`/`Referer` 호스트가 요청 `Host`와 일치 |
| 해시 생성 | `python -m app.security hash` | `python -m app.cli hash-password` (+ `create-device`) |
| 업로드 포맷 | JPEG/PNG/WebP, HEIC는 Should | + MPO(아이폰 JPEG), HEIC 구현 |
| 수동 지정 `pinned_photo_id` | 선택 로직에 포함 | **미구현** (컬럼만 존재) |
| 표시 이력 API | `GET /devices/{id}/history` | **미구현** |
| 편집 화면 | "원본 / 6색 결과" 전환 보기 | 좌우 나란히 표시 |
| 미리보기 디바운스 | 300ms | 250ms |
| 설정 항목 | `DISPLAY_WIDTH/HEIGHT`, `DEFAULT_*` 보정, `PREVIEW_PALETTE` | 만들지 않음. `ROTATION`, `LOGIN_*` 추가 |
| 요청 로그 | 디바이스 요청마다 JSON 한 줄 | 미구현 |
| 런타임 | Python 3.12 | 개발 환경 3.14, `tzdata`·`numba` 추가 |
| 프록시 | Caddy | **Nginx Proxy Manager** (사용자 운영). 앱은 컨테이너만 제공 |
| Origin 검사 | 호스트(포트 포함) 비교 | 호스트 이름만 비교 + `PUBLIC_BASE_URL` 호스트 허용 (외부 포트가 달라도 동작) |
| 디바이스 API 외부 차단 | Caddy가 404 | 앱이 `X-Forwarded-For`가 붙은 요청을 404 (`DEVICE_LAN_ONLY`) + NPM Advanced 설정 권장 |
| compose 형식 | 소스 빌드(`build: .`)·외부 NPM 네트워크 | 사용자의 기존 compose 형식: Docker Hub 이미지, 절대 경로, 자체 `app-network`, healthcheck·logging·메모리 제한 |
| NPM 연결 | 같은 도커 네트워크로 컨테이너 이름 접속 | NAS 호스트 포트 `<NAS IP>:8800`으로 접속 (네트워크 공유 안 함) |
| 컨테이너 사용자 | 비루트(uid:gid 지정) | root (기존 compose들과 같음) |
| 로그인 쿠키 | 운영에서 항상 `Secure` | **요청별로 정함**: HTTPS(프록시)에는 `Secure`, 내부망 HTTP 직접 접속에는 없음. `SESSION_COOKIE_SECURE`로 강제 가능 |
| 메모리 | 제한 없음 | 1G 제한, 실측 기반. 업로드 시 JPEG 축소 디코딩 추가 |
| 포트 | 8000 | NAS에서는 **8800 고정** (컨테이너 안·밖 동일). 개발 PC의 `fastapi dev`는 그대로 8000 |
| 서버 장비 | Synology 등 일반 NAS | UGREEN DXP2800 (Intel N100, x86-64). arm64 대응 불필요 |
| 배포 파일 | `deploy/` 아래 compose·Caddyfile·Dockerfile | 루트의 `Dockerfile`·`docker-compose.yml`·`.dockerignore` (Caddyfile 없음) |
| 테스트 | — | 85건. 단위 테스트에서 "핀 우선" 항목 삭제 |
