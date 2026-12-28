"""
그래프를 예쁘게 그리는 파일
==========================
두 배 크게 그린 다음 줄여서, 선과 둥근 모서리가 계단처럼 보이지 않게 한다.
글자는 main.py가 위에 따로 쓴다. 색은 모두 (R, G, B)이고 마지막에 BGR로 바꾼다.
"""

import cv2
import numpy as np

import spectrometer as sp

S = 2                                            # 몇 배로 크게 그릴지
TOP_COLOR, BOTTOM_COLOR = (32, 38, 52), (19, 22, 31)   # 배경 (위, 아래)
_cache = {}


def rainbow(nm):
    """파장 → 부드러운 무지개색 (0~255). 눈에 안 보이는 적외선은 은은한 보랏빛 회색."""
    nm = np.asarray(nm, float)
    rgb = sp.wavelength_to_rgb(np.clip(nm, 400, 690)) * 255
    rgb = rgb * 0.80 + 255 * 0.20                                  # 하양을 조금 섞어 눈이 편하게
    k = np.clip((nm - 690) / 50, 0, 1)[..., None]
    return rgb * (1 - k) + np.array([124, 116, 146.0]) * k


def background(w, h):
    """위에서 아래로 살짝 어두워지는 배경. 한 번만 만들어 두고 다시 쓴다."""
    if (w, h) not in _cache:
        t = np.linspace(0, 1, h * S)[:, None, None]
        img = np.array(TOP_COLOR, float) * (1 - t) + np.array(BOTTOM_COLOR, float) * t
        _cache[(w, h)] = np.repeat(img, w * S, axis=1).astype(np.uint8)
    return _cache[(w, h)].copy()


def finish(big):
    small = cv2.resize(big, (big.shape[1] // S, big.shape[0] // S), interpolation=cv2.INTER_AREA)
    return small[:, :, ::-1]


def blend(img, x0, y0, color, alpha):
    """img의 (x0, y0) 자리에 color를 alpha(0~1)만큼 비치게 얹는다."""
    h, w = alpha.shape
    part = img[y0:y0 + h, x0:x0 + w].astype(np.float32)
    a = alpha[:, :, None].astype(np.float32)
    img[y0:y0 + h, x0:x0 + w] = (part * (1 - a) + np.asarray(color, np.float32) * a).astype(np.uint8)


def grid_line(img, x0, x1, y, strength=20):
    y = int(y * S)
    img[y:y + S, int(x0 * S):int(x1 * S)] = np.clip(
        img[y:y + S, int(x0 * S):int(x1 * S)].astype(int) + strength, 0, 255).astype(np.uint8)


def bar(img, x, top, bottom, half, color, bright=False):
    """위가 둥글고, 아래로 갈수록 어두워지는 막대."""
    x0, x1 = int((x - half) * S), int((x + half) * S)
    y0, y1 = int(top * S), int(bottom * S)
    h, w = max(y1 - y0, S), x1 - x0
    y0 = y1 - h
    r = min(w // 2, h, int(7 * S))
    mask = np.zeros((h, w), np.uint8)
    cv2.rectangle(mask, (0, r), (w, h), 255, -1)
    cv2.rectangle(mask, (r, 0), (w - r - 1, h), 255, -1)
    for cx in (r, w - r - 1):
        cv2.circle(mask, (cx, r), r, 255, -1, cv2.LINE_AA)
    t = np.linspace(0, 1, h)[:, None, None] ** 0.9
    c = np.asarray(color, np.float32) * (1.0 - 0.55 * t)
    if bright:
        c = c * 0.75 + 255 * 0.25
    blend(img, x0, y0, np.broadcast_to(c, (h, w, 3)), mask / 255 * 0.96)


def curve(img, xs, ys, bottom, colors=None, line=(255, 255, 255), fill=0.5, glow=0.55, width=2.0, low=0.25):
    """선 아래를 은은하게 채우고, 선 둘레가 살짝 빛나게 그린다."""
    h, w = img.shape[:2]
    pts = np.round(np.stack([xs, ys], 1) * S * 16).astype(np.int32)      # 16분의 1칸까지 정확하게
    b = int(bottom * S)
    if colors is not None and fill > 0:
        mask = np.zeros((h, w), np.uint8)
        end = np.array([[pts[-1, 0], b * 16], [pts[0, 0], b * 16]], np.int32)
        cv2.fillPoly(mask, [np.concatenate([pts, end])], 255, cv2.LINE_AA, shift=4)
        y0 = max(0, int(np.min(ys) * S) - 2)
        fade = np.linspace(1.0, low, max(1, b - y0))[:, None]
        cols = np.stack([np.interp(np.arange(w) / S, xs, colors[:, i]) for i in range(3)], 1)
        blend(img, 0, y0, np.broadcast_to(cols[None], (b - y0, w, 3)), mask[y0:b] / 255 * fade * fill)
    if glow > 0:
        q = 8
        layer = np.zeros((h // q + 1, w // q + 1), np.uint8)
        small = np.round(np.stack([xs, ys], 1) * S / q * 16).astype(np.int32)
        cv2.polylines(layer, [small], False, 255, 1, cv2.LINE_AA, shift=4)
        layer = cv2.GaussianBlur(layer, (0, 0), 1.6)
        soft = cv2.resize(layer, (w, h), interpolation=cv2.INTER_LINEAR)
        tint = np.dstack([cv2.convertScaleAbs(soft, alpha=glow * c / 255) for c in line])
        img[:] = cv2.add(img, tint)
    cv2.polylines(img, [pts], False, line, max(1, int(round(width * S))), cv2.LINE_AA, shift=4)


def dot(img, x, y, color, r=5.0):
    """하얀 테두리 안에 그 파장의 색이 들어 있는 점."""
    c = (int(x * S * 16), int(y * S * 16))
    cv2.circle(img, c, int((r + 1.6) * S * 16), (18, 21, 29), -1, cv2.LINE_AA, shift=4)
    cv2.circle(img, c, int(r * S * 16), (255, 255, 255), -1, cv2.LINE_AA, shift=4)
    cv2.circle(img, c, int((r - 2.0) * S * 16), tuple(int(v) for v in color), -1, cv2.LINE_AA, shift=4)


def strip(img, x0, x1, y, height, colors):
    """가로축에 까는 무지개 띠. colors는 x0~x1을 고르게 나눈 색."""
    a, b, h = int(x0 * S), int(x1 * S), int(height * S)
    c = cv2.resize(colors.astype(np.float32)[None], (b - a, h), interpolation=cv2.INTER_LINEAR)
    mask = np.zeros((h, b - a), np.uint8)
    r = h // 2
    cv2.rectangle(mask, (r, 0), (b - a - r, h), 255, -1)
    for cx in (r, b - a - r - 1):
        cv2.circle(mask, (cx, r), r, 255, -1, cv2.LINE_AA)
    blend(img, a, int(y * S), c, mask / 255 * 0.95)


def shade(img, x0, x1, y0, y1, color=(150, 140, 190), alpha=0.07):
    """한 구역을 살짝 다른 색으로."""
    a = np.full((int((y1 - y0) * S), int((x1 - x0) * S)), alpha)
    blend(img, int(x0 * S), int(y0 * S), color, a)


def bubble(img, x0, y0, x1, y1, color=(248, 250, 255), r=7):
    """말풍선 상자."""
    a, b, c, d, r = (int(v * S) for v in (x0, y0, x1, y1, r))
    cv2.rectangle(img, (a + r, b), (c - r, d), color, -1)
    cv2.rectangle(img, (a, b + r), (c, d - r), color, -1)
    for p in ((a + r, b + r), (c - r, b + r), (a + r, d - r), (c - r, d - r)):
        cv2.circle(img, p, r, color, -1, cv2.LINE_AA)
