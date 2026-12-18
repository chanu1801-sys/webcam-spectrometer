"""
카메라 없이 프로그램을 검사하는 파일.

    python test_spectrometer.py

가짜 카메라(DemoCamera)는 "몇 번째 픽셀이 몇 nm인지" 정답을 알고 있다.
그래서 봉우리 찾기, 보정, 좌우 반전, 저장이 맞게 되는지 숫자로 확인할 수 있다.
검사 중에 만든 파일은 임시 폴더에 만들었다가 지운다 (진짜 calibration.json은 건드리지 않음).
"""
import csv
import json
import tempfile
from pathlib import Path

import numpy as np

import spectrometer as sp

ARROW_UP_WINDOWS = 2490368
ARROW_RIGHT_WINDOWS = 2555904


def make_app(tmp, width=1280, height=720):
    cam = sp.DemoCamera(width, height)
    app = sp.Spectrometer(cam, directshow=False,
                          cal_path=tmp / "calibration.json",
                          results_dir=tmp / "results",
                          backup_dir=tmp / "calibration_backup")
    for _ in range(sp.AVG_FRAMES):
        app.step()
    return cam, app


def calibrate(app, cam, lines, click_offset=4):
    """사람이 봉우리에서 조금 빗나가게 클릭했다고 치고 보정한다."""
    app.handle_key(ord("c"))
    for i, wl in enumerate(lines):
        offset = click_offset if i % 2 == 0 else -click_offset
        app.on_click(int(round(cam.pixel_of(wl))) + offset)
    if len(lines) < len(sp.CAL_LINES):
        app.handle_key(13)                    # Enter


def max_error_nm(app, cam, lo=400, hi=700):
    """보정식이 400~700nm 구간에서 정답(가짜 카메라의 true_nm)과 최대 몇 nm 다른가."""
    m = (cam.true_nm >= lo) & (cam.true_nm <= hi)
    return float(np.abs(app.nm - cam.true_nm)[m].max())


def test_peaks_found(tmp):
    cam, app = make_app(tmp)
    peaks = sp.find_peaks(app.spectrum)
    for wl in (435.8, 546.1, 611.6):
        true_px = cam.pixel_of(wl)
        nearest = min(peaks, key=lambda p: abs(p - true_px))
        assert abs(nearest - true_px) < 1.0, (wl, nearest, true_px)
    print(f"  봉우리 {len(peaks)}개 찾음, 435.8/546.1/611.6nm 모두 1픽셀 안")


def test_calibration_3_points(tmp):
    cam, app = make_app(tmp)
    calibrate(app, cam, [435.8, 546.1, 611.6])
    assert app.coeffs is not None and app.cal_npoints == 3
    err = max_error_nm(app, cam)
    assert err < 3.0, err
    data = json.loads((tmp / "calibration.json").read_text(encoding="utf-8"))
    assert data["model"] == "grating_angle_linear" and data["frame_width"] == 1280
    print(f"  기준 선 3개: 400~700nm 최대 오차 {err:.2f}nm")


def test_calibration_2_points(tmp):
    cam, app = make_app(tmp)
    calibrate(app, cam, [435.8, 546.1])
    assert app.cal_npoints == 2
    err = max_error_nm(app, cam)
    assert err < 3.0, err
    print(f"  기준 선 2개: 400~700nm 최대 오차 {err:.2f}nm (목표 ±10nm 이하)")


def test_backup_and_reload(tmp):
    cam, app = make_app(tmp)
    calibrate(app, cam, [435.8, 546.1, 611.6])
    calibrate(app, cam, [435.8, 546.1, 611.6])          # 두 번째 보정 → 예전 것 백업
    backups = list((tmp / "calibration_backup").glob("calibration_*.json"))
    assert len(backups) >= 1, backups
    _, app2 = make_app(tmp)                               # 새로 켜면 보정을 불러온다
    assert app2.coeffs is not None
    assert np.allclose(app2.nm, app.nm)
    _, app3 = make_app(tmp, width=640, height=480)        # 해상도가 다르면 안 쓴다
    assert app3.coeffs is None
    print("  보정 저장 → 백업 → 다시 켤 때 불러오기 OK, 해상도 다르면 무시 OK")


def test_flip_keeps_wavelengths(tmp):
    cam, app = make_app(tmp)
    calibrate(app, cam, [435.8, 546.1, 611.6])
    app.handle_key(ord("f"))
    for _ in range(sp.AVG_FRAMES):
        app.step()
    # 반전 후에는 546.1nm 선이 (w-1-원래 픽셀) 자리에 있다. 거기 nm가 여전히 546.1이어야 한다.
    flipped_px = app.w - 1 - cam.pixel_of(546.1)
    peak = sp.refine_peak(app.spectrum, flipped_px, window=3)
    wl = np.interp(peak, np.arange(app.w), app.nm)
    assert abs(wl - 546.1) < 1.0, wl
    print(f"  좌우 반전 후에도 초록 선 = {wl:.2f}nm")


def test_keys(tmp):
    _, app = make_app(tmp)
    y, h, e = app.roi_y, app.roi_h, app.exposure
    app.handle_key(ARROW_UP_WINDOWS)
    app.handle_key(ARROW_RIGHT_WINDOWS)
    app.handle_key(ord("+"))
    assert (app.roi_y, app.roi_h, app.exposure) == (y - sp.ROI_MOVE_STEP, h + sp.ROI_SIZE_STEP, e + 1)
    for _ in range(20):
        app.handle_key(ord("+"))
    assert app.exposure == sp.EXPOSURE_MAX
    app.step()
    assert app.saturated                                   # 노출을 끝까지 올리면 포화
    assert app.handle_key(ord("q")) is False
    assert app.handle_key(27) is False
    print("  방향키, 노출 키, 포화 표시, 종료 키 OK")


def test_save(tmp):
    cam, app = make_app(tmp)
    csv_path, png_path, cam_path = app.save()              # 보정 전 저장
    calibrate(app, cam, [435.8, 546.1, 611.6])
    import time
    time.sleep(1.1)                                         # 파일 이름(초 단위)이 겹치지 않게
    csv_path, png_path, cam_path = app.save()              # 보정 후 저장
    for p in (csv_path, png_path, cam_path):
        assert p.exists() and p.stat().st_size > 1000, p
    with open(csv_path, encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(line for line in f if not line.startswith("#"))]
    assert rows[0] == ["pixel", "wavelength_nm", "intensity", "red", "green", "blue"]
    assert len(rows) == 1 + app.w
    green = rows[1 + int(round(cam.pixel_of(546.1)))]
    assert abs(float(green[1]) - 546.1) < 2, green
    print(f"  CSV {len(rows) - 1}줄 + 그래프 PNG + 카메라 PNG 저장 OK")


def test_bad_clicks(tmp):
    cam, app = make_app(tmp)
    app.handle_key(ord("c"))
    x = int(cam.pixel_of(546.1))
    app.on_click(x)
    app.on_click(x + 1)                                    # 같은 봉우리를 두 번 클릭
    app.handle_key(13)
    assert app.coeffs is None                              # 보정 거부
    app.handle_key(ord("c"))
    app.handle_key(ord("c"))
    app.on_click(x)
    app.handle_key(ord("u"))                               # 취소
    assert app.cal_points == []
    print("  같은 봉우리 두 번 클릭 거부, 되돌리기(u) OK")


if __name__ == "__main__":
    tests = [test_peaks_found, test_calibration_3_points, test_calibration_2_points,
             test_backup_and_reload, test_flip_keeps_wavelengths, test_keys, test_save,
             test_bad_clicks]
    failed = 0
    for t in tests:
        print(f"[{t.__name__}]")
        with tempfile.TemporaryDirectory() as d:
            try:
                t(Path(d))
            except AssertionError as e:
                failed += 1
                print(f"  실패: {e!r}")
    print()
    print("모두 통과" if failed == 0 else f"{failed}개 실패")
    raise SystemExit(1 if failed else 0)
