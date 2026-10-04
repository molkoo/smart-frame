#include "epd.h"
#include <SPI.h>
#include "config.h"

namespace {

constexpr uint32_t BUSY_TIMEOUT_MS = 40000;  // 전체 갱신 15~22초 + 여유

const SPISettings kSpi(10000000, MSBFIRST, SPI_MODE0);  // 공식 샘플: Mode 0, 10 MHz

struct InitCmd {
  uint8_t cmd;
  uint8_t len;
  uint8_t data[6];
};

// 일반 초기화 EPD_init() (마지막 0x04 전원 켜기는 코드에서 따로 보낸다)
const InitCmd kInitNormal[] = {
    {0xAA, 6, {0x49, 0x55, 0x20, 0x08, 0x09, 0x18}},
    {0x01, 1, {0x3F}},
    {0x00, 2, {0x5F, 0x69}},
    {0x03, 4, {0x00, 0x54, 0x00, 0x44}},
    {0x05, 4, {0x40, 0x1F, 0x1F, 0x2C}},
    {0x06, 4, {0x6F, 0x1F, 0x17, 0x49}},
    {0x08, 4, {0x6F, 0x1F, 0x1F, 0x22}},
    {0x30, 1, {0x08}},
    {0x50, 1, {0x3F}},
    {0x60, 2, {0x02, 0x00}},
    {0x61, 4, {0x03, 0x20, 0x01, 0xE0}},  // 800 x 480
    {0x84, 1, {0x01}},
    {0xE3, 1, {0x2F}},
};

// 고속 초기화 EPD_init_fast() (공식 샘플이 사진 표시에 사용)
const InitCmd kInitFast[] = {
    {0xAA, 6, {0x49, 0x55, 0x20, 0x08, 0x09, 0x18}},
    {0x01, 6, {0x3F, 0x00, 0x32, 0x2A, 0x0E, 0x2A}},
    {0x00, 2, {0x5F, 0x69}},
    {0x03, 4, {0x00, 0x54, 0x00, 0x44}},
    {0x05, 4, {0x40, 0x1F, 0x1F, 0x2C}},
    {0x06, 4, {0x6F, 0x1F, 0x16, 0x25}},
    {0x08, 4, {0x6F, 0x1F, 0x1F, 0x22}},
    {0x13, 2, {0x00, 0x04}},
    {0x30, 1, {0x02}},
    {0x41, 1, {0x00}},
    {0x50, 1, {0x3F}},
    {0x60, 2, {0x02, 0x00}},
    {0x61, 4, {0x03, 0x20, 0x01, 0xE0}},
    {0x82, 1, {0x1E}},
    {0x84, 1, {0x01}},
    {0x86, 1, {0x00}},
    {0xE3, 1, {0x2F}},
    {0xE0, 1, {0x00}},
    {0xE6, 1, {0x00}},
};

// 공식 샘플과 같이 바이트마다 CS 를 토글한다.
inline void sendByte(uint8_t v, bool isData) {
  digitalWrite(PIN_EPD_DC, isData ? HIGH : LOW);
  digitalWrite(PIN_EPD_CS, LOW);
  SPI.transfer(v);
  digitalWrite(PIN_EPD_CS, HIGH);
}

inline void sendCmd(uint8_t c) { sendByte(c, false); }
inline void sendData(uint8_t d) { sendByte(d, true); }

// BUSY: LOW = 처리 중, HIGH = 끝 (공식 샘플. 서드파티 드라이버와 반대)
bool waitBusy(const char *what) {
  uint32_t start = millis();
  while (digitalRead(PIN_EPD_BUSY) == LOW) {
    if (millis() - start > BUSY_TIMEOUT_MS) {
      Serial.printf("[epd] BUSY timeout: %s\n", what);
      return false;
    }
    delay(10);  // 태스크 양보 (워치독)
  }
  return true;
}

void sendTable(const InitCmd *table, size_t n) {
  for (size_t i = 0; i < n; i++) {
    sendCmd(table[i].cmd);
    for (uint8_t j = 0; j < table[i].len; j++) sendData(table[i].data[j]);
  }
}

}  // namespace

void epdBegin() {
  pinMode(PIN_EPD_BUSY, INPUT);
  pinMode(PIN_EPD_RST, OUTPUT);
  pinMode(PIN_EPD_DC, OUTPUT);
  pinMode(PIN_EPD_CS, OUTPUT);
  digitalWrite(PIN_EPD_CS, HIGH);
  SPI.begin(PIN_EPD_SCK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
}

bool epdInit() {
  digitalWrite(PIN_EPD_RST, LOW);
  delay(10);
  digitalWrite(PIN_EPD_RST, HIGH);
  delay(10);

  SPI.beginTransaction(kSpi);
#if EPD_USE_FAST_INIT
  sendTable(kInitFast, sizeof(kInitFast) / sizeof(kInitFast[0]));
#else
  sendTable(kInitNormal, sizeof(kInitNormal) / sizeof(kInitNormal[0]));
#endif
  sendCmd(0x04);  // 전원 켜기
  bool ok = waitBusy("power on");
  SPI.endTransaction();
  return ok;
}

bool epdShow(const uint8_t *frame) {
  SPI.beginTransaction(kSpi);

  sendCmd(0x10);  // 데이터 시작. 서버가 보낸 192,000바이트를 그대로 이어 붙인다
  for (size_t i = 0; i < EPD_FRAME_BYTES; i++) sendData(frame[i]);

  sendCmd(0x12);  // 화면 갱신
  sendData(0x00);
  delay(1);       // 공식 샘플: "The delay here is necessary, 200uS at least!!!"
  bool ok = waitBusy("refresh");

  SPI.endTransaction();
  return ok;
}

bool epdPowerOff() {
  SPI.beginTransaction(kSpi);
  sendCmd(0x02);  // 전원 끄기 (공식 샘플: 지우면 패널 수명 단축). 0x07 deep sleep 은 샘플에서 주석 처리됨
  sendData(0x00);
  bool ok = waitBusy("power off");
  SPI.endTransaction();
  return ok;
}
