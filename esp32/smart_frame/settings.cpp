#include "settings.h"
#include <Preferences.h>

Settings loadSettings() {
  Preferences p;
  p.begin("cfg", true);
  Settings s;
  s.ssid = p.getString("ssid", "");
  s.password = p.getString("pass", "");
  s.url = p.getString("url", "");
  s.token = p.getString("token", "");
  p.end();
  return s;
}

void saveSettings(const Settings &s) {
  Preferences p;
  p.begin("cfg", false);
  p.putString("ssid", s.ssid);
  p.putString("pass", s.password);
  p.putString("url", s.url);
  p.putString("token", s.token);
  p.end();

  // 서버/토큰이 바뀌면 이전 ETag 는 의미가 없다. 다음 호출에서 반드시 새로 그린다
  Preferences f;
  f.begin("frame", false);
  f.remove("etag");
  f.end();
}
