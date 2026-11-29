import ctypes, json, os, sys, threading, time, tkinter as tk
from tkinter import messagebox, ttk
import winsound, mss, numpy as np, requests
from pynput import keyboard

def get_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def get_resource_path(filename):
    base = getattr(sys, "_MEIPASS", get_base_dir())
    return os.path.join(base, filename)

CONFIG_PATH = os.path.join(get_base_dir(), "config.json")
DEBUG_IMG_PATH = os.path.join(get_base_dir(), "debug_zone.png")

DEFAULT_CONFIG = {
    "webhook_url": "",
    "discord_user_id": "",
    "pushover_user_key": "",
    "pushover_api_token": "",
    "region": {"top": 514, "left": 341, "width": 65, "height": 24},
    "baseline_brightness": None,
    "brightness_delta": 5.0,
    "brightness_threshold": 42.0,
    "pixel_diff_threshold": 12.0,
    "min_changed_ratio": 0.015,
    "check_interval": 0.5,
    "cooldown": 15.0,
    "only_when_warframe_focused": True,
    "keybinds": {"capture_zone": "f2", "toggle_script": "f3"},
}

def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k == "region" and isinstance(v, dict):
                        cfg["region"].update(v)
                    elif k == "keybinds" and isinstance(v, dict):
                        cfg["keybinds"].update(v)
                    else:
                        cfg[k] = v
        except Exception:
            pass
    return cfg

def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

def normalize_key_name(key):
    if isinstance(key, keyboard.Key):
        return key.name.lower()
    if isinstance(key, keyboard.KeyCode) and key.char:
        return key.char.lower()
    return None

def get_cursor_pos():
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)

def is_warframe_active():
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return False
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return "warframe" in buf.value.lower()

def grab_gray(sct, region):
    img = np.array(sct.grab(region), dtype=np.float32)
    return 0.114 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.299 * img[:, :, 2]

def compute_trigger_threshold(cfg):
    delta = float(cfg.get("brightness_delta", 5.0))
    base = cfg.get("baseline_brightness")
    fallback = float(cfg.get("brightness_threshold", 42.0))
    return max(float(base) + delta, fallback) if base is not None else fallback

def send_discord_alert(webhook_url, user_id, log_fn):
    url = (webhook_url or "").strip()
    if not url:
        log_fn("[INFO] Aucun webhook Discord renseigne.")
        return
    uid = (user_id or "").strip()
    payload = {"content": f"<@{uid}> Vous avez un nouveau message", "allowed_mentions": {"users": [uid]}} if uid else {"content": "Vous avez un nouveau message"}
    try:
        r = requests.post(url, json=payload, timeout=8)
        log_fn("[DISCORD] Notification envoyee !" if 200 <= r.status_code < 300 else f"[ERREUR DISCORD] HTTP {r.status_code}")
    except Exception as e:
        log_fn(f"[ERREUR DISCORD] {e}")

def send_pushover_alert(user_key, api_token, title, message, log_fn):
    uk, tok = (user_key or "").strip(), (api_token or "").strip()
    if not uk or not tok:
        log_fn("[INFO] Pushover ignore (User Key ou API Token manquant).")
        return
    try:
        r = requests.post("https://api.pushover.net/1/messages.json", data={"user": uk, "token": tok, "title": title, "message": message, "priority": 1}, timeout=10)
        log_fn("[PUSHOVER] Notification envoyee !" if 200 <= r.status_code < 300 else f"[ERREUR PUSHOVER] HTTP {r.status_code} : {r.text[:140]}")
    except Exception as e:
        log_fn(f"[ERREUR PUSHOVER] {e}")

def get_virtual_screen_bounds():
    u = ctypes.windll.user32
    vx, vy, vw, vh = int(u.GetSystemMetrics(76)), int(u.GetSystemMetrics(77)), int(u.GetSystemMetrics(78)), int(u.GetSystemMetrics(79))
    return (vx, vy, vw, vh) if (vw > 0 and vh > 0) else (0, 0, int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1)))

def select_screen_region(parent=None):
    res = {"rect": None}
    vx, vy, vw, vh = get_virtual_screen_bounds()
    ov = tk.Toplevel(parent) if parent is not None else tk.Tk()
    ov.overrideredirect(True)
    ov.attributes("-topmost", True)
    ov.attributes("-alpha", 0.25)
    ov.geometry(f"{vw}x{vh}+{vx}+{vy}")
    ov.configure(bg="black", cursor="crosshair")
    cv = tk.Canvas(ov, width=vw, height=vh, bg="black", highlightthickness=0)
    cv.pack(fill="both", expand=True)
    st = {"x": 0, "y": 0}
    rid = [None]
    def on_p(e):
        st["x"], st["y"] = int(e.x_root), int(e.y_root)
        if rid[0] is not None:
            cv.delete(rid[0])
        x0, y0 = st["x"] - vx, st["y"] - vy
        rid[0] = cv.create_rectangle(x0, y0, x0, y0, outline="#00FFAA", width=2, fill="#00FFAA", stipple="gray25")
    def on_m(e):
        if rid[0] is not None:
            cv.coords(rid[0], st["x"] - vx, st["y"] - vy, int(e.x_root) - vx, int(e.y_root) - vy)
    def on_r(e):
        ex, ey = int(e.x_root), int(e.y_root)
        x1, y1, x2, y2 = min(st["x"], ex), min(st["y"], ey), max(st["x"], ex), max(st["y"], ey)
        ov.destroy()
        if (x2 - x1) >= 4 and (y2 - y1) >= 4:
            res["rect"] = (int(y1), int(x1), int(x2 - x1), int(y2 - y1))
    cv.bind("<ButtonPress-1>", on_p)
    cv.bind("<B1-Motion>", on_m)
    cv.bind("<ButtonRelease-1>", on_r)
    ov.bind("<Escape>", lambda _e: ov.destroy())
    ov.update_idletasks()
    try:
        ov.grab_set()
    except Exception:
        pass
    ov.focus_force()
    ov.wait_window()
    return res["rect"]

class WarframeAlertApp:
    def __init__(self, root):
        self.root = root
        self.root.title("WF Market checker")
        self.root.geometry("530x490")
        self.root.resizable(False, False)
        icon_path = get_resource_path("icon.ico")
        if os.path.exists(icon_path):
            try:
                self.root.iconbitmap(icon_path)
            except Exception:
                pass
        self.cfg = load_config()
        self.stop_event = threading.Event()
        self.worker_thread = None
        self.hotkey_listener = None
        self.is_running = False
        self.capturing_bind_target = None
        self.reference_gray = None
        self.lock = threading.Lock()
        self._build_ui()
        self._load_fields_from_config()
        self._start_hotkey_listener()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def log(self, msg):
        def _app():
            if hasattr(self, "txt_log") and self.txt_log.winfo_exists():
                self.txt_log.config(state="normal")
                self.txt_log.insert(tk.END, msg + "\n")
                self.txt_log.see(tk.END)
                self.txt_log.config(state="disabled")
        try:
            self.root.after(0, _app)
        except Exception:
            pass

    def _build_ui(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(10, 6))
        self.tab_discord = ttk.Frame(self.notebook)
        self.tab_screen = ttk.Frame(self.notebook)
        self.tab_keybinds = ttk.Frame(self.notebook)
        self.tab_status = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_discord, text="Alertes & ID")
        self.notebook.add(self.tab_screen, text="Zone & Detection")
        self.notebook.add(self.tab_keybinds, text="Keybinds")
        self.notebook.add(self.tab_status, text="Surveillance")
        self._build_tab_discord()
        self._build_tab_screen()
        self._build_tab_keybinds()
        self._build_tab_status()
        bot = ttk.Frame(self.root)
        bot.pack(fill="x", padx=12, pady=(0, 10))
        self.btn_toggle = ttk.Button(bot, text="Activer (F3)", command=self.toggle_monitoring)
        self.btn_toggle.pack(side="left", padx=(0, 6))
        self.lbl_state = ttk.Label(bot, text="Etat : Inactif", foreground="#888888")
        self.lbl_state.pack(side="left", padx=(4, 12))
        ttk.Button(bot, text="Sauvegarder", command=self.save_fields).pack(side="right")

    def _build_tab_discord(self):
        pad = {"padx": 12, "pady": 6}
        frm = ttk.LabelFrame(self.tab_discord, text="Discord & Pushover (config locale)")
        frm.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(frm, text="URL Webhook :").grid(row=0, column=0, sticky="w", **pad)
        self.ent_webhook = ttk.Entry(frm, width=36, show="*")
        self.ent_webhook.grid(row=0, column=1, sticky="w", padx=(0, 6))
        self.btn_toggle_hook = ttk.Button(frm, text="Voir", width=7, command=self.toggle_webhook_visibility)
        self.btn_toggle_hook.grid(row=0, column=2)
        ttk.Label(frm, text="ID Discord (tag) :").grid(row=1, column=0, sticky="w", **pad)
        self.ent_user_id = ttk.Entry(frm, width=26)
        self.ent_user_id.grid(row=1, column=1, sticky="w")
        ttk.Label(frm, text="Pushover User Key :").grid(row=2, column=0, sticky="w", **pad)
        self.ent_po_user = ttk.Entry(frm, width=36)
        self.ent_po_user.grid(row=2, column=1, sticky="w", padx=(0, 6))
        ttk.Label(frm, text="Pushover API Token :").grid(row=3, column=0, sticky="w", **pad)
        self.ent_po_token = ttk.Entry(frm, width=36, show="*")
        self.ent_po_token.grid(row=3, column=1, sticky="w", padx=(0, 6))
        self.btn_toggle_po = ttk.Button(frm, text="Voir", width=7, command=self.toggle_pushover_visibility)
        self.btn_toggle_po.grid(row=3, column=2)
        ttk.Button(frm, text="Tester alertes (Discord + Pushover)", command=self.test_ping).grid(row=4, column=1, sticky="w", padx=4, pady=10)

    def _build_tab_screen(self):
        pad = {"padx": 12, "pady": 4}
        frm = ttk.LabelFrame(self.tab_screen, text="Selection de zone + sensibilite")
        frm.pack(fill="both", expand=True, padx=10, pady=10)
        self.lbl_f2_hint = ttk.Label(frm, text="Glisse une zone ou appuie sur F2 pour calibrer\nla zone et la reference (Echap pour annuler).")
        self.lbl_f2_hint.grid(row=0, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(frm, text="Top / Left :").grid(row=1, column=0, sticky="w", **pad)
        tl = ttk.Frame(frm)
        tl.grid(row=1, column=1, sticky="w")
        self.ent_top = ttk.Entry(tl, width=7)
        self.ent_top.pack(side="left", padx=(0, 8))
        self.ent_left = ttk.Entry(tl, width=7)
        self.ent_left.pack(side="left")
        ttk.Button(frm, text="Selectionner zone", command=self.select_zone_interactive).grid(row=1, column=2, padx=6, pady=2)
        ttk.Label(frm, text="Largeur / Hauteur :").grid(row=2, column=0, sticky="w", **pad)
        wh = ttk.Frame(frm)
        wh.grid(row=2, column=1, sticky="w")
        self.ent_width = ttk.Entry(wh, width=7)
        self.ent_width.pack(side="left", padx=(0, 8))
        self.ent_height = ttk.Entry(wh, width=7)
        self.ent_height.pack(side="left")
        ttk.Label(frm, text="Hausse min (+delta) :").grid(row=3, column=0, sticky="w", **pad)
        self.ent_delta = ttk.Entry(frm, width=10)
        self.ent_delta.grid(row=3, column=1, sticky="w")
        self.lbl_base_lum = ttk.Label(frm, text="Luminosite ref : -- | Seuil actif : --")
        self.lbl_base_lum.grid(row=4, column=0, columnspan=3, sticky="w", **pad)
        self.lbl_live_lum = ttk.Label(frm, text="Luminosite actuelle : --")
        self.lbl_live_lum.grid(row=5, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(frm, text="Lire & debug_zone.png", command=self.check_brightness_and_debug).grid(row=5, column=2, padx=6, pady=4)

    def _build_tab_keybinds(self):
        pad = {"padx": 12, "pady": 8}
        frm = ttk.LabelFrame(self.tab_keybinds, text="Raccourcis clavier")
        frm.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(frm, text="Capturer zone + reference :").grid(row=0, column=0, sticky="w", **pad)
        self.ent_bind_capture = ttk.Entry(frm, width=14)
        self.ent_bind_capture.grid(row=0, column=1, sticky="w")
        ttk.Button(frm, text="Changer", command=lambda: self.begin_rebind("capture_zone")).grid(row=0, column=2, padx=6)
        ttk.Label(frm, text="Activer / Desactiver :").grid(row=1, column=0, sticky="w", **pad)
        self.ent_bind_toggle = ttk.Entry(frm, width=14)
        self.ent_bind_toggle.grid(row=1, column=1, sticky="w")
        ttk.Button(frm, text="Changer", command=lambda: self.begin_rebind("toggle_script")).grid(row=1, column=2, padx=6)

    def _build_tab_status(self):
        self.var_only_wf = tk.BooleanVar()
        ttk.Checkbutton(self.tab_status, text="Surveiller uniquement quand Warframe est la fenetre active", variable=self.var_only_wf).pack(anchor="w", padx=12, pady=(10, 4))
        frm_log = ttk.LabelFrame(self.tab_status, text="Journal")
        frm_log.pack(fill="both", expand=True, padx=10, pady=(4, 8))
        self.txt_log = tk.Text(frm_log, height=10, state="disabled", wrap="word")
        self.txt_log.pack(fill="both", expand=True, padx=6, pady=6)

    def select_zone_interactive(self):
        self.root.withdraw()
        self.root.update()
        time.sleep(0.15)
        try:
            rect = select_screen_region(self.root)
        finally:
            self.root.deiconify()
        if not rect:
            self.log("[ZONE] Selection annulee.")
            return
        top, left, width, height = rect
        new_region = {"top": top, "left": left, "width": width, "height": height}
        for ent, val in [(self.ent_top, top), (self.ent_left, left), (self.ent_width, width), (self.ent_height, height)]:
            ent.delete(0, tk.END)
            ent.insert(0, str(val))
        try:
            with mss.mss() as sct:
                gray = grab_gray(sct, new_region)
                lum = float(gray.mean())
            with self.lock:
                self.reference_gray = gray
        except Exception as e:
            lum = None
            self.log(f"[ERREUR CAPTURE ZONE] {e}")
        cfg = self._collect_and_validate(silent=True) or dict(self.cfg)
        cfg["region"] = new_region
        if lum is not None:
            cfg["baseline_brightness"] = round(lum, 2)
        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()
        if lum is not None:
            self.lbl_live_lum.config(text=f"Luminosite actuelle : {lum:.2f}")
            self.log(f"[ZONE] Selectionnee top={top}, left={left}, {width}x{height} | Ref={lum:.2f} (alerte > {compute_trigger_threshold(self.cfg):.2f})")

    def begin_rebind(self, target):
        self.capturing_bind_target = target

    def _start_hotkey_listener(self):
        def on_press(key):
            name = normalize_key_name(key)
            if name:
                self.root.after(0, lambda kname=name: self._handle_key_press(kname))
        self.hotkey_listener = keyboard.Listener(on_press=on_press)
        self.hotkey_listener.daemon = True
        self.hotkey_listener.start()

    def _handle_key_press(self, kname):
        if self.capturing_bind_target is not None:
            target = self.capturing_bind_target
            self.capturing_bind_target = None
            ent = self.ent_bind_capture if target == "capture_zone" else self.ent_bind_toggle
            ent.delete(0, tk.END)
            ent.insert(0, kname)
            cfg = self._collect_and_validate(silent=True)
            if cfg:
                self.cfg = cfg
                save_config(self.cfg)
            self._refresh_hints()
            self.log(f"[KEYBIND] {target} -> {kname.upper()}")
            return
        binds = self.cfg.get("keybinds", {})
        if kname == str(binds.get("capture_zone", "f2")).strip().lower():
            x, y = get_cursor_pos()
            self.apply_capture_at_cursor(x, y)
        elif kname == str(binds.get("toggle_script", "f3")).strip().lower():
            self.toggle_monitoring()

    def _refresh_hints(self):
        tog_u = str(self.cfg.get("keybinds", {}).get("toggle_script", "f3")).strip().upper()
        self.btn_toggle.config(text=f"{'Desactiver' if self.is_running else 'Activer'} ({tog_u})")

    def _update_threshold_label(self):
        base = self.cfg.get("baseline_brightness")
        b_str = f"{base:.2f}" if base is not None else "--"
        self.lbl_base_lum.config(text=f"Luminosite ref : {b_str} | Seuil actif : {compute_trigger_threshold(self.cfg):.2f}")

    def apply_capture_at_cursor(self, x, y):
        try:
            w, h = int(self.ent_width.get().strip()), int(self.ent_height.get().strip())
        except ValueError:
            w, h = 65, 24
        left, top = x - w, y - (h // 2)
        new_region = {"top": top, "left": left, "width": w, "height": h}
        self.ent_left.delete(0, tk.END)
        self.ent_left.insert(0, str(left))
        self.ent_top.delete(0, tk.END)
        self.ent_top.insert(0, str(top))
        try:
            with mss.mss() as sct:
                gray = grab_gray(sct, new_region)
                lum = float(gray.mean())
            with self.lock:
                self.reference_gray = gray
        except Exception as e:
            lum = None
            self.log(f"[ERREUR CAPTURE] {e}")
        cfg = self._collect_and_validate(silent=True) or dict(self.cfg)
        cfg["region"] = new_region
        if lum is not None:
            cfg["baseline_brightness"] = round(lum, 2)
        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()
        if lum is not None:
            self.lbl_live_lum.config(text=f"Luminosite actuelle : {lum:.2f}")
            self.log(f"[CAPTURE] Curseur ({x}, {y}) -> top={top}, left={left} | Lum={lum:.2f}")

    def check_brightness_and_debug(self):
        cfg = self._collect_and_validate()
        if not cfg:
            return
        try:
            with mss.mss() as sct:
                raw = sct.grab(cfg["region"])
                val = float(grab_gray(sct, cfg["region"]).mean())
                mss.tools.to_png(raw.rgb, raw.size, output=DEBUG_IMG_PATH)
            trig = compute_trigger_threshold(cfg)
            self.lbl_live_lum.config(text=f"Luminosite actuelle : {val:.2f} (alerte > {trig:.2f})")
            self.log(f"[TEST] Luminosite = {val:.2f} | Seuil = {trig:.2f} | debug_zone.png cree")
        except Exception as e:
            self.log(f"[ERREUR TEST] {e}")

    def toggle_webhook_visibility(self):
        show = "" if self.ent_webhook.cget("show") == "*" else "*"
        self.ent_webhook.config(show=show)
        self.btn_toggle_hook.config(text="Masquer" if show == "" else "Voir")

    def toggle_pushover_visibility(self):
        show = "" if self.ent_po_token.cget("show") == "*" else "*"
        self.ent_po_token.config(show=show)
        self.btn_toggle_po.config(text="Masquer" if show == "" else "Voir")

    def _load_fields_from_config(self):
        for ent, key in [(self.ent_webhook, "webhook_url"), (self.ent_user_id, "discord_user_id"), (self.ent_po_user, "pushover_user_key"), (self.ent_po_token, "pushover_api_token")]:
            ent.delete(0, tk.END)
            ent.insert(0, str(self.cfg.get(key, "")))
        reg = self.cfg.get("region", {})
        for ent, key, dft in [(self.ent_top, "top", 514), (self.ent_left, "left", 341), (self.ent_width, "width", 65), (self.ent_height, "height", 24)]:
            ent.delete(0, tk.END)
            ent.insert(0, str(reg.get(key, dft)))
        self.ent_delta.delete(0, tk.END)
        self.ent_delta.insert(0, str(self.cfg.get("brightness_delta", 5.0)))
        binds = self.cfg.get("keybinds", {})
        self.ent_bind_capture.delete(0, tk.END)
        self.ent_bind_capture.insert(0, str(binds.get("capture_zone", "f2")))
        self.ent_bind_toggle.delete(0, tk.END)
        self.ent_bind_toggle.insert(0, str(binds.get("toggle_script", "f3")))
        self.var_only_wf.set(bool(self.cfg.get("only_when_warframe_focused", True)))
        self._update_threshold_label()
        self._refresh_hints()

    def _collect_and_validate(self, silent=False):
        try:
            top, left = int(self.ent_top.get().strip()), int(self.ent_left.get().strip())
            width, height = int(self.ent_width.get().strip()), int(self.ent_height.get().strip())
            delta = float(self.ent_delta.get().strip().replace(",", "."))
        except ValueError:
            if not silent:
                messagebox.showerror("Erreur de saisie", "Top, Left, Largeur, Hauteur et Hausse min doivent etre des nombres.")
            return None
        if width <= 0 or height <= 0:
            if not silent:
                messagebox.showerror("Erreur de saisie", "La largeur et la hauteur doivent etre superieures a 0.")
            return None
        cfg = dict(self.cfg)
        cfg["webhook_url"] = self.ent_webhook.get().strip()
        cfg["discord_user_id"] = self.ent_user_id.get().strip()
        cfg["pushover_user_key"] = self.ent_po_user.get().strip()
        cfg["pushover_api_token"] = self.ent_po_token.get().strip()
        cfg["region"] = {"top": top, "left": left, "width": width, "height": height}
        cfg["brightness_delta"] = delta
        cfg["only_when_warframe_focused"] = bool(self.var_only_wf.get())
        cfg["keybinds"] = {"capture_zone": self.ent_bind_capture.get().strip().lower() or "f2", "toggle_script": self.ent_bind_toggle.get().strip().lower() or "f3"}
        return cfg

    def save_fields(self):
        cfg = self._collect_and_validate()
        if cfg:
            self.cfg = cfg
            save_config(self.cfg)
            self._update_threshold_label()
            self._refresh_hints()
            self.log("Parametres enregistres localement dans config.json.")

    def _dispatch_alerts(self, cfg):
        send_discord_alert(cfg.get("webhook_url", ""), cfg.get("discord_user_id", ""), self.log)
        send_pushover_alert(cfg.get("pushover_user_key", ""), cfg.get("pushover_api_token", ""), "WF Market checker", "Nouveau message / MP detecte !", self.log)

    def test_ping(self):
        cfg = self._collect_and_validate()
        if cfg:
            self.cfg = cfg
            save_config(self.cfg)
            self.log("[TEST] Envoi des alertes en cours...")
            threading.Thread(target=self._dispatch_alerts, args=(cfg,), daemon=True).start()

    def toggle_monitoring(self):
        if self.is_running:
            self.stop_monitoring()
        else:
            self.start_monitoring()

    def start_monitoring(self):
        if self.is_running:
            return
        cfg = self._collect_and_validate()
        if not cfg:
            return
        try:
            with mss.mss() as sct:
                gray = grab_gray(sct, cfg["region"])
                lum = float(gray.mean())
            with self.lock:
                self.reference_gray = gray
            if cfg.get("baseline_brightness") is None:
                cfg["baseline_brightness"] = round(lum, 2)
        except Exception as e:
            self.log(f"[ERREUR INIT CAPTURE] {e}")
        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()
        self.stop_event.clear()
        self.is_running = True
        self.lbl_state.config(text="Etat : Actif", foreground="#1a7f37")
        self._refresh_hints()
        self.log(f"Surveillance activee (seuil luminosite : > {compute_trigger_threshold(cfg):.2f}).")
        self.worker_thread = threading.Thread(target=self._monitor_loop, args=(cfg,), daemon=True)
        self.worker_thread.start()

    def stop_monitoring(self):
        if self.is_running:
            self.stop_event.set()

    def _monitor_loop(self, cfg):
        region = cfg["region"]
        threshold = compute_trigger_threshold(cfg)
        px_thresh = float(cfg.get("pixel_diff_threshold", 12.0))
        min_ratio = float(cfg.get("min_changed_ratio", 0.015))
        interval = float(cfg.get("check_interval", 0.5))
        cooldown = float(cfg.get("cooldown", 15.0))
        only_wf = bool(cfg.get("only_when_warframe_focused", True))
        last_alert = 0.0
        try:
            with mss.mss() as sct:
                while not self.stop_event.is_set():
                    if only_wf and not is_warframe_active():
                        time.sleep(interval)
                        continue
                    current_gray = grab_gray(sct, region)
                    current_lum = float(current_gray.mean())
                    with self.lock:
                        ref_gray = self.reference_gray
                    changed_ratio = 0.0
                    pixel_triggered = False
                    if ref_gray is not None and ref_gray.shape == current_gray.shape:
                        changed_ratio = float(np.mean(np.abs(current_gray - ref_gray) > px_thresh))
                        pixel_triggered = changed_ratio >= min_ratio
                    now = time.time()
                    if (current_lum > threshold or pixel_triggered) and (now - last_alert) > cooldown:
                        self.log(f"[ALERTE] Lum={current_lum:.2f} (seuil {threshold:.2f}) | Pixels modifies={changed_ratio * 100:.1f}%")
                        try:
                            winsound.Beep(1000, 400)
                        except Exception:
                            pass
                        self._dispatch_alerts(cfg)
                        last_alert = now
                    time.sleep(interval)
        except Exception as e:
            self.log(f"[ERREUR] {e}")
        finally:
            self.root.after(0, self._on_stopped)

    def _on_stopped(self):
        self.is_running = False
        self.lbl_state.config(text="Etat : Inactif", foreground="#888888")
        self._refresh_hints()
        self.log("Surveillance desactivee.")

    def on_close(self):
        self.stop_event.set()
        if self.hotkey_listener:
            try:
                self.hotkey_listener.stop()
            except Exception:
                pass
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = WarframeAlertApp(root)
    root.mainloop()
