#include <Servo.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <Keypad.h>
#include <Keypad_I2C.h>

#define LCD_ADDR 0x27
#define KEYPAD_ADDR 0x20

const byte MAX_ID = 11;

// ---------- Keypad ----------
const byte ROWS = 4;
const byte COLS = 4;

char keys[ROWS][COLS] = {
  {'D', 'C', 'B', 'A'},
  {'#', '9', '6', '3'},
  {'0', '8', '5', '2'},
  {'*', '7', '4', '1'}
};

byte rowPins[ROWS] = {0, 1, 2, 3};
byte colPins[COLS] = {4, 5, 6, 7};

Keypad_I2C keypad(
  makeKeymap(keys),
  rowPins,
  colPins,
  ROWS,
  COLS,
  KEYPAD_ADDR,
  PCF8574
);

LiquidCrystal_I2C lcd(LCD_ADDR, 16, 2);

// ---------- Ultrasonic Sensors ----------
const byte SENSOR_COUNT = 4;
const byte trigPins[SENSOR_COUNT] = {2, 4, 6, 8};
const byte echoPins[SENSOR_COUNT] = {3, 5, 7, 9};

float distancesCM[SENSOR_COUNT] = {-1.0, -1.0, -1.0, -1.0};

// ---------- Servos (MG996R slow-step control to prevent stalling/buzzing) ----------
Servo bottom;
Servo top;

const byte BOTTOM_SERVO_PIN = 13;
const byte TOP_SERVO_PIN = 12;

const int BOTTOM_HOME = 45;
const int TOP_HOME = 90;
const int SERVO_STEP_DELAY_MS = 20;

int bottomPos = BOTTOM_HOME;
int topPos = TOP_HOME;

// ---------- Session ----------
enum State {
  ENTER_ID,
  ACTIVE
};

State state = ENTER_ID;
char id[MAX_ID + 1] = "";
byte idLen = 0;

// Camera is controlled by serial status lines consumed by Python.
bool cameraEnabled = false;

void setCameraEnabled(bool enabled) {
  if (cameraEnabled == enabled) return;
  cameraEnabled = enabled;
  Serial.println(cameraEnabled ? "CAMERA_START" : "CAMERA_STOP");
}

// ---------- LCD Functions ----------
void showEnterId() {
  lcd.clear();
  lcd.print("Enter ID then #");
  lcd.setCursor(0, 1);
  lcd.print(id);
}

void showActive() {
  lcd.clear();
  lcd.print("ID:");
  lcd.print(id);
  lcd.setCursor(0, 1);
  lcd.print("A1 B2 C3 D4 *new");
}

// ---------- Servo Movement (MG996R smooth 1-degree stepping) ----------
void moveSlow(Servo &s, int &pos, int target, int stepDelay) {
  while (pos != target) {
    pos += (target > pos) ? 1 : -1;
    s.write(pos);
    delay(stepDelay);
  }
}

void runCombo(int bottomTarget, int topTarget) {
  moveSlow(bottom, bottomPos, bottomTarget, SERVO_STEP_DELAY_MS);
  delay(500);

  moveSlow(top, topPos, topTarget, SERVO_STEP_DELAY_MS);
  delay(1000);

  moveSlow(top, topPos, TOP_HOME, SERVO_STEP_DELAY_MS);
  delay(500);

  moveSlow(bottom, bottomPos, BOTTOM_HOME, SERVO_STEP_DELAY_MS);
  delay(1000);
}

void a() { runCombo(0, 0); }       // Paper
void b() { runCombo(90, 180); }    // Plastic
void c() { runCombo(0, 180); }     // Metal
void d() { runCombo(90, 0); }      // Other

// ---------- Read One Ultrasonic Sensor ----------
float readDistanceCM(byte trigPin, byte echoPin) {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);

  unsigned long duration = pulseIn(echoPin, HIGH, 25000UL);
  if (duration == 0) return -1.0;

  return duration * 0.0343f / 2.0f;
}

// ---------- Fast Single-Attempt Ultrasonic Read (for on-demand 'r' poll) ----------
float readFastDistanceCM(byte trigPin, byte echoPin) {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);

  // 15000 us timeout (~257 cm max) keeps worst-case blocking across 4 sensors <= ~105 ms.
  unsigned long duration = pulseIn(echoPin, HIGH, 15000UL);
  if (duration == 0) return -1.0;

  float distance = duration * 0.0343f / 2.0f;
  if (distance < 2.0f || distance > 400.0f) return -1.0;
  return distance;
}

// ---------- Read Stable Distance ----------
float readStableDistanceCM(byte trigPin, byte echoPin) {
  const byte ATTEMPTS = 3;
  float readings[ATTEMPTS];
  byte validCount = 0;

  for (byte i = 0; i < ATTEMPTS; i++) {
    float distance = readDistanceCM(trigPin, echoPin);
    if (distance >= 2.0 && distance <= 400.0) {
      readings[validCount++] = distance;
    }
    delay(60);
  }

  if (validCount == 0) return -1.0;

  for (byte i = 0; i < validCount; i++) {
    for (byte j = i + 1; j < validCount; j++) {
      if (readings[j] < readings[i]) {
        float temp = readings[i];
        readings[i] = readings[j];
        readings[j] = temp;
      }
    }
  }

  if (validCount % 2 == 1) return readings[validCount / 2];
  return (readings[validCount / 2 - 1] + readings[validCount / 2]) / 2.0;
}

void readAndPrintDistancesAfterThrow() {
  for (byte i = 0; i < SENSOR_COUNT; i++) {
    distancesCM[i] = readStableDistanceCM(trigPins[i], echoPins[i]);
  }

  Serial.print("DIST");
  for (byte i = 0; i < SENSOR_COUNT; i++) {
    Serial.print(",");
    Serial.print(distancesCM[i], 1);
  }
  Serial.println();
}

void readAndPrintDistancesOnDemand() {
  for (byte i = 0; i < SENSOR_COUNT; i++) {
    distancesCM[i] = readFastDistanceCM(trigPins[i], echoPins[i]);
    if (i + 1 < SENSOR_COUNT) {
      delay(15);
    }
  }

  Serial.print("DIST");
  for (byte i = 0; i < SENSOR_COUNT; i++) {
    Serial.print(",");
    Serial.print(distancesCM[i], 1);
  }
  Serial.println();
}

// ---------- Execute One Action ----------
// This is used by both keypad and AI serial commands.
void executeAction(char k, bool fromAI) {
  int points = 0;

  lcd.setCursor(0, 1);
  lcd.print("Working...      ");

  if (k == 'A') {
    a();
    points = 1;
  } else if (k == 'B') {
    b();
    points = 2;
  } else if (k == 'C') {
    c();
    points = 3;
  } else if (k == 'D') {
    d();
    points = 4;
  } else {
    return;
  }

  // Preserve the existing score protocol only for a logged-in user.
  // AI classification and servo actions are allowed before ID entry.
  if (state == ACTIVE) {
    Serial.print("SCORE,");
    Serial.print(id);
    Serial.print(",");
    Serial.print(k);
    Serial.print(",");
    Serial.println(points);
  }

  if (fromAI) {
    Serial.print("AI_DONE,");
    Serial.println(k);
  }

  readAndPrintDistancesAfterThrow();

  if (state == ACTIVE) showActive();
  else showEnterId();
}

void handleCombo(char k) {
  executeAction(k, false);
}

// ---------- Read AI Commands From Python ----------
// Python sends one lowercase byte: a/b/c/d to sort, or 'r' for on-demand DIST poll.
void handleSerialCommands() {
  while (Serial.available() > 0) {
    char command = Serial.read();

    if (command == '\r' || command == '\n' || command == ' ' || command == '\t') {
      continue;
    }

    if (command == 'r') {
      readAndPrintDistancesOnDemand();
      return;
    }

    char actionKey = '\0';
    switch (command) {
      case 'a': actionKey = 'A'; break;  // paper
      case 'b': actionKey = 'B'; break;  // plastic
      case 'c': actionKey = 'C'; break;  // metal
      case 'd': actionKey = 'D'; break;  // other
      default: continue;
    }

    Serial.print("AI_CMD,");
    Serial.println(command);
    executeAction(actionKey, true);

    // One complete physical action at a time.
    return;
  }
}

// ---------- Setup ----------
void setup() {
  Serial.begin(9600);
  Serial.println("BOOT_OK");

  for (byte i = 0; i < SENSOR_COUNT; i++) {
    pinMode(trigPins[i], OUTPUT);
    pinMode(echoPins[i], INPUT);
    digitalWrite(trigPins[i], LOW);
  }

  Wire.begin();
  keypad.begin(makeKeymap(keys));

  lcd.init();
  lcd.backlight();

  // Write home positions BEFORE attach() so MG996R does not jerk on power-up
  bottom.write(BOTTOM_HOME);
  bottom.attach(BOTTOM_SERVO_PIN);
  bottomPos = BOTTOM_HOME;
  delay(1000);

  top.write(TOP_HOME);
  top.attach(TOP_SERVO_PIN);
  topPos = TOP_HOME;
  delay(1000);

  showEnterId();

  // Start Python camera and emit initial 4-sensor reading on boot.
  setCameraEnabled(true);
  readAndPrintDistancesOnDemand();
}

// ---------- Main Loop ----------
void loop() {
  // Service AI commands first.
  handleSerialCommands();

  char k = keypad.getKey();
  if (!k) return;

  if (state == ENTER_ID) {
    if (k >= '0' && k <= '9') {
      // After a session ended with *, restart the camera as soon as
      // the next ID entry begins (before the user presses #).
      if (!cameraEnabled) setCameraEnabled(true);

      if (idLen < MAX_ID) {
        id[idLen++] = k;
        id[idLen] = '\0';
      }
      showEnterId();
    }
    else if (k == '*') {
      idLen = 0;
      id[0] = '\0';
      showEnterId();
    }
    else if (k == '#' && idLen > 0) {
      state = ACTIVE;
      Serial.print("USER,");
      Serial.println(id);
      showActive();
    }
  }
  else {
    if (k >= 'A' && k <= 'D') {
      handleCombo(k);
    }
    else if (k == '*') {
      // End the user session and stop all Python classification/sends.
      state = ENTER_ID;
      idLen = 0;
      id[0] = '\0';
      setCameraEnabled(false);
      showEnterId();
    }
  }
}
