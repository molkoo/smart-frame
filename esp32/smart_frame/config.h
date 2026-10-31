// 핀과 옵션 설정. Wi-Fi, 서버 주소, 토큰은 여기 없습니다 (비밀 값 없음, 커밋해도 됨).
// 설정 모드의 웹 페이지에서 입력해 NVS 에 저장합니다.
#pragma once

#define FW_VERSION     "1.0.0"
#define WIFI_TIMEOUT_MS 15000

// ---- 설정 모드 (웹 페이지로 Wi-Fi/서버/토큰 입력) ----
// 진입 조건: 저장된 설정이 없을 때, 또는 전원/리셋 직후 SETUP_BUTTON_WINDOW_MS 안에 버튼을 눌렀을 때
// (타이머로 깨어난 경우는 버튼을 확인하지 않는다). BOOT 버튼(GPIO0)은 리셋 중에 누르고 있으면
// 다운로드 모드가 되므로, 리셋한 뒤 로그가 나오는 3초 안에 누른다.
#define SETUP_AP_SSID        "SmartFrame-Setup"
#define SETUP_AP_PASSWORD    "smartframe"   // 8자 이상이면 WPA2, 아니면 열린 AP
#define SETUP_BUTTON_PIN     0
#define SETUP_BUTTON_WINDOW_MS 3000
#define SETUP_TIMEOUT_SEC    300            // 입력이 없으면 설정 모드를 끝낸다

// ---- 개발 모드 (PC에 USB로 연결해 테스트할 때) ----
// 1: deep sleep 대신 깨어 있다가, 시리얼 모니터에 n 을 입력하거나 BOOT 버튼을 누르면 서버를 다시 호출해
//    다음 사진을 표시한다. 배터리/실사용에서는 반드시 0.
// 서버가 10분 안의 재호출에는 같은 사진을 주므로, 호출마다 사진을 바꾸려면 서버 .env 에 MIN_ADVANCE_SEC=0
#define DEV_MODE 0

// ---- 깨우기 버튼 (VCC / GND / OUT 3핀 버튼 모듈) ----
// deep sleep 중에 누르면 깨어나 리셋(EN)을 눌렀을 때처럼 처음부터 실행해서 서버를 호출한다.
// WAKE_BUTTON_PIN: OUT 을 연결한 GPIO. RTC 지원 핀(ESP32-S3: GPIO 0~21)이어야 한다. -1 이면 사용 안 함
// WAKE_BUTTON_ACTIVE_LEVEL: 누르고 있을 때 OUT 의 레벨. 0 = 누르면 LOW (KY-004 같은 모듈), 1 = 누르면 HIGH (터치/일부 모듈)
//   극성이 반대로 설정되어 있으면(대기 중에 이미 active 레벨) 계속 깨어나는 것을 막으려고 시리얼에 경고를 찍고 깨우기를 끈다.
#define WAKE_BUTTON_PIN          21
#define WAKE_BUTTON_ACTIVE_LEVEL 1  // 이 모듈은 대기 중 LOW, 누르면 HIGH (로그로 확인)

// ---- 패널 핀 (N16R8: GPIO 26~37 은 플래시/옥타 PSRAM 이 쓰므로 피한다) ----
#define PIN_EPD_SCK    12
#define PIN_EPD_MOSI   11
#define PIN_EPD_CS     10
#define PIN_EPD_DC      9
#define PIN_EPD_RST     8
#define PIN_EPD_BUSY    7

// 1: 공식 샘플이 사진 표시에 쓰는 고속 초기화, 0: 일반 초기화 (실물에서 비교, 참고사항 §12-10)
#define EPD_USE_FAST_INIT 0

// ---- 배터리 (BATTERY_ADC_PIN -1 이면 측정/헤더 전송 안 함) ----
#define BATTERY_ADC_PIN     -1
#define BATTERY_DIVIDER     2.0f   // 분압비: 배터리 전압 = ADC 전압 * 이 값
#define BATTERY_LOW_MV      3300   // 이 값 미만이면 패널 갱신 없이 바로 잔다

// ---- 대기 시간 (초) ----
#define DEFAULT_SLEEP_SEC   (6 * 3600)   // 서버 값이 없거나 이상할 때
#define FAIL_SLEEP_BASE_SEC (30 * 60)    // 접속 실패 시 시작 값, 연속 실패마다 2배
#define FAIL_SLEEP_MAX_SEC  (6 * 3600)
#define CONFIG_ERROR_SLEEP_SEC (6 * 3600) // 401/404 (재시도해도 소용없음)
