"""
c.py  –  Impedance Analyzer GUI
Talks to the Pico running all_config.py over a serial REPL.
"""

import tkinter as tk
from tkinter import ttk, scrolledtext, filedialog, messagebox
import threading, serial, serial.tools.list_ports
import time, csv, io, re
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
import numpy as np

# ── colour palette ──────────────────────────────────────────────────────────
BG        = "#1e1e2e"
PANEL     = "#2a2a3e"
ACCENT    = "#89b4fa"
GREEN     = "#a6e3a1"
RED       = "#f38ba8"
YELLOW    = "#f9e2af"
FG        = "#cdd6f4"
SUBTEXT   = "#6c7086"
BTN_BG    = "#313244"
BTN_ACT   = "#45475a"

FONT      = ("Consolas", 10)
FONT_B    = ("Consolas", 10, "bold")
FONT_LG   = ("Consolas", 13, "bold")
FONT_SM   = ("Consolas", 9)

# ── helpers ──────────────────────────────────────────────────────────────────
def _btn(parent, text, cmd, color=BTN_BG, fg=FG, **kw):
    b = tk.Button(parent, text=text, command=cmd,
                  bg=color, fg=fg, activebackground=BTN_ACT,
                  activeforeground=FG, relief="flat", cursor="hand2",
                  font=FONT_B, padx=8, pady=4, **kw)
    return b

def _label(parent, text, **kw):
    kw.setdefault("font", FONT)
    kw.setdefault("fg", FG)
    return tk.Label(parent, text=text, bg=PANEL, **kw)

def _sep(parent):
    return ttk.Separator(parent, orient="horizontal")

# ═══════════════════════════════════════════════════════════════════════════
class App(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("Impedance Analyzer – GUI")
        self.configure(bg=BG)
        self.geometry("1450x820")
        self.minsize(1100, 680)

        # serial state
        self.ser        = None
        self._rx_buf    = ""
        self._reading   = False
        self._device_ready = False
        self._init_lock = threading.Lock()

        # data store  →  list of dicts: {freq, z, phase, rfb, mode, label}
        self.measurements = []

        # theoretical overlay params
        self._theo_mode = tk.StringVar(value="Only Cap")
        self._cap_pf    = tk.StringVar(value="68")
        self._r1_k      = tk.StringVar(value="9")
        self._r2_k      = tk.StringVar(value="6.78")

        self._build_ui()
        self._refresh_ports()

    # ── UI BUILD ─────────────────────────────────────────────────────────────
    def _build_ui(self):
        # top bar
        top = tk.Frame(self, bg=BG, pady=6)
        top.pack(fill="x", padx=12)
        tk.Label(top, text="⚡ Impedance Analyzer", bg=BG, fg=ACCENT,
                 font=("Consolas", 15, "bold")).pack(side="left")

        # three-column layout
        cols = tk.Frame(self, bg=BG)
        cols.pack(fill="both", expand=True, padx=8, pady=4)

        left  = tk.Frame(cols, bg=PANEL, width=260, padx=10, pady=10)
        mid   = tk.Frame(cols, bg=PANEL, padx=10, pady=10)
        right = tk.Frame(cols, bg=PANEL, padx=10, pady=10)

        left .pack(side="left",  fill="y",    padx=(0, 6))
        mid  .pack(side="left",  fill="both", expand=True, padx=(0, 6))
        right.pack(side="right", fill="both", expand=True)

        self._build_left(left)
        self._build_mid(mid)
        self._build_right(right)

    # ── LEFT PANEL (connection + controls) ────────────────────────────────
    def _build_left(self, p):
        # ── serial connection ──
        _label(p, "── Serial Connection ──", font=FONT_B, fg=ACCENT).pack(pady=(0,4))

        row = tk.Frame(p, bg=PANEL); row.pack(fill="x")
        self._port_var = tk.StringVar()
        self._port_cb  = ttk.Combobox(row, textvariable=self._port_var,
                                      width=16, state="readonly", font=FONT)
        self._port_cb.pack(side="left", padx=(0,4))
        _btn(row, "⟳", self._refresh_ports, color=ACCENT, fg=BG).pack(side="left")

        row2 = tk.Frame(p, bg=PANEL); row2.pack(fill="x", pady=4)
        self._baud_var = tk.StringVar(value="115200")
        ttk.Combobox(row2, textvariable=self._baud_var, width=9,
                     values=["9600","19200","38400","57600","115200"],
                     state="readonly", font=FONT).pack(side="left", padx=(0,4))
        self._conn_btn = _btn(row2, "Connect", self._toggle_connect, color=GREEN, fg=BG)
        self._conn_btn.pack(side="left")

        self._status_lbl = _label(p, "● Not connected", fg=RED)
        self._status_lbl.pack(pady=2)
        _btn(p, "↺ Reload device", self._reload_device,
             color=BTN_BG, fg=YELLOW).pack(fill="x", pady=2)

        ttk.Separator(p, orient="h").pack(fill="x", pady=8)

        # ── calibration ──
        _label(p, "── Calibration ──", font=FONT_B, fg=ACCENT).pack(pady=(0,4))

        _btn(p, "allcal  (10k + 47k + 100k)", self._do_allcal,
             color="#585b70", fg=YELLOW).pack(fill="x", pady=2)

        _label(p, "Single cal:").pack(anchor="w", pady=(6,2))
        cal_row = tk.Frame(p, bg=PANEL); cal_row.pack(fill="x")
        self._scal_var = tk.StringVar(value="10k")
        for v in ("10k","47k","100k"):
            tk.Radiobutton(cal_row, text=v, variable=self._scal_var, value=v,
                           bg=PANEL, fg=FG, selectcolor=BTN_BG, font=FONT,
                           activebackground=PANEL).pack(side="left")
        _btn(p, "scal", self._do_scal, color="#585b70", fg=YELLOW).pack(fill="x", pady=2)

        ttk.Separator(p, orient="h").pack(fill="x", pady=8)

        # ── single measurement ──
        _label(p, "── Single Measurement ──", font=FONT_B, fg=ACCENT).pack(pady=(0,4))

        _label(p, "Frequency (Hz):").pack(anchor="w")
        self._freq_var = tk.StringVar(value="40000")
        tk.Entry(p, textvariable=self._freq_var, bg=BTN_BG, fg=FG,
                 insertbackground=FG, font=FONT).pack(fill="x", pady=2)

        _label(p, "Mode:").pack(anchor="w", pady=(4,0))
        self._meas_mode = tk.StringVar(value="dut")
        mr = tk.Frame(p, bg=PANEL); mr.pack(fill="x")
        for v in ("dut", "rcal"):
            tk.Radiobutton(mr, text=v, variable=self._meas_mode, value=v,
                           bg=PANEL, fg=FG, selectcolor=BTN_BG, font=FONT,
                           activebackground=PANEL).pack(side="left")

        _label(p, "RFB:").pack(anchor="w", pady=(4,0))
        self._rfb_var = tk.StringVar(value="auto")
        rfbr = tk.Frame(p, bg=PANEL); rfbr.pack(fill="x")
        for v in ("10k","47k","100k","auto"):
            tk.Radiobutton(rfbr, text=v, variable=self._rfb_var, value=v,
                           bg=PANEL, fg=FG, selectcolor=BTN_BG, font=FONT,
                           activebackground=PANEL).pack(side="left")

        _btn(p, "meas  (single point)", self._do_meas, color=ACCENT, fg=BG).pack(fill="x", pady=4)

        ttk.Separator(p, orient="h").pack(fill="x", pady=8)

        # ── sweep ──
        _label(p, "── Sweep (ms dut) ──", font=FONT_B, fg=ACCENT).pack(pady=(0,4))

        sw_rfb_row = tk.Frame(p, bg=PANEL); sw_rfb_row.pack(fill="x")
        self._sweep_rfb = tk.StringVar(value="auto")
        for v in ("10k","47k","100k","auto"):
            tk.Radiobutton(sw_rfb_row, text=v, variable=self._sweep_rfb, value=v,
                           bg=PANEL, fg=FG, selectcolor=BTN_BG, font=FONT,
                           activebackground=PANEL).pack(side="left")

        self._sweep_mode = tk.StringVar(value="dut")
        sm_row = tk.Frame(p, bg=PANEL); sm_row.pack(fill="x", pady=2)
        for v in ("dut","rcal"):
            tk.Radiobutton(sm_row, text=v, variable=self._sweep_mode, value=v,
                           bg=PANEL, fg=FG, selectcolor=BTN_BG, font=FONT,
                           activebackground=PANEL).pack(side="left")

        _btn(p, "ms dut  (sweep)", self._do_sweep, color=GREEN, fg=BG).pack(fill="x", pady=2)

        ttk.Separator(p, orient="h").pack(fill="x", pady=8)

        # ── manual command ──
        _label(p, "── Manual Command ──", font=FONT_B, fg=ACCENT).pack(pady=(0,4))
        self._cmd_var = tk.StringVar()
        ce = tk.Entry(p, textvariable=self._cmd_var, bg=BTN_BG, fg=FG,
                      insertbackground=FG, font=FONT)
        ce.pack(fill="x")
        ce.bind("<Return>", lambda _e: self._send_raw_cmd())
        _btn(p, "Send", self._send_raw_cmd, color="#585b70", fg=FG).pack(fill="x", pady=2)

        ttk.Separator(p, orient="h").pack(fill="x", pady=8)

        # ── set frequency on device ──
        _btn(p, "Set freq on device (f <val>)", self._do_set_freq,
             color="#585b70", fg=FG).pack(fill="x", pady=2)

    # ── MIDDLE PANEL (terminal + data table) ─────────────────────────────
    def _build_mid(self, p):
        nb = ttk.Notebook(p)
        nb.pack(fill="both", expand=True)

        # tab 1 – terminal
        t_frame = tk.Frame(nb, bg=PANEL)
        nb.add(t_frame, text="  Terminal  ")

        self._terminal = scrolledtext.ScrolledText(
            t_frame, bg="#11111b", fg=FG, insertbackground=FG,
            font=FONT_SM, state="disabled", relief="flat")
        self._terminal.pack(fill="both", expand=True, pady=(4, 0))

        # colour tags
        self._terminal.tag_config("cmd",  foreground=ACCENT)
        self._terminal.tag_config("ok",   foreground=GREEN)
        self._terminal.tag_config("err",  foreground=RED)
        self._terminal.tag_config("data", foreground=YELLOW)
        self._terminal.tag_config("dim",  foreground=SUBTEXT)

        _btn(t_frame, "Clear Terminal", self._clear_terminal, color=BTN_BG).pack(pady=4)

        # tab 2 – data table
        d_frame = tk.Frame(nb, bg=PANEL)
        nb.add(d_frame, text="  Data Table  ")

        cols = ("freq_hz","z_ohm","phase_deg","rfb","mode","label")
        self._tree = ttk.Treeview(d_frame, columns=cols, show="headings",
                                  selectmode="extended")
        hdrs = ("Freq (Hz)","Z (Ω)","Phase (°)","RFB","Mode","Label")
        widths = (100, 110, 90, 60, 60, 80)
        for c, h, w in zip(cols, hdrs, widths):
            self._tree.heading(c, text=h)
            self._tree.column(c, width=w, anchor="center")

        sb = ttk.Scrollbar(d_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._tree.pack(fill="both", expand=True)

        btn_row = tk.Frame(d_frame, bg=PANEL); btn_row.pack(fill="x", pady=4)
        _btn(btn_row, "Clear Data",    self._clear_data,    color=RED,    fg=BG).pack(side="left", padx=4)
        _btn(btn_row, "Delete Selected", self._del_selected, color=BTN_BG).pack(side="left", padx=4)
        _btn(btn_row, "Save CSV",      self._save_csv,      color=GREEN,  fg=BG).pack(side="right", padx=4)

    # ── RIGHT PANEL (plots + theoretical overlay) ─────────────────────────
    def _build_right(self, p):
        # theoretical controls row
        ctrl = tk.Frame(p, bg=PANEL); ctrl.pack(fill="x", pady=(0,6))
        _label(ctrl, "Theoretical: ").pack(side="left")
        self._theo_mode_cb = ttk.Combobox(ctrl, textvariable=self._theo_mode,
            values=["Only Cap","Only Resistor","R+C Series","R||C Parallel","R1||C + R2"],
            width=16, state="readonly", font=FONT)
        self._theo_mode_cb.pack(side="left", padx=4)
        for lbl, var, def_ in [("C(pF)",self._cap_pf,"68"),
                                 ("R1(kΩ)",self._r1_k,"9"),
                                 ("R2(kΩ)",self._r2_k,"6.78")]:
            _label(ctrl, lbl).pack(side="left", padx=(6,0))
            tk.Entry(ctrl, textvariable=var, width=6, bg=BTN_BG, fg=FG,
                     insertbackground=FG, font=FONT).pack(side="left")
        _btn(ctrl, "Update Plot", self._update_plot, color=ACCENT, fg=BG).pack(side="left", padx=8)
        _btn(ctrl, "Save Plot",   self._save_plot,   color=BTN_BG).pack(side="left")
        _btn(ctrl, "Clear Plot",  self._clear_plot,  color=BTN_BG).pack(side="left", padx=4)

        # matplotlib figure
        self._fig = Figure(figsize=(7, 8), dpi=96, facecolor="#1e1e2e")
        self._ax1 = self._fig.add_subplot(211)
        self._ax2 = self._fig.add_subplot(212)
        self._style_axes()

        self._canvas = FigureCanvasTkAgg(self._fig, master=p)
        self._canvas.get_tk_widget().pack(fill="both", expand=True)

        toolbar_frame = tk.Frame(p, bg=PANEL)
        toolbar_frame.pack(fill="x")
        NavigationToolbar2Tk(self._canvas, toolbar_frame)

        # status bar at bottom
        self._prog_var = tk.StringVar(value="Ready")
        tk.Label(self, textvariable=self._prog_var, bg=BG, fg=SUBTEXT,
                 font=FONT_SM, anchor="w").pack(fill="x", padx=12, pady=2)

    def _style_axes(self):
        for ax in (self._ax1, self._ax2):
            ax.set_facecolor("#11111b")
            ax.tick_params(colors=FG, labelsize=8)
            ax.xaxis.label.set_color(FG)
            ax.yaxis.label.set_color(FG)
            ax.title.set_color(FG)
            for spine in ax.spines.values():
                spine.set_edgecolor(SUBTEXT)
            ax.grid(True, linestyle="--", alpha=0.35, color=SUBTEXT)
        self._fig.tight_layout(pad=2.5)

    # ── SERIAL ────────────────────────────────────────────────────────────
    def _refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self._port_cb["values"] = ports
        if ports:
            self._port_var.set(ports[0])

    def _toggle_connect(self):
        if self.ser and self.ser.is_open:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        port = self._port_var.get()
        baud = int(self._baud_var.get())
        if not port:
            messagebox.showwarning("No Port", "Select a serial port first.")
            return
        try:
            self.ser = serial.Serial(port, baud, timeout=0.1)
            self._reading = False
            self._device_ready = False
            self._rx_buf = ""
            self._status_lbl.config(text=f"● {port} (initializing)", fg=YELLOW)
            self._conn_btn.config(text="Disconnect", bg=RED)
            self._log(f"Connected to {port} @ {baud}\n", "ok")
            self._prog_var.set("Initializing device...")
            self._reload_device()
        except Exception as e:
            messagebox.showerror("Connection Error", str(e))

    def _reload_device(self):
        if not (self.ser and self.ser.is_open):
            self._log("Not connected!\n", "err")
            return
        threading.Thread(target=self._init_device, daemon=True).start()

    def _init_device(self):
        """Interrupt whatever is running, wait for >>>, then import all_config from the Pico."""
        with self._init_lock:
            if not (self.ser and self.ser.is_open):
                return

            self._device_ready = False
            was_reading = self._reading
            self._reading = False
            if was_reading:
                time.sleep(0.2)

            self._rx_buf = ""
            self.after(0, self._log, "[init] sending Ctrl+C ...\n", "dim")
            self.after(0, self._prog_var.set, "Initializing device...")

            try:
                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()
                # Two Ctrl+C break out of any running loop / input() call.
                self.ser.write(b"\r\x03\x03")
                time.sleep(0.4)
                found_prompt, _ = self._read_until_prompt((">>>",), timeout=3.0)
                if not found_prompt:
                    self.ser.write(b"\r\n")
                    found_prompt, _ = self._read_until_prompt((">>>",), timeout=2.0)

                self.after(0, self._log, "[init] importing all_config from Pico ...\n", "dim")
                cmd = (
                    "import sys; "
                    "sys.modules.pop('all_config', None); "
                    "import all_config; "
                    "from all_config import *"
                )
                self.ser.write((cmd + "\r\n").encode())
                found_prompt, response = self._read_until_prompt((">>>",), timeout=8.0)
                ready = found_prompt and not any(
                    marker in response
                    for marker in ("Traceback", "SyntaxError", "ImportError", "NameError")
                )
            except Exception as exc:
                ready = False
                self.after(0, self._log, f"[init] ERROR: {exc}\n", "err")

            if self.ser and self.ser.is_open:
                self._reading = True
                threading.Thread(target=self._rx_loop, daemon=True).start()

            self._device_ready = ready
            port_text = getattr(self.ser, "port", None) or self._port_var.get() or "Connected"
            if ready:
                self.after(0, lambda: self._status_lbl.config(text=f"● {port_text}", fg=GREEN))
                self.after(0, self._log, "[init] READY - all functions loaded\n", "ok")
                self.after(0, self._prog_var.set, "Device ready")
            else:
                self.after(0, lambda: self._status_lbl.config(text=f"● {port_text} (init failed)", fg=RED))
                self.after(0, self._log, "[init] WARNING: could not load all_config cleanly\n", "err")
                self.after(0, self._prog_var.set, "Device init failed")

    def _read_until_prompt(self, prompts, timeout=5.0):
        """Read bytes until one of the REPL prompts appears or timeout."""
        prompt_bytes = [prompt.encode() for prompt in prompts]
        buf = b""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                chunk = self.ser.read(64)
            except Exception:
                chunk = b""
            if chunk:
                buf += chunk
                if any(prompt in buf for prompt in prompt_bytes):
                    break
            else:
                time.sleep(0.05)

        text = buf.decode("utf-8", errors="replace")
        display = text.replace("\r\n", "\n").replace("\r", "\n")
        if display:
            self.after(0, self._log, display, "dim")
        return any(prompt in buf for prompt in prompt_bytes), text

    def _disconnect(self):
        self._reading = False
        self._device_ready = False
        self._rx_buf = ""
        if self.ser:
            self.ser.close()
        self._status_lbl.config(text="● Not connected", fg=RED)
        self._conn_btn.config(text="Connect", bg=GREEN)
        self._prog_var.set("Disconnected")
        self._log("Disconnected\n", "dim")

    def _send(self, text):
        if not (self.ser and self.ser.is_open):
            self._log("Not connected!\n", "err")
        elif not self._device_ready:
            self._log("Device still initializing. Wait for READY before sending commands.\n", "err")
        else:
            self.ser.write((text + "\r\n").encode())

    def _rx_loop(self):
        """Background thread: read serial bytes, show raw + parse data lines."""
        while self._reading:
            try:
                raw = self.ser.read(256)
                if raw:
                    txt = raw.decode("utf-8", errors="replace")
                    # Show raw bytes in terminal immediately (strip bare \r)
                    display = txt.replace("\r\n", "\n").replace("\r", "")
                    if display:
                        self.after(0, self._log, display, "dim")

                    self._rx_buf += txt.replace("\r\n", "\n").replace("\r", "\n")
                    while "\n" in self._rx_buf:
                        line, self._rx_buf = self._rx_buf.split("\n", 1)
                        self._process_line(line.strip())
            except Exception:
                pass

    _RE_DATA = re.compile(
        r"([-+]?\d+(?:\.\d+)?)Hz\s*\|\s*([-+]?\d+(?:\.\d+)?)\s*(?:Ω|ohm)?\s*\|\s*([-+]?\d+(?:\.\d+)?)\s*\|\s*(\S+)",
        re.IGNORECASE,
    )
    _RE_SINGLE = re.compile(
        r"\[(AUTO|FIXED)\]\s*(\w+)\s*\|\s*RFB=(\S+)\s*(?:→|->)\s*([-+]?\d+(?:\.\d+)?)\s*(?:Ω|ohm)?\s*\|?\s*Phase=([-+]?\d+(?:\.\d+)?)",
        re.IGNORECASE,
    )

    def _process_line(self, line):
        tag = "dim"
        # sweep data  e.g.  20000Hz | 5432.12Ω | -34.56 | 10k
        m = self._RE_DATA.match(line)
        if m:
            freq, z, phase, rfb = m.groups()
            self._add_row(float(freq), float(z), float(phase), rfb,
                          self._sweep_mode.get(), self._sweep_rfb.get())
            tag = "data"
        # single meas e.g.  [AUTO] DUT | RFB=10k → 5432.12Ω  Phase=-34.56
        m2 = self._RE_SINGLE.match(line)
        if m2:
            kind, mode, rfb, z, phase = m2.groups()
            try:
                f = float(self._freq_var.get())
            except ValueError:
                f = 0
            self._add_row(f, float(z), float(phase), rfb,
                          mode.lower(), self._rfb_var.get())
            tag = "data"
        if "Error" in line or "error" in line:
            tag = "err"
        elif line.startswith("[CAL"):
            tag = "ok"

        self.after(0, self._log, line + "\n", tag)

    # ── DATA TABLE ────────────────────────────────────────────────────────
    def _add_row(self, freq, z, phase, rfb, mode, label):
        row = {"freq_hz": freq, "z_ohm": z, "phase_deg": phase,
               "rfb": rfb, "mode": mode, "label": label}
        self.measurements.append(row)
        self.after(0, self._insert_tree_row, row)

    def _insert_tree_row(self, row):
        self._tree.insert("", "end", values=(
            f"{row['freq_hz']:.0f}",
            f"{row['z_ohm']:.2f}",
            f"{row['phase_deg']:.2f}",
            row["rfb"], row["mode"], row["label"]
        ))

    def _clear_data(self):
        if messagebox.askyesno("Clear Data", "Delete all measurements?"):
            self.measurements.clear()
            for item in self._tree.get_children():
                self._tree.delete(item)

    def _del_selected(self):
        sel = self._tree.selection()
        for item in sel:
            idx = self._tree.index(item)
            self._tree.delete(item)
            if 0 <= idx < len(self.measurements):
                self.measurements.pop(idx)

    # ── COMMANDS ─────────────────────────────────────────────────────────
    # We talk directly to the MicroPython >>> REPL (main() is NOT running).
    # All commands are valid Python expressions that call the functions
    # defined in all_config.py.

    def _do_allcal(self):
        self._log(">> allcal()\n", "cmd")
        self._run_cmd("allcal()")

    def _do_scal(self):
        label = self._scal_var.get()
        self._log(f">> scal('{label}')\n", "cmd")
        self._run_cmd(f"scal('{label}')")

    def _do_meas(self):
        try:
            f = float(self._freq_var.get())
        except ValueError:
            messagebox.showwarning("Bad Input", "Enter a valid frequency.")
            return
        mode  = self._meas_mode.get()
        label = self._rfb_var.get()
        self._log(f">> current_freq={int(f)}\n", "cmd")
        self._run_cmd(f"current_freq={int(f)}")
        self._log(f">> meas('{mode}','{label}')\n", "cmd")
        self.after(150, lambda: self._run_cmd(f"meas('{mode}','{label}')"))

    def _do_sweep(self):
        mode  = self._sweep_mode.get()
        label = self._sweep_rfb.get()
        self._log(f">> meassweep('{mode}','{label}')\n", "cmd")
        self._run_cmd(f"meassweep('{mode}','{label}')")

    def _do_set_freq(self):
        try:
            f = float(self._freq_var.get())
        except ValueError:
            messagebox.showwarning("Bad Input", "Enter a valid frequency.")
            return
        self._log(f">> current_freq={int(f)}\n", "cmd")
        self._run_cmd(f"current_freq={int(f)}")

    def _send_raw_cmd(self):
        cmd = self._cmd_var.get().strip()
        if cmd:
            self._log(f">> {cmd}\n", "cmd")
            self._run_cmd(cmd)
            self._cmd_var.set("")

    def _run_cmd(self, cmd):
        """Send one Python expression to the MicroPython >>> REPL."""
        self._send(cmd)
        if self.ser and self.ser.is_open and self._device_ready:
            self._prog_var.set(f"Sent: {cmd}")

    # ── TERMINAL ─────────────────────────────────────────────────────────
    def _log(self, text, tag="dim"):
        self._terminal.config(state="normal")
        self._terminal.insert("end", text, tag)
        self._terminal.see("end")
        self._terminal.config(state="disabled")

    def _clear_terminal(self):
        self._terminal.config(state="normal")
        self._terminal.delete("1.0", "end")
        self._terminal.config(state="disabled")

    # ── PLOTS ─────────────────────────────────────────────────────────────
    def _theo_z(self, mode, f, c_pf, r1_k, r2_k):
        c  = c_pf * 1e-12
        r1 = r1_k * 1e3
        r2 = r2_k * 1e3
        w  = 2 * np.pi * f
        zc = 1 / (1j * w * c) if c != 0 else complex(1e18, 0)
        if mode == "Only Cap":
            z = zc
        elif mode == "Only Resistor":
            z = complex(r1, 0)
        elif mode == "R+C Series":
            z = r1 + zc
        elif mode == "R||C Parallel":
            z = (r1 * zc) / (r1 + zc)
        elif mode == "R1||C + R2":
            zp = (r1 * zc) / (r1 + zc)
            z  = zp + r2
        else:
            z = complex(0, 0)
        return abs(z), np.degrees(np.angle(z))

    def _update_plot(self):
        if not self.measurements:
            messagebox.showinfo("No Data", "No measurements to plot yet.")
            return

        self._ax1.cla()
        self._ax2.cla()
        self._style_axes()

        freqs  = np.array([m["freq_hz"]   for m in self.measurements])
        z_exp  = np.array([m["z_ohm"]     for m in self.measurements])
        p_exp  = np.array([m["phase_deg"] for m in self.measurements])

        idx = np.argsort(freqs)
        freqs, z_exp, p_exp = freqs[idx], z_exp[idx], p_exp[idx]

        self._ax1.plot(freqs/1e3, z_exp/1e3, "o-", color="#f38ba8",
                       label="Measured", lw=1.8, ms=5)
        self._ax2.plot(freqs/1e3, p_exp, "o-", color="#f38ba8",
                       label="Measured", lw=1.8, ms=5)

        try:
            c_pf = float(self._cap_pf.get())
            r1_k = float(self._r1_k.get())
            r2_k = float(self._r2_k.get())
            mode = self._theo_mode.get()
            if mode != "":
                t_z, t_p = [], []
                for f in freqs:
                    zm, pm = self._theo_z(mode, f, c_pf, r1_k, r2_k)
                    t_z.append(zm); t_p.append(pm)
                self._ax1.plot(freqs/1e3, np.array(t_z)/1e3, "b--",
                               label=f"Theoretical ({mode})", lw=1.5)
                self._ax2.plot(freqs/1e3, t_p, "b--",
                               label=f"Theoretical ({mode})", lw=1.5)
        except (ValueError, ZeroDivisionError):
            pass

        self._ax1.set_ylabel("Z (kΩ)", color=FG)
        self._ax1.set_title("Impedance Magnitude", color=FG)
        self._ax1.legend(facecolor=PANEL, edgecolor=SUBTEXT, labelcolor=FG, fontsize=8)

        self._ax2.set_ylabel("Phase (°)", color=FG)
        self._ax2.set_xlabel("Frequency (kHz)", color=FG)
        self._ax2.set_ylim(-180, 180)
        self._ax2.set_yticks(np.arange(-180, 225, 45))
        self._ax2.legend(facecolor=PANEL, edgecolor=SUBTEXT, labelcolor=FG, fontsize=8)

        self._fig.tight_layout(pad=2.5)
        self._canvas.draw()

    def _clear_plot(self):
        self._ax1.cla()
        self._ax2.cla()
        self._style_axes()
        self._canvas.draw()

    # ── SAVE ──────────────────────────────────────────────────────────────
    def _save_csv(self):
        if not self.measurements:
            messagebox.showinfo("Empty", "No data to save.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files","*.csv"),("All files","*.*")],
            title="Save Measurements as CSV")
        if not path:
            return
        fields = ["freq_hz","z_ohm","phase_deg","rfb","mode","label"]
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(self.measurements)
        self._log(f"CSV saved → {path}\n", "ok")
        messagebox.showinfo("Saved", f"CSV saved to:\n{path}")

    def _save_plot(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG","*.png"),("PDF","*.pdf"),("SVG","*.svg"),("All","*.*")],
            title="Save Plot")
        if not path:
            return
        self._fig.savefig(path, dpi=150, bbox_inches="tight", facecolor=self._fig.get_facecolor())
        self._log(f"Plot saved → {path}\n", "ok")
        messagebox.showinfo("Saved", f"Plot saved to:\n{path}")

    def on_close(self):
        self._reading = False
        if self.ser and self.ser.is_open:
            self.ser.close()
        self.destroy()


# ── DEMO / OFFLINE MODE ───────────────────────────────────────────────────
class DemoInjector:
    """Inject fake sweep data so the UI can be tested without hardware."""
    def __init__(self, app: App):
        self._app = app

    def inject_sweep(self):
        rfbs   = ["10k","10k","47k","47k","100k","100k"]
        freqs  = [20000, 30000, 40000, 50000, 60000, 70000]
        z_vals = [12000, 10500, 9200, 8800, 8500, 8100]
        ph_val = [-72,  -68,   -65,  -62,  -60,  -58]
        for f, z, ph, rfb in zip(freqs, z_vals, ph_val, rfbs):
            self._app._add_row(f, z, ph, rfb, "dut", "auto")
        self._app._update_plot()


# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = App()
    app.protocol("WM_DELETE_WINDOW", app.on_close)

    # Uncomment to inject demo data immediately for offline testing:
    # DemoInjector(app).inject_sweep()

    app.mainloop()
