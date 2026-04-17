from machine import Pin, I2C
import time, math
# All_config_2
# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
F_START = 20000
F_STOP  = 70000
N_POINTS = 6

# ─────────────────────────────────────────────
# I2C + AD5933
# ─────────────────────────────────────────────
i2c = I2C(0, sda=Pin(4), scl=Pin(5), freq=400000)
ADDR = 0x0D
MCLK = 16_776_000

REG_CTRL_HI = 0x80
REG_STATUS  = 0x8F
REG_REAL_HI = 0x94
REG_REAL_LO = 0x95
REG_IMAG_HI = 0x96
REG_IMAG_LO = 0x97

CMD_INIT = 0x10
CMD_START = 0x20
CMD_STANDBY = 0xB0

STATUS_READY = 0x02

# ─────────────────────────────────────────────
# GPIO
# ─────────────────────────────────────────────
_ASL1 = Pin(2, Pin.OUT)
_ASL0 = Pin(1, Pin.OUT)
_SW   = Pin(28, Pin.OUT)
_EN   = Pin(26, Pin.OUT)

# ─────────────────────────────────────────────
# RESISTORS
# ─────────────────────────────────────────────
r_map = {
    "10k": (1,0),
    "100k":(0,1),
    "47k": (1,1)
}

r_values = {
    "10k": 14800.0,
    "47k": 56300.0,
    "100k": 269200.0
}

# ─────────────────────────────────────────────
# GLOBAL STATE
# ─────────────────────────────────────────────
current_freq = 10000
current_rfb = "10k"
current_path = "dut"

cal_data = {
    "10k": None,
    "47k": None,
    "100k": None
}

# ─────────────────────────────────────────────
# LOW LEVEL
# ─────────────────────────────────────────────
def wr(reg, val):
    i2c.writeto_mem(ADDR, reg, bytes([val]))

def rd(reg):
    return i2c.readfrom_mem(ADDR, reg, 1)[0]

def rd16s(h,l):
    v = (rd(h)<<8)|rd(l)
    return v-65536 if v&0x8000 else v

def freq_code(f):
    return int((f*4/MCLK)*(2**27)) & 0xFFFFFF

def program(freq):
    code = freq_code(freq)
    wr(0x82,(code>>16)&0xFF)
    wr(0x83,(code>>8)&0xFF)
    wr(0x84,code&0xFF)
    wr(0x85,0); wr(0x86,0); wr(0x87,0)
    wr(0x88,0); wr(0x89,0)
    wr(0x8A,0x01); wr(0x8B,0xFF)

def send_cmd(c):
    wr(REG_CTRL_HI, c | 0x01)

def wait_data():
    for _ in range(2000):
        if rd(REG_STATUS)&STATUS_READY:
            return True
        time.sleep_ms(1)
    return False

# ─────────────────────────────────────────────
# CONTROL
# ─────────────────────────────────────────────
def set_mux(label):
    global current_rfb
    a1,a0 = r_map[label]
    _ASL1.value(a1)
    _ASL0.value(a0)
    current_rfb = label
    time.sleep_ms(20)
    # print(f"[MUX] {label}")

def set_path(mode):
    global current_path
    _SW.value(0 if mode=="rcal" else 1)
    _EN.value(not (0 if mode=="rcal" else 1))
    current_path = mode
    time.sleep_ms(20)
    # print(f"[PATH] {mode}")

# ─────────────────────────────────────────────
# CORE READ
# ─────────────────────────────────────────────
def read_once(freq):
    program(freq)

    send_cmd(CMD_STANDBY); time.sleep_ms(2)
    send_cmd(CMD_INIT); time.sleep_ms(2)
    send_cmd(CMD_START)

    if not wait_data():
        return None

    r = rd16s(REG_REAL_HI,REG_REAL_LO)
    i = rd16s(REG_IMAG_HI,REG_IMAG_LO)
    return r,i

def avg_read(freq,n=8):
    sr=si=0
    for _ in range(n):
        reading = read_once(freq)
        if reading is None:
            raise RuntimeError("AD5933 data not ready")
        r,i = reading
        sr+=r; si+=i
    return sr/n, si/n

# ─────────────────────────────────────────────
# CALIBRATION
# ─────────────────────────────────────────────
def get_freqs():
    return [F_START + i*(F_STOP-F_START)/(N_POINTS-1) for i in range(N_POINTS)]

def scal(label):
    set_mux(label)
    set_path("rcal")

    data=[]
    for f in get_freqs():
        r,i = avg_read(f,12)
        mag = math.sqrt(r*r+i*i)
        gf = 1/(r_values[label]*mag)
        phase = math.atan2(i,r)
        data.append((f,gf,phase))

    cal_data[label]=data
    print(f"[CAL DONE] {label}")

def allcal():
    for k in r_map:
        scal(k)

# ─────────────────────────────────────────────
# INTERPOLATION
# ─────────────────────────────────────────────
def interp(label, freq):
    data = cal_data[label]
    for i in range(len(data)-1):
        f1,g1,p1 = data[i]
        f2,g2,p2 = data[i+1]
        if f1 <= freq <= f2:
            t=(freq-f1)/(f2-f1)
            return g1+t*(g2-g1), p1+t*(p2-p1)
    return data[-1][1], data[-1][2]

# ─────────────────────────────────────────────
# RAW MEASURE
# ─────────────────────────────────────────────
def measure_raw(mode, label, freq):

    if cal_data[label] is None:
        scal(label)

    set_mux(label)
    set_path(mode)

    gf, phase_sys = interp(label, freq)

    r,i = avg_read(freq,8)
    mag = math.sqrt(r*r+i*i)

    z = 1/(gf*mag)
    ph = math.degrees(math.atan2(i,r)-phase_sys)
    r = z * math.cos(math.radians(ph))
    i = z * math.sin(math.radians(ph))

    return z, ph, r, i

# ─────────────────────────────────────────────
# SIMPLE AUTO LOGIC
# ─────────────────────────────────────────────
def auto_select_simple(z):

    if z >= 270000:
        return "100k"
    elif z >= 56000:
        return "47k"
    else:
        return "10k"

# ─────────────────────────────────────────────
# USER FUNCTIONS
# ─────────────────────────────────────────────
def meas(mode, label):

    if label == "auto":
        # first rough measurement at current RFB
        z,_,_,_ = measure_raw(mode, current_rfb, current_freq)

        best = auto_select_simple(z)

        z,ph,_,_ = measure_raw(mode, best, current_freq)

        print(f"[AUTO] {mode.upper()} | RFB={best} -> {z:.2f} ohm | Phase={ph:.2f}")

    else:
        z,ph,_,_ = measure_raw(mode, label, current_freq)
        print(f"[FIXED] {mode.upper()} | RFB={label} -> {z:.2f} ohm | Phase={ph:.2f}")

def meassweep(mode, label):

    print(f"\n[SWEEP] {mode.upper()} {label}")
    print("Freq | Z | Phase | RFB")
    print("-----------------------------------------")

    for f in get_freqs():

        if label == "auto":
            z,_,_,_ = measure_raw(mode, current_rfb, f)
            best = auto_select_simple(z)
            z,ph,_,_ = measure_raw(mode, best, f)
        else:
            best = label
            z,ph,_,_ = measure_raw(mode, label, f)

        print(f"{f:.0f}Hz | {z:.2f} ohm | {ph:.2f} | {best}")

def sweep(start, stop, number):
    global F_START, F_STOP, N_POINTS
    mode = "dut"
    if start != F_START or stop != F_STOP or number != N_POINTS:
        F_START = start
        F_STOP = stop
        N_POINTS = number
        allcal()

    readings = []
    for f in get_freqs():
        z, _, _, _ = measure_raw(mode, current_rfb, f)
        best = auto_select_simple(z)
        _, _, r, i = measure_raw(mode, best, f)
        readings.append((f, r, i))
    return readings

# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────
def main():

    global current_freq

    print("""
=== SIMPLE AUTO TOOL ===

allcal
scal <10k/47k/100k>

meas dut <res/auto>
ms dut <res/auto>

r <10k/47k/100k>     -> set RFB
s <dut/rcal>         -> set path

f <freq>
q
""")

    while True:
        try:
            cmd = input(">> ").split()
            if not cmd: continue

            if cmd[0]=="q":
                break

            elif cmd[0]=="f":
                current_freq=float(cmd[1])

            elif cmd[0]=="r":
                set_mux(cmd[1])

            elif cmd[0]=="s":
                set_path(cmd[1])

            elif cmd[0]=="scal":
                scal(cmd[1])

            elif cmd[0]=="allcal":
                allcal()

            elif cmd[0]=="meas":
                meas(cmd[1], cmd[2])

            elif cmd[0]=="ms":
                meassweep(cmd[1], cmd[2])

        except Exception as e:
            print("Error:", e)

if __name__ == "__main__":
    main()
