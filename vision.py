#!/usr/bin/env python3
"""
Vision for the robot: reads the IP Webcam stream, analyzes each frame with OpenCV
and publishes the result over MQTT (by default on topic robot/vision).

Examples:
  python vision.py --url http://PHONE_IP:PORT/video --modo color --color todos
  python vision.py --url http://PHONE_IP:PORT/video --modo movimiento
  python vision.py --url http://PHONE_IP:PORT/video --modo qr --sin-mqtt

Published message (JSON):
  {"modo": "color", "detectado": true, "color": "verde",
   "colores": ["verde"], "x": 0.31, "area": 0.05}
  x    = horizontal position of the object (0 = left, 0.5 = center, 1 = right)
  area = fraction of the image it covers (used as a rough proximity estimate)
  In qr mode a "texto" field with the QR code content is added.
"""
import argparse
import json
import os
import sys
import threading
import time

import cv2
import numpy as np

# HSV ranges (OpenCV: H 0-179, S and V 0-255). Adjust to lighting and object.
COLORES = {
    "verde":    [((35, 80, 50), (85, 255, 255))],
    "azul":     [((95, 100, 50), (130, 255, 255))],
    "amarillo": [((20, 100, 100), (35, 255, 255))],
    "rojo":     [((0, 120, 70), (10, 255, 255)), ((170, 120, 70), (179, 255, 255))],
}
COLORES_INDICADORES = ("verde", "rojo", "amarillo")


def _detectar_color_hsv(hsv, rangos, area_min):
    mask = None
    for lo, hi in rangos:
        m = cv2.inRange(hsv, np.array(lo), np.array(hi))
        mask = m if mask is None else cv2.bitwise_or(mask, m)
    mask = cv2.dilate(cv2.erode(mask, None, iterations=2), None, iterations=2)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = hsv.shape[:2]
    if not cnts:
        return {"detectado": False}
    c = max(cnts, key=cv2.contourArea)
    area = cv2.contourArea(c) / (w * h)
    if area < area_min:
        return {"detectado": False}
    x, y, bw, bh = cv2.boundingRect(c)
    return {"detectado": True, "x": round((x + bw / 2) / w, 3),
            "area": round(area, 4), "_caja": (x, y, bw, bh)}


def detectar_color(frame, rangos, area_min=0.002):
    """Finds the largest blob of the requested color."""
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (5, 5), 0), cv2.COLOR_BGR2HSV)
    return _detectar_color_hsv(hsv, rangos, area_min)


def detectar_colores(frame, area_min=0.002):
    """Detects green, red and yellow at once; returns the largest as target."""
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (5, 5), 0), cv2.COLOR_BGR2HSV)
    encontrados = []
    for nombre in COLORES_INDICADORES:
        resultado = _detectar_color_hsv(hsv, COLORES[nombre], area_min)
        if resultado["detectado"]:
            encontrados.append((nombre, resultado))
    if not encontrados:
        return {"detectado": False, "colores": []}

    color, mayor = max(encontrados, key=lambda item: item[1]["area"])
    return {
        **mayor,
        "color": color,
        "colores": [nombre for nombre, _ in encontrados],
    }


def detectar_movimiento(gris_prev, frame, umbral=25, area_min=0.01):
    """Compares with the previous frame. Returns (current_gray, result)."""
    gris = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (21, 21), 0)
    if gris_prev is None:
        return gris, {"detectado": False}
    dif = cv2.absdiff(gris_prev, gris)
    mask = cv2.dilate(cv2.threshold(dif, umbral, 255, cv2.THRESH_BINARY)[1], None, iterations=2)
    h, w = mask.shape[:2]
    area = cv2.countNonZero(mask) / (w * h)
    if area < area_min:
        return gris, {"detectado": False}
    x, y, bw, bh = cv2.boundingRect(mask)
    return gris, {"detectado": True, "x": round((x + bw / 2) / w, 3),
                  "area": round(area, 4), "_caja": (x, y, bw, bh)}


def detectar_qr(frame, detector):
    texto, pts, _ = detector.detectAndDecode(frame)
    if not texto or pts is None:
        return {"detectado": False}
    h, w = frame.shape[:2]
    xs = pts[0][:, 0]
    ys = pts[0][:, 1]
    bw, bh = xs.max() - xs.min(), ys.max() - ys.min()
    return {"detectado": True, "texto": texto, "x": round(float(xs.mean()) / w, 3),
            "area": round(float(bw * bh) / (w * h), 4),
            "_caja": (int(xs.min()), int(ys.min()), int(bw), int(bh))}


class LectorUltimoCuadro:
    """Reads video in a separate thread and keeps only the newest frame.

    Without this, if the Raspberry Pi analyzes slower than the video arrives,
    frames pile up and detection falls further and further behind (seconds).
    """

    def __init__(self, url):
        self.url = url
        self.cuadro = None
        self.numero = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self):
        cap = cv2.VideoCapture(self.url)
        while True:
            ok, frame = cap.read()
            if not ok:
                print("No frame received. Retrying...", file=sys.stderr)
                cap.release(); time.sleep(1); cap = cv2.VideoCapture(self.url)
                continue
            with self.lock:
                self.cuadro = frame
                self.numero += 1

    def ultimo(self, despues_de):
        """Returns (number, frame) if there is a newer one than 'despues_de'."""
        with self.lock:
            if self.cuadro is None or self.numero == despues_de:
                return despues_de, None
            return self.numero, self.cuadro


def crear_cliente_mqtt(host, port):
    import paho.mqtt.client as mqtt
    try:                                   # paho-mqtt 2.x
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:                 # paho-mqtt 1.x
        cli = mqtt.Client()
    cli.connect(host, port, 60)
    cli.loop_start()
    return cli


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("VISION_URL"),
                    help="IP Webcam MJPEG stream (or VISION_URL environment variable)")
    ap.add_argument("--modo", choices=["color", "movimiento", "qr"], default="color")
    ap.add_argument("--color", choices=[*COLORES, "todos"], default="verde",
                    help="color to detect, or 'todos' for green, red and yellow")
    ap.add_argument("--broker", default=os.getenv("MQTT_BROKER", "localhost"),
                    help="MQTT broker host (or MQTT_BROKER environment variable)")
    ap.add_argument("--puerto", type=int, default=int(os.getenv("MQTT_PORT", "1883")),
                    help="MQTT port (or MQTT_PORT environment variable)")
    ap.add_argument("--topic", default=os.getenv("MQTT_TOPIC", "robot/vision"),
                    help="MQTT topic (or MQTT_TOPIC environment variable)")
    ap.add_argument("--hz", type=float, default=10,
                    help="maximum MQTT messages per second (does not change video FPS)")
    ap.add_argument("--ver", action="store_true",
                    help="show a local preview window (disabled by default)")
    ap.add_argument("--sin-mqtt", action="store_true", help="print only, do not publish")
    a = ap.parse_args()
    if not a.url:
        ap.error("specify --url or set VISION_URL")
    if a.hz <= 0:
        ap.error("--hz must be greater than zero")

    cli = None if a.sin_mqtt else crear_cliente_mqtt(a.broker, a.puerto)
    qr = cv2.QRCodeDetector() if a.modo == "qr" else None
    gris_prev, ultimo_envio = None, 0.0

    lector = LectorUltimoCuadro(a.url)      # always analyzes the newest frame (no growing delay)
    visto = 0
    print(f"Mode: {a.modo} | Source: {a.url} | MQTT: {'no' if cli is None else a.broker + '/' + a.topic}")

    while True:
        visto, frame = lector.ultimo(visto)
        if frame is None:
            time.sleep(0.005)
            continue
        frame = cv2.resize(frame, (320, 240))      # small = faster on the Raspberry Pi

        if a.modo == "color":
            if a.color == "todos":
                res = detectar_colores(frame)
            else:
                res = detectar_color(frame, COLORES[a.color])
                res["colores"] = [a.color] if res["detectado"] else []
                if res["detectado"]:
                    res["color"] = a.color
        elif a.modo == "movimiento":
            gris_prev, res = detectar_movimiento(gris_prev, frame)
        else:
            res = detectar_qr(frame, qr)

        caja = res.pop("_caja", None)
        res["modo"] = a.modo

        ahora = time.time()
        if ahora - ultimo_envio >= 1.0 / a.hz:
            msg = json.dumps(res, ensure_ascii=False)
            if cli: cli.publish(a.topic, msg)
            else:   print(msg)
            ultimo_envio = ahora

        if a.ver:
            if caja:
                x, y, bw, bh = caja
                dibujo = {"verde": (0, 255, 0), "rojo": (0, 0, 255),
                          "amarillo": (0, 255, 255)}.get(res.get("color"), (255, 255, 255))
                cv2.rectangle(frame, (x, y), (x + bw, y + bh), dibujo, 2)
            cv2.imshow("vision_robot (press q to quit)", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

    if a.ver:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
