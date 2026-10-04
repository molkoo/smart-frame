// GooDisplay GDEP073E01 (7.3" Spectra 6, 800x480) 드라이버 — 공식 ESP32 샘플 기준
#pragma once
#include <Arduino.h>

constexpr size_t EPD_FRAME_BYTES = 192000;  // 800 * 480 / 2 (4bpp, 상위 니블 = 왼쪽 픽셀)

void epdBegin();                          // 핀·SPI 설정 (부팅마다 1회)
bool epdInit();                           // 하드웨어 리셋 + 초기화 + 전원 켜기. 갱신마다 필요
bool epdShow(const uint8_t *frame);       // 192,000바이트 전송 + 갱신 (15~22초). 성공 시 true
bool epdPowerOff();                       // 갱신 후 반드시 호출 (공식 샘플의 EPD_sleep)
