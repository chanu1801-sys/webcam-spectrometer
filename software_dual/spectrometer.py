"""
웹캠 분광기 프로그램
====================
면도날 슬릿 → 회절격자(1000줄/mm) → 웹캠(LifeCam HD-3000)으로 찍은 무지개를 읽어서
"색깔(파장)마다 빛이 얼마나 센지"를 그래프로 보여 줍니다.

실행:
    python spectrometer.py              웹캠(0번 카메라)으로 시작
    python spectrometer.py --camera 1   다른 번호의 카메라
    python spectrometer.py --demo       카메라 없이 가짜 형광등 빛으로 연습

키 (영어 입력 상태에서 누르세요):
    ↑ ↓      읽는 띠(ROI)를 위/아래로 옮기기      (i / k 도 됨)
    ← →      띠 두께 줄이기 / 늘리기              (j / l 도 됨)
    + -      노출(셔터 시간) 늘리기 / 줄이기
    p        카메라 설정 창 열기 (Windows, 노출이 안 바뀔 때)
    a        평균(잡음 줄이기) 켜기 / 끄기
    c        보정 모드 시작 / 취소 → Spectrum 창에서 봉우리 클릭
    u        보정 중 마지막 클릭 취소
    Enter    보정 끝내기 (점 2개 이상일 때)
    s        스펙트럼 저장 (CSV + PNG)
    f        좌우 반전
    h        도움말 다시 보기
    q / Esc  종료

[원리 한눈에 보기]
  1) 회절격자는 빛을 색깔(파장)마다 다른 각도로 꺾는다:  sin(각도) = 파장 × 1mm당 줄 수
     → 웹캠 사진에서 "가로 위치(픽셀 열)"가 곧 "파장"이 된다.
  2) 슬릿이 세로로 길어서, 무지개는 세로로 긴 색 띠들이 가로로 늘어선 모양이다.
     → 가로 띠(ROI) 안의 밝기를 세로로 평균 내면, 열마다 숫자 하나 = 스펙트럼.
  3) 픽셀 번호는 아직 nm가 아니다. 파장을 이미 아는 빛(형광등 속 수은 선)을 눈금자로
     써서 "픽셀 → nm" 변환식을 만든다. 이것이 보정(calibration)이다.
  4) 픽셀과 nm는 직선 관계가 아니다(sin 때문에 휜다). 하지만 픽셀과 "꺾인 각도"는 거의
     직선 관계다. 그래서 nm를 각도로 바꾼 뒤 직선을 맞추고, 다시 nm로 되돌린다.
     설계(카메라 33°, 1000줄/mm)로 계산해 보면, nm에 바로 직선을 맞추면 700nm에서
     약 19nm나 틀리지만, 각도에 직선을 맞추면 약 1~3nm만 틀린다.

창 제목과 화면 글자는 영어입니다. OpenCV는 한글 글자를 그리지 못하기 때문입니다.
설명은 이 주석과 콘솔(검은 창)에 한국어로 나옵니다.
"""

import argparse
import csv
import json
import shutil
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# 설정값
# ---------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent
CALIBRATION_FILE = HERE / "calibration.json"   # 보정식이 저장되는 파일
BACKUP_DIR = HERE / "calibration_backup"        # 새로 보정하면 예전 파일을 여기로 옮겨 둠
RESULTS_DIR = HERE / "results"                  # 's'로 저장한 CSV, PNG가 모이는 곳

# 보정에 쓰는 "파장을 이미 아는 선" (형광등 = 수은 증기 + 형광체)
#   435.8nm 파랑, 546.1nm 초록: 수은(Hg) 원자가 내는 선. 가장 뚜렷하다.
#   611.6nm 빨강: 수은이 아니라 형광체 속 유로퓸(Eu)이 내는 선. 있으면 정확도가 오른다.
#   주의: 546.1 바로 옆에 형광체(테르븀)의 542.4nm 선이 붙어 있을 수 있다.
#        둘 중 더 뾰족하고 높은 봉우리를 고르면 된다.
#   점 2개면 보정이 되고, 3번째(611.6)까지 찍으면 클릭 오차가 평균되고 검산도 된다.
CAL_LINES = [
    (435.8, "Hg blue"),
    (546.1, "Hg green"),
    (611.6, "Eu red, optional"),
]
LINES_PER_MM = 1000       # 회절격자 1mm당 줄 수 (줄 간격 = 1000nm)

ROI_HEIGHT_START = 20     # 띠 두께(픽셀). 두꺼울수록 잡음이 줄지만 슬릿 상 밖으로 나가면 어두워짐
ROI_MOVE_STEP = 2         # ↑↓ 한 번에 움직이는 픽셀
ROI_SIZE_STEP = 2         # ←→ 한 번에 바뀌는 두께
AVG_FRAMES = 8            # 평균 켤 때 몇 장을 평균 낼지
SATURATION_LEVEL = 250    # 밝기 0~255 중 이 이상이면 "꽉 참(포화)" → 봉우리 꼭대기가 잘림

# 노출: 2^n 초. -6 이면 1/64초. (Windows DirectShow 카메라가 쓰는 단위와 같다)
EXPOSURE_START = -6
EXPOSURE_MIN, EXPOSURE_MAX = -13, -1

GRAPH_H = 360             # Spectrum 창 높이
GRAPH_TOP = 48            # 위쪽 글자 자리
GRAPH_BOTTOM = 28         # 아래쪽 눈금 자리
FONT = cv2.FONT_HERSHEY_SIMPLEX

# 방향키 코드는 운영체제마다 다르다 (Windows, Linux, Mac 순서). 글자 키도 같이 받아 준다.
KEYS_UP = {2490368, 65362, 63232, ord("i")}
KEYS_DOWN = {2621440, 65364, 63233, ord("k")}
KEYS_LEFT = {2424832, 65361, 63234, ord("j")}
KEYS_RIGHT = {2555904, 65363, 63235, ord("l")}
KEYS_ENTER = {10, 13, 65293, 65421}
KEYS_EXPOSURE_UP = {ord("+"), ord("="), 65451}
KEYS_EXPOSURE_DOWN = {ord("-"), ord("_"), 65453}
KEY_ESC = 27


# ---------------------------------------------------------------------------
# 1. 사진 → 스펙트럼
# ---------------------------------------------------------------------------
def roi_bounds(frame_height, roi_y, roi_h):
    """띠의 가운데(roi_y)와 두께(roi_h)로 위/아래 경계를 구한다."""
    y0 = int(np.clip(roi_y - roi_h // 2, 0, frame_height - 1))
    y1 = int(np.clip(y0 + roi_h, y0 + 1, frame_height))
    return y0, y1


def extract_spectrum(frame, roi_y, roi_h):
    """띠(ROI) 안의 밝기를 세로로 평균 낸다.

    결과: intensity[x] = x번째 열의 밝기 (0~255)
          channels[x] = 같은 열의 파랑·초록·빨강(B, G, R) 밝기

    웹캠 센서는 빛을 B, G, R 세 칸으로 나눠 잰다. 우리는 "얼마나 센가"만 알고 싶으므로
    세 칸을 평균 낸다. (흑백 변환 공식은 초록을 특히 크게 쳐서 파랑·빨강이 약해지므로 쓰지 않음)
    """
    y0, y1 = roi_bounds(frame.shape[0], roi_y, roi_h)
    band = frame[y0:y1].astype(np.float32)
    channels = band.mean(axis=0)            # 세로 평균 → (가로, 3)
    intensity = channels.mean(axis=1)       # B, G, R 평균 → (가로,)
    return intensity, channels


def refine_peak(spectrum, x, window=10):
    """클릭한 자리 근처(±window 픽셀)에서 진짜 봉우리 꼭대기를 찾는다.

    사람 손으로 클릭하면 몇 픽셀 빗나가므로, 근처에서 가장 밝은 열로 옮겨 준다.
    그다음 꼭대기와 양옆 세 점으로 포물선을 그려서 '픽셀 사이'의 위치까지 구한다(소수점).
    밝기가 꽉 차서(포화) 꼭대기가 평평하면 평평한 구간의 가운데를 쓴다.
    """
    s = np.asarray(spectrum, dtype=float)
    n = len(s)
    x = int(round(x))
    a, b = max(0, x - window), min(n, x + window + 1)
    if a >= b:
        return float(np.clip(x, 0, n - 1))
    i = a + int(np.argmax(s[a:b]))

    if s[i] >= SATURATION_LEVEL:            # 평평한 꼭대기 → 가운데
        left = right = i
        while left > 0 and s[left - 1] >= s[i] - 0.5:
            left -= 1
        while right < n - 1 and s[right + 1] >= s[i] - 0.5:
            right += 1
        return (left + right) / 2.0

    if 0 < i < n - 1:
        y0, y1, y2 = s[i - 1], s[i], s[i + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:                          # 위로 볼록할 때만 포물선 꼭짓점 사용
            return i + 0.5 * (y0 - y2) / den
    return float(i)


def find_peaks(spectrum, max_peaks=8, min_distance=8, min_height=0.15):
    """그래프에서 눈에 띄는 봉우리들을 찾는다 (그래프에 파장 숫자를 써 주는 용도).

    - 좌우 min_distance 픽셀 안에서 가장 높고
    - 바닥에서 꼭대기까지 높이의 15% 이상인 점만 봉우리로 친다.
    """
    s = np.convolve(np.asarray(spectrum, dtype=float), np.ones(3) / 3, mode="same")
    lo, hi = float(s.min()), float(s.max())
    if hi - lo < 5:
        return []
    padded = np.pad(s, min_distance, mode="edge")
    window_max = np.lib.stride_tricks.sliding_window_view(padded, 2 * min_distance + 1).max(axis=1)
    idx = np.flatnonzero((s >= window_max) & (s > lo + min_height * (hi - lo)))
    if len(idx) == 0:
        return []
    idx = idx[np.insert(np.diff(idx) > 1, 0, True)]          # 평평한 꼭대기는 하나로
    idx = sorted(idx, key=lambda i: s[i], reverse=True)[:max_peaks]
    return sorted(refine_peak(spectrum, i, window=3) for i in idx)


# ---------------------------------------------------------------------------
# 2. 보정: 픽셀 → 파장(nm)
# ---------------------------------------------------------------------------
def nm_to_angle(nm, lines_per_mm=LINES_PER_MM):
    """격자 식:  sin(꺾인 각도) = 파장 × 1mm당 줄 수   (nm → mm로 바꾸려고 1e-6을 곱함)"""
    return np.arcsin(np.asarray(nm, dtype=float) * lines_per_mm * 1e-6)


def angle_to_nm(angle, lines_per_mm=LINES_PER_MM):
    """nm_to_angle의 반대: 각도(라디안) → 파장(nm)"""
    return np.sin(angle) / (lines_per_mm * 1e-6)


def fit_calibration(pixels, wavelengths, width, lines_per_mm=LINES_PER_MM):
    """클릭한 점들로 '픽셀 → nm' 식을 만든다.

    1) 기준 파장을 꺾인 각도로 바꾼다 (격자 식).
    2) 각도 = a × 픽셀 + b  직선을 맞춘다. 점이 3개면 셋에 가장 가까운 직선(최소제곱).
    3) 화면의 모든 픽셀에 대해 각도를 구하고, 다시 nm로 바꾼다.

    돌려주는 것: (계수 [a, b], 점마다 어긋난 정도(nm), 안내 문장 목록)
    """
    px = np.asarray(pixels, dtype=float)
    nm = np.asarray(wavelengths, dtype=float)
    notes = []
    if len(px) < 2:
        raise ValueError("보정하려면 점이 2개 이상 있어야 합니다.")
    if np.min(np.abs(np.subtract.outer(px, px))[~np.eye(len(px), dtype=bool)]) < 5:
        raise ValueError("두 점이 너무 가깝습니다(5픽셀 미만). 서로 다른 봉우리를 클릭하세요.")

    coeffs = np.polyfit(px, nm_to_angle(nm, lines_per_mm), 1)
    residual = angle_to_nm(np.polyval(coeffs, px), lines_per_mm) - nm

    # 파란 선이 초록 선과 같은 쪽 끝에 오는 등 순서가 꼬이면, 화면 중간에서 nm가 되돌아간다.
    full = pixel_to_nm(coeffs, width, lines_per_mm)
    slope = np.diff(full)
    if not (np.all(slope > 0) or np.all(slope < 0)):
        notes.append("화면 안에서 파장이 되돌아갑니다. 클릭 순서(파랑 → 초록 → 빨강)를 확인하세요.")
    if np.max(np.abs(residual)) > 4:
        notes.append("기준 선과 4nm 넘게 어긋나는 점이 있습니다. 엉뚱한 봉우리를 클릭했을 수 있어요.")
    return coeffs, residual, notes


def pixel_to_nm(coeffs, width, lines_per_mm=LINES_PER_MM):
    """모든 열의 파장(nm)을 한꺼번에 계산."""
    return angle_to_nm(np.polyval(coeffs, np.arange(width, dtype=float)), lines_per_mm)


def flip_coeffs(coeffs, width):
    """좌우 반전하면 x번째 열이 (width-1-x)번째 열이 된다. 그에 맞게 식을 다시 만든다."""
    x = np.arange(width, dtype=float)
    return np.polyfit(x, np.polyval(coeffs, width - 1 - x), len(coeffs) - 1)


def save_calibration(path, data, backup_dir):
    """calibration.json 저장. 예전 파일이 있으면 calibration_backup 폴더로 복사해 둔다."""
    path, backup_dir = Path(path), Path(backup_dir)
    if path.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(path, backup_dir / f"calibration_{stamp}.json")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_calibration(path, width, lines_per_mm=LINES_PER_MM):
    """저장된 보정을 읽는다. 없거나 화면 크기·격자가 다르면 None."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["coefficients"] = [float(c) for c in data["coefficients"]]
        if data.get("model") != "grating_angle_linear" or len(data["coefficients"]) != 2:
            raise ValueError("이 프로그램이 만든 보정 형식이 아닙니다")
    except (ValueError, KeyError, TypeError) as e:
        print(f"[보정] {path.name} 파일을 읽지 못했습니다: {e}")
        return None
    if float(data.get("lines_per_mm", -1)) != float(lines_per_mm):
        print(f"[보정] {path.name}은(는) {data.get('lines_per_mm')}줄/mm 격자로 만든 보정이라 "
              f"지금 설정({lines_per_mm}줄/mm)에는 쓸 수 없습니다. 다시 보정하세요(c).")
        return None
    if int(data.get("frame_width", -1)) != width:
        print(f"[보정] {path.name}은(는) 가로 {data.get('frame_width')}픽셀 화면에서 만든 보정이라 "
              f"지금 화면(가로 {width})에는 쓸 수 없습니다. 다시 보정하세요(c).")
        return None
    return data


# ---------------------------------------------------------------------------
# 3. 그림 그리기
# ---------------------------------------------------------------------------
def wavelength_to_rgb(nm):
    """파장(nm) → 사람 눈에 보이는 색 (R, G, B 각각 0~1). 380~780nm 밖은 검정.

    무지개 순서(보라 → 파랑 → 초록 → 노랑 → 빨강)를 구간별 직선으로 흉내 낸 근사식이다.
    눈이 잘 못 보는 양 끝(보라, 진한 빨강)은 어둡게 한다.
    """
    nm = np.asarray(nm, dtype=float)
    r, g, b = np.zeros_like(nm), np.zeros_like(nm), np.zeros_like(nm)

    m = (nm >= 380) & (nm < 440); r[m] = (440 - nm[m]) / 60; b[m] = 1
    m = (nm >= 440) & (nm < 490); g[m] = (nm[m] - 440) / 50; b[m] = 1
    m = (nm >= 490) & (nm < 510); g[m] = 1; b[m] = (510 - nm[m]) / 20
    m = (nm >= 510) & (nm < 580); r[m] = (nm[m] - 510) / 70; g[m] = 1
    m = (nm >= 580) & (nm < 645); r[m] = 1; g[m] = (645 - nm[m]) / 65
    m = (nm >= 645) & (nm <= 780); r[m] = 1

    fade = np.zeros_like(nm)
    m = (nm >= 380) & (nm < 420); fade[m] = 0.3 + 0.7 * (nm[m] - 380) / 40
    m = (nm >= 420) & (nm <= 700); fade[m] = 1
    m = (nm > 700) & (nm <= 780); fade[m] = 0.3 + 0.7 * (780 - nm[m]) / 80
    return np.stack([r, g, b], axis=-1) * fade[..., None]


def put_text(img, text, org, color=(255, 255, 255), scale=0.5):
    """검은 바탕 상자 위에 글자 쓰기 (어떤 배경에서도 잘 보이게)."""
    (tw, th), base = cv2.getTextSize(text, FONT, scale, 1)
    x, y = org
    cv2.rectangle(img, (x - 2, y - th - 3), (x + tw + 2, y + base), (0, 0, 0), -1)
    cv2.putText(img, text, org, FONT, scale, color, 1, cv2.LINE_AA)


def draw_spectrum(spectrum, nm=None, status_lines=(), cal_marks=(), peaks=(), saturated=False):
    """Spectrum 창 그림. 가로 1픽셀 = 카메라 사진의 열 1개 (그래서 클릭 위치 = 픽셀 번호)."""
    spectrum = np.asarray(spectrum, dtype=float)
    w = len(spectrum)
    img = np.full((GRAPH_H, w, 3), 25, np.uint8)
    top, bottom = GRAPH_TOP, GRAPH_H - GRAPH_BOTTOM
    plot_h = bottom - top

    # 세로축은 0~255로 고정: 노출이 바뀌면 그래프 높이도 바뀌어서 포화 여부가 바로 보인다.
    for level in (64, 128, 192, 255):
        y = int(bottom - level / 255 * plot_h)
        cv2.line(img, (0, y), (w - 1, y), (55, 55, 55), 1)
        put_text(img, str(level), (2, y - 2), (120, 120, 120), 0.35)

    # 가로 눈금: 보정했으면 50nm마다, 아니면 100픽셀마다
    if nm is not None:
        order = np.argsort(nm)
        for tick in range(int(np.ceil(nm.min() / 50) * 50), int(nm.max()) + 1, 50):
            x = int(round(np.interp(tick, nm[order], np.arange(w)[order])))
            cv2.line(img, (x, top), (x, bottom), (55, 55, 55), 1)
            put_text(img, f"{tick}nm", (max(0, x - 18), GRAPH_H - 8), (200, 200, 200), 0.4)
    else:
        for x in range(0, w, 100):
            cv2.line(img, (x, top), (x, bottom), (55, 55, 55), 1)
            put_text(img, f"{x}px", (x + 2, GRAPH_H - 8), (200, 200, 200), 0.4)

    # 그래프 아래를 색으로 채우기 (보정했으면 그 파장의 색, 아니면 회색)
    ys = bottom - np.clip(spectrum, 0, 255) / 255 * plot_h
    if nm is not None:
        colors = (wavelength_to_rgb(nm)[:, ::-1] * 200).astype(np.uint8)   # RGB → BGR
        colors[colors.max(axis=1) < 40] = 60                                 # 안 보이는 빛은 회색
    else:
        colors = np.full((w, 3), 90, np.uint8)
    rows = np.arange(top, bottom)[:, None]
    mask = rows >= ys[None, :]
    region = img[top:bottom]
    region[mask] = np.broadcast_to(colors, (plot_h, w, 3))[mask]

    pts = np.stack([np.arange(w), ys], axis=1).round().astype(np.int32)
    cv2.polylines(img, [pts], False, (255, 255, 255), 1, cv2.LINE_AA)

    # 봉우리에 숫자 붙이기
    for p in peaks:
        x = int(round(p))
        y = int(ys[x])
        label = f"{np.interp(p, np.arange(w), nm):.1f}" if nm is not None else f"{p:.0f}px"
        cv2.circle(img, (x, y), 3, (0, 255, 255), -1)
        put_text(img, label, (max(0, x - 18), max(top + 12, y - 8)), (0, 255, 255), 0.4)

    # 보정 중 클릭한 점
    for px, wl in cal_marks:
        x = int(round(px))
        cv2.line(img, (x, top), (x, bottom), (0, 200, 255), 1)
        put_text(img, f"{wl}", (min(w - 50, x + 4), top + 14), (0, 200, 255), 0.45)

    for i, (text, color) in enumerate(status_lines):
        put_text(img, text, (6, 18 + 20 * i), color, 0.5)
    if saturated:
        put_text(img, "SATURATED", (w - 110, 18), (0, 0, 255), 0.55)
    return img


def draw_camera(frame, roi_y, roi_h, saturated=False):
    """Camera 창 그림: 카메라 사진 위에 읽는 띠(ROI)를 표시."""
    img = frame.copy()
    h, w = img.shape[:2]
    y0, y1 = roi_bounds(h, roi_y, roi_h)
    color = (0, 0, 255) if saturated else (0, 255, 0)
    cv2.rectangle(img, (0, max(0, y0 - 1)), (w - 1, min(h - 1, y1)), color, 2)
    put_text(img, f"ROI y={roi_y} h={roi_h}", (8, max(20, y0 - 8)), color, 0.6)
    put_text(img, "arrows: ROI  +/-: exposure  c: calibrate  s: save  f: flip  a: average  q: quit",
             (8, h - 10), (255, 255, 255), 0.5)
    return img


def imwrite_any_path(path, img):
    """cv2.imwrite는 Windows에서 한글이 들어간 폴더에 저장을 못 해서, 이렇게 우회한다."""
    ok, buf = cv2.imencode(Path(path).suffix, img)
    if ok:
        buf.tofile(str(path))
    return ok


# ---------------------------------------------------------------------------
# 4. 저장
# ---------------------------------------------------------------------------
def save_results(results_dir, spectrum, channels, nm, camera_img, info):
    """스펙트럼을 CSV(숫자)와 PNG(그래프), 카메라 사진 PNG로 저장."""
    import matplotlib
    matplotlib.use("Agg")                    # 창을 띄우지 않고 파일로만 그리기
    import matplotlib.pyplot as plt

    results_dir = Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = results_dir / f"spectrum_{stamp}"
    w = len(spectrum)

    # CSV: 엑셀에서 열 수 있다. 맨 위 # 줄들은 측정 조건 메모.
    csv_path = base.with_suffix(".csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        for k, v in info.items():
            f.write(f"# {k}: {v}\n")
        writer = csv.writer(f)
        writer.writerow(["pixel", "wavelength_nm", "intensity", "red", "green", "blue"])
        for x in range(w):
            b, g, r = channels[x]
            wl = f"{nm[x]:.2f}" if nm is not None else ""
            writer.writerow([x, wl, f"{spectrum[x]:.2f}", f"{r:.2f}", f"{g:.2f}", f"{b:.2f}"])

    # PNG 그래프
    png_path = base.with_suffix(".png")
    fig, ax = plt.subplots(figsize=(10, 4.5), dpi=120)
    if nm is not None:
        order = np.argsort(nm)
        x, y = nm[order], spectrum[order]
        poly = ax.fill_between(x, y, 0, color="none")
        rainbow = wavelength_to_rgb(np.linspace(x.min(), x.max(), 512))
        rainbow[rainbow.max(axis=1) < 0.15] = 0.35
        gradient = ax.imshow(rainbow[np.newaxis], extent=[x.min(), x.max(), 0, 255],
                             aspect="auto", origin="lower", alpha=0.8)
        gradient.set_clip_path(poly.get_paths()[0], transform=ax.transData)
        ax.set_xlabel("Wavelength (nm)")
        for p in find_peaks(spectrum):
            wl = float(np.interp(p, np.arange(w), nm))
            ax.annotate(f"{wl:.1f}", (wl, float(np.interp(p, np.arange(w), spectrum))),
                        textcoords="offset points", xytext=(0, 5), ha="center", fontsize=8)
    else:
        x, y = np.arange(w), spectrum
        ax.fill_between(x, y, 0, color="0.8")
        ax.set_xlabel("Pixel (not calibrated)")
    ax.plot(x, y, color="black", lw=1)
    if nm is not None:
        # 웹캠이 느끼는 범위(대략 350~800nm)만 크게 보여 준다. 나머지는 CSV에 다 있음.
        ax.set_xlim(max(x.min(), 350), min(x.max(), 800))
    else:
        ax.set_xlim(x.min(), x.max())
    ax.set_ylim(0, 260)
    ax.set_ylabel("Intensity (0-255)")
    ax.set_title(f"Spectrum {info.get('time', stamp)}   exposure {info.get('exposure', '')}")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(png_path)
    plt.close(fig)

    cam_path = results_dir / f"spectrum_{stamp}_camera.png"
    imwrite_any_path(cam_path, camera_img)
    return csv_path, png_path, cam_path


# ---------------------------------------------------------------------------
# 5. 카메라
# ---------------------------------------------------------------------------
def open_camera(index, width, height):
    """웹캠을 연다. Windows에서는 DirectShow(CAP_DSHOW)로 열어야 노출을 직접 바꿀 수 있다."""
    is_windows = sys.platform.startswith("win")
    backend = cv2.CAP_DSHOW if is_windows else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        return None, is_windows
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    # 자동 화이트밸런스 끄기: 켜져 있으면 카메라가 색 비율을 멋대로 바꿔서
    # 같은 빛을 재도 스펙트럼 모양이 조금씩 달라진다. (지원 안 하는 카메라면 그냥 무시됨)
    cap.set(cv2.CAP_PROP_AUTO_WB, 0)
    return cap, is_windows


def apply_exposure(cap, step, directshow):
    """자동 노출을 끄고 노출을 2^step 초로 맞춘다.

    자동 노출이 켜져 있으면 빛이 밝을 땐 카메라가 알아서 어둡게 찍는다.
    그러면 형광등과 LED의 밝기를 비교할 수 없고, 측정할 때마다 결과가 달라진다.
    """
    if isinstance(cap, DemoCamera):
        cap.set(cv2.CAP_PROP_EXPOSURE, step)
    elif directshow:
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)    # DirectShow: 1이 아니면 수동
        cap.set(cv2.CAP_PROP_EXPOSURE, step)          # DirectShow 단위가 바로 2^step 초
    else:
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)        # Linux(V4L2): 1이 수동
        cap.set(cv2.CAP_PROP_EXPOSURE, round(10000 * 2.0 ** step))   # 0.1ms 단위


class DemoCamera:
    """카메라 없이 연습하는 가짜 카메라. 형광등 스펙트럼 사진을 만들어 준다.

    '픽셀 → nm' 관계(true_nm)는 이 분광기 설계(카메라 33.4°, 1000줄/mm, 렌즈 시야 가로
    약 61°)로 계산했다. 그래서 진짜처럼 무지개가 화면 가운데 1/3쯤에만 찍힌다.
    렌즈 중심이 20픽셀 비뚤어지고 렌즈가 조금 휘어 보이는(술통 왜곡) 것도 넣었다.
    보정이 잘 되는지 시험할 때 정답으로 쓴다. 노출을 바꾸면 밝기도 바뀌고, 너무 길면 포화된다.
    """

    # 형광등이 내는 선: (파장 nm, 상대 세기)
    LINES = [(404.7, 0.35), (435.8, 0.8), (487.7, 0.35), (542.4, 0.55), (546.1, 0.9),
             (577.0, 0.2), (579.1, 0.2), (587.6, 0.25), (611.6, 1.0), (631.1, 0.3)]

    def __init__(self, width=1280, height=720, seed=0):
        self.w, self.h = width, height
        self.exposure = EXPOSURE_START
        self.rng = np.random.default_rng(seed)
        px = np.arange(width, dtype=float)
        focal = (width / 2) / np.tan(np.radians(61.4 / 2))          # 렌즈 초점거리(픽셀)
        u = (px - width / 2 + 20) / focal
        u = u * (1 - 0.05 * u * u)                                   # 술통 왜곡
        self.true_nm = angle_to_nm(np.radians(33.4) + np.arctan(u))

        sigma = 1.5                                            # 선 굵기(nm)
        profile = 0.03 * np.exp(-((self.true_nm - 560) / 90) ** 2)   # 약한 바탕빛
        for wl, amp in self.LINES:
            profile += amp * np.exp(-0.5 * ((self.true_nm - wl) / sigma) ** 2)
        colors = 0.25 + 0.75 * wavelength_to_rgb(self.true_nm)[:, ::-1]  # BGR, 센서가 조금씩은 다 느낌

        rows = np.arange(height, dtype=float)
        vertical = 1 / (1 + np.exp((np.abs(rows - height / 2) - 50) / 4))  # 슬릿 상(세로 띠)
        self.base = vertical[:, None, None] * profile[None, :, None] * colors[None, :, :]

    def pixel_of(self, nm):
        """정답: 이 파장은 몇 번째 픽셀에 찍히나."""
        return float(np.interp(nm, self.true_nm, np.arange(self.w)))

    def read(self):
        gain = 230 * 2.0 ** (self.exposure - EXPOSURE_START)
        img = self.base * gain + 6 + self.rng.normal(0, 2.5, self.base.shape)
        return True, np.clip(img, 0, 255).astype(np.uint8)

    def isOpened(self):
        return True

    def set(self, prop, value):
        if prop == cv2.CAP_PROP_EXPOSURE:
            self.exposure = value
        return True

    def get(self, prop):
        return {cv2.CAP_PROP_EXPOSURE: self.exposure,
                cv2.CAP_PROP_FRAME_WIDTH: self.w,
                cv2.CAP_PROP_FRAME_HEIGHT: self.h}.get(prop, 0)

    def release(self):
        pass


# ---------------------------------------------------------------------------
# 6. 프로그램 본체 (상태 + 키/마우스 처리)
# ---------------------------------------------------------------------------
class Spectrometer:
    def __init__(self, cap, directshow=False, cal_path=CALIBRATION_FILE,
                 results_dir=RESULTS_DIR, backup_dir=BACKUP_DIR, lines_per_mm=LINES_PER_MM):
        self.cap = cap
        self.directshow = directshow
        self.lines_per_mm = lines_per_mm
        self.cal_path = Path(cal_path)
        self.results_dir = Path(results_dir)
        self.backup_dir = Path(backup_dir)

        self.exposure = EXPOSURE_START
        apply_exposure(cap, self.exposure, directshow)

        ok, frame = self._read_raw()
        if not ok:
            raise RuntimeError("카메라에서 사진을 받지 못했습니다.")
        self.h, self.w = frame.shape[:2]
        self.frame = frame
        self.roi_y = self.h // 2
        self.roi_h = ROI_HEIGHT_START
        self.flip = False
        self.avg_on = True
        self.history = deque(maxlen=AVG_FRAMES)
        self.coeffs = None                   # 보정식 [a, b]: 각도 = a × 픽셀 + b
        self.cal_npoints = 0
        self.calibrating = False
        self.cal_points = []                 # [(픽셀, nm), ...]
        self.message = ("", (255, 255, 255))
        self.message_until = 0.0
        self.spectrum = np.zeros(self.w)
        self.channels = np.zeros((self.w, 3))
        self.saturated = False

        data = load_calibration(self.cal_path, self.w, self.lines_per_mm)
        if data is not None:
            self.coeffs = np.array(data["coefficients"])
            self.cal_npoints = len(data.get("points", []))
            self.flip = bool(data.get("flip", False))
            self.roi_y = int(np.clip(data.get("roi_y", self.roi_y), 0, self.h - 1))
            self.roi_h = int(np.clip(data.get("roi_h", self.roi_h), 2, self.h))
            print(f"[보정] {self.cal_path.name} 불러옴 ({data.get('created', '?')}, 점 {len(data.get('points', []))}개)")
        self._process(frame)

    # ----- 사진 읽기 -----
    def _read_raw(self):
        ok, frame = self.cap.read()
        if ok and frame is not None and frame.ndim == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        return ok and frame is not None, frame

    def step(self):
        """카메라에서 한 장 읽어 스펙트럼을 새로 계산. 실패하면 False."""
        ok, frame = self._read_raw()
        if not ok:
            return False
        self._process(frame)
        return True

    def _process(self, frame):
        if self.flip:
            frame = cv2.flip(frame, 1)       # 1 = 좌우 반전
        self.frame = frame
        intensity, channels = extract_spectrum(frame, self.roi_y, self.roi_h)
        self.saturated = bool(channels.max() >= SATURATION_LEVEL)
        self.history.append((intensity, channels))
        if self.avg_on:
            # 여러 장을 평균 내면 잡음(자글자글한 흔들림)은 줄고 진짜 봉우리는 남는다.
            self.spectrum = np.mean([h[0] for h in self.history], axis=0)
            self.channels = np.mean([h[1] for h in self.history], axis=0)
        else:
            self.spectrum, self.channels = intensity, channels

    @property
    def nm(self):
        if self.coeffs is None:
            return None
        return pixel_to_nm(self.coeffs, self.w, self.lines_per_mm)

    # ----- 화면 -----
    def say(self, text, color=(255, 255, 255), seconds=4.0):
        """화면 위쪽에 잠깐 안내 문구 표시 (영어)."""
        self.message = (text, color)
        self.message_until = time.time() + seconds

    def render(self):
        exp_text = f"exposure 2^{self.exposure} s (1/{2 ** -self.exposure:.0f})"
        avg_text = f"avg x{len(self.history)}" if self.avg_on else "avg off"
        cal_text = (f"calibrated ({self.cal_npoints} lines)"
                    if self.coeffs is not None else "NOT calibrated (press c)")
        line1 = (f"{exp_text} | ROI y={self.roi_y} h={self.roi_h} | {avg_text}"
                 f"{' | flipped' if self.flip else ''} | {cal_text}", (255, 255, 255))

        if self.calibrating:
            k = len(self.cal_points)
            wl, name = CAL_LINES[k]
            extra = "  [Enter] finish" if k >= 2 else ""
            line2 = (f"CALIBRATION {k + 1}/{len(CAL_LINES)}: click the {wl} nm peak ({name})"
                     f"  [u] undo  [c] cancel{extra}", (0, 200, 255))
        elif time.time() < self.message_until:
            line2 = self.message
        elif self.saturated:
            line2 = ("Too bright: peak tops are cut. Press - to lower exposure.", (0, 0, 255))
        else:
            line2 = ("", (255, 255, 255))

        graph = draw_spectrum(self.spectrum, self.nm, [line1, line2],
                              cal_marks=self.cal_points if self.calibrating else (),
                              peaks=() if self.calibrating else find_peaks(self.spectrum),
                              saturated=self.saturated)
        camera = draw_camera(self.frame, self.roi_y, self.roi_h, self.saturated)
        return camera, graph

    # ----- 조작 -----
    def move_roi(self, dy=0, dh=0):
        self.roi_h = int(np.clip(self.roi_h + dh, 2, self.h))
        self.roi_y = int(np.clip(self.roi_y + dy, self.roi_h // 2, self.h - 1 - self.roi_h // 2))
        self.history.clear()                 # 다른 곳을 읽으니 예전 평균은 버린다

    def set_exposure(self, step):
        self.exposure = int(np.clip(step, EXPOSURE_MIN, EXPOSURE_MAX))
        apply_exposure(self.cap, self.exposure, self.directshow)
        self.history.clear()
        print(f"[노출] 2^{self.exposure}초 = 1/{2 ** -self.exposure:.0f}초")

    def toggle_flip(self):
        self.flip = not self.flip
        if self.coeffs is not None:
            self.coeffs = flip_coeffs(self.coeffs, self.w)
        self.cal_points = [(self.w - 1 - px, wl) for px, wl in self.cal_points]
        self.history.clear()
        print(f"[반전] 좌우 반전 {'켬' if self.flip else '끔'}")

    def start_or_cancel_calibration(self):
        self.calibrating = not self.calibrating
        self.cal_points = []
        if self.calibrating:
            print("[보정] 형광등을 슬릿에 비추고, Spectrum 창에서 안내하는 봉우리를 차례로 클릭하세요.")
            print("       435.8nm(파랑) → 546.1nm(초록) → 611.6nm(빨강, 없으면 Enter)")
        else:
            print("[보정] 취소했습니다. 예전 보정을 그대로 씁니다.")

    def on_click(self, x):
        """Spectrum 창 클릭. 보정 중일 때만 쓴다."""
        if not self.calibrating:
            return
        px = refine_peak(self.spectrum, x)
        wl, name = CAL_LINES[len(self.cal_points)]
        self.cal_points.append((px, wl))
        print(f"[보정] {wl}nm ({name}) = {px:.1f}번째 픽셀 (클릭 {x} → 봉우리로 맞춤)")
        if len(self.cal_points) == len(CAL_LINES):
            self.finish_calibration()

    def undo_click(self):
        if self.calibrating and self.cal_points:
            px, wl = self.cal_points.pop()
            print(f"[보정] {wl}nm 클릭 취소")

    def finish_calibration(self):
        if len(self.cal_points) < 2:
            self.say("Need at least 2 peaks.", (0, 0, 255))
            return
        px = [p for p, _ in self.cal_points]
        wl = [w for _, w in self.cal_points]
        try:
            coeffs, residual, notes = fit_calibration(px, wl, self.w, self.lines_per_mm)
        except ValueError as e:
            print(f"[보정] 실패: {e}")
            self.say("Calibration failed. See console.", (0, 0, 255))
            self.cal_points = []
            return

        self.coeffs, self.cal_npoints = coeffs, len(px)
        self.calibrating = False
        nm = self.nm
        data = {
            "created": datetime.now().isoformat(timespec="seconds"),
            "model": "grating_angle_linear",
            "description": ("angle(rad) = coefficients[0] * pixel + coefficients[1]; "
                            "nm = sin(angle) / (lines_per_mm * 1e-6)"),
            "coefficients": [float(c) for c in coeffs],
            "lines_per_mm": self.lines_per_mm,
            "points": [{"pixel": round(p, 2), "nm": w, "fit_error_nm": round(float(r), 2)}
                       for (p, w), r in zip(self.cal_points, residual)],
            "frame_width": self.w,
            "frame_height": self.h,
            "flip": self.flip,
            "roi_y": self.roi_y,
            "roi_h": self.roi_h,
            "exposure": self.exposure,
        }
        save_calibration(self.cal_path, data, self.backup_dir)

        mid = int(np.clip(round(np.mean(px)), 0, self.w - 2))
        print(f"[보정] 완료! 기준 선 {len(px)}개, 화면 왼쪽 끝 {nm[0]:.0f}nm ~ 오른쪽 끝 {nm[-1]:.0f}nm, "
              f"초록 근처에서 1픽셀 = {abs(nm[mid + 1] - nm[mid]):.2f}nm")
        if len(px) >= 3:
            # 점 3개에 직선 하나를 맞추면 딱 맞지는 않는다. 어긋난 정도가 곧 '검산 결과'.
            for (p, w), r in zip(self.cal_points, residual):
                print(f"       {w}nm 선: 보정식으로 계산하면 {w + r:.1f}nm (차이 {r:+.1f}nm)")
        else:
            print("       611.6nm(빨강) 선까지 찍으면 검산이 되고 조금 더 정확해집니다.")
        for note in notes:
            print(f"[보정] 주의: {note}")
        print(f"[보정] {self.cal_path} 에 저장했습니다.")
        self.say(f"Calibrated: {nm[0]:.0f}-{nm[-1]:.0f} nm. Saved calibration.json", (0, 255, 0))
        self.cal_points = []

    def save(self):
        camera, _ = self.render()
        info = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "exposure": f"2^{self.exposure} s",
            "roi_y": self.roi_y,
            "roi_h": self.roi_h,
            "averaged_frames": len(self.history) if self.avg_on else 1,
            "flip": self.flip,
            "calibrated": self.coeffs is not None,
            "saturated": self.saturated,
        }
        paths = save_results(self.results_dir, self.spectrum, self.channels, self.nm, camera, info)
        print("[저장] " + ", ".join(str(p.name) for p in paths) + f"  →  {self.results_dir}")
        if self.coeffs is None:
            print("[저장] 아직 보정 전이라 파장(nm) 칸은 비어 있습니다.")
        self.say(f"Saved {paths[0].stem}", (0, 255, 0))
        return paths

    def handle_key(self, key):
        """키 하나 처리. 종료해야 하면 False."""
        if key in KEYS_UP:
            self.move_roi(dy=-ROI_MOVE_STEP)
        elif key in KEYS_DOWN:
            self.move_roi(dy=ROI_MOVE_STEP)
        elif key in KEYS_LEFT:
            self.move_roi(dh=-ROI_SIZE_STEP)
        elif key in KEYS_RIGHT:
            self.move_roi(dh=ROI_SIZE_STEP)
        elif key in KEYS_EXPOSURE_UP:
            self.set_exposure(self.exposure + 1)
        elif key in KEYS_EXPOSURE_DOWN:
            self.set_exposure(self.exposure - 1)
        elif key in KEYS_ENTER:
            if self.calibrating:
                self.finish_calibration()
        elif key == KEY_ESC:
            return False
        elif 0 <= key < 256:
            ch = chr(key).lower()
            if ch == "q":
                return False
            elif ch == "s":
                self.save()
            elif ch == "f":
                self.toggle_flip()
            elif ch == "a":
                self.avg_on = not self.avg_on
                self.history.clear()
                print(f"[평균] {'켬' if self.avg_on else '끔'}")
            elif ch == "c":
                self.start_or_cancel_calibration()
            elif ch == "u":
                self.undo_click()
            elif ch == "p":
                if self.directshow:
                    self.cap.set(cv2.CAP_PROP_SETTINGS, 1)   # Windows 카메라 설정 창
                else:
                    print("[설정] 카메라 설정 창은 Windows에서만 열 수 있습니다.")
            elif ch == "h":
                print_help()
        return True


def print_help():
    print(__doc__.split("[원리 한눈에 보기]")[0].strip())
    print()


def main(argv=None):
    parser = argparse.ArgumentParser(description="웹캠 분광기")
    parser.add_argument("--camera", type=int, default=0, help="카메라 번호 (기본 0)")
    parser.add_argument("--width", type=int, default=1280, help="가로 해상도 (기본 1280)")
    parser.add_argument("--height", type=int, default=720, help="세로 해상도 (기본 720)")
    parser.add_argument("--lines", type=int, default=LINES_PER_MM, help="회절격자 1mm당 줄 수 (기본 1000)")
    parser.add_argument("--demo", action="store_true", help="카메라 없이 가짜 형광등으로 연습")
    args = parser.parse_args(argv)

    if args.demo:
        cap, directshow = DemoCamera(args.width, args.height), False
        print("[데모] 가짜 형광등 빛으로 실행합니다.")
    else:
        cap, directshow = open_camera(args.camera, args.width, args.height)
        if cap is None:
            print(f"[카메라] {args.camera}번 카메라를 열지 못했습니다.")
            print("  - USB를 다시 꽂거나, --camera 1 처럼 다른 번호를 써 보세요.")
            print("  - 카메라 없이 연습하려면: python spectrometer.py --demo")
            return 1

    try:
        app = Spectrometer(cap, directshow, lines_per_mm=args.lines)
    except RuntimeError as e:
        print(f"[카메라] {e}")
        cap.release()
        return 1
    print(f"[카메라] 화면 크기 {app.w} x {app.h}")
    print_help()

    cv2.namedWindow("Camera", cv2.WINDOW_NORMAL)
    cv2.namedWindow("Spectrum", cv2.WINDOW_NORMAL)
    view_w = min(app.w, 960)
    cv2.resizeWindow("Camera", view_w, int(app.h * view_w / app.w))
    cv2.resizeWindow("Spectrum", view_w, int(GRAPH_H * view_w / app.w))

    def on_mouse(event, x, y, flags, param):
        # WINDOW_NORMAL 창은 크기를 줄여 보여도 x가 원래 그림 좌표(=픽셀 번호)로 들어온다.
        if event == cv2.EVENT_LBUTTONDOWN:
            app.on_click(x)

    cv2.setMouseCallback("Spectrum", on_mouse)

    failures = 0
    try:
        while True:
            if app.step():
                failures = 0
            else:
                failures += 1
                if failures > 30:
                    print("[카메라] 사진이 계속 안 들어옵니다. 연결을 확인하세요.")
                    break
                continue
            camera, graph = app.render()
            cv2.imshow("Camera", camera)
            cv2.imshow("Spectrum", graph)
            key = cv2.waitKeyEx(1)
            if key != -1 and not app.handle_key(key):
                break
            # 창의 X 버튼을 눌러도 끝내기
            if (cv2.getWindowProperty("Spectrum", cv2.WND_PROP_VISIBLE) < 1
                    or cv2.getWindowProperty("Camera", cv2.WND_PROP_VISIBLE) < 1):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
