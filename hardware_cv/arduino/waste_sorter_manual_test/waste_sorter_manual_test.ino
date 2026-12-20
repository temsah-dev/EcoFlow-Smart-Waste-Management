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

// ---------- Servos ----------
Servo bottom;
Servo top;

const int BOTTOM_HOME = 45;
const int TOP_HOME = 90;

// ---------- Session ----------
enum State {
  ENTER_ID,
  ACTIVE
};

State state = ENTER_ID;
char id[MAX_ID + 1] = "";
byte idLen = 0;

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

// ---------- Servo Movement ----------
void runCombo(int bottomTarget, int topTarget) {
  Serial.print("SERVO -> bottom=");
  Serial.print(bottomTarget);
  Serial.print(", top=");
  Serial.println(topTarget);

  bottom.write(bottomTarget);
  delay(500);

  top.write(topTarget);
  delay(1000);

  top.write(TOP_HOME);
  delay(500);

  bottom.write(BOTTOM_HOME);
  delay(1000);

  Serial.println("SERVO -> HOME DONE");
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

// ---------- Execute One Action ----------
void handleCombo(char k) {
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

  if (state == ACTIVE) {
    Serial.print("SCORE,");
    Serial.print(id);
    Serial.print(",");
    Serial.print(k);
    Serial.print(",");
    Serial.println(points);
  }

  readAndPrintDistancesAfterThrow();

  if (state == ACTIVE) showActive();
  else showEnterId();
}

// ---------- Manual Test From Serial Monitor (Optional) ----------
// Send A/B/C/D (or a/b/c/d) in Serial Monitor @ 9600 to test motors directly.
void handleSerialTest() {
  while (Serial.available() > 0) {
    char ch = Serial.read();
    if (ch == '\r' || ch == '\n' || ch == ' ' || ch == '\t') continue;

    if (ch >= 'a' && ch <= 'd') ch = ch - 'a' + 'A';
    if (ch >= 'A' && ch <= 'D') {
      Serial.print("MANUAL_TEST,");
      Serial.println(ch);
      handleCombo(ch);
      return;
    }
  }
}

// ---------- Setup ----------
void setup() {
  Serial.begin(9600);
  Serial.println("MANUAL_TEST_BOOT_OK");
  Serial.println("Use Keypad (ID + # then A/B/C/D) OR type A/B/C/D in Serial Monitor.");

  for (byte i = 0; i < SENSOR_COUNT; i++) {
    pinMode(trigPins[i], OUTPUT);
    pinMode(echoPins[i], INPUT);
    digitalWrite(trigPins[i], LOW);
  }

  Wire.begin();
  keypad.begin(makeKeymap(keys));

  lcd.init();
  lcd.backlight();

  bottom.attach(13);
  bottom.write(BOTTOM_HOME);
  delay(1000);

  top.attach(12);
  top.write(TOP_HOME);
  delay(1000);

  showEnterId();
}

// ---------- Main Loop ----------
void loop() {
  // Optional: test motors directly from Arduino Serial Monitor
  handleSerialTest();

  char k = keypad.getKey();
  if (!k) return;

  if (state == ENTER_ID) {
    if (k >= '0' && k <= '9') {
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
      state = ENTER_ID;
      idLen = 0;
      id[0] = '\0';
      showEnterId();
    }
  }
}
