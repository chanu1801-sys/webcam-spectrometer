/*
  AS7265x(Triad) 센서의 18칸 값을 읽어서 컴퓨터로 보내는 코드
  ---------------------------------------------------------
  준비: 아두이노 IDE > 라이브러리 관리 > "SparkFun AS7265X" 검색해서 설치

  연결 (센서 -> 보드)
    GND -> GND,  3.3V -> 3.3V,  SDA -> SDA,  SCL -> SCL
    ※ 센서는 3.3V용입니다. 우노처럼 5V로 신호를 보내는 보드에는 바로 꽂지 말고
      레벨 변환기(또는 Qwiic Shield)를 사이에 두세요.

  컴퓨터로 보내는 것 (한 줄)
    DATA,410nm값,435nm값, ... ,940nm값,가장 큰 원래 숫자
  컴퓨터에서 받는 것
    LED1 / LED0   : 보드의 흰색 LED 켜기 / 끄기
    GAIN0 ~ GAIN3 : 감도 1배, 3.7배, 16배, 64배
*/
#include <Wire.h>
#include "SparkFun_AS7265X.h"

AS7265X sensor;
bool ready = false;

void setup() {
  Serial.begin(115200);
  Wire.begin();
}

void startSensor() {
  ready = sensor.begin();
  if (!ready) {
    Serial.println("ERR,NO_SENSOR");       // 선이 빠졌거나 전원이 안 들어옴
    delay(1000);
    return;
  }
  sensor.disableIndicator();               // 파란 상태 LED 끄기 (측정에 섞이지 않게)
  sensor.setGain(AS7265X_GAIN_16X);
  sensor.setIntegrationCycles(63);         // 빛 모으는 시간 약 0.18초
  Serial.println("READY");
}

void readCommand() {
  while (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "LED1") {
      sensor.setBulbCurrent(AS7265X_LED_CURRENT_LIMIT_12_5MA, AS7265x_LED_WHITE);
      sensor.enableBulb(AS7265x_LED_WHITE);
    } else if (cmd == "LED0") {
      sensor.disableBulb(AS7265x_LED_WHITE);
    } else if (cmd.startsWith("GAIN")) {
      int g = cmd.substring(4).toInt();
      if (g >= 0 && g <= 3) sensor.setGain(g);
    }
  }
}

void loop() {
  if (!ready) {
    startSensor();
    return;
  }
  readCommand();
  sensor.takeMeasurements();               // 18칸을 모두 잴 때까지 기다림

  // 글자 순서가 아니라 파장(nm) 순서입니다: 610(R) 645(I) 680(S) 705(J) 에 주의!
  float v[18] = {
    sensor.getCalibratedA(), sensor.getCalibratedB(), sensor.getCalibratedC(),   // 410 435 460
    sensor.getCalibratedD(), sensor.getCalibratedE(), sensor.getCalibratedF(),   // 485 510 535
    sensor.getCalibratedG(), sensor.getCalibratedH(), sensor.getCalibratedR(),   // 560 585 610
    sensor.getCalibratedI(), sensor.getCalibratedS(), sensor.getCalibratedJ(),   // 645 680 705
    sensor.getCalibratedT(), sensor.getCalibratedU(), sensor.getCalibratedV(),   // 730 760 810
    sensor.getCalibratedW(), sensor.getCalibratedK(), sensor.getCalibratedL()    // 860 900 940
  };
  uint16_t raw[18] = {
    sensor.getA(), sensor.getB(), sensor.getC(), sensor.getD(), sensor.getE(), sensor.getF(),
    sensor.getG(), sensor.getH(), sensor.getR(), sensor.getI(), sensor.getS(), sensor.getJ(),
    sensor.getT(), sensor.getU(), sensor.getV(), sensor.getW(), sensor.getK(), sensor.getL()
  };
  uint16_t biggest = 0;                    // 65535에 가까우면 너무 밝아서 값이 잘린 것
  for (int i = 0; i < 18; i++) if (raw[i] > biggest) biggest = raw[i];

  Serial.print("DATA");
  for (int i = 0; i < 18; i++) {
    Serial.print(",");
    Serial.print(v[i], 2);
  }
  Serial.print(",");
  Serial.println(biggest);
}
