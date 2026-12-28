"""
그래프를 읽어서 쉬운 말로 풀어 주는 파일
========================================
센서 18칸의 "모양"만 보고 어떤 빛에 가까운지 짐작한다. 연습 빛의 이름은 몰래 보지 않는다.
짐작이라서 틀릴 수 있다. 그래서 항상 '왜 그렇게 생각했는지'를 같이 보여 준다.
"""

import numpy as np

from sensor import CHANNELS

NAMES = [(425, "보라"), (475, "파랑"), (500, "청록"), (548, "초록"), (575, "연두"), (592, "노랑"),
         (625, "주황"), (720, "빨강"), (2000, "적외선")]
VISIBLE = CHANNELS < 720


def color_name(nm):
    return next(name for limit, name in NAMES if nm < limit)


def color_adjective(nm):
    return {"파랑": "파란색", "노랑": "노란색", "빨강": "빨간색"}.get(color_name(nm), color_name(nm) + "색")


def area(v, part):
    """칸 사이 간격이 달라서, 막대를 그냥 더하지 않고 그래프 아래 넓이를 구한다."""
    x, y = CHANNELS[part], v[part]
    return float(np.sum((y[1:] + y[:-1]) / 2 * np.diff(x)))


def between(v, a, b):
    return float(v[(CHANNELS >= a) & (CHANNELS <= b)].mean())


def explain(values, lines=()):
    """values: 센서 18칸, lines: 웹캠에서 찾은 뾰족한 봉우리들의 파장(nm)

    돌려주는 것: title(무슨 빛), facts(숫자 3개), why(이유), learn(알 수 있는 것)
    """
    v = np.clip(np.asarray(values, float), 0, None)
    if v.max() < 3:
        return {"title": "빛이 거의 없어요", "facts": [], "why": "18칸이 모두 0에 가까워요.",
                "learn": "빛을 켜거나 센서를 빛 쪽으로 돌려 봐요."}
    v = v / v.max()
    top = int(np.argmax(v))
    vis, ir = area(v, VISIBLE), area(v, ~VISIBLE)
    ir_share = ir / (vis + ir)
    vv = v[VISIBLE] / max(v[VISIBLE].max(), 1e-9)
    bumpy = float(np.abs(np.diff(vv, 2)).sum())                 # 막대가 들쭉날쭉할수록 크다
    near = v[max(0, top - 1): top + 2].sum() / v.sum()           # 가장 센 칸 근처에 몰린 정도
    blue, red = between(v, 435, 485), between(v, 610, 680)
    mercury = [w for w in (436, 546) if any(abs(p - w) < 4 for p in lines)]

    if CHANNELS[top] < 720:
        strongest = f"{color_name(CHANNELS[top])} ({CHANNELS[top]:.0f}nm)"
    else:
        strongest = f"적외선 ({CHANNELS[top]:.0f}nm)"
    feel = "푸른 느낌" if blue > 1.3 * red else "붉은 느낌" if red > 1.3 * blue else "고른 느낌"
    if ir_share > 0.95:
        feel = "눈에 안 보임"
    facts = [("가장 센 곳", strongest), ("적외선 비율", f"약 {ir_share * 100:.0f}%"), ("빛의 느낌", feel)]

    if near > 0.72 and ir_share > 0.9:
        title = "적외선 LED나 리모컨"
        why = f"눈에 안 보이는 {CHANNELS[top]:.0f}nm 근처에만 빛이 몰려 있어요."
        learn = "사람 눈에는 안 보이는데 센서는 봤어요. 이게 센서를 같이 쓰는 이유예요."
    elif near > 0.72:
        name = color_adjective(CHANNELS[top])
        title = f"{name} 한 가지 빛"
        why = f"{CHANNELS[top]:.0f}nm 근처에만 막대가 몰려 있어요. 다른 색은 거의 없어요."
        learn = f"색 LED의 빛이거나, {name} 물체에 반사된 빛일 수 있어요. 무엇을 비췄는지 같이 적어 둬요."
    elif len(mercury) == 2 or (bumpy > 3.2 and ir_share < 0.25):
        title = "형광등"
        why = ("웹캠에 436nm와 546nm 뾰족한 선이 있어요. 수은이 내는 색이에요." if len(mercury) == 2 else
               "막대가 높았다 낮았다 들쭉날쭉해요. 정해진 색만 세게 나온다는 뜻이에요.")
        learn = "이 등 안에 수은이 들어 있다는 걸 빛만 보고 알 수 있어요. 깨지면 만지지 말고 어른에게 알려요."
    elif ir_share > 0.55 and between(v, 810, 940) > between(v, 610, 680) > between(v, 435, 485):
        title = "백열등처럼 뜨거워서 나는 빛"
        why = "끊긴 곳 없이 파랑에서 적외선으로 갈수록 계속 세져요."
        learn = f"이 센서가 본 빛의 약 {ir_share * 100:.0f}%가 눈에 안 보이는 적외선이에요. 백열등이 뜨겁고 전기를 많이 쓰는 이유예요."
    elif ir_share < 0.15 and max(v[1], v[2]) > 1.25 * v[3] and v[3] < between(v, 535, 610):
        title = "흰색 LED"
        why = "파랑(460nm)이 솟고, 청록(485nm)이 푹 꺼지고, 초록에서 주황까지 넓은 언덕이 있어요."
        learn = "파란 LED에 노란 형광 물질을 섞어 하얗게 만든 빛이에요. 적외선이 거의 없어서 백열등보다 전기를 아껴요."
    elif 0.25 < ir_share <= 0.6 and blue > 0.45 and bumpy < 2.2:
        title = "햇빛처럼 모든 색이 고른 빛"
        why = "파랑부터 적외선까지 큰 구멍 없이 고르게 있어요."
        learn = "모든 색이 있어서 물체의 진짜 색을 보기 좋은 빛이에요. 해를 직접 겨누지는 마세요."
    else:
        title = None
        why = f"가장 센 곳은 {strongest}이고, 아는 빛의 모양과 딱 맞지 않아요."
        learn = "여러 빛이 섞였거나, 물체에 반사된 빛일 수 있어요. 다른 불을 끄고 다시 재 봐요."
    return {"title": f"'{title}'에 가까워요" if title else "아직 모르는 빛이에요", "facts": facts, "why": why, "learn": learn}
