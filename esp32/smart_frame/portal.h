// 설정 모드: ESP32 가 자체 Wi-Fi(AP)를 열고 웹 폼으로 Wi-Fi/서버/토큰을 입력받는다
#pragma once
#include "settings.h"

// 저장하면 재부팅하므로 반환하지 않는다. SETUP_TIMEOUT_SEC 동안 입력이 없으면 false 를 반환한다.
bool runSetupPortal(const Settings &current);
