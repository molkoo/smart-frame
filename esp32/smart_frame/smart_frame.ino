// Smart Frame 펌웨어 (ESP32-S3 N16R8 + GooDisplay GDEP073E01)
// 깨어남 → Wi-Fi → GET /api/v1/device/frame → 패널 갱신 → deep sleep
// 서버 계약: docs/esp32 개발 참고사항.md
#include <WiFi.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <esp_sleep.h>
#include <esp_system.h>
#include <driver/rtc_io.h>
#include <sys/time.h>

#include "config.h"
#include "epd.h"
#include "portal.h"
#include "settings.h"

namespace {

constexpr int MIN_SLEEP_SEC = 60;
constexpr int MAX_SLEEP_SEC = 25 * 3600;  // 서버 최댓값 87,660초보다 여유 있게
constexpr int MAX_ATTEMPTS = 3;           // 요청 재시도 (10분 안에는 같은 사진이 온다)

RTC_DATA_ATTR uint8_t g_failCount = 0;    // deep sleep 동안 유지되는 연속 실패 횟수
Preferences g_prefs;                      // ETag 는 전원이 꺼져도 남도록 NVS 에 저장
Settings g_cfg;                           // 웹 설정 페이지에서 저장한 Wi-Fi/서버/토큰

struct FrameResult {
  int status = 0;            // HTTP 상태 코드, 연결 실패면 음수
  String etag;
  int sleepSeconds = 0;
  int64_t serverTime = 0;
  bool gotFrame = false;     // 192,000바이트를 전부 받았는가
};

// ---------- 유틸 ----------

#if WAKE_BUTTON_PIN >= 0
bool wakeButtonPressed() { return digitalRead(WAKE_BUTTON_PIN) == WAKE_BUTTON_ACTIVE_LEVEL; }

// deep sleep 중 버튼으로 깨어나게 설정한다. 대기 상태에서 이미 active 레벨이면(극성 반대, 배선 불량, 버튼 눌림 유지)
// 깨우자마자 다시 깨어나는 반복이 되므로 깨우기를 켜지 않는다.
void enableWakeButton() {
  pinMode(WAKE_BUTTON_PIN, WAKE_BUTTON_ACTIVE_LEVEL == 0 ? INPUT_PULLUP : INPUT_PULLDOWN);
  uint32_t t0 = millis();
  while (wakeButtonPressed() && millis() - t0 < 3000) delay(10);  // 눌러 둔 손을 뗄 때까지 잠깐 기다린다
  if (wakeButtonPressed()) {
    Serial.printf("[btn] GPIO%d 가 대기 중에 이미 %s 입니다. 극성(WAKE_BUTTON_ACTIVE_LEVEL)이나 배선을 확인하세요. 버튼 깨우기 끔\n",
                  WAKE_BUTTON_PIN, WAKE_BUTTON_ACTIVE_LEVEL ? "HIGH" : "LOW");
    return;
  }
  esp_sleep_enable_ext0_wakeup((gpio_num_t)WAKE_BUTTON_PIN, WAKE_BUTTON_ACTIVE_LEVEL);
  if (WAKE_BUTTON_ACTIVE_LEVEL == 0) {  // deep sleep 중에도 대기 레벨을 유지하는 내부 풀업/풀다운
    rtc_gpio_pullup_en((gpio_num_t)WAKE_BUTTON_PIN);
    rtc_gpio_pulldown_dis((gpio_num_t)WAKE_BUTTON_PIN);
  } else {
    rtc_gpio_pulldown_en((gpio_num_t)WAKE_BUTTON_PIN);
    rtc_gpio_pullup_dis((gpio_num_t)WAKE_BUTTON_PIN);
  }
}
#endif

#if DEV_MODE
// 개발 모드: 잠들지 않고 트리거를 기다린다. 시리얼에 n(+Enter) 또는 BOOT 버튼이면 소프트 리셋으로 처음부터 다시 실행한다.
[[noreturn]] void waitForDevTrigger() {
  Serial.println("[dev] 시리얼에 n 입력 또는 BOOT 버튼 -> 서버를 다시 호출해 다음 사진 표시");
  pinMode(SETUP_BUTTON_PIN, INPUT_PULLUP);
#if WAKE_BUTTON_PIN >= 0
  pinMode(WAKE_BUTTON_PIN, WAKE_BUTTON_ACTIVE_LEVEL == 0 ? INPUT_PULLUP : INPUT_PULLDOWN);
#endif
  while (true) {
    if (Serial.available() && tolower(Serial.read()) == 'n') break;
#if WAKE_BUTTON_PIN >= 0
    if (wakeButtonPressed()) {
      while (wakeButtonPressed()) delay(10);  // 뗄 때까지
      break;
    }
#endif
    if (digitalRead(SETUP_BUTTON_PIN) == LOW) {
      delay(50);  // 채터링 제거
      if (digitalRead(SETUP_BUTTON_PIN) == LOW) {
        while (digitalRead(SETUP_BUTTON_PIN) == LOW) delay(10);  // 놓을 때까지 (누른 채 재시작하면 설정 모드로 오인)
        break;
      }
    }
    delay(20);
  }
  Serial.println("[dev] restart");
  Serial.flush();
  ESP.restart();
  while (true) delay(1000);
}
#endif

[[noreturn]] void goToSleep(int seconds) {
  if (seconds < MIN_SLEEP_SEC) seconds = MIN_SLEEP_SEC;
  Serial.printf("[sleep] %d sec\n", seconds);
  Serial.flush();
#if DEV_MODE
  Serial.println("[dev] DEV_MODE: deep sleep 생략");
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  waitForDevTrigger();
#endif
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
#if WAKE_BUTTON_PIN >= 0
  enableWakeButton();
#endif
  esp_deep_sleep_start();
}

// 접속 실패가 이어질수록 대기 간격을 늘린다 (배터리 보호)
[[noreturn]] void sleepAfterFailure() {
  if (g_failCount < 255) g_failCount++;
  int sec = FAIL_SLEEP_BASE_SEC;
  for (uint8_t i = 1; i < g_failCount && sec < FAIL_SLEEP_MAX_SEC; i++) sec *= 2;
  if (sec > FAIL_SLEEP_MAX_SEC) sec = FAIL_SLEEP_MAX_SEC;
  goToSleep(sec);
}

// 배터리 mV. 측정 안 하거나 실패하면 0 (이때 X-Battery-Mv 헤더를 보내지 않는다)
int readBatteryMv() {
#if BATTERY_ADC_PIN >= 0
  uint32_t sum = 0;
  for (int i = 0; i < 8; i++) {
    sum += analogReadMilliVolts(BATTERY_ADC_PIN);
    delay(2);
  }
  return (int)((sum / 8) * BATTERY_DIVIDER);
#else
  return 0;
#endif
}

bool connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(g_cfg.ssid.c_str(), g_cfg.password.c_str());
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - start > WIFI_TIMEOUT_MS) return false;
    delay(100);
  }
  Serial.printf("[wifi] %s rssi=%d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
  return true;
}

// ---------- 서버 통신 ----------

// 한 번 요청한다. 200 이면 buf 에 본문을 받는다.
FrameResult fetchFrame(const String &savedEtag, int batteryMv, uint8_t *buf) {
  FrameResult r;
  HTTPClient http;
  http.setReuse(false);
  http.setTimeout(15000);
  if (!http.begin(g_cfg.url)) {
    r.status = -1;
    return r;
  }

  http.addHeader("Authorization", String("Bearer ") + g_cfg.token);
  if (savedEtag.length() > 0) http.addHeader("If-None-Match", savedEtag);  // 따옴표 포함 그대로
  // 정수가 아니면 서버가 422 로 거절하므로, 측정 못 했으면 헤더를 뺀다
  if (batteryMv > 0) http.addHeader("X-Battery-Mv", String(batteryMv));
  http.addHeader("X-Rssi", String(WiFi.RSSI()));
  http.addHeader("X-Fw-Version", FW_VERSION);

  const char *keys[] = {"ETag", "X-Sleep-Seconds", "X-Server-Time"};
  http.collectHeaders(keys, 3);

  r.status = http.GET();
  Serial.printf("[http] status=%d\n", r.status);
  if (r.status <= 0) {
    http.end();
    return r;
  }

  r.etag = http.header("ETag");
  r.sleepSeconds = http.header("X-Sleep-Seconds").toInt();
  r.serverTime = http.header("X-Server-Time").toInt();

  if (r.status == 200 && http.getSize() == (int)EPD_FRAME_BYTES) {
    WiFiClient *stream = http.getStreamPtr();
    stream->setTimeout(15000);
    size_t total = 0;
    while (total < EPD_FRAME_BYTES) {
      size_t n = stream->readBytes(buf + total, EPD_FRAME_BYTES - total);
      if (n == 0) break;  // 타임아웃 또는 연결 종료
      total += n;
    }
    r.gotFrame = (total == EPD_FRAME_BYTES);
    Serial.printf("[http] body %u/%u bytes\n", (unsigned)total, (unsigned)EPD_FRAME_BYTES);
  }

  http.end();
  return r;
}

// 패널을 갱신한다. 성공해야 ETag 를 저장할 수 있다.
bool refreshPanel(const uint8_t *frame) {
  bool ok = epdInit();
  if (ok) ok = epdShow(frame);
  epdPowerOff();  // 성공/실패와 관계없이 전원은 끈다
  return ok;
}

int validSleep(int sec) {
  return (sec >= MIN_SLEEP_SEC && sec <= MAX_SLEEP_SEC) ? sec : DEFAULT_SLEEP_SEC;
}

}  // namespace

void setup() {
  Serial.begin(115200);
  uint32_t serialWait = millis();
  while (!Serial && millis() - serialWait < 3000) delay(10);  // 네이티브 USB 연결 대기 (UART 포트는 바로 통과)
  delay(200);
  Serial.printf("\n[boot] smart-frame fw %s\n", FW_VERSION);

  // 0. 설정 모드: 저장된 설정이 없거나, 전원/리셋 직후 버튼을 눌렀을 때 (타이머 깨어남은 확인 생략)
  g_cfg = loadSettings();
  bool wantSetup = !g_cfg.valid();
  if (!wantSetup && esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_UNDEFINED && esp_reset_reason() != ESP_RST_SW) {
    pinMode(SETUP_BUTTON_PIN, INPUT_PULLUP);
    Serial.printf("[setup] %d ms 안에 버튼(GPIO%d)을 누르면 설정 모드\n", SETUP_BUTTON_WINDOW_MS, SETUP_BUTTON_PIN);
    uint32_t t0 = millis();
    while (millis() - t0 < SETUP_BUTTON_WINDOW_MS) {
      if (digitalRead(SETUP_BUTTON_PIN) == LOW) {
        wantSetup = true;
        break;
      }
      delay(20);
    }
  }
  if (wantSetup) {
    runSetupPortal(g_cfg);  // 저장하면 재부팅. 반환되면 시간 초과
    if (!g_cfg.valid()) {
      Serial.println("[setup] 설정이 없어 잠듭니다 (리셋 후 다시 시도)");
      goToSleep(DEFAULT_SLEEP_SEC);
    }
  }

  // 1. 배터리는 Wi-Fi 켜기 전에 잰다. 저전압이면 패널 갱신 도중 전원이 떨어질 수 있으므로 잔다
  int batteryMv = readBatteryMv();
  if (batteryMv > 0) {
    Serial.printf("[batt] %d mV\n", batteryMv);
    if (batteryMv < BATTERY_LOW_MV) {
      Serial.println("[batt] low voltage, skip refresh");
      goToSleep(DEFAULT_SLEEP_SEC);
    }
  }

  // 2. 프레임 버퍼 (PSRAM 우선). Arduino IDE: Tools > PSRAM > "OPI PSRAM"
  uint8_t *frame = (uint8_t *)ps_malloc(EPD_FRAME_BYTES);
  if (!frame) frame = (uint8_t *)malloc(EPD_FRAME_BYTES);
  if (!frame) {
    Serial.println("[mem] frame buffer alloc failed (PSRAM 설정 확인)");
    goToSleep(DEFAULT_SLEEP_SEC);
  }

  epdBegin();

  g_prefs.begin("frame", false);
  String savedEtag = g_prefs.getString("etag", "");

  // 3. Wi-Fi
  if (!connectWifi()) {
    Serial.println("[wifi] connect failed");
    sleepAfterFailure();
  }

  // 4. 요청 (끊김/서버 오류는 짧게 재시도. 10분 안에는 같은 사진이 온다)
  FrameResult r;
  for (int attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
    r = fetchFrame(savedEtag, batteryMv, frame);

    bool done = (r.status == 200 && r.gotFrame) || r.status == 304 || r.status == 204;
    bool fatal = (r.status == 401 || r.status == 404 || r.status == 405 || r.status == 422);
    if (done || fatal) break;

    if (r.status == 200) g_prefs.remove("etag");  // 도중에 끊김: 다음에 다시 받도록 지운다
    Serial.printf("[http] attempt %d/%d failed\n", attempt, MAX_ATTEMPTS);
    if (attempt < MAX_ATTEMPTS) delay(attempt * 5000);
  }

  // 5. 시계 보정 (선택, 로그용)
  if (r.serverTime > 0) {
    struct timeval tv = {.tv_sec = (time_t)r.serverTime, .tv_usec = 0};
    settimeofday(&tv, NULL);
  }

  // 6. 상태 코드별 처리
  if (r.status == 200 && r.gotFrame) {
    g_failCount = 0;
    Serial.println("[epd] refreshing (15~22 s)");
    if (refreshPanel(frame)) {
      g_prefs.putString("etag", r.etag);  // 갱신이 끝난 뒤에만 저장
      Serial.printf("[epd] done, etag=%s\n", r.etag.c_str());
    } else {
      g_prefs.remove("etag");  // 화면이 깨졌을 수 있으니 다음에 반드시 새로 그린다
      Serial.println("[epd] refresh failed");
    }
    goToSleep(validSleep(r.sleepSeconds));
  } else if (r.status == 304 || r.status == 204) {
    g_failCount = 0;
    Serial.println(r.status == 304 ? "[frame] unchanged" : "[frame] no photo");
    goToSleep(validSleep(r.sleepSeconds));
  } else if (r.status == 401 || r.status == 404) {
    Serial.println("[config] 토큰 또는 URL 오류. LAN 의 NAS IP:8800 으로 직접 접속해야 한다");
    goToSleep(CONFIG_ERROR_SLEEP_SEC);
  } else if (r.status == 405 || r.status == 422) {
    Serial.println("[code] 요청 형식 오류 (헤더 값 확인)");
    goToSleep(CONFIG_ERROR_SLEEP_SEC);
  } else {
    sleepAfterFailure();  // 연결 실패, 5xx, 수신 중 끊김
  }
}

void loop() {}
