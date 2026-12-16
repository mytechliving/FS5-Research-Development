#include <Arduino.h>
#include <avr/interrupt.h>

#if !defined(__AVR_ATmega328P__) || F_CPU != 16000000UL
#error Select a 16 MHz ATmega328P Arduino Uno or classic Nano.
#endif

// D8 (PB0/ICP1) stays a high-impedance input with its pull-up disabled.
constexpr uint8_t capturePin = 8;
constexpr uint16_t capacity = 224;
constexpr unsigned long captureMs = 15000;

volatile uint32_t timestamps[capacity];
volatile uint16_t wraps;
volatile uint16_t saved;
volatile uint32_t edgeCount;
volatile uint32_t lastEdge;
bool captureActive;
bool initialHigh;
unsigned long started;

ISR(TIMER1_OVF_vect) {
  ++wraps;
}

ISR(TIMER1_CAPT_vect) {
  const uint16_t ticks = ICR1;
  TCCR1B ^= _BV(ICES1);

  uint16_t epoch = wraps;
  if ((TIFR1 & _BV(TOV1)) && ticks < 0x8000) {
    ++epoch;
  }
  const uint32_t timestamp = (uint32_t(epoch) << 16) | ticks;
  if (saved < capacity) {
    timestamps[saved++] = timestamp;
  }
  lastEdge = timestamp;
  ++edgeCount;
}

void setup() {
  pinMode(capturePin, INPUT);
  Serial.begin(115200);
  Serial.println(F("Send g to start a 15-second D8 capture."));
}

void loop() {
  if (!captureActive) {
    if (Serial.read() != 'g') {
      return;
    }
    Serial.println(F("ARMED. Power on the camera now."));
    Serial.flush();

    noInterrupts();
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    wraps = 0;
    saved = 0;
    edgeCount = 0;
    lastEdge = 0;
    initialHigh = (PINB & _BV(PB0)) != 0;
    TIFR1 = _BV(ICF1) | _BV(TOV1);
    TIMSK1 = _BV(ICIE1) | _BV(TOIE1);
    // Prescaler /8 gives one timer tick every 0.5 microsecond.
    TCCR1B = _BV(CS11) | (initialHigh ? 0 : _BV(ICES1));
    interrupts();
    started = millis();
    captureActive = true;
    return;
  }

  if (millis() - started < captureMs) {
    return;
  }

  noInterrupts();
  TIMSK1 = 0;
  TCCR1B = 0;
  const bool finalHigh = (PINB & _BV(PB0)) != 0;
  interrupts();
  captureActive = false;

  Serial.print(F("initial_high=")); Serial.println(initialHigh);
  Serial.print(F("final_high=")); Serial.println(finalHigh);
  Serial.print(F("edges_seen=")); Serial.println(edgeCount);
  Serial.print(F("edges_saved=")); Serial.println(saved);
  Serial.print(F("last_edge_ticks=")); Serial.println(lastEdge);
  Serial.println(F("tick_0.5us,delta_ticks,index"));
  uint32_t previous = 0;
  for (uint16_t i = 0; i < saved; ++i) {
    const uint32_t timestamp = timestamps[i];
    Serial.print(timestamp); Serial.print(',');
    Serial.print(timestamp - previous); Serial.print(',');
    Serial.println(i);
    previous = timestamp;
  }
  Serial.println(F("DONE. Send g to capture again."));
}
