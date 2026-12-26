# RaspiRobot Vision — eyes for a Raspberry Pi robot

A computer-vision pipeline for a Raspberry Pi robot. A phone is used as the robot's camera:
`vision.py` reads the HTTP video stream, detects **colors, motion or QR codes** with OpenCV
and publishes the results over **MQTT** to **Node-RED**. The Node-RED flow renders a
dashboard, drives the motors, steering servo, LEDs and buzzer over GPIO, reads an HC-SR04
ultrasonic sensor, and offers an experimental visual-follow mode.

<img src="docs/images/raspirobot.jpg" alt="RaspiRobot with a phone used as the camera" width="320">

## Architecture

```
Phone camera (HTTP MJPEG stream)
        │  video (never goes through MQTT)
        ▼
vision.py on the Raspberry Pi (OpenCV)
  color / motion / QR detection
        │  MQTT JSON  topic: robot/vision
        ▼
Mosquitto broker
        │
        ▼
Node-RED flow (flows/flow_vision.json)
  ├─ Dashboard at http://<pi>:1880/robot
  ├─ GPIO: motors, steering servo, LEDs, buzzer
  └─ HC-SR04 ultrasonic sensor script
```

The browser connects directly to the phone for the live camera feed; MQTT carries only the
detection results, not the video.

## Requirements

- Raspberry Pi 3 running Raspberry Pi OS.
- A phone with an app that publishes video over HTTP, and a stream URL reachable from the
  Pi (for example `http://PHONE_IP:8080/video`).
- Node-RED and Mosquitto reachable from the Pi.
- Node-RED modules: `@flowfuse/node-red-dashboard` and `node-red-node-pi-gpiod`.
- For the ultrasonic sensor: `python3-rpi.gpio`.

The Pi, the phone and the computer that opens the dashboard must be able to reach each
other on the network. Do not commit your network IP addresses or credentials to the
repository.

## Install on the Raspberry Pi

Install the system dependencies and prepare the virtual environment:

```bash
sudo apt update
sudo apt install python3-opencv python3-paho-mqtt python3-numpy \
  python3-venv python3-rpi.gpio mosquitto mosquitto-clients
cd ~/robot-cloud
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
```

On Raspberry Pi OS, installing OpenCV with `apt` and creating the virtual environment with
`--system-site-packages` lets it see `cv2`. Do not use `sudo pip` or
`--break-system-packages`. On other systems you can install the Python dependencies from
`requirements.txt`:

```bash
python -m pip install -r requirements.txt
```

If the Pi has no access to GitHub, copy the project as a ZIP from another computer:

```bash
git archive --format=zip -o ../robot-cloud.zip HEAD
scp ../robot-cloud.zip USER@PI_IP:~
```

Then, on the Pi:

```bash
mkdir -p ~/robot-cloud
unzip -o ~/robot-cloud.zip -d ~/robot-cloud
```

## Run the detection

1. Start the phone camera app and note its video URL.
2. Make sure Mosquitto is running:

   ```bash
   sudo systemctl enable --now mosquitto
   ```

3. From `~/robot-cloud`, activate the environment and run:

   ```bash
   source .venv/bin/activate
   python vision.py --url http://PHONE_IP:8080/video \
     --modo color --color todos --broker localhost
   ```

`--color todos` detects green, red and yellow. The `movimiento` (motion) and `qr` modes are
also available; to pick a single color use `verde`, `rojo`, `amarillo` or `azul`. The
default MQTT topic is `robot/vision` and the default port is `1883`. To avoid typing the
URL every time you can set `VISION_URL`; `MQTT_BROKER`, `MQTT_PORT` and `MQTT_TOPIC`
configure the broker and topic.

To test the camera without publishing MQTT messages add `--sin-mqtt`. To open a local
preview window add `--ver`. The phone camera in the dashboard connects directly from the
browser to the phone; MQTT carries the detection results, not the video.

### MQTT message format

Example payload published on `robot/vision`:

```json
{"detectado": true, "color": "verde", "colores": ["verde", "amarillo"],
 "x": 0.31, "area": 0.05, "modo": "color"}
```

| Field | Meaning |
|---|---|
| `modo` | detection mode: `color`, `movimiento` or `qr` |
| `detectado` | `true` if something was found in the frame |
| `color` / `colores` | largest detected color / all indicator colors detected |
| `x` | horizontal position of the object (0 = left, 0.5 = center, 1 = right) |
| `area` | fraction of the image covered by the object |
| `texto` | QR content (only in `qr` mode) |

> CLI flags, MQTT field names and the dashboard labels are in Spanish on purpose: they are
> the existing interface shared with the Node-RED flow and its tests. Only the
> documentation and code comments were translated to English.

## Import and test the flow

1. In Node-RED, back up your flows and import [`flows/flow_vision.json`](flows/flow_vision.json).
   If you already imported an older version, remove only this project's tabs to avoid
   duplicates.
2. Configure the MQTT broker to match the one used by `vision.py`. If both run directly on
   the Pi, use `localhost` or `127.0.0.1`. Inside Docker, `localhost` points to the
   container, not to the Pi.
3. Deploy and open `http://PI_IP:1880/robot`.
4. In "Cámara en vivo" (live camera), enter the phone URL and connect. The URL is stored in
   the browser; the browser must also be able to reach the stream.
5. Run `vision.py` without `--sin-mqtt`, show a color to the camera and check the detection
   in the dashboard.

If no messages appear, watch the topic from another terminal:

```bash
mosquitto_sub -h 127.0.0.1 -t robot/vision -v
```

To test MQTT manually, publish a sample message:

```bash
mosquitto_pub -h 127.0.0.1 -t robot/vision \
  -m '{"detectado":true,"x":0.5,"area":0.01,"modo":"prueba"}'
```

## Safety and tests with the robot

Manual control and the ultrasonic sensor work through the flow. Visual follow is
experimental, disabled by default and does not measure distance to the object. The
ultrasonic sensor and the STOP button have priority to stop the robot; still, verify the
wiring and motor direction before moving it.

Test first with the wheels lifted, in a clear area and with a person next to the STOP
button. Enable follow mode only after checking the motors, servo and sensor. BCM pins, MQTT
topics and electrical safety details are in [`docs/pins.md`](docs/pins.md).

## Troubleshooting

- **`No module named cv2` or `paho`:** activate `.venv` and check that it was created with
  `--system-site-packages`; on the Pi, install the packages listed above with `apt`.
- **`externally-managed-environment`:** do not install with `sudo pip`; use the system
  packages and the virtual environment described above.
- **Mosquitto does not connect:** check `sudo systemctl status mosquitto` and make sure
  Python and Node-RED use the same broker, port and topic.
- **No video:** open the URL directly in the dashboard browser and confirm that the phone is
  still streaming on the same network.
- **Unknown nodes in Node-RED or SR04 errors:** install the Node-RED modules listed above
  and confirm `python3-rpi.gpio` and GPIO permissions.

## Software tests

The follow and color tests can run without the robot connected:

```bash
node --test tests/vision-follow.test.cjs
python -m unittest discover -s tests -p 'test_vision_colors.py'
```

## Project structure

```
vision.py                  OpenCV color / motion / QR detection → MQTT publisher
flows/flow_vision.json     Node-RED flow: dashboard, GPIO, ultrasonic sensor, follow
docs/pins.md               BCM pin map, MQTT topics and follow-mode details
docs/images/               Project photo
tests/                     Flow logic tests (Node) and color detection tests (Python)
requirements.txt           Python dependencies for non-Raspberry Pi systems
```

## License

MIT — see [`LICENSE`](LICENSE).
