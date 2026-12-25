# Glass Cockpit: RC plane telemetry

Glass Cockpit is a live flight display for our 3D-printed RC plane. Sensors in the plane send its roll, pitch, heading and altitude to a laptop over Bluetooth, about 40 times a second.

<img src="photos/telemetry.jpg" alt="A motion sensor held at an angle, and the horizon on the laptop tilted by the same angle" width="760">

*Motion sensor and display, 22 February 2026*

When an RC plane is high up, it's hard to see from the ground how far it's banking. A real pilot has instruments for that, and so does the X-Plane simulator I grew up with, so I built the same thing for our plane.

## The display

![The display: artificial horizon, heading, altitude and a small 3D plane](photos/ground-station.gif)

An ESP32-S3 in the plane reads a motion sensor and a pressure sensor and sends one line of text over Bluetooth for every reading. The laptop program is in Python. It draws the horizon, the heading and the altitude, and a small 3D plane that moves with the real one. In a second tab, a joystick or the keyboard moves the ailerons, elevator and rudder on a 3D model, which I used to show visitors how a plane turns.

I presented it at the ICIA Cambodia National Selection in March 2026. A judge picked up the plane and tilted it, and the 3D plane on the screen tilted with it.

## The plane

<p>
  <img src="photos/flight.gif" alt="The white plane being thrown by hand and flying off" width="380">
  <img src="photos/black-plane.jpg" alt="The black plane with its electronics bay open" width="330">
</p>

The plane is the RC Shark, a free design by [Shark.Aero](https://www.thingiverse.com/thing:2865167). Our team printed it, built it and flew it. The black one is the rebuild and carries the electronics.

[Watch the build on YouTube](https://www.youtube.com/watch?v=n-2ouwN9uVo)

| Part | Used |
| --- | --- |
| Telemetry board | ESP32-S3 |
| Motion sensor | BNO055 type |
| Pressure sensor | MS5611 (GY-63 board) |
| Motor | 3530, 1100 kV, with a 9x6 propeller |
| ESC | 30 A |
| Battery | 3S 2200 mAh |
| Servos | 4 x EMAX ES08MA II, 12 g |
| Receiver | FlySky FS-iA6B |
| Regulator | Step-down, for the receiver and the servos |

## Wiring

![Motion sensor and pressure sensor on an ESP32-S3, drawn in Fritzing](photos/wiring-sensors.webp)

*Sensor circuit of the black plane*

The motion sensor is on pins 8 (SDA) and 9 (SCL) of the ESP32-S3, the pressure sensor on pins 4 (SDA) and 5 (SCL). Both run on 3.3 V from the board.

![Battery, speed controller, motor, regulator, receiver and four servos, drawn in Fritzing](photos/wiring-flight.webp)

*Flight circuit of the white plane*

The radio control has a receiver and wiring of its own. The receiver sends a signal to each servo and to the speed controller, and the regulator powers the receiver and the servos.

## Problems and fixes

| Problem | Fix |
| --- | --- |
| Flat on a table, the display showed 11° of roll, because the sensor sits at an angle inside the plane | A "Set level" button that saves the current angle as zero |
| Altitude from air pressure is noisy, so the climb speed jumped around | Fit a straight line through the last 0.6 s of altitude and use its slope |
| Air pressure changes with the weather, so the same spot reads a different altitude each day | A button that makes the current height zero |
| Bluetooth drops out | The program looks for the plane again by itself |

![Climb speed from air pressure. The simple way jumps up and down, the line through 0.6 seconds follows the GPS](photos/climb-speed.png)

*Climb speed in a take-off recorded by my drone, [ZENITH Z1](https://github.com/hao0x1/ZENITH-Z1). Error against GPS (RMS, over 16 s): 0.98 m/s before, 0.28 m/s after*

## Files

- [firmware](firmware): the ESP32 code, a PlatformIO project
- [ground-station](ground-station): the laptop program
- [photos](photos)

The ground station runs on a Mac:

```sh
cd ground-station
pip install -r requirements.txt
python main.py
```

`python main.py --demo` flies the loop shown above without a plane.

## Further improvements

- Record each flight to a file, to compare with the video afterwards
- Add an airspeed sensor
- Call out bank angle and height by voice, so I can keep my eyes on the plane

## Credits

I led this project in our school team, RoboWarriors, and did the electronics and the software. The airframe is [RC Shark 1/8 scale](https://www.thingiverse.com/thing:2865167) by Shark.Aero, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Libraries: Adafruit BNO055, NimBLE-Arduino, PyQt6, bleak, qasync and PyOpenGL. Part graphics in the wiring drawings: [Fritzing](https://fritzing.org), [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), with parts by SparkFun and vanepp.
