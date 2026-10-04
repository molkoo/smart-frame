// 웹 설정 페이지에서 입력해 NVS 에 저장하는 값 (소스·저장소에는 들어가지 않는다)
#pragma once
#include <Arduino.h>

struct Settings {
  String ssid;
  String password;
  String url;    // 예: http://192.168.0.10:8800/api/v1/device/frame
  String token;  // 관리 화면에서 발급받은 43자 토큰

  // Wi-Fi 이름, URL(http://), 토큰이 모두 있어야 동작할 수 있다
  bool valid() const { return ssid.length() > 0 && url.startsWith("http://") && token.length() > 0; }
};

Settings loadSettings();
void saveSettings(const Settings &s);
