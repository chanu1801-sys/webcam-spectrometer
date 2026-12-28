"""
AS7265x 센서와 "연습용 빛"을 맡는 파일
=====================================
- SerialSensor : 진짜 센서. 아두이노/ESP32가 USB로 보내는 줄을 읽는다.
- DemoSensor   : 연습용 가짜 센서
- LightDemo    : 연습용 가짜 웹캠. DemoSensor와 "같은 빛"을 본다.
"""

import threading
import time

import numpy as np

import spectrometer as sp

# 센서의 18칸이 보는 파장(nm)
CHANNELS = np.array([410, 435, 460, 485, 510, 535, 560, 585, 610,
                     645, 680, 705, 730, 760, 810, 860, 900, 940], dtype=float)
FWHM = 20.0                      # 한 칸의 폭(nm)
RAW_LIMIT = 65000                # 원래 숫자가 이보다 크면 너무 밝은 것
GAMMA = 2.2                      # 웹캠이 어두운 곳을 밝게 보이려고 숫자를 휘어 놓은 정도(근삿값)


def filter_curve(nm, center):
    """센서 필터 모양: 가운데가 1이고 ±10nm에서 절반이 되는 종 모양."""
    return np.exp(-4 * np.log(2) * ((nm - center) / FWHM) ** 2)


# ---------------------------------------------------------------------------
# 진짜 센서
# ---------------------------------------------------------------------------
def list_ports():
    """[(포트 이름, 설명), ...]"""
    from serial.tools import list_ports as lp
    return [(p.device, p.description) for p in lp.comports()]


def parse_line(line):
    """보드가 보낸 한 줄을 읽는다. 데이터 줄이면 (값 18개, 가장 큰 원래 숫자), 아니면 None."""
    parts = line.strip().split(",")
    if parts[0] != "DATA" or len(parts) != 20:
        return None
    try:
        values = np.array([float(p) for p in parts[1:19]])
        raw = int(parts[19])
    except ValueError:                      # 줄이 중간에 깨진 경우
        return None
    return (np.clip(values, 0, None), raw) if np.all(np.isfinite(values)) else None


class SerialSensor:
    """USB에서 줄을 읽는 일은 따로(스레드에서) 한다. 그래서 화면이 멈추지 않는다."""

    def __init__(self, port):
        import serial
        self.ser = serial.Serial(port, 115200, timeout=0.5, write_timeout=1)
        self.values, self.raw = None, 0
        self.problem = "센서를 기다리는 중이에요..."
        self.last = time.time()
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.running:
            try:
                line = self.ser.readline().decode("ascii", "ignore")
            except Exception:
                if self.running:
                    self.values, self.problem = None, "USB가 빠진 것 같아요. 다시 꽂고 [연결]을 눌러요."
                return
            data = parse_line(line)
            if data:
                self.values, self.raw = data
                self.problem, self.last = "", time.time()
            elif line.startswith("ERR"):
                self.values, self.problem = None, "보드는 연결됐는데 센서가 안 보여요. 선 4개를 확인해요."
                self.last = time.time()
            elif time.time() - self.last > 5:
                self.values, self.problem = None, "값이 안 와요. 보드에 as7265x_reader 코드를 넣었나요?"

    def read(self):
        return self.values

    @property
    def saturated(self):
        return self.values is not None and self.raw >= RAW_LIMIT

    def send(self, command):
        try:
            self.ser.write((command + "\n").encode())
        except Exception:
            self.problem = "센서에 명령을 보내지 못했어요."

    def close(self):
        self.running = False
        try:
            self.ser.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 연습용 빛
# ---------------------------------------------------------------------------
LIGHTS = ["형광등", "백열등", "흰색 LED"]


def light(name, nm):
    """연습용 빛이 파장마다 얼마나 센지 (가장 센 곳이 대략 1)."""
    if name == "백열등":                     # 2700도로 달군 물체가 내는 빛: 적외선으로 갈수록 세다
        def glow(x):
            return x ** -5.0 / (np.exp(1.4388e7 / (x * 2700)) - 1)
        return glow(np.maximum(nm, 200.0)) / glow(1000.0)
    if name == "흰색 LED":                   # 파란 LED + 노란 형광체
        return np.exp(-0.5 * ((nm - 452) / 10) ** 2) + 0.55 * np.exp(-0.5 * ((nm - 565) / 50) ** 2)
    out = 0.03 * np.exp(-((nm - 560) / 90) ** 2)
    for wl, amp in sp.DemoCamera.LINES:
        out = out + amp * np.exp(-0.5 * ((nm - wl) / 1.5) ** 2)
    return out


class LightDemo(sp.DemoCamera):
    """여러 가지 빛을 보는 가짜 웹캠. 진짜 웹캠처럼 색마다 느끼는 정도가 다르고 적외선을 못 본다."""

    BRIGHT = {"형광등": 0.8, "백열등": 3.0, "흰색 LED": 0.8}

    def __init__(self):
        super().__init__()
        nm = self.true_nm
        self.response = np.exp(-((nm - 545) / 95) ** 2) / (1 + np.exp((nm - 690) / 6))
        self.colors = 0.25 + 0.75 * sp.wavelength_to_rgb(nm)[:, ::-1]
        rows = np.arange(self.h, dtype=float)
        self.vertical = 1 / (1 + np.exp((np.abs(rows - self.h / 2) - 50) / 4))
        self.noise = [self.rng.normal(0, 2.5, (self.h, self.w, 3)).astype(np.float32) for _ in range(4)]
        self.count = 0
        self.set_light(LIGHTS[0])

    def set_light(self, name):
        self.name = name
        self.profile = light(name, self.true_nm) * self.response * self.BRIGHT[name]
        self._render()

    def _render(self):
        gain = 2.0 ** (self.exposure - sp.EXPOSURE_START)
        one = np.clip(self.profile[:, None] * self.colors * gain, 0, 1)
        img = 255 * np.clip(self.vertical[:, None, None] * one[None], 0, 1) ** (1 / GAMMA) + 4
        self.clean = img.astype(np.float32)

    def set(self, prop, value):
        before = self.exposure
        super().set(prop, value)
        if self.exposure != before and hasattr(self, "vertical"):
            self._render()
        return True

    def read(self):
        self.count = (self.count + 1) % len(self.noise)
        return True, np.clip(self.clean + self.noise[self.count], 0, 255).astype(np.uint8)


class DemoSensor:
    """LightDemo와 같은 빛을 18칸으로 재는 가짜 센서."""

    problem, saturated = "", False
    GRID = np.arange(350, 1050, 0.5)

    def __init__(self):
        self.rng = np.random.default_rng(1)
        self.set_light(LIGHTS[0])

    def set_light(self, name):
        spectrum = light(name, self.GRID)
        self.base = np.array([np.sum(spectrum * filter_curve(self.GRID, c)) for c in CHANNELS]) * 20

    def read(self):
        return np.clip(self.base * (1 + self.rng.normal(0, 0.004, 18)) + self.rng.normal(0, 0.5, 18), 0, None)

    def send(self, command):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------------------
# 웹캠과 센서 비교하기
# ---------------------------------------------------------------------------
def webcam_light(channels):
    """웹캠 숫자(0~255)를 '진짜 빛의 양'에 가깝게 되돌린다.

    웹캠은 숫자 2배가 빛 2배가 아니다(감마). 그래서 2.2제곱을 해서 편다.
    바닥에 깔린 어두운 값도 뺀다. 진짜 웹캠마다 조금씩 달라서 근삿값이다.
    """
    x = np.clip(np.asarray(channels, float), 0, 255) / 255
    x = np.clip(x - np.percentile(x, 5, axis=0), 0, None)
    return (x ** GAMMA).mean(axis=1)


def to_18(nm, amount):
    """촘촘한 웹캠 스펙트럼을 센서와 똑같은 18칸으로 뭉친다. 웹캠이 못 보는 칸은 nan."""
    width = np.abs(np.gradient(nm))
    out = np.full(len(CHANNELS), np.nan)
    for i, c in enumerate(CHANNELS):
        if nm.min() + 10 < c < nm.max() - 10 and c < 690:
            w = filter_curve(nm, c) * width
            out[i] = np.sum(w * amount) / np.sum(w)
    return out


def fit_height(web18, sensor18):
    """칸마다 '웹캠에 몇을 곱하면 센서와 같아지나'를 구한다. 돌려주는 것: (파장들, 곱할 수들)"""
    ok = np.isfinite(web18)
    ok[ok] = web18[ok] > 0.01 * np.nanmax(web18)
    ok &= sensor18 > 0.01 * np.max(sensor18)
    if ok.sum() < 5 or not np.isfinite(web18).any():
        raise ValueError("둘 다 잘 보이는 칸이 5개보다 적어요.")
    k = sensor18[ok] / web18[ok]
    return CHANNELS[ok], k / np.median(k)


def apply_height(nm, amount, knots, factors):
    """구해 둔 수를 칸 사이는 부드럽게 이어서 곱한다. 맞춘 범위 밖은 믿을 수 없어서 0으로 둔다."""
    grid = np.arange(knots[0] - 60, knots[-1] + 60, 1.0)
    # 곱할 수는 비율이라서 로그로 바꿔 잇고, 꺾인 자리는 종 모양으로 문질러 부드럽게 만든다
    logs = np.interp(grid, knots, np.log(factors))
    bell = np.exp(-0.5 * (np.arange(-24, 25) / 7.0) ** 2)
    logs = np.convolve(np.pad(logs, 24, mode="edge"), bell / bell.sum(), mode="valid")
    out = amount * np.exp(np.interp(nm, grid, logs))
    out[(nm < knots[0] - 10) | (nm > knots[-1] + 10)] = 0
    return out


def match_scale(web18, sensor18):
    """웹캠 18칸을 센서 높이에 가장 가깝게 맞추는 배율과, 평균 차이(%)."""
    ok = np.isfinite(web18)
    a, b = web18[ok], sensor18[ok]
    if len(a) == 0 or a.max() <= 0 or b.max() <= 0:
        return 0.0, None
    scale = float(np.sum(a * b) / np.sum(a * a))
    return scale, float(np.mean(np.abs(a * scale - b)) / b.max() * 100)
