#include <Arduino.h>
#include <Wire.h>
#include <NimBLEDevice.h>

#include <Adafruit_BNO055.h>
#include <utility/imumaths.h>

HardwareSerial MySerial(0);

// ===== BLE UUIDs (Nordic UART style / NUS) =====
static NimBLEUUID SVC_UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E");
static NimBLEUUID RX_UUID ("6E400002-B5A3-F393-E0A9-E50E24DCCA9E");
static NimBLEUUID TX_UUID ("6E400003-B5A3-F393-E0A9-E50E24DCCA9E");

static const char* NAME = "ESP32_Attitude";

static NimBLECharacteristic* txChar = nullptr;
static NimBLECharacteristic* rxChar = nullptr;
static NimBLEAdvertising* g_adv = nullptr;

// ===== Two I2C buses =====
TwoWire I2C_IMU  = TwoWire(0);
TwoWire I2C_BARO = TwoWire(1);

// ===== BNO055 =====
static const uint8_t BNO_ADDR_28 = 0x28;
static const uint8_t BNO_ADDR_29 = 0x29;
Adafruit_BNO055 bno(55, BNO_ADDR_28, &I2C_IMU);

// ===== MS5611 (GY-63) =====
static uint8_t MS_ADDR = 0x77;

static const uint8_t CMD_RESET        = 0x1E;
static const uint8_t CMD_ADC_READ     = 0x00;
static const uint8_t CMD_PROM_READ    = 0xA0;
static const uint8_t CMD_CONV_D1_4096 = 0x48;
static const uint8_t CMD_CONV_D2_4096 = 0x58;

uint16_t C[7] = {0};

// =======================
// Helpers
// =======================
static void startAdvertising() {
  if (!g_adv) g_adv = NimBLEDevice::getAdvertising();

  NimBLEAdvertisementData ad;
  ad.setName(NAME);
  ad.setFlags(0x06);
  ad.addServiceUUID(SVC_UUID);
  g_adv->setAdvertisementData(ad);

  NimBLEAdvertisementData sr;
  sr.setName(NAME);
  g_adv->setScanResponseData(sr);

  g_adv->start();
  MySerial.println("Advertising START");
}

class ServerCallbacks : public NimBLEServerCallbacks {
public:
  void onConnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo) override {
    (void)pServer; (void)connInfo;
    MySerial.println("BLE client connected");
  }

  void onDisconnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo, int reason) override {
    (void)pServer; (void)connInfo;
    MySerial.printf("BLE client disconnected (reason=%d)\n", reason);
    delay(50);
    startAdvertising();
  }
};

static ServerCallbacks serverCallbacks;

// =======================
// MS5611 helpers
// =======================
bool msWrite(uint8_t cmd) {
  I2C_BARO.beginTransmission(MS_ADDR);
  I2C_BARO.write(cmd);
  return I2C_BARO.endTransmission(true) == 0;
}

bool msReadBytes(uint8_t cmd, uint8_t* buf, size_t n) {
  I2C_BARO.beginTransmission(MS_ADDR);
  I2C_BARO.write(cmd);
  if (I2C_BARO.endTransmission(false) != 0) return false;

  size_t got = I2C_BARO.requestFrom((uint8_t)MS_ADDR, (size_t)n, (bool)true);
  if (got != n) return false;
  for (size_t i = 0; i < n; i++) buf[i] = I2C_BARO.read();
  return true;
}

bool msReset() {
  if (!msWrite(CMD_RESET)) return false;
  delay(3);
  return true;
}

bool msReadPROM() {
  for (int i = 1; i <= 6; i++) {
    uint8_t b[2];
    uint8_t cmd = CMD_PROM_READ + (uint8_t)(i * 2);
    if (!msReadBytes(cmd, b, 2)) return false;
    C[i] = (uint16_t)(b[0] << 8 | b[1]);
  }
  return true;
}

bool msConvertAndRead(uint8_t convCmd, uint32_t& adc) {
  if (!msWrite(convCmd)) return false;
  delay(10);
  uint8_t b[3];
  if (!msReadBytes(CMD_ADC_READ, b, 3)) return false;
  adc = ((uint32_t)b[0] << 16) | ((uint32_t)b[1] << 8) | (uint32_t)b[2];
  return true;
}

bool msReadAll(uint32_t& D1, uint32_t& D2, int32_t& temp_cC, int32_t& press_Pa) {
  if (!msConvertAndRead(CMD_CONV_D1_4096, D1)) return false;
  if (!msConvertAndRead(CMD_CONV_D2_4096, D2)) return false;

  int32_t dT = (int32_t)D2 - ((int32_t)C[5] * 256);
  int64_t OFF  = ((int64_t)C[2] * 65536) + (((int64_t)C[4] * dT) / 128);
  int64_t SENS = ((int64_t)C[1] * 32768) + (((int64_t)C[3] * dT) / 256);

  int32_t TEMP = 2000 + (int32_t)(((int64_t)dT * (int64_t)C[6]) / 8388608);
  int32_t P    = (int32_t)(((((int64_t)D1 * SENS) / 2097152) - OFF) / 32768);

  temp_cC  = TEMP;
  press_Pa = P;
  return true;
}

static inline int32_t altitude_cm_from_pressurePa(int32_t pPa) {
  const float p0 = 101325.0f;
  float alt_m = 44330.0f * (1.0f - powf(((float)pPa) / p0, 0.1903f));
  return (int32_t)(alt_m * 100.0f);
}

// =======================
// BLE setup
// =======================
void setupBLE() {
  NimBLEDevice::init(NAME);
  NimBLEDevice::setPower(ESP_PWR_LVL_P9);

  NimBLEServer* server = NimBLEDevice::createServer();
  server->setCallbacks(&serverCallbacks);

  NimBLEService* svc = server->createService(SVC_UUID);

  txChar = svc->createCharacteristic(TX_UUID, NIMBLE_PROPERTY::NOTIFY);
  rxChar = svc->createCharacteristic(RX_UUID,
                                     NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);

  svc->start();

  g_adv = NimBLEDevice::getAdvertising();
  startAdvertising();

  MySerial.println("BLE started");
}

// =======================
// Sensor setup
// =======================
bool setupBNO055() {
  I2C_IMU.begin(8, 9);
  I2C_IMU.setClock(400000);

  // Try 0x28 then 0x29
  if (!bno.begin()) {
    MySerial.println("BNO055 not found at 0x28. Trying 0x29...");
    bno = Adafruit_BNO055(55, BNO_ADDR_29, &I2C_IMU);
    if (!bno.begin()) return false;
  }

  delay(200);
  bno.setExtCrystalUse(true);
  return true;
}

bool setupMS5611(int sda, int scl) {
  I2C_BARO.begin(sda, scl);
  I2C_BARO.setClock(400000);

  MS_ADDR = 0x77;
  if (!msReset() || !msReadPROM()) {
    MS_ADDR = 0x76;
    if (!msReset() || !msReadPROM()) return false;
  }

  for (int i = 1; i <= 6; i++) {
    if (C[i] == 0x0000 || C[i] == 0xFFFF) return false;
  }
  return true;
}

// =======================
// Main loop
// =======================
unsigned long lastMs = 0;

void setup() {
  MySerial.begin(115200);
  delay(400);
  MySerial.println("\n\n=== BOOT (BNO055 + MS5611) ===");

  setupBLE();
  delay(300);

  if (!setupBNO055()) MySerial.println("BNO055 init failed (addr/pins/wiring)");
  if (!setupMS5611(4, 5)) MySerial.println("MS5611 init failed (addr/pins/wiring)");

  lastMs = millis();
}

void loop() {
  // --- Baro ---
  uint32_t D1=0, D2=0;
  int32_t t_cC=0, p_Pa=0;
  if (!msReadAll(D1, D2, t_cC, p_Pa)) { delay(5); return; }
  int32_t alt_cm = altitude_cm_from_pressurePa(p_Pa);

  // --- BNO055 fusion ---
  imu::Vector<3> e = bno.getVector(Adafruit_BNO055::VECTOR_EULER);
  // Adafruit convention:
  // e.x = heading (yaw), e.y = roll, e.z = pitch   (degrees)
  float heading = e.x();
  float roll    = e.y();
  float pitch   = e.z();

  imu::Vector<3> gyro = bno.getVector(Adafruit_BNO055::VECTOR_GYROSCOPE);     // deg/s
  imu::Vector<3> lin  = bno.getVector(Adafruit_BNO055::VECTOR_LINEARACCEL);  // m/s^2

  uint8_t sys, gcal, acal, mcal;
  bno.getCalibration(&sys, &gcal, &acal, &mcal);

  unsigned long now = millis();
  unsigned long dt_ms = now - lastMs;
  lastMs = now;
  if (dt_ms == 0 || dt_ms > 200) dt_ms = 16;

  static unsigned long lastSend = 0;
  if (now - lastSend >= 20) {
    lastSend = now;

    // New CSV:
    // heading,roll,pitch, gx,gy,gz, linx,liny,linz, p_Pa,t_cC,alt_cm, sys,gcal,acal,mcal, dt_ms
    char msg[220];
    int n = snprintf(msg, sizeof(msg),
      "%.2f,%.2f,%.2f,%.4f,%.4f,%.4f,%.3f,%.3f,%.3f,%ld,%ld,%ld,%u,%u,%u,%u,%lu\n",
      heading, roll, pitch,
      gyro.x(), gyro.y(), gyro.z(),
      lin.x(),  lin.y(),  lin.z(),
      (long)p_Pa, (long)t_cC, (long)alt_cm,
      sys, gcal, acal, mcal,
      (unsigned long)dt_ms
    );

    MySerial.print(msg);

    if (txChar && n > 0) {
      txChar->setValue((uint8_t*)msg, (size_t)n);
      txChar->notify();
    }
  }

  delay(1);
}