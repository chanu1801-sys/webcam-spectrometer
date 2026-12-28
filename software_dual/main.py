"""
웹캠 + AS7265x 센서 분광기
=========================
실행:  python main.py      (같은 폴더의 파일들과 fonts 폴더가 모두 있어야 해요)

웹캠  = 어떤 색인지 촘촘하게 본다 (가로 눈금)
센서  = 얼마나 센지 믿을 만하게 잰다 (세로 눈금) + 적외선

파일 안내
  main.py          이 창 (버튼, 그림)
  sensor.py        센서 읽기, 웹캠과 센서 비교 계산
  plot.py          그래프 예쁘게 그리기
  explain.py       그래프를 보고 무슨 빛인지, 무엇을 알 수 있는지 설명
  spectrometer.py  웹캠 스펙트럼 읽기, 파장 보정
  as7265x_reader/  아두이노에 넣는 코드
"""

import csv
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk

HERE = Path(__file__).resolve().parent


def load_fonts():
    """fonts 폴더의 글꼴(Pretendard)을 이 프로그램에서만 쓰게 한다. 컴퓨터에 설치하지 않는다."""
    if sys.platform.startswith("win"):
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)      # 글자가 흐릿해지지 않게
        except Exception:
            pass
        for f in (HERE / "fonts").glob("*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, 0)


load_fonts()
try:
    import cv2
    import numpy as np
    import explain as ex
    import plot
    import sensor as sn
    import spectrometer as sp
    import serial  # noqa: F401  (pyserial)
except ImportError as e:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("준비가 덜 됐어요",
                         f"불러오지 못한 것: {e.name}\n\n1) 압축을 푼 폴더에서 실행했는지 보세요.\n"
                         "2) 검은 창에서  pip install -r requirements.txt  를 실행하세요.")
    sys.exit(1)

BG, PANEL, FIELD, LINE = "#15181f", "#1f242e", "#11141a", "#39414f"
FG, DIM = "#f4f6fa", "#a9b3c3"
GREEN, RED, YELLOW, BLUE = "#4ade80", "#ff7b7b", "#ffd24a", "#3b82f6"
BUTTON = "#363e4d"
CAL_NAMES = ["파랑", "초록", "주황빛 빨강"]
GAINS = ["1배", "3.7배", "16배", "64배"]
NM_MIN, NM_MAX = 380, 960                     # '함께 보기' 그래프의 가로 범위


class LogWriter:
    """프로그램이 print 한 안내를 창 안의 기록 칸에도 보여 준다."""

    def __init__(self, widget, original):
        self.widget, self.original = widget, original

    def write(self, text):
        if self.original:
            try:
                self.original.write(text)
            except UnicodeError:
                pass
        text = text.replace("Spectrum 창", "아래 그래프").replace("없으면 Enter", "없으면 [끝내기]")
        try:
            self.widget.configure(state="normal")
            self.widget.insert("end", text)
            self.widget.see("end")
            self.widget.configure(state="disabled")
        except tk.TclError:
            pass

    def flush(self):
        if self.original:
            self.original.flush()


class App:
    def __init__(self, root):
        self.root = root
        root.title("웹캠 + 센서 분광기")
        root.configure(bg=BG)
        root.resizable(False, False)
        self.k = max(1.0, root.winfo_fpixels("1i") / 96)       # 화면 확대 비율 (125%면 1.25)

        names = set(tkfont.families())
        fam = next((n for n in ("Pretendard", "Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR") if n in names),
                   "TkDefaultFont")
        self.f_title, self.f_big = (fam, 15, "bold"), (fam, 12, "bold")
        self.f_bold, self.f, self.f_small = (fam, 11, "bold"), (fam, 11), (fam, 10)
        self.f_axis, self.f_axis_b = (fam, 9), (fam, 10, "bold")
        self.tip_font = tkfont.Font(font=self.f_bold)
        root.option_add("*TCombobox*Listbox.font", self.f)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=FIELD, background=BUTTON, foreground=FG, arrowcolor=FG,
                        bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)],
                  selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)])

        # 창이 화면 밖으로 나가지 않게 그림 크기를 정한다
        self.gh = self.px(210)
        room = min(root.winfo_screenheight() - self.gh - self.px(225), self.px(500))
        self.vw = int(np.clip(min(room * 16 / 9, root.winfo_screenwidth() - self.px(390)), self.px(480), self.px(900)))
        self.vh = self.vw * 9 // 16

        self.spec, self.sensor = None, None
        self.cam_demo, self.sen_demo = True, True
        self.matches = {}                       # {연습인지: (파장들, 곱할 수들)}
        self.page, self.fail_count, self.mouse_x, self.updating = 0, 0, None, False
        self.light_name = sn.LIGHTS[0]
        self.compare, self.shown, self.legend_x = None, None, None
        self._build()
        self.stdout = sys.stdout
        sys.stdout = LogWriter(self.log, sys.stdout)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.load_match()
        self.connect_camera(True)
        self.connect_sensor(True)
        self.show_page(0)
        self.loop()

    def px(self, n):
        return int(round(n * self.k))

    # ================================================================ 화면 만들기
    def _button(self, parent, text, command, color=BUTTON, width=None):
        b = tk.Button(parent, text=text, command=command, font=self.f_bold, bg=color, fg=FG, relief="flat", bd=0,
                      activebackground=color, activeforeground=FG, disabledforeground="#737d8c",
                      highlightthickness=0, padx=self.px(8), pady=self.px(5), cursor="hand2")
        if width:
            b.configure(width=width)
        return b

    def _section(self, parent, title):
        tk.Label(parent, text=title, font=self.f_big, bg=PANEL, fg=YELLOW, anchor="w"
                 ).pack(fill="x", pady=(self.px(9), self.px(3)))
        box = tk.Frame(parent, bg=PANEL)
        box.pack(fill="x")
        return box

    def _row(self, parent, label, width=7):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", pady=self.px(2))
        tk.Label(row, text=label, font=self.f, bg=PANEL, fg=FG, width=width, anchor="w").pack(side="left")
        return row

    def _combo(self, parent, values, width, command=None):
        c = ttk.Combobox(parent, values=values, width=width, state="readonly", font=self.f)
        if values:
            c.set(values[0])
        if command:
            c.bind("<<ComboboxSelected>>", lambda e: command())
        return c

    def _slider(self, parent, label, lo, hi, command):
        row = self._row(parent, label)
        value = tk.Label(row, text="", font=self.f_small, bg=PANEL, fg=DIM, width=8, anchor="e")
        value.pack(side="right")
        s = tk.Scale(row, from_=lo, to=hi, orient="horizontal", showvalue=False, bg="#5b6678", bd=0,
                     troughcolor=FIELD, highlightthickness=0, sliderrelief="flat", width=self.px(15),
                     command=lambda v: None if self.updating else command(int(float(v))))
        s.pack(side="left", fill="x", expand=True)
        return s, value

    def _build(self):
        p = self.px
        left = tk.Frame(self.root, bg=BG)
        left.pack(side="left", padx=(p(14), p(8)), pady=p(10), anchor="n")

        # --- 위쪽 화면 고르기 단추
        top = tk.Frame(left, bg=BG)
        top.pack(fill="x", pady=(0, p(6)))
        self.tabs = []
        for i, text in enumerate(("1. 웹캠 맞추기", "2. 결과 보기")):
            b = self._button(top, text, lambda i=i: self.show_page(i))
            b.configure(font=self.f_big, padx=p(14))
            b.pack(side="left", padx=(0, p(6)))
            self.tabs.append(b)
        self.status = tk.Label(top, text="", font=self.f_small, bg=BG, fg=DIM, anchor="e")
        self.status.pack(side="right")

        self.guide = tk.Label(left, text="", font=self.f_big, bg=BG, fg=FG, anchor="w", justify="left")
        self.guide.pack(fill="x", pady=(0, p(5)))

        # --- 화면 1: 카메라 + 웹캠 그래프
        body = tk.Frame(left, bg=BG, width=self.vw, height=self.vh + p(6) + self.gh)
        body.pack()
        body.pack_propagate(False)
        self.page1 = tk.Frame(body, bg=BG)
        self.cam_view = tk.Canvas(self.page1, width=self.vw, height=self.vh, bg="black", highlightthickness=0,
                                  cursor="sb_v_double_arrow")
        self.cam_view.pack(pady=(0, p(6)))
        self.cam_img = self.cam_view.create_image(0, 0, anchor="nw")
        for ev in ("<Button-1>", "<B1-Motion>"):
            self.cam_view.bind(ev, self.on_camera_drag)
        self.graph = tk.Canvas(self.page1, width=self.vw, height=self.gh, bg="#13161f", highlightthickness=0,
                               cursor="crosshair")
        self.graph.pack()
        self.graph_img = self.graph.create_image(0, 0, anchor="nw")
        self.graph.bind("<Button-1>", self.on_graph_click)

        # --- 화면 2: 웹캠과 센서를 한 그래프에
        self.page2 = tk.Frame(body, bg=BG)
        card_h = p(196)
        self.both_h = self.vh + p(6) + self.gh - card_h - p(6)
        self.both = tk.Canvas(self.page2, width=self.vw, height=self.both_h, bg="#13161f", highlightthickness=0,
                              cursor="crosshair")
        self.both.pack()
        self._build_card(self.page2, card_h)
        self.both_img = self.both.create_image(0, 0, anchor="nw")
        for c in (self.graph, self.both):
            c.bind("<Motion>", lambda e: setattr(self, "mouse_x", e.x))
            c.bind("<Leave>", lambda e: setattr(self, "mouse_x", None))
        self.hover = tk.Label(left, text="", font=self.f, bg=BG, fg=DIM, anchor="w")
        self.hover.pack(fill="x", pady=(p(5), 0))

        # --- 오른쪽 조작판
        outer = tk.Frame(self.root, bg=PANEL, width=p(335))
        outer.pack(side="right", fill="y", padx=(0, p(12)), pady=p(10))
        outer.pack_propagate(False)
        panel = tk.Frame(outer, bg=PANEL)
        panel.pack(fill="both", expand=True, padx=p(14), pady=(0, p(10)))

        box = self._section(panel, "연결")
        row = self._row(box, "웹캠", 5)
        self.b_cam_demo = self._button(row, "연습", lambda: self.connect_camera(True))
        self.b_cam_demo.pack(side="left", padx=(0, p(4)))
        self.b_cam = self._button(row, "연결", lambda: self.connect_camera(False))
        self.b_cam.pack(side="left", padx=(0, p(6)))
        self.cam_no = self._combo(row, ["0번", "1번", "2번", "3번"], 4)
        self.cam_no.pack(side="left", fill="x", expand=True)
        row = self._row(box, "센서", 5)
        self.b_sen_demo = self._button(row, "연습", lambda: self.connect_sensor(True))
        self.b_sen_demo.pack(side="left", padx=(0, p(4)))
        self.b_sen = self._button(row, "연결", lambda: self.connect_sensor(False))
        self.b_sen.pack(side="left", padx=(0, p(6)))
        self.port = self._combo(row, [], 4)
        self.port.set("포트 고르기")
        self.port.configure(postcommand=self.refresh_ports)
        self.port.pack(side="left", fill="x", expand=True)
        self.light_row = self._row(box, "연습 빛", 5)
        self.light = self._combo(self.light_row, sn.LIGHTS, 8, self.change_light)
        self.light.pack(side="left", fill="x", expand=True)

        self.controls = tk.Frame(panel, bg=PANEL)
        self.controls.pack(fill="x")
        c1 = self.controls1 = tk.Frame(self.controls, bg=PANEL)
        box = self._section(c1, "화면 맞추기")
        self.s_exp, self.v_exp = self._slider(box, "밝기", sp.EXPOSURE_MIN, sp.EXPOSURE_MAX, self.set_exposure)
        self.s_y, self.v_y = self._slider(box, "띠 위치", 0, 719, lambda v: self.set_band(y=v))
        self.s_h, self.v_h = self._slider(box, "띠 두께", 2, 200, lambda v: self.set_band(h=v))
        self.flip_var = tk.BooleanVar()
        tk.Checkbutton(box, text="좌우 반전", variable=self.flip_var, command=self.set_flip, font=self.f, bg=PANEL,
                       fg=FG, selectcolor=FIELD, activebackground=PANEL, activeforeground=FG, bd=0,
                       highlightthickness=0).pack(anchor="w")
        box = self._section(c1, "색 눈금 맞추기 (형광등으로)")
        self.b_cal = self._button(box, "보정 시작", self.toggle_cal)
        self.b_cal.pack(side="left", expand=True, fill="x", padx=(0, p(4)))
        self.b_undo = self._button(box, "되돌리기", lambda: self.spec.undo_click())
        self.b_undo.pack(side="left", expand=True, fill="x", padx=(0, p(4)))
        self.b_fin = self._button(box, "끝내기", self.finish)
        self.b_fin.pack(side="left", expand=True, fill="x")

        c2 = self.controls2 = tk.Frame(self.controls, bg=PANEL)
        box = self._section(c2, "센서 설정")
        row = self._row(box, "감도", 5)
        self.gain = self._combo(row, GAINS, 6, self.set_gain)
        self.gain.set(GAINS[2])
        self.gain.pack(side="left")
        self.led_var = tk.BooleanVar()
        self.led_box = tk.Checkbutton(row, text="센서 LED 켜기", variable=self.led_var, command=self.set_led,
                                      font=self.f, bg=PANEL, fg=FG, selectcolor=FIELD, activebackground=PANEL,
                                      activeforeground=FG, disabledforeground="#737d8c", bd=0, highlightthickness=0)
        self.led_box.pack(side="left", padx=(p(10), 0))
        box = self._section(c2, "세기 눈금 맞추기 (백열등으로)")
        self.b_match = self._button(box, "센서에 맞추기", self.do_match)
        self.b_match.pack(side="left", expand=True, fill="x", padx=(0, p(4)))
        self.b_unmatch = self._button(box, "지우기", self.clear_match)
        self.b_unmatch.pack(side="left", expand=True, fill="x")
        self.match_text = tk.Label(c2, text="", font=self.f, bg=PANEL, fg=FG, anchor="w", justify="left")
        self.match_text.pack(fill="x", pady=(p(5), 0))

        box = self._section(panel, "저장")
        self._button(box, "지금 결과 저장", self.save, BLUE).pack(side="left", expand=True, fill="x", padx=(0, p(4)))
        self._button(box, "폴더 열기", self.open_folder).pack(side="left", expand=True, fill="x")

        tk.Label(panel, text="기록", font=self.f_big, bg=PANEL, fg=YELLOW, anchor="w"
                 ).pack(fill="x", pady=(p(9), p(3)))
        self.log = tk.Text(panel, font=self.f_small, bg=FIELD, fg="#d5dbe6", wrap="char", bd=0, height=3,
                           highlightthickness=0, padx=p(8), pady=p(6), spacing1=p(2), state="disabled")
        self.log.pack(fill="both", expand=True)

    def _build_card(self, parent, height):
        """그래프 아래 설명 칸: 무슨 빛인지, 왜 그런지, 무엇을 알 수 있는지."""
        p = self.px
        card = tk.Frame(parent, bg=PANEL, width=self.vw, height=height)
        card.pack(pady=(p(6), 0))
        card.pack_propagate(False)
        head = tk.Frame(card, bg=PANEL)
        head.pack(fill="x", padx=p(14), pady=(p(8), p(4)))
        tk.Label(head, text="이 빛은", font=self.f, bg=PANEL, fg=DIM).pack(side="left", padx=(0, p(6)))
        self.x_title = tk.Label(head, text="", font=self.f_title, bg=PANEL, fg=YELLOW, anchor="w")
        self.x_title.pack(side="left")
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=p(14))
        self.x_facts = []
        for i in range(3):
            box = tk.Frame(row, bg=FIELD)
            box.grid(row=0, column=i, sticky="ew", padx=(0, p(6) if i < 2 else 0))
            row.columnconfigure(i, weight=1, uniform="fact")
            name = tk.Label(box, text="", font=self.f_axis, bg=FIELD, fg=DIM)
            name.pack(pady=(p(3), 0))
            value = tk.Label(box, text="", font=self.f_bold, bg=FIELD, fg=FG)
            value.pack(pady=(0, p(3)))
            self.x_facts.append((name, value))
        self.x_lines = []
        for title in ("왜?", "알 수 있는 것"):
            line = tk.Frame(card, bg=PANEL)
            line.pack(fill="x", padx=p(14), pady=(p(5), 0))
            tk.Label(line, text=title, font=self.f_bold, bg=PANEL, fg=GREEN, width=10, anchor="nw"
                     ).pack(side="left", anchor="n")
            text = tk.Label(line, text="", font=self.f, bg=PANEL, fg=FG, justify="left", anchor="nw",
                            wraplength=self.vw - p(135))
            text.pack(side="left", anchor="n")
            self.x_lines.append(text)
        self.explained, self.smooth, self.next_explain = None, None, 0.0

    def explain_now(self, values):
        """센서 값으로 무슨 빛인지 설명을 만든다. 값이 없으면 None."""
        if values is None:
            return None
        lines = []
        if self.compare:
            s = self.spec
            lines = [float(np.interp(q, np.arange(s.w), s.nm)) for q in sp.find_peaks(s.spectrum)]
        return ex.explain(values, lines)

    def draw_card(self, values):
        now = time.time()
        if values is None:
            self.smooth = None
        else:                                                   # 글자가 깜빡이지 않게 값을 부드럽게 만든다
            self.smooth = values if self.smooth is None else 0.7 * self.smooth + 0.3 * values
        if now < self.next_explain:
            return
        self.next_explain = now + 0.6
        d = self.explained = self.explain_now(self.smooth)
        if d is None:
            d = {"title": "센서를 연결하면 알 수 있어요", "facts": [], "why": self.sensor.problem, "learn": ""}
        elif self.sensor.saturated:
            d = dict(d, why="지금은 너무 밝아서 틀릴 수 있어요! 감도를 낮추고 다시 봐요.")
        self.x_title.configure(text=d["title"])
        for i, (name, value) in enumerate(self.x_facts):
            a, b = d["facts"][i] if i < len(d["facts"]) else ("", "-")
            name.configure(text=a)
            value.configure(text=b)
        self.x_lines[0].configure(text=d["why"])
        self.x_lines[1].configure(text=d["learn"])

    def show_page(self, i):
        self.page = i
        for page, controls in ((self.page1, self.controls1), (self.page2, self.controls2)):
            page.pack_forget()
            controls.pack_forget()
        (self.page1, self.page2)[i].pack()
        (self.controls1, self.controls2)[i].pack(fill="x")
        for n, b in enumerate(self.tabs):
            b.configure(bg=BLUE if n == i else BUTTON, activebackground=BLUE if n == i else BUTTON)

    # ================================================================ 연결
    def connect_camera(self, demo):
        self.guide.configure(text="카메라를 여는 중이에요...", fg=FG)
        self.root.update_idletasks()
        number = int(self.cam_no.get()[0])
        if not demo and self.spec is not None and not self.cam_demo:
            self.spec.cap.release()             # 같은 웹캠을 다시 열 수 있게 먼저 놓아 준다
            self.spec = None
        cap, directshow = (sn.LightDemo(), False) if demo else sp.open_camera(number, 1280, 720)
        tail = "_demo" if demo else ""
        try:
            if cap is None:
                raise RuntimeError(f"{number}번 카메라를 열지 못했어요.")
            spec = sp.Spectrometer(cap, directshow, cal_path=HERE / f"calibration{tail}.json",
                                   results_dir=HERE / f"results{tail}", backup_dir=HERE / f"calibration_backup{tail}")
        except RuntimeError as e:
            if cap is not None:
                cap.release()
            messagebox.showwarning("웹캠 연결 실패", f"{e}\n\n- USB를 다시 꽂아 보세요.\n"
                                   "- 웹캠을 쓰는 다른 프로그램을 끄세요.\n- 번호를 1번이나 2번으로 바꿔 보세요.")
            if self.spec is None:
                self.connect_camera(True)
            return
        if self.spec is not None:
            self.spec.cap.release()
        self.spec, self.cam_demo, self.fail_count = spec, demo, 0
        if demo:
            cap.set_light(self.light_name)
        print("[웹캠] 연습용 가짜 웹캠이에요." if demo else f"[웹캠] {number}번 연결됨 ({spec.w}x{spec.h})")
        self.updating = True
        self.s_y.configure(to=spec.h - 1)
        self.s_exp.set(spec.exposure)
        self.s_y.set(spec.roi_y)
        self.s_h.set(spec.roi_h)
        self.root.update_idletasks()
        self.updating = False
        self.flip_var.set(spec.flip)
        self._paint_sources()

    def refresh_ports(self):
        self.ports = sn.list_ports()
        self.port.configure(values=[f"{name}  {desc}" for name, desc in self.ports])

    def connect_sensor(self, demo):
        if demo:
            new = sn.DemoSensor()
            new.set_light(self.light_name)
        else:
            chosen = self.port.get().split("  ")[0]
            if not chosen or chosen == "포트 고르기":
                self.refresh_ports()
                usb = [n for n, d in self.ports if "bluetooth" not in d.lower()]
                if len(usb) != 1:
                    messagebox.showinfo("포트를 골라요", "보드를 USB로 꽂은 다음, 연결 단추 옆 칸에서\n"
                                        "포트(COM3 같은 이름)를 고르고 다시 눌러요." if usb else
                                        "꽂혀 있는 보드가 안 보여요.\nUSB 선을 꽂고 다시 눌러 보세요.")
                    return
                chosen = usb[0]
                self.port.set(chosen)
            if self.sensor is not None and not self.sen_demo:
                self.sensor.close()
            try:
                new = sn.SerialSensor(chosen)
            except Exception as e:
                messagebox.showwarning("센서 연결 실패", f"{chosen} 포트를 열지 못했어요.\n\n"
                                       f"- 아두이노의 시리얼 모니터를 닫아 주세요.\n- USB를 다시 꽂아 보세요.\n\n({e})")
                if not self.sen_demo:
                    self.connect_sensor(True)
                return
        if self.sensor is not None:
            self.sensor.close()
        self.sensor, self.sen_demo = new, demo
        self.led_var.set(False)
        self.gain.set(GAINS[2])
        print("[센서] 연습용 가짜 센서예요." if demo else f"[센서] {chosen} 연결. 첫 값까지 몇 초 걸려요.")
        self._paint_sources()

    def _paint_sources(self):
        for demo, a, b in ((self.cam_demo, self.b_cam_demo, self.b_cam), (self.sen_demo, self.b_sen_demo, self.b_sen)):
            for button, on in ((a, demo), (b, not demo)):
                button.configure(bg=BLUE if on else BUTTON, activebackground=BLUE if on else BUTTON)
        self.light.configure(state="readonly" if self.cam_demo or self.sen_demo else "disabled")
        self.led_box.configure(state="disabled" if self.sen_demo else "normal")

    def change_light(self):
        self.light_name = self.light.get()
        self.light.selection_clear()
        if self.cam_demo:
            self.spec.cap.set_light(self.light_name)
            self.spec.history.clear()
        if self.sen_demo:
            self.sensor.set_light(self.light_name)
        self.smooth, self.next_explain = None, time.time() + 0.3

    # ================================================================ 버튼이 하는 일
    def set_exposure(self, v):
        if self.spec and v != self.spec.exposure:
            self.spec.set_exposure(v)

    def set_band(self, y=None, h=None):
        s = self.spec
        if s:
            s.move_roi(dy=0 if y is None else y - s.roi_y, dh=0 if h is None else h - s.roi_h)

    def on_camera_drag(self, e):
        self.set_band(y=int(np.clip(e.y / self.vh * self.spec.h, 0, self.spec.h - 1)))
        self.updating = True
        self.s_y.set(self.spec.roi_y)
        self.root.update_idletasks()
        self.updating = False

    def set_flip(self):
        if self.spec.flip != self.flip_var.get():
            self.spec.toggle_flip()

    def set_gain(self):
        self.gain.selection_clear()
        self.sensor.send(f"GAIN{GAINS.index(self.gain.get())}")

    def set_led(self):
        self.sensor.send("LED1" if self.led_var.get() else "LED0")

    def toggle_cal(self):
        if self.cam_demo and not self.spec.calibrating and self.light_name != "형광등":
            messagebox.showinfo("형광등이 필요해요", "뾰족한 색 선이 있는 형광등으로 맞춰야 해요.\n연습 빛을 '형광등'으로 바꿔 주세요.")
            return
        self.spec.start_or_cancel_calibration()

    def on_graph_click(self, e):
        s = self.spec
        if s.calibrating:
            s.on_click(int(np.clip(e.x / self.vw * s.w, 0, s.w - 1)))
            self.after_cal()

    def finish(self):
        if self.spec.calibrating:
            self.spec.finish_calibration()
            self.after_cal()

    def after_cal(self):
        s = self.spec
        if s.calibrating:
            if not s.cal_points:
                messagebox.showwarning("다시 해 봐요", "같은 봉우리를 두 번 누른 것 같아요.\n파랑부터 다시 눌러 주세요.")
            return
        pts = json.loads(s.cal_path.read_text(encoding="utf-8"))["points"]
        worst = max(abs(q["fit_error_nm"]) for q in pts)
        if len(pts) < 3:
            text = "다 됐어요! 주황빛 빨강까지 3개를 누르면 맞는지 검산도 할 수 있어요."
        elif worst <= 4:
            text = f"다 됐어요! 가장 많이 어긋난 점이 {worst:.1f}nm예요. 잘 맞아요."
        else:
            text = f"가장 많이 어긋난 점이 {worst:.1f}nm예요.\n다른 봉우리를 눌렀을 수 있으니 다시 해 보세요."
        messagebox.showinfo("색 눈금 보정 결과", text + "\n\n이제 '2. 결과 보기'로 가 봐요.")

    # ---- 세기 눈금: 센서를 기준으로 웹캠의 높이를 고친다
    def match_file(self, demo):
        return HERE / f"intensity_match{'_demo' if demo else ''}.json"

    def load_match(self):
        for demo in (True, False):
            try:
                d = json.loads(self.match_file(demo).read_text(encoding="utf-8"))
                self.matches[demo] = (np.array(d["nm"], float), np.array(d["factor"], float))
            except (OSError, ValueError, KeyError):
                pass

    def do_match(self):
        if self.compare is None:
            messagebox.showinfo("아직 못 해요", self.why_no_compare())
            return
        if self.spec.saturated or self.sensor.saturated:
            messagebox.showinfo("너무 밝아요", "꼭대기가 잘린 값으로는 맞출 수 없어요.\n밝기나 감도를 낮춘 다음 다시 해요.")
            return
        if self.cam_demo and self.light_name != "백열등":
            messagebox.showinfo("백열등이 좋아요", "모든 색이 골고루 나오는 빛으로 맞춰야 정확해요.\n연습 빛을 '백열등'으로 바꿔 주세요.")
            return
        try:
            nm, factor = sn.fit_height(sn.to_18(self.spec.nm, sn.webcam_light(self.spec.channels)), self.sensor.read())
        except ValueError as e:
            messagebox.showinfo("다시 해 봐요", f"{e}\n둘이 같은 빛을 보고 있는지, 빛이 충분한지 확인해요.")
            return
        self.matches[self.cam_demo] = (nm, factor)
        self.match_file(self.cam_demo).write_text(json.dumps(
            {"created": datetime.now().isoformat(timespec="seconds"), "nm": nm.tolist(),
             "factor": [round(float(v), 4) for v in factor]}, indent=2), encoding="utf-8")
        print("[세기] 센서에 맞췄어요. 곱할 수: " + ", ".join(f"{a:.0f}nm x{b:.2f}" for a, b in zip(nm, factor)))

    def clear_match(self):
        if self.matches.pop(self.cam_demo, None) is not None:
            self.match_file(self.cam_demo).unlink(missing_ok=True)
            print("[세기] 맞춘 것을 지웠어요.")

    def why_no_compare(self):
        if self.cam_demo != self.sen_demo:
            return "하나는 연습용, 하나는 진짜라서 비교할 수 없어요.\n둘 다 연습 또는 둘 다 진짜로 연결해요."
        if self.spec.coeffs is None:
            return "웹캠 색 눈금이 아직 없어요.\n'1. 웹캠 맞추기'에서 보정을 먼저 해요."
        return self.sensor.problem or "센서 값을 기다리는 중이에요."

    def calculate(self):
        """웹캠과 센서를 같은 눈금 위에 올린다."""
        self.compare = None
        values, s = self.sensor.read(), self.spec
        if values is None or s.coeffs is None or self.cam_demo != self.sen_demo:
            return values
        amount = sn.webcam_light(s.channels)
        match = self.matches.get(self.cam_demo)
        if match:
            amount = sn.apply_height(s.nm, amount, *match)
        web18 = sn.to_18(s.nm, amount)
        if match:
            web18[(sn.CHANNELS < match[0][0]) | (sn.CHANNELS > match[0][-1])] = np.nan
        scale, diff = sn.match_scale(web18, values)
        if diff is not None:
            self.compare = {"amount": amount, "web18": web18 * scale, "diff": diff, "matched": bool(match)}
        return values

    # ================================================================ 저장
    def save(self):
        """웹캠 결과(CSV, 그림) + 센서 CSV + 함께 본 그림을 저장한다."""
        values = self.calculate()
        both_real_or_demo = self.cam_demo == self.sen_demo
        try:
            names = [q.name for q in self.spec.save()]
            folder = self.spec.results_dir
            if values is not None and both_real_or_demo:
                stem = names[0][:-4]
                path = folder / f"{stem}_sensor.csv"
                with open(path, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(["# 연습용 가짜 빛: " + self.light_name if self.sen_demo else "# AS7265x 측정"])
                    w.writerow(["파장(nm)", "센서 값", "웹캠을 18칸으로 뭉친 값(센서 높이에 맞춤)"])
                    for i, c in enumerate(sn.CHANNELS):
                        web = self.compare["web18"][i] if self.compare else np.nan
                        w.writerow([int(c), f"{values[i]:.2f}", f"{web:.2f}" if np.isfinite(web) else ""])
                self.save_picture(folder / f"{stem}_both.png", values)
                names += [path.name, f"{stem}_both.png"]
                d = self.explain_now(values)
                text = [("[연습용 가짜 빛] " if self.sen_demo else "") + "이 빛은 " + d["title"]]
                text += [f"- {a}: {b}" for a, b in d["facts"]] + ["왜? " + d["why"], "알 수 있는 것: " + d["learn"]]
                (folder / f"{stem}_explain.txt").write_text("\n".join(text), encoding="utf-8-sig")
                names.append(f"{stem}_explain.txt")
        except Exception as e:
            messagebox.showerror("저장 실패", f"저장하지 못했어요.\n{e}")
            return
        extra = ""
        if self.cam_demo:
            extra = "\n\n연습용 가짜 빛이에요. 기록할 때 꼭 '데모'라고 적어요."
        elif values is None or not both_real_or_demo:
            extra = "\n\n센서 값은 없어서 웹캠 결과만 저장했어요."
        messagebox.showinfo("저장 완료", f"{folder.name} 폴더에 파일 {len(names)}개를 저장했어요.{extra}")

    def save_picture(self, path, values):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager as fm
        for f in (HERE / "fonts").glob("*.ttf"):
            fm.fontManager.addfont(str(f))
        with plt.rc_context({"font.family": ["Pretendard", "DejaVu Sans"], "axes.unicode_minus": False}):
            fig, ax = plt.subplots(figsize=(10, 5.2), dpi=150)
            top = values.max() or 1
            colors = plot.rainbow(sn.CHANNELS) / 255
            ax.axvspan(720, NM_MAX, color="#7c7492", alpha=0.08, lw=0)
            ax.text((720 + NM_MAX) / 2, 109, "눈에 거의 안 보이는 적외선", ha="center", va="center", color="#7c7492", fontsize=9)
            ax.bar(sn.CHANNELS, values / top * 100, width=17, color=colors, label="센서 (18칸)", zorder=2)
            if self.compare:
                nm, a = self.spec.nm, self.compare["amount"]
                o = np.argsort(nm)
                y = (a / (a.max() or 1) * 100)[o]
                keep = (nm[o] > 385) & (nm[o] < 715)
                ax.plot(nm[o][keep], y[keep], color="#2b3245", lw=1.6, label="웹캠 (가장 센 곳 = 100)", zorder=3)
                ax.scatter(sn.CHANNELS, self.compare["web18"] / top * 100, s=52, c=colors, edgecolors="#2b3245",
                           linewidths=1.5, label="웹캠을 18칸으로 뭉친 값", zorder=4)
            ax.imshow(plot.rainbow(np.linspace(NM_MIN, NM_MAX, 400))[None] / 255, extent=[NM_MIN, NM_MAX, -3.2, -0.8],
                      aspect="auto", zorder=1)
            ax.set(xlim=(NM_MIN, NM_MAX), ylim=(-3.2, 115), xlabel="파장 (nm)", ylabel="세기 (가장 센 곳 = 100)")
            name = self.explain_now(values)["title"]
            ax.set_title(("[데모] " if self.sen_demo else "") + "이 빛은 " + name, fontsize=15, fontweight="bold",
                         loc="left", pad=30, color="#1b2130")
            for side in ("top", "right", "left", "bottom"):
                ax.spines[side].set_visible(False)
            ax.tick_params(length=0, colors="#5b6478")
            ax.set_yticks([0, 25, 50, 75, 100])
            ax.grid(axis="y", color="#e4e8f0", lw=1)
            ax.set_axisbelow(True)
            handles, labels = ax.get_legend_handles_labels()
            ax.legend(handles, labels, ncols=3, frameon=False, loc="lower left", bbox_to_anchor=(-0.01, 1.0))
            fig.tight_layout()
            fig.savefig(path)
            plt.close(fig)

    def open_folder(self):
        folder = self.spec.results_dir
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])

    # ================================================================ 그리기
    @staticmethod
    def _photo(bgr):
        return tk.PhotoImage(data=cv2.imencode(".ppm", bgr)[1].tobytes())

    def draw_page1(self):
        s, vw, c = self.spec, self.vw, self.graph
        img = cv2.resize(s.frame, (vw, self.vh), interpolation=cv2.INTER_AREA)
        y0, y1 = (int(v * self.vh / s.h) for v in sp.roi_bounds(s.h, s.roi_y, s.roi_h))
        cv2.rectangle(img, (1, y0), (vw - 2, max(y0 + 2, y1)), (123, 123, 255) if s.saturated else (128, 222, 74),
                      self.px(2))
        self.cam_photo = self._photo(img)
        self.cam_view.itemconfigure(self.cam_img, image=self.cam_photo)

        top, bottom = self.px(34), self.gh - self.px(34)
        cols, px = np.linspace(0, s.w - 1, vw), np.arange(s.w)
        k = max(1, int(np.ceil(s.w / vw)))                      # 뾰족한 봉우리가 깎이지 않게 이웃의 최댓값을 쓴다
        kept = np.lib.stride_tricks.sliding_window_view(np.pad(s.spectrum, (k // 2, k - 1 - k // 2), "edge"), k).max(1)
        ys = bottom - np.clip(np.interp(cols, px, kept), 0, 255) / 255 * (bottom - top)
        nm = s.nm
        if nm is not None:
            colors = plot.rainbow(np.interp(cols, px, nm))
            colors[(np.interp(cols, px, nm) < 385)] = (124, 116, 146)
        else:                                                   # 보정 전에는 카메라가 본 색을 그대로 칠한다
            ch = np.stack([np.interp(cols, px, s.channels[:, i]) for i in (2, 1, 0)], axis=1)
            ch = np.clip(ch - 12, 0, None)
            peak = ch.max(axis=1, keepdims=True)
            colors = np.where(peak > 10, ch / np.maximum(peak, 1) * 205 + 50, 120)
        img = plot.background(vw, self.gh)
        for level in (85, 170, 255):
            plot.grid_line(img, 0, vw, bottom - level / 255 * (bottom - top), 12)
        plot.curve(img, np.arange(vw, dtype=float), ys, bottom, colors, fill=0.95, glow=0.18, width=self.k * 0.9, low=0.8)
        plot.strip(img, self.px(4), vw - self.px(4), bottom + self.px(3), self.px(5), colors)
        self.graph_photo = self._photo(plot.finish(img))
        c.itemconfigure(self.graph_img, image=self.graph_photo)
        c.delete("t")
        if nm is not None:
            order = np.argsort(nm)
            for tick in range(400, 751, 50):
                x = np.interp(tick, nm[order], px[order]) / s.w * vw
                c.create_text(x, self.gh - self.px(13), text=str(tick), fill=DIM, font=self.f_axis, tags="t")
            c.create_text(vw - self.px(8), self.gh - self.px(13), text="파장(nm)", anchor="e", fill=DIM,
                          font=self.f_axis, tags="t")
        else:
            for tick in range(200, s.w - 150, 200):
                c.create_text(tick / s.w * vw, self.gh - self.px(13), text=str(tick), fill=DIM, font=self.f_axis, tags="t")
            c.create_text(vw - self.px(8), self.gh - self.px(13), text="픽셀 번호", anchor="e", fill=DIM,
                          font=self.f_axis, tags="t")
        if s.calibrating:
            for p, wl in s.cal_points:
                x = p / s.w * vw
                c.create_line(x, top, x, bottom, fill=YELLOW, width=self.px(2), tags="t")
                c.create_text(x, self.px(14), text=f"{wl:.0f}", fill=YELLOW, font=self.f_bold, tags="t")
        else:
            last = -999
            for p in sp.find_peaks(s.spectrum):
                x = p / s.w * vw
                if x - last >= self.px(34):                     # 숫자끼리 겹치면 건너뛴다
                    last = x
                    y = ys[int(np.clip(round(x), 0, vw - 1))]
                    c.create_text(x, max(self.px(11), y - self.px(10)), fill=YELLOW, font=self.f_axis_b, tags="t",
                                  text=f"{np.interp(p, px, nm):.0f}" if nm is not None else f"{p:.0f}")
        if self.mouse_x is not None:
            c.create_line(self.mouse_x, top, self.mouse_x, bottom, fill="#7dd3fc", tags="t")
            i = int(np.clip(self.mouse_x / vw * s.w, 0, s.w - 1))
            where = f"파장 {nm[i]:.0f}nm" if nm is not None else f"{i}번째 픽셀 (보정하면 nm로 나와요)"
            self.hover.configure(text=f"마우스 위치: {where}, 웹캠 세기 {s.spectrum[i]:.0f}")
        else:
            self.hover.configure(text="그래프에 마우스를 올리면 숫자가 나와요.")

    def draw_page2(self, values):
        c, vw, h, p = self.both, self.vw, self.both_h, self.px
        l, r, top, bottom = p(44), vw - p(16), p(64), h - p(52)
        top100 = top + (bottom - top) * 0.06

        def X(nm):
            return l + (np.asarray(nm, float) - NM_MIN) / (NM_MAX - NM_MIN) * (r - l)

        def Y(pct):
            return bottom - np.clip(np.asarray(pct, float), 0, 106) / 100 * (bottom - top100)

        # 값이 바뀔 때 막대가 스르륵 움직이게 한다
        if values is None:
            self.shown = None
        else:
            goal = np.append(values / max(values.max(), 1e-9) * 100, 0)[:18]
            self.shown = goal if self.shown is None else self.shown + (goal - self.shown) * 0.35
        d = self.compare
        half = float(X(410) - X(410 - 8.5))
        colors = plot.rainbow(sn.CHANNELS)
        hot = None
        if self.mouse_x is not None and values is not None and l - p(8) <= self.mouse_x <= r + p(8):
            hot = int(np.argmin(np.abs(X(sn.CHANNELS) - self.mouse_x)))

        img = plot.background(vw, h)
        plot.shade(img, X(720), r, top, bottom)
        for pct in (25, 50, 75, 100):
            plot.grid_line(img, l, r, Y(pct), 14)
        if values is not None:
            for i, nm in enumerate(sn.CHANNELS):
                plot.bar(img, float(X(nm)), float(Y(self.shown[i])), bottom, half, colors[i], i == hot)
        if d:
            s = self.spec
            match = self.matches.get(self.cam_demo)
            lo, hi = (max(NM_MIN, match[0][0] - 9), match[0][-1] + 9) if match else (NM_MIN, 715)
            grid = np.arange(lo, hi, 0.75)
            order = np.argsort(s.nm)
            line = np.interp(grid, s.nm[order], d["amount"][order]) / (d["amount"].max() or 1) * 100
            plot.curve(img, X(grid), Y(line), bottom, plot.rainbow(grid), fill=0.22, glow=0.6, width=self.k * 1.5)
            top_value = max(values.max(), 1e-9)
            for i, w in enumerate(d["web18"]):
                if np.isfinite(w):
                    plot.dot(img, float(X(sn.CHANNELS[i])), float(Y(w / top_value * 100)), colors[i], self.k * 5.2)
        plot.strip(img, l, r, bottom + p(5), p(6), plot.rainbow(np.linspace(NM_MIN, NM_MAX, 200)))
        # 설명표의 그림
        plot.bar(img, l + p(6), p(17), p(33), p(6), (150, 165, 200))
        if self.legend_x:
            x1, x2 = self.legend_x
            t = np.linspace(0, 1, 30)
            plot.curve(img, x1 + t * p(24), p(25) - np.sin(t * 6.28) * p(5), p(33), width=self.k * 1.5)
            plot.dot(img, x2 + p(6), p(25), (120, 220, 150), self.k * 5.2)
        tip = None
        if hot is not None:
            text = f"{sn.CHANNELS[hot]:.0f}nm  {ex.color_name(sn.CHANNELS[hot])}"
            more = f"센서 {values[hot] / max(values.max(), 1e-9) * 100:.0f}"
            if d and np.isfinite(d["web18"][hot]):
                more += f"  ·  웹캠 {d['web18'][hot] / max(values.max(), 1e-9) * 100:.0f}"
            tw = max(self.tip_font.measure(text), self.tip_font.measure(more)) + p(22)
            tx = float(np.clip(X(sn.CHANNELS[hot]) - tw / 2, l, r - tw))
            ty = max(p(42), float(Y(self.shown[hot])) - p(62))
            plot.bubble(img, tx, ty, tx + tw, ty + p(46), r=self.k * 8)
            tip = (tx + tw / 2, ty, text, more)
        self.both_photo = self._photo(plot.finish(img))
        c.itemconfigure(self.both_img, image=self.both_photo)

        # 글자는 그림 위에 또렷하게 쓴다
        c.delete("t")
        for pct in (0, 25, 50, 75, 100):
            c.create_text(l - p(8), Y(pct), text=str(pct), anchor="e", fill=DIM, font=self.f_axis, tags="t")
        for nm in range(400, 951, 50):
            c.create_text(X(nm), bottom + p(22), text=str(nm), fill=DIM, font=self.f_axis, tags="t")
        c.create_text(l, h - p(12), text="세로: 세기 (가장 센 곳 = 100)", anchor="w", fill="#8590a3", font=self.f_axis, tags="t")
        c.create_text(r, h - p(12), text="가로: 파장(nm)", anchor="e", fill="#8590a3", font=self.f_axis, tags="t")
        c.create_text((X(720) + r) / 2, top - p(9), text="눈에 거의 안 보이는 적외선", fill="#b3a8d6", font=self.f_axis, tags="t")
        a = c.create_text(l + p(20), p(25), text="센서 18칸", anchor="w", fill=FG, font=self.f, tags="t")
        x1 = c.bbox(a)[2] + p(20)
        a = c.create_text(x1 + p(32), p(25), text="웹캠", anchor="w", fill=FG, font=self.f, tags="t")
        x2 = c.bbox(a)[2] + p(20)
        c.create_text(x2 + p(18), p(25), text="웹캠을 18칸으로 뭉친 값", anchor="w", fill=FG, font=self.f, tags="t")
        self.legend_x = (x1, x2)
        if values is None:
            c.create_text((l + r) / 2, (top + bottom) / 2, text=self.sensor.problem, fill=YELLOW, font=self.f_big, tags="t")
        if tip:
            c.create_text(tip[0], tip[1] + p(14), text=tip[2], fill="#1b2130", font=self.f_bold, tags="t")
            c.create_text(tip[0], tip[1] + p(32), text=tip[3], fill="#475066", font=self.f_small, tags="t")
        self.hover.configure(text="막대에 마우스를 올려 봐요. 점이 막대 꼭대기에 가까우면 둘이 잘 맞는 거예요.")

    def draw_texts(self, values):
        s = self.spec
        if self.cam_demo and self.sen_demo:
            text = f"연습 모드 (가짜 {self.light_name})"
        else:
            text = f"웹캠: {'연습' if self.cam_demo else '진짜'}  /  센서: {'연습' if self.sen_demo else '진짜'}"
        self.status.configure(text=text, fg=YELLOW if self.cam_demo or self.sen_demo else GREEN)
        self.v_exp.configure(text=f"1/{2 ** -s.exposure}초")
        self.v_y.configure(text=str(s.roi_y))
        self.v_h.configure(text=str(s.roi_h))
        n = len(s.cal_points)
        self.b_cal.configure(text="취소" if s.calibrating else "보정 시작")
        self.b_undo.configure(state="normal" if s.calibrating and n else "disabled")
        self.b_fin.configure(state="normal" if s.calibrating and n >= 2 else "disabled")
        self.b_unmatch.configure(state="normal" if self.cam_demo in self.matches else "disabled")
        d = self.compare
        if d:
            self.match_text.configure(text=f"웹캠과 센서의 차이: 평균 {d['diff']:.0f}%\n" +
                                      ("센서에 맞춘 상태예요." if d["matched"] else "아직 안 맞춘 상태예요."),
                                      fg=GREEN if d["matched"] else FG)
        else:
            self.match_text.configure(text="", fg=FG)

        if self.page == 0:
            if s.calibrating:
                text, color = f"{n + 1}/3  아래 그래프에서 {CAL_NAMES[n]} 봉우리({sp.CAL_LINES[n][0]:.0f}nm)를 눌러요.", YELLOW
            elif s.saturated:
                text, color = "너무 밝아요! 꼭대기가 잘렸으니 밝기를 낮춰요.", RED
            elif s.spectrum.max() < 25:
                text, color = "빛이 거의 없어요. 초록 띠를 무지개 위로 옮기거나 밝기를 올려요.", RED
            elif s.coeffs is None:
                text, color = "먼저 [보정 시작]을 눌러서 색 눈금을 맞춰요.", FG
            else:
                text, color = "색 눈금이 있어요. 이제 '2. 결과 보기'로 가 봐요.", GREEN
        elif self.sensor.saturated:
            text, color = "센서가 너무 밝아요! 감도를 낮추거나 빛에서 멀어져요.", RED
        elif d is None:
            text, color = self.why_no_compare().replace("\n", " "), YELLOW
        elif not d["matched"]:
            text, color = "백열등을 비추고 [센서에 맞추기]를 눌러 봐요.", FG
        else:
            text, color = "이제 다른 빛으로 바꿔서 비교해 봐요!", GREEN
        self.guide.configure(text=text, fg=color)

    def loop(self):
        if self.spec.step():
            self.fail_count = 0
            values = self.calculate()
            if self.page == 0:
                self.draw_page1()
            else:
                self.draw_page2(values)
                self.draw_card(values)
            self.draw_texts(values)
        else:
            self.fail_count += 1
            if self.fail_count == 30:
                messagebox.showwarning("웹캠이 끊겼어요", "사진이 안 들어와요. USB를 확인해 주세요.\n연습 웹캠으로 바꿀게요.")
                self.connect_camera(True)
        self.timer = self.root.after(20, self.loop)

    def close(self):
        self.root.after_cancel(self.timer)
        sys.stdout = self.stdout
        self.spec.cap.release()
        self.sensor.close()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    App(window)
    window.mainloop()
