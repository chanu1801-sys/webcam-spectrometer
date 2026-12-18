"""
3D 프린팅 웹캠 분광기 본체 (CadQuery)
- 부품 1: body      = 빛 통로(튜브) + 회절격자 슬롯 + 웹캠 거치대 (한 덩어리)
- 부품 2: slit_cap  = 튜브 앞에 끼우는 슬릿 캡 (면도날 2조각을 붙이는 자리)

좌표: 빛은 +X 방향으로 진행. 슬릿은 세로(Z), 스펙트럼은 가로(Y)로 펼쳐짐.
단위: mm
"""
import math
import cadquery as cq

# ---------------- 파라미터 (실측 후 여기만 고치면 됨) ----------------
L = 120.0            # 슬릿 ~ 회절격자 거리
TUBE_OUT = 34.0      # 튜브 바깥 한 변
WALL = 4.0           # 튜브 벽 두께
TUBE_IN = TUBE_OUT - 2 * WALL   # 26

LINES_PER_MM = 1000  # 회절격자
CENTER_NM = 550      # 화면 가운데에 올 파장
THETA = math.degrees(math.asin(CENTER_NM * 1e-6 * LINES_PER_MM))  # ≈33.4°

# 회절격자 슬라이드 (50x50mm)
SLIDE = 50.0
SLIDE_CLEAR = 0.8    # 슬라이드 둘레 여유
SLOT_T = 3.2         # 슬롯 두께(슬라이드 두께 + 여유)

# 웹캠 머리 부분 (LifeCam HD-3000) — 꼭 실측해서 고치기!
CAM_W = 44.5         # 가로 (공식 폭 44.5mm)
CAM_H = 33.0         # 세로 (추정값)
CAM_CLEAR = 0.6      # 둘레 여유
CAM_LENS_DZ = 0.0    # 렌즈 중심이 머리 중심보다 위(+)/아래(-)로 얼마나
CAM_DEPTH = 16.0     # 거치대가 감싸는 깊이
CAM_WALL = 2.5
LENS_WIN_W, LENS_WIN_H = 22.0, 14.0   # 렌즈 앞 창
CAM_DIST = 18.0      # 격자 중심 ~ 웹캠 앞면 거리

# 슬릿 캡
CAP_CLEAR = 0.25
CAP_DEPTH = 12.0
CAP_WALL = 2.5
CAP_PLATE_T = 3.0
CAP_PLATE_H = 54.0
SLIT_WIN_W, SLIT_WIN_H = 3.0, 18.0     # 면도날 뒤 구멍
BLADE_SEAT_W, BLADE_SEAT_H, BLADE_SEAT_D = 26.0, 46.0, 0.6  # 면도날 자리(얕은 홈)

# ---------------- 계산 ----------------
th = math.radians(THETA)
u = (math.cos(th), math.sin(th))          # 카메라 축(평면)
v = (-math.sin(th), math.cos(th))         # 카메라 가로 방향
G = (L, 0.0)                              # 격자 중심
P0 = (G[0] + CAM_DIST * u[0], G[1] + CAM_DIST * u[1])  # 웹캠 앞면 벽 안쪽 면 중심


def pt(s, t):
    """카메라 좌표 (s: 축 방향, t: 가로) -> 월드 XY"""
    return (P0[0] + s * u[0] + t * v[0], P0[1] + s * u[1] + t * v[1])


def cam_box(s0, s1, t_half, z0, z1):
    """카메라 좌표계에서 정렬된 상자"""
    pts = [pt(s0, -t_half), pt(s1, -t_half), pt(s1, t_half), pt(s0, t_half)]
    return (cq.Workplane("XY").workplane(offset=z0)
            .polyline(pts).close().extrude(z1 - z0))


def poly_prism(pts, z0, z1):
    return (cq.Workplane("XY").workplane(offset=z0)
            .polyline(pts).close().extrude(z1 - z0))


def box(x0, x1, y0, y1, z0, z1):
    return (cq.Workplane("XY")
            .box(x1 - x0, y1 - y0, z1 - z0, centered=False)
            .translate((x0, y0, z0)))


half_in = TUBE_IN / 2
half_out = TUBE_OUT / 2
slot_half = SLIDE / 2 + SLIDE_CLEAR
gb_half_y = slot_half + 3.0
gb_bottom = -(slot_half + 3.0)
gb_top = slot_half + 2.0

# 격자 뒤 어두운 방(위에서 본 사다리꼴): 격자 창 -> 렌즈 창
win_half = 15.0
chamber = [(L - 0.5, -half_in), pt(0, -win_half), pt(0, win_half), (L - 0.5, half_in)]


def offset_poly(pts, d):
    """볼록 다각형을 d만큼 바깥으로 키우기 (간단 버전)"""
    import shapely.geometry as sg
    poly = sg.Polygon(pts).buffer(d, join_style=2)
    return list(poly.exterior.coords)[:-1]


# ---------------- 본체 ----------------
cam_s0, cam_s1 = 0.0, CAM_WALL + CAM_DEPTH
cam_t_half_out = CAM_W / 2 + CAM_CLEAR + CAM_WALL
cam_z_c = -CAM_LENS_DZ
cam_z_half_out = CAM_H / 2 + CAM_CLEAR + CAM_WALL

body = box(0, L, -half_out, half_out, -half_out, half_out)                # 튜브
body = body.union(box(L - 5, L + 5, -gb_half_y, gb_half_y, gb_bottom, gb_top))  # 격자 블록
body = body.union(poly_prism(offset_poly(chamber, 3.0), -half_in - 3, half_in + 3))  # 어두운 방
body = body.union(cam_box(cam_s0, cam_s1, cam_t_half_out,
                          cam_z_c - cam_z_half_out, cam_z_c + cam_z_half_out))   # 웹캠 거치대
# 받침 다리 (바닥 높이를 격자 블록과 맞춤)
for x0 in (8.0, L - 30.0):
    body = body.union(box(x0, x0 + 14, -half_out, half_out, gb_bottom, -half_out + 0.01))

# 고무줄 걸이 (거치대 양옆, 뒤쪽)
for sgn in (-1, 1):
    hook_c = pt(cam_s1 - 4, sgn * (cam_t_half_out + 2.0))
    # 세로 기둥 + 위쪽 머리(고무줄이 빠지지 않게)
    post = (cq.Workplane("XY").workplane(offset=cam_z_c - 8)
            .center(*hook_c).circle(2.5).extrude(16))
    cap_top = (cq.Workplane("XY").workplane(offset=cam_z_c + 8)
               .center(*hook_c).circle(4.0).extrude(2))
    cap_bot = (cq.Workplane("XY").workplane(offset=cam_z_c - 10)
               .center(*hook_c).circle(4.0).extrude(2))
    body = body.union(post).union(cap_top).union(cap_bot)

# --- 빼기 ---
body = body.cut(box(-1, L + 0.01, -half_in, half_in, -half_in, half_in))          # 튜브 속
body = body.cut(poly_prism(chamber, -half_in, half_in))                          # 어두운 방
body = body.cut(box(L - SLOT_T / 2, L + SLOT_T / 2, -slot_half, slot_half,
                    -slot_half, gb_top + 1))                                     # 격자 슬롯 (위에서 꽂기)
# 웹캠 포켓 (뒤로 열림)
body = body.cut(cam_box(CAM_WALL, cam_s1 + 1, CAM_W / 2 + CAM_CLEAR,
                        cam_z_c - CAM_H / 2 - CAM_CLEAR, cam_z_c + CAM_H / 2 + CAM_CLEAR))
# 렌즈 창
body = body.cut(cam_box(-0.5, CAM_WALL + 0.5, LENS_WIN_W / 2,
                        -LENS_WIN_H / 2, LENS_WIN_H / 2))
# 웹캠 목(받침 연결부) 빠지는 홈 — 포켓 아래쪽 뒤편
body = body.cut(cam_box(CAM_WALL + 6, cam_s1 + 1, 12,
                        cam_z_c - cam_z_half_out - 1, cam_z_c - CAM_H / 2))

# ---------------- 슬릿 캡 ----------------
cap_in = TUBE_OUT + 2 * CAP_CLEAR
cap_out = cap_in + 2 * CAP_WALL
cap = (cq.Workplane("YZ").rect(cap_out, CAP_PLATE_H).extrude(CAP_PLATE_T))      # 앞판 (x: 0~3)
sleeve = (cq.Workplane("YZ").workplane(offset=CAP_PLATE_T)
          .rect(cap_out, cap_out).extrude(CAP_DEPTH)
          .cut(cq.Workplane("YZ").workplane(offset=CAP_PLATE_T)
               .rect(cap_in, cap_in).extrude(CAP_DEPTH)))
cap = cap.union(sleeve)
cap = cap.cut(cq.Workplane("YZ").workplane(offset=-1).rect(SLIT_WIN_W, SLIT_WIN_H).extrude(CAP_PLATE_T + 2))
cap = cap.cut(cq.Workplane("YZ").workplane(offset=-0.01).rect(BLADE_SEAT_W, BLADE_SEAT_H).extrude(BLADE_SEAT_D))

if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    print(f"THETA = {THETA:.1f} deg")
    cq.exporters.export(body, f"{out}/spectrometer_body.step")
    cq.exporters.export(body, f"{out}/spectrometer_body.stl", tolerance=0.05, angularTolerance=0.1)
    cq.exporters.export(cap, f"{out}/slit_cap.step")
    cq.exporters.export(cap, f"{out}/slit_cap.stl", tolerance=0.05, angularTolerance=0.1)
    asm = body.union(cap.translate((-CAP_PLATE_T - CAP_DEPTH + 10, 0, 0)))
    cq.exporters.export(asm, f"{out}/assembly_preview.stl", tolerance=0.1, angularTolerance=0.2)
    bb = body.val().BoundingBox()
    print("body bbox", round(bb.xlen, 1), round(bb.ylen, 1), round(bb.zlen, 1))
    bb = cap.val().BoundingBox()
    print("cap bbox", round(bb.xlen, 1), round(bb.ylen, 1), round(bb.zlen, 1))
