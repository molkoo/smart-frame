#include "portal.h"
#include <DNSServer.h>
#include <WebServer.h>
#include <WiFi.h>
#include "config.h"

namespace {

WebServer g_server(80);
DNSServer g_dns;
Settings g_current;
bool g_saved = false;

String htmlEscape(const String &in) {
  String out;
  out.reserve(in.length() + 8);
  for (size_t i = 0; i < in.length(); i++) {
    char c = in[i];
    switch (c) {
      case '&': out += "&amp;"; break;
      case '<': out += "&lt;"; break;
      case '>': out += "&gt;"; break;
      case '"': out += "&quot;"; break;
      case '\'': out += "&#39;"; break;
      default: out += c;
    }
  }
  return out;
}

String page(const String &body) {
  return String(
             "<!doctype html><html lang=ko><head><meta charset=utf-8>"
             "<meta name=viewport content='width=device-width,initial-scale=1'>"
             "<title>Smart Frame 설정</title><style>"
             "body{font:16px system-ui;max-width:480px;margin:0 auto;padding:16px}"
             "label{display:block;margin-top:14px;font-weight:600}"
             "input{width:100%;box-sizing:border-box;padding:10px;font-size:16px;margin-top:4px}"
             "button{margin-top:20px;width:100%;padding:12px;font-size:16px}"
             "small{color:#666}.err{color:#b00020}"
             "</style></head><body>") +
         body + "</body></html>";
}

void handleRoot(const String &error = "") {
  String b = "<h2>Smart Frame 설정</h2>";
  if (error.length()) b += "<p class=err>" + htmlEscape(error) + "</p>";
  b += "<form method=post action=/save>";
  b += "<label>Wi-Fi 이름 (2.4GHz)<input name=ssid required value=\"" + htmlEscape(g_current.ssid) + "\"></label>";
  b += "<label>Wi-Fi 비밀번호<input name=pass type=password autocomplete=off placeholder=\"" +
       String(g_current.password.length() ? "비워두면 기존 값 유지" : "") + "\"></label>";
  b += "<label>서버 주소<input name=url required placeholder=\"http://192.168.0.10:8800/api/v1/device/frame\" value=\"" +
       htmlEscape(g_current.url) + "\"></label>";
  b += "<small>NAS의 LAN IP로 직접 접속하는 http 주소여야 합니다 (도메인/https 불가).</small>";
  b += "<label>기기 토큰<input name=token type=password autocomplete=off placeholder=\"" +
       String(g_current.token.length() ? "비워두면 기존 값 유지" : "관리 화면에서 발급한 토큰") + "\"></label>";
  b += "<button type=submit>저장하고 재시작</button></form>";
  g_server.send(200, "text/html; charset=utf-8", page(b));
}

void handleSave() {
  Settings s = g_current;
  s.ssid = g_server.arg("ssid");
  s.url = g_server.arg("url");
  s.ssid.trim();
  s.url.trim();
  String pass = g_server.arg("pass");        // 공백이 비밀번호의 일부일 수 있으니 trim 하지 않는다
  String token = g_server.arg("token");
  token.trim();
  if (pass.length()) s.password = pass;      // 비워두면 기존 값 유지
  if (token.length()) s.token = token;

  if (!s.valid()) {
    handleRoot("입력값을 확인하세요: Wi-Fi 이름, http:// 로 시작하는 서버 주소, 토큰이 필요합니다.");
    return;
  }

  saveSettings(s);
  g_saved = true;
  g_server.send(200, "text/html; charset=utf-8",
                page("<h2>저장했습니다</h2><p>잠시 후 재시작하고 액자를 갱신합니다. 이 창은 닫아도 됩니다.</p>"));
}

// 캡티브 포털: 어떤 주소로 접속해도 설정 페이지로 보낸다
void handleNotFound() {
  g_server.sendHeader("Location", "http://192.168.4.1/", true);
  g_server.send(302, "text/plain", "");
}

}  // namespace

bool runSetupPortal(const Settings &current) {
  g_current = current;
  g_saved = false;

  WiFi.disconnect(true);
  WiFi.mode(WIFI_AP);
  // WPA2 비밀번호는 8자 이상이어야 한다. 비어 있거나 짧으면 열린 AP 로 연다
  const char *apPass = (strlen(SETUP_AP_PASSWORD) >= 8) ? SETUP_AP_PASSWORD : nullptr;
  WiFi.softAP(SETUP_AP_SSID, apPass);
  IPAddress ip = WiFi.softAPIP();

  g_dns.start(53, "*", ip);
  g_server.on("/", HTTP_GET, []() { handleRoot(); });
  g_server.on("/save", HTTP_POST, handleSave);
  g_server.onNotFound(handleNotFound);
  g_server.begin();

  uint32_t start = millis();
  uint32_t lastHint = 0;
  bool firstHint = true;
  while (!g_saved && millis() - start < (uint32_t)SETUP_TIMEOUT_SEC * 1000UL) {
    // 시리얼 모니터를 늦게 열어도 보이도록 10초마다 안내를 다시 찍는다
    if (firstHint || millis() - lastHint >= 10000) {
      firstHint = false;
      lastHint = millis();
      Serial.printf("[setup] Wi-Fi \"%s\" (password: %s) 에 접속해 http://%s 을 여세요\n", SETUP_AP_SSID,
                    apPass ? SETUP_AP_PASSWORD : "없음", ip.toString().c_str());
    }
    g_dns.processNextRequest();
    g_server.handleClient();
    delay(5);
  }

  if (g_saved) {
    delay(1500);  // 응답이 브라우저에 도착할 시간
    Serial.println("[setup] saved, restarting");
    ESP.restart();
  }

  g_server.stop();
  g_dns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_OFF);
  Serial.println("[setup] timeout");
  return false;
}
