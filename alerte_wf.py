import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import winsound
import mss
import numpy as np
from pynput import keyboard
import requests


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
    "region": {"top": 514, "left": 341, "width": 65, "height": 24},
    "baseline_brightness": None,
    "brightness_delta": 5.0,
    "brightness_threshold": 42.0,
    "check_interval": 0.5,
    "cooldown": 15.0,
    "only_when_warframe_focused": True,
    "keybinds": {
        "capture_zone": "f2",
        "toggle_script": "f3",
    },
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
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    length = user32.GetWindowTextLengthW(hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buff, length + 1)
    return "warframe" in buff.value.lower()


def get_mean_brightness(sct, region):
    img = np.array(sct.grab(region))
    rgb = img[:, :, :3]
    return float(rgb.mean())


def compute_trigger_threshold(cfg):
    delta = float(cfg.get("brightness_delta", 5.0))
    base = cfg.get("baseline_brightness")
    fallback = float(cfg.get("brightness_threshold", 42.0))
    if base is not None:
        return max(float(base) + delta, fallback)
    return fallback


def build_payload(user_id):
    user_id = user_id.strip()
    if user_id:
        return {
            "content": f"<@{user_id}> Vous avez un nouveau message",
            "allowed_mentions": {"users": [user_id]},
        }
    return {"content": "Vous avez un nouveau message"}


def send_discord_alert(webhook_url, user_id, log_fn):
    webhook_url = webhook_url.strip()
    if not webhook_url:
        log_fn("[INFO] Aucun webhook renseigné : son joué uniquement.")
        return
    try:
        resp = requests.post(
            webhook_url,
            json=build_payload(user_id),
            timeout=5,
        )
        if 200 <= resp.status_code < 300:
            log_fn("[DISCORD] Notification envoyée !")
        else:
            log_fn(f"[ERREUR DISCORD] Code HTTP {resp.status_code}")
    except Exception as e:
        log_fn(f"[ERREUR DISCORD] {e}")


class WarframeAlertApp:
    def __init__(self, root):
        self.root = root
        self.root.title("WF Market checker")
        self.root.geometry("510x455")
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

        self._build_ui()
        self._load_fields_from_config()
        self._start_hotkey_listener()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(10, 6))

        self.tab_discord = ttk.Frame(self.notebook)
        self.tab_screen = ttk.Frame(self.notebook)
        self.tab_keybinds = ttk.Frame(self.notebook)
        self.tab_status = ttk.Frame(self.notebook)

        self.notebook.add(self.tab_discord, text="Webhook & ID")
        self.notebook.add(self.tab_screen, text="Zone & Luminosité")
        self.notebook.add(self.tab_keybinds, text="Keybinds")
        self.notebook.add(self.tab_status, text="Surveillance")

        self._build_tab_discord()
        self._build_tab_screen()
        self._build_tab_keybinds()
        self._build_tab_status()

        frm_bottom = ttk.Frame(self.root)
        frm_bottom.pack(fill="x", padx=12, pady=(0, 10))

        self.btn_toggle = ttk.Button(frm_bottom, text="Activer (F3)", command=self.toggle_monitoring)
        self.btn_toggle.pack(side="left", padx=(0, 6))

        self.lbl_state = ttk.Label(frm_bottom, text="État : Inactif", foreground="#888888")
        self.lbl_state.pack(side="left", padx=(4, 12))

        ttk.Button(frm_bottom, text="Sauvegarder", command=self.save_fields).pack(side="right")

    def _build_tab_discord(self):
        pad = {"padx": 12, "pady": 6}
        frm = ttk.LabelFrame(self.tab_discord, text="Configuration locale (non partagée)")
        frm.pack(fill="both", expand=True, padx=10, pady=10)

        ttk.Label(frm, text="URL Webhook :").grid(row=0, column=0, sticky="w", **pad)
        self.ent_webhook = ttk.Entry(frm, width=42, show="*")
        self.ent_webhook.grid(row=0, column=1, sticky="w", padx=(0, 6))

        self.btn_toggle_hook = ttk.Button(frm, text="Voir", width=7, command=self.toggle_webhook_visibility)
        self.btn_toggle_hook.grid(row=0, column=2)

        ttk.Label(frm, text="ID Discord (tag) :").grid(row=1, column=0, sticky="w", **pad)
        self.ent_user_id = ttk.Entry(frm, width=28)
        self.ent_user_id.grid(row=1, column=1, sticky="w")

        ttk.Button(frm, text="Tester le ping Discord", command=self.test_ping).grid(
            row=2, column=1, sticky="w", padx=4, pady=10
        )

        ttk.Label(
            frm,
            text="Astuce : clic droit sur ton profil Discord (mode développeur actif)\n-> Copier l'identifiant utilisateur. Tout reste dans config.json.",
            foreground="#555555",
        ).grid(row=3, column=0, columnspan=3, sticky="w", **pad)

    def _build_tab_screen(self):
        pad = {"padx": 12, "pady": 4}
        frm = ttk.LabelFrame(self.tab_screen, text="Calibration curseur + luminosité")
        frm.pack(fill="both", expand=True, padx=10, pady=10)

        self.lbl_f2_hint = ttk.Label(
            frm,
            text="Place ton curseur à la cible puis appuie sur F2\npour enregistrer la position et la luminosité de référence.",
        )
        self.lbl_f2_hint.grid(row=0, column=0, columnspan=3, sticky="w", **pad)

        ttk.Label(frm, text="Top / Left :").grid(row=1, column=0, sticky="w", **pad)
        sub_tl = ttk.Frame(frm)
        sub_tl.grid(row=1, column=1, sticky="w")
        self.ent_top = ttk.Entry(sub_tl, width=7)
        self.ent_top.pack(side="left", padx=(0, 8))
        self.ent_left = ttk.Entry(sub_tl, width=7)
        self.ent_left.pack(side="left")

        ttk.Label(frm, text="Largeur / Hauteur :").grid(row=2, column=0, sticky="w", **pad)
        sub_wh = ttk.Frame(frm)
        sub_wh.grid(row=2, column=1, sticky="w")
        self.ent_width = ttk.Entry(sub_wh, width=7)
        self.ent_width.pack(side="left", padx=(0, 8))
        self.ent_height = ttk.Entry(sub_wh, width=7)
        self.ent_height.pack(side="left")

        ttk.Label(frm, text="Hausse min (+delta) :").grid(row=3, column=0, sticky="w", **pad)
        self.ent_delta = ttk.Entry(frm, width=10)
        self.ent_delta.grid(row=3, column=1, sticky="w")

        self.lbl_base_lum = ttk.Label(frm, text="Luminosité réf : -- | Seuil actif : --")
        self.lbl_base_lum.grid(row=4, column=0, columnspan=2, sticky="w", **pad)

        self.lbl_live_lum = ttk.Label(frm, text="Luminosité actuelle : --")
        self.lbl_live_lum.grid(row=5, column=0, columnspan=2, sticky="w", **pad)

        ttk.Button(frm, text="Lire & debug_zone.png", command=self.check_brightness_and_debug).grid(
            row=5, column=2, padx=6, pady=4
        )

    def _build_tab_keybinds(self):
        pad = {"padx": 12, "pady": 8}
        frm = ttk.LabelFrame(self.tab_keybinds, text="Raccourcis clavier (personnalisables)")
        frm.pack(fill="both", expand=True, padx=10, pady=10)

        ttk.Label(frm, text="Capturer zone + luminosité :").grid(row=0, column=0, sticky="w", **pad)
        self.ent_bind_capture = ttk.Entry(frm, width=14)
        self.ent_bind_capture.grid(row=0, column=1, sticky="w")
        self.btn_rebind_capture = ttk.Button(
            frm, text="Changer", command=lambda: self.begin_rebind("capture_zone")
        )
        self.btn_rebind_capture.grid(row=0, column=2, padx=6)

        ttk.Label(frm, text="Activer / Désactiver script :").grid(row=1, column=0, sticky="w", **pad)
        self.ent_bind_toggle = ttk.Entry(frm, width=14)
        self.ent_bind_toggle.grid(row=1, column=1, sticky="w")
        self.btn_rebind_toggle = ttk.Button(
            frm, text="Changer", command=lambda: self.begin_rebind("toggle_script")
        )
        self.btn_rebind_toggle.grid(row=1, column=2, padx=6)

        self.lbl_rebind_status = ttk.Label(
            frm,
            text="Par défaut : F2 pour capturer la zone, F3 pour activer/désactiver.\nClique sur « Changer » puis appuie sur la touche souhaitée.",
            foreground="#555555",
        )
        self.lbl_rebind_status.grid(row=2, column=0, columnspan=3, sticky="w", **pad)

    def _build_tab_status(self):
        self.var_only_wf = tk.BooleanVar()
        ttk.Checkbutton(
            self.tab_status,
            text="Surveiller uniquement quand Warframe est la fenêtre active",
            variable=self.var_only_wf,
        ).pack(anchor="w", padx=12, pady=(10, 4))

        frm_log = ttk.LabelFrame(self.tab_status, text="Journal")
        frm_log.pack(fill="both", expand=True, padx=10, pady=(4, 8))

        self.txt_log = tk.Text(frm_log, height=10, state="disabled", wrap="word")
        self.txt_log.pack(fill="both", expand=True, padx=6, pady=6)

    def begin_rebind(self, target):
        self.capturing_bind_target = target
        label = "Capturer zone" if target == "capture_zone" else "Activer/Désactiver"
        self.lbl_rebind_status.config(
            text=f"Appuie sur la nouvelle touche pour « {label} »...",
            foreground="#b35900",
        )

    def _start_hotkey_listener(self):
        def on_press(key):
            name = normalize_key_name(key)
            if not name:
                return
            self.root.after(0, lambda kname=name: self._handle_key_press(kname))

        self.hotkey_listener = keyboard.Listener(on_press=on_press)
        self.hotkey_listener.daemon = True
        self.hotkey_listener.start()

    def _handle_key_press(self, kname):
        if self.capturing_bind_target is not None:
            target = self.capturing_bind_target
            self.capturing_bind_target = None
            if target == "capture_zone":
                self.ent_bind_capture.delete(0, tk.END)
                self.ent_bind_capture.insert(0, kname)
            elif target == "toggle_script":
                self.ent_bind_toggle.delete(0, tk.END)
                self.ent_bind_toggle.insert(0, kname)

            cfg = self._collect_and_validate(silent=True)
            if cfg:
                self.cfg = cfg
                save_config(self.cfg)
            self._refresh_hints()
            self.lbl_rebind_status.config(
                text=f"Touche enregistrée : {kname.upper()} (sauvegardé dans config.json).",
                foreground="#555555",
            )
            self.log(f"[KEYBIND] {target} -> {kname.upper()}")
            return

        binds = self.cfg.get("keybinds", {})
        cap_key = str(binds.get("capture_zone", "f2")).strip().lower()
        tog_key = str(binds.get("toggle_script", "f3")).strip().lower()

        if kname == cap_key:
            x, y = get_cursor_pos()
            self.apply_capture_at_cursor(x, y)
        elif kname == tog_key:
            self.toggle_monitoring()

    def _refresh_hints(self):
        binds = self.cfg.get("keybinds", {})
        cap_u = str(binds.get("capture_zone", "f2")).strip().upper()
        tog_u = str(binds.get("toggle_script", "f3")).strip().upper()
        self.lbl_f2_hint.config(
            text=f"Place ton curseur à la cible puis appuie sur {cap_u}\npour enregistrer la position et la luminosité de référence."
        )
        self.btn_toggle.config(
            text=f"{'Désactiver' if self.is_running else 'Activer'} ({tog_u})"
        )

    def _update_threshold_label(self):
        base = self.cfg.get("baseline_brightness")
        trig = compute_trigger_threshold(self.cfg)
        base_str = f"{base:.2f}" if base is not None else "--"
        self.lbl_base_lum.config(text=f"Luminosité réf : {base_str} | Seuil actif : {trig:.2f}")

    def apply_capture_at_cursor(self, x, y):
        try:
            w = int(self.ent_width.get().strip())
            h = int(self.ent_height.get().strip())
        except ValueError:
            w, h = 65, 24

        left = max(0, x - w)
        top = max(0, y - (h // 2))
        new_region = {"top": top, "left": left, "width": w, "height": h}

        self.ent_left.delete(0, tk.END)
        self.ent_left.insert(0, str(left))
        self.ent_top.delete(0, tk.END)
        self.ent_top.insert(0, str(top))

        try:
            with mss.MSS() as sct:
                lum = get_mean_brightness(sct, new_region)
        except Exception as e:
            lum = None
            self.log(f"[ERREUR CAPTURE] {e}")

        cfg = self._collect_and_validate(silent=True)
        if not cfg:
            cfg = dict(self.cfg)
            cfg["region"] = new_region
        if lum is not None:
            cfg["baseline_brightness"] = round(lum, 2)

        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()

        if lum is not None:
            self.lbl_live_lum.config(text=f"Luminosité actuelle : {lum:.2f}")
            self.log(
                f"[CAPTURE] Curseur ({x}, {y}) -> top={top}, left={left} | "
                f"Luminosité={lum:.2f} (alerte > {compute_trigger_threshold(self.cfg):.2f})"
            )

    def check_brightness_and_debug(self):
        cfg = self._collect_and_validate()
        if not cfg:
            return
        try:
            with mss.MSS() as sct:
                raw = sct.grab(cfg["region"])
                rgb = np.array(raw)[:, :, :3]
                val = float(rgb.mean())
                mss.tools.to_png(raw.rgb, raw.size, output=DEBUG_IMG_PATH)
            trig = compute_trigger_threshold(cfg)
            self.lbl_live_lum.config(text=f"Luminosité actuelle : {val:.2f} (alerte > {trig:.2f})")
            self.log(f"[TEST] Luminosité = {val:.2f} | Seuil = {trig:.2f} | debug_zone.png créé")
        except Exception as e:
            self.log(f"[ERREUR TEST] {e}")

    def toggle_webhook_visibility(self):
        if self.ent_webhook.cget("show") == "*":
            self.ent_webhook.config(show="")
            self.btn_toggle_hook.config(text="Masquer")
        else:
            self.ent_webhook.config(show="*")
            self.btn_toggle_hook.config(text="Voir")

    def _load_fields_from_config(self):
        self.ent_webhook.delete(0, tk.END)
        self.ent_webhook.insert(0, self.cfg.get("webhook_url", ""))

        self.ent_user_id.delete(0, tk.END)
        self.ent_user_id.insert(0, str(self.cfg.get("discord_user_id", "")))

        reg = self.cfg.get("region", {})
        self.ent_top.delete(0, tk.END)
        self.ent_top.insert(0, str(reg.get("top", 514)))

        self.ent_left.delete(0, tk.END)
        self.ent_left.insert(0, str(reg.get("left", 341)))

        self.ent_width.delete(0, tk.END)
        self.ent_width.insert(0, str(reg.get("width", 65)))

        self.ent_height.delete(0, tk.END)
        self.ent_height.insert(0, str(reg.get("height", 24)))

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
            top = int(self.ent_top.get().strip())
            left = int(self.ent_left.get().strip())
            width = int(self.ent_width.get().strip())
            height = int(self.ent_height.get().strip())
            delta = float(self.ent_delta.get().strip())
        except ValueError:
            if not silent:
                messagebox.showerror("Erreur de saisie", "Top, Left, Largeur, Hauteur et Hausse min doivent être des nombres.")
            return None

        if width <= 0 or height <= 0:
            if not silent:
                messagebox.showerror("Erreur de saisie", "La largeur et la hauteur doivent être supérieures à 0.")
            return None

        cap_key = self.ent_bind_capture.get().strip().lower() or "f2"
        tog_key = self.ent_bind_toggle.get().strip().lower() or "f3"

        cfg = dict(self.cfg)
        cfg["webhook_url"] = self.ent_webhook.get().strip()
        cfg["discord_user_id"] = self.ent_user_id.get().strip()
        cfg["region"] = {"top": top, "left": left, "width": width, "height": height}
        cfg["brightness_delta"] = delta
        cfg["only_when_warframe_focused"] = bool(self.var_only_wf.get())
        cfg["keybinds"] = {"capture_zone": cap_key, "toggle_script": tog_key}
        return cfg

    def save_fields(self):
        cfg = self._collect_and_validate()
        if not cfg:
            return
        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()
        self._refresh_hints()
        self.log("Paramètres enregistrés localement dans config.json.")

    def log(self, message):
        def _append():
            self.txt_log.config(state="normal")
            self.txt_log.insert(tk.END, f"{message}\n")
            self.txt_log.see(tk.END)
            self.txt_log.config(state="disabled")

        self.root.after(0, _append)

    def test_ping(self):
        cfg = self._collect_and_validate()
        if not cfg:
            return
        self.cfg = cfg
        save_config(self.cfg)
        threading.Thread(
            target=send_discord_alert,
            args=(cfg["webhook_url"], cfg["discord_user_id"], self.log),
            daemon=True,
        ).start()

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

        if cfg.get("baseline_brightness") is None:
            try:
                with mss.MSS() as sct:
                    cfg["baseline_brightness"] = round(get_mean_brightness(sct, cfg["region"]), 2)
            except Exception:
                pass

        self.cfg = cfg
        save_config(self.cfg)
        self._update_threshold_label()

        self.stop_event.clear()
        self.is_running = True
        self.lbl_state.config(text="État : Actif", foreground="#1a7f37")
        self._refresh_hints()
        self.log(f"Surveillance activée (seuil d'alerte : > {compute_trigger_threshold(cfg):.2f}).")

        self.worker_thread = threading.Thread(target=self._monitor_loop, args=(cfg,), daemon=True)
        self.worker_thread.start()

    def stop_monitoring(self):
        if not self.is_running:
            return
        self.stop_event.set()

    def _monitor_loop(self, cfg):
        region = cfg["region"]
        threshold = compute_trigger_threshold(cfg)
        interval = float(cfg.get("check_interval", 0.5))
        cooldown = float(cfg.get("cooldown", 15.0))
        only_wf = bool(cfg.get("only_when_warframe_focused", True))
        webhook_url = cfg["webhook_url"]
        user_id = cfg["discord_user_id"]
        last_alert = 0.0

        try:
            with mss.MSS() as sct:
                while not self.stop_event.is_set():
                    if only_wf and not is_warframe_active():
                        time.sleep(interval)
                        continue

                    current = get_mean_brightness(sct, region)
                    now = time.time()

                    if current > threshold and (now - last_alert) > cooldown:
                        self.log(f"[ALERTE] Luminosité en hausse : {current:.2f} (> {threshold:.2f})")
                        try:
                            winsound.Beep(1000, 400)
                        except Exception:
                            pass
                        send_discord_alert(webhook_url, user_id, self.log)
                        last_alert = now

                    time.sleep(interval)
        except Exception as e:
            self.log(f"[ERREUR] {e}")
        finally:
            self.root.after(0, self._on_stopped)

    def _on_stopped(self):
        self.is_running = False
        self.lbl_state.config(text="État : Inactif", foreground="#888888")
        self._refresh_hints()
        self.log("Surveillance désactivée.")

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