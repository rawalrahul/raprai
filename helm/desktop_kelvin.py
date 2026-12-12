"""
helm/desktop_kelvin.py — Kelvin on your desktop, like Codex Pets.

A small, frameless, always-on-top window showing an animated Kelvin that
follows what RAPR's AIs are doing (helm/kelvin_status.py). He's always around,
like an assistant: he starts with Windows (helm/autostart.py), stays awake
while you're at your PC (he only naps after 10 minutes without keyboard or
mouse), and speaks up in a speech bubble when something is for you: your
brief and check-ins, approvals, and finished work while RAPR's window is
closed (helm/kelvin_voice.py). Users can:
  - click Kelvin to ask him anything; the answer shows in his bubble
    (or open RAPR when an approval waits)
  - click the bubble to open that part of RAPR, ✕ to dismiss it
  - drag Kelvin anywhere (position is remembered, across monitors)
  - double-click to open RAPR AI
  - scroll the mouse wheel over Kelvin to make him bigger or smaller
  - hover for a ✕ that hides him
  - right-click for a menu (status, Ask Kelvin, Open RAPR AI, Size, Show, Hide for 1 hour, Hide)

KELVIN_DESKTOP_PET picks when Kelvin is on screen: "1" always (default),
"working" only while an AI is working or needs you, "0" never.
KELVIN_DESKTOP_SIZE is small, medium (default) or large. Both are also in the
tray menu ("Kelvin on desktop") and Settings, so he can be brought back any time.

Built on Tkinter. The animation is pre-rendered from frontend2/js/kelvin.js into
sprite strips frontend2/assets/kelvin/pet-<mood>.png by
scripts/render_kelvin_assets.cjs.
Windows uses a colour-key for the transparent background; elsewhere Kelvin
sits on a small dark tile.
"""

import json
import logging
import os
import queue
import sys
import threading
from typing import Callable, Optional

from helm.paths import PROJECT_ROOT, user_data_dir

logger = logging.getLogger("helm")

ASSET_DIR = PROJECT_ROOT / "frontend2" / "assets" / "kelvin"
PET_W, PET_H = 160, 170
FRAME_MS = 75
KEY_COLOR = (255, 0, 254)          # colour-key for the transparent window background
KEY_HEX = "#ff00fe"
FALLBACK_BG = (24, 22, 20)        # non-Windows: Kelvin sits on a dark tile
ALPHA_CUTOFF = 110                # colour-key windows have no partial transparency
SLEEP_AFTER_SECONDS = 10 * 60     # away from keyboard and mouse this long: Kelvin naps
POKE_MS = 1200
CLICK_DELAY_MS = 280              # wait this long before a click counts as a click, not a double-click
BUBBLE_WRAP = 230
BUBBLE_BG = "#1f1a14"
BUBBLE_FG = "#f6efe3"
BUBBLE_ACCENT = {"brief": "#f2b33d", "approval": "#5b9cf5", "error": "#f87171",
                 "done": "#34d399", "reply": "#f6efe3", "thinking": "#8a8070"}
DRAG_THRESHOLD = 4
PET_MOODS = ("idle", "working", "thinking", "approval", "done", "error", "sleeping")
MOVE_SECONDS = 7                  # a different move for the same mood after this long

SIZES = {"small": 0.5, "medium": 0.75, "large": 1.0}
SIZE_ORDER = ("small", "medium", "large")
DEFAULT_SIZE = "medium"
MODES = ("always", "working", "off")
MODE_LABELS = {"always": "Always", "working": "Only while AI works", "off": "Hidden"}
SNOOZE_SECONDS = 60 * 60
# Moods that bring Kelvin out in "working" mode ("done" lingers a few seconds, then he leaves).
BUSY_MOODS = ("working", "thinking", "approval", "error", "done")


def pet_mode() -> str:
    """always | working | off, from KELVIN_DESKTOP_PET."""
    raw = os.environ.get("KELVIN_DESKTOP_PET", "1").strip().lower()
    if raw in ("0", "false", "no", "off", "hidden"):
        return "off"
    if raw in ("working", "auto", "busy"):
        return "working"
    return "always"


def pet_enabled() -> bool:
    return pet_mode() != "off"


def pet_size() -> str:
    raw = os.environ.get("KELVIN_DESKTOP_SIZE", DEFAULT_SIZE).strip().lower()
    return raw if raw in SIZES else DEFAULT_SIZE


def pet_box(size: Optional[str] = None) -> tuple:
    """Window size in pixels for a Kelvin size."""
    f = SIZES[size or pet_size()]
    return round(PET_W * f), round(PET_H * f)


def next_size(size: str, step: int) -> str:
    i = SIZE_ORDER.index(size) + step
    return SIZE_ORDER[min(max(i, 0), len(SIZE_ORDER) - 1)]


def should_show(mode: str, mood: str, snoozed: bool, speaking: bool = False) -> bool:
    """Is Kelvin on screen right now? (speaking: he has something to tell you)"""
    if mode == "off":
        return False
    if mood == "approval":
        return True          # an approval waiting always gets a Kelvin, even when snoozed
    if snoozed:
        return False
    return mode == "always" or mood in BUSY_MOODS or speaking


def user_away_seconds() -> Optional[float]:
    """Seconds since the last keyboard or mouse input (Windows), else None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except (AttributeError, OSError):
        return None


def resize_anchor(x: int, y: int, old: tuple, new: tuple) -> tuple:
    """Keep the bottom-right corner where it was, so Kelvin grows up and left."""
    return x + old[0] - new[0], y + old[1] - new[1]


def state_file():
    return user_data_dir() / "kelvin_desktop.json"


def load_position() -> Optional[tuple]:
    try:
        data = json.loads(state_file().read_text())
        return int(data["x"]), int(data["y"])
    except Exception:
        return None


def save_position(x: int, y: int) -> None:
    try:
        state_file().write_text(json.dumps({"x": int(x), "y": int(y)}))
    except Exception as exc:
        logger.debug("Could not save desktop Kelvin position: %s", exc)


def clamp_position(x: int, y: int, screen: tuple, box: Optional[tuple] = None) -> tuple:
    """Keep at least part of Kelvin on screen (e.g. after a monitor was unplugged).

    screen = (left, top, width, height) of the whole virtual desktop.
    """
    left, top, width, height = screen
    w = (box or (PET_W, PET_H))[0]
    margin = 40
    x = min(max(x, left - w + margin), left + width - margin)
    y = min(max(y, top), top + height - margin)
    return x, y


def default_position(screen: tuple, box: Optional[tuple] = None) -> tuple:
    """Bottom-right corner, above the taskbar."""
    left, top, width, height = screen
    w, h = box or (PET_W, PET_H)
    return left + width - w - 24, top + height - h - 64


def pet_mood(status, now: Optional[float] = None, away: Optional[float] = None) -> str:
    """Kelvin's mood. away = seconds since your last keyboard/mouse input, when known:
    he then naps only while you're away, not just because the AIs are quiet."""
    mood = status.mood(now)
    quiet = away if away is not None else status.idle_seconds(now)
    if mood == "idle" and quiet > SLEEP_AFTER_SECONDS:
        return "sleeping"
    counts = status.counts()
    if mood == "working" and not (counts["pipelines"] or counts["groups"]) and not status.acting(now):
        return "thinking"   # waiting on the AI; group chats, pipelines and AIs running commands are "working"
    return mood


def strip_path(mood: str, move: int = 0):
    """pet-<mood>.png is the first move; pet-<mood>-1.png, -2.png… are the others."""
    return ASSET_DIR / (f"pet-{mood}.png" if not move else f"pet-{mood}-{move}.png")


def move_count(mood: str) -> int:
    """How many moves (sprite strips) this mood has."""
    n = 1
    while strip_path(mood, n).exists():
        n += 1
    return n


def next_move(current: int, count: int, rnd=None) -> int:
    """A different move from the current one (the same one when there's only one)."""
    import random
    if count <= 1:
        return 0
    return (current + 1 + (rnd or random).randrange(count - 1)) % count


def load_strip(mood: str, box: Optional[tuple] = None, move: int = 0):
    """Return the RGBA frames for one mood (and move) from its sprite strip, scaled to box."""
    from PIL import Image
    strip = Image.open(strip_path(mood, move)).convert("RGBA")
    count = max(1, strip.width // PET_W)
    frames = [strip.crop((i * PET_W, 0, (i + 1) * PET_W, PET_H)) for i in range(count)]
    if box and tuple(box) != (PET_W, PET_H):
        frames = [f.resize(box, Image.LANCZOS) for f in frames]
    return frames


def flatten(frame, background=KEY_COLOR):
    """Flatten an RGBA frame onto a solid background, with a hard alpha cut.

    Colour-key transparency is all-or-nothing, so soft edges and the drop
    shadow are dropped instead of being blended into a magenta fringe.
    """
    from PIL import Image
    bg = Image.new("RGB", frame.size, background)
    mask = frame.getchannel("A").point(lambda a: 255 if a >= ALPHA_CUTOFF else 0)
    bg.paste(frame.convert("RGB"), (0, 0), mask)
    return bg


def _virtual_screen(root) -> tuple:
    if sys.platform == "win32":
        try:
            import ctypes
            m = ctypes.windll.user32.GetSystemMetrics
            return m(76), m(77), m(78), m(79)  # SM_X/YVIRTUALSCREEN, SM_CX/CYVIRTUALSCREEN
        except (AttributeError, OSError):
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


class DesktopKelvin:
    """The floating Kelvin window. Tk lives entirely on its own thread."""

    def __init__(self, status, open_ui: Callable[..., None],
                 set_enabled: Optional[Callable[[bool], None]] = None,
                 transparent: Optional[bool] = None,
                 on_hidden: Optional[Callable[[str], None]] = None,
                 notify: Optional[Callable[[str, str], None]] = None,
                 get_loop: Optional[Callable[[], object]] = None,
                 has_windows: Optional[Callable[[], bool]] = None,
                 ask_fn: Optional[Callable] = None):
        self.status = status
        self.open_ui = open_ui
        self.notify = notify or (lambda title, message: None)
        self.get_loop = get_loop or (lambda: None)
        self.has_windows = has_windows or (lambda: False)
        self.ask_fn = ask_fn
        self.set_enabled = set_enabled or (lambda on: os.environ.__setitem__("KELVIN_DESKTOP_PET", "1" if on else "0"))
        self.on_hidden = on_hidden or (lambda message: None)
        self.transparent = (sys.platform == "win32") if transparent is None else transparent
        self.root = None
        self.ready = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._frames: dict = {}
        self._mood = None
        self._frame = 0
        self._move = 0
        self._move_since = 0.0
        self._poke_until = 0.0
        self._press = None
        self._dragged_to = None
        self._shown = None
        self._size = None
        self._snooze_until = 0.0
        # Speech bubble: Says arrive from the server's thread, Tk shows them on its own.
        self._says: "queue.SimpleQueue" = queue.SimpleQueue()
        self._bubble = None            # the kelvin_voice.Say on screen
        self._bubble_win = None
        self._ask_win = None
        self._asking = False
        self._click_job = None
        if hasattr(status, "watch"):
            status.watch(self._on_event)

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="desktop-kelvin")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            self._build()
            self.ready.set()
            self.root.mainloop()
        except Exception as exc:
            logger.warning("Desktop Kelvin unavailable: %s", exc)
            self.ready.set()
        finally:
            # Tk objects must be released on the thread that created them,
            # or Tcl aborts when Python later collects them elsewhere.
            import gc
            self._frames.clear()
            self._bubble_win = self._ask_win = None
            self.__dict__.pop("_bubble_frame", None)
            self.__dict__.pop("_bubble_text", None)
            self.__dict__.pop("_ask_entry", None)
            self.label = self.menu = self.root = None
            gc.collect()

    def _build(self) -> None:
        import tkinter as tk

        tk.NoDefaultRoot()  # keep no hidden global reference to this thread's Tk
        root = tk.Tk()
        root.withdraw()
        root.title("Kelvin")
        root.overrideredirect(True)          # no title bar, no taskbar button
        root.attributes("-topmost", True)
        bg_hex = KEY_HEX if self.transparent else "#%02x%02x%02x" % FALLBACK_BG
        root.configure(bg=bg_hex)
        if self.transparent:
            root.attributes("-transparentcolor", KEY_HEX)
        self.label = tk.Label(root, bd=0, highlightthickness=0, bg=bg_hex, cursor="hand2")
        self.label.pack()
        # A small ✕ in the corner while the pointer is over Kelvin: one click hides him.
        self.close_btn = tk.Label(root, text="✕", font=("Segoe UI", 9, "bold"), fg="#f6efe3", bg="#1f1a14",
                                  padx=4, pady=0, cursor="hand2")
        self.close_btn.bind("<ButtonRelease-1>", lambda e: self._hide_by_user())

        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label="Kelvin", state="disabled")
        self.menu.add_separator()
        self.menu.add_command(label="Ask Kelvin…", command=self._open_ask)
        self.menu.add_command(label="Open RAPR AI", command=self._open)
        self.size_var = tk.StringVar(master=root, value=pet_size())
        size_menu = tk.Menu(self.menu, tearoff=0)
        for name in SIZE_ORDER:
            size_menu.add_radiobutton(label=name.title(), value=name, variable=self.size_var,
                                      command=lambda n=name: set_pet_size(n))
        self.menu.add_cascade(label="Size (or scroll over Kelvin)", menu=size_menu)
        self.mode_var = tk.StringVar(master=root, value=pet_mode())
        show_menu = tk.Menu(self.menu, tearoff=0)
        for mode in ("always", "working"):
            show_menu.add_radiobutton(label=MODE_LABELS[mode], value=mode, variable=self.mode_var,
                                      command=lambda m=mode: set_pet_mode(m))
        self.menu.add_cascade(label="Show", menu=show_menu)
        self.menu.add_separator()
        self.menu.add_command(label="Hide for 1 hour", command=self._snooze)
        self.menu.add_command(label="Hide Kelvin", command=self._hide_by_user)

        for widget in (root, self.label):
            widget.bind("<ButtonPress-1>", self._on_press)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._on_release)
            widget.bind("<Double-Button-1>", self._on_double)
            widget.bind("<Button-3>", self._on_menu)
            widget.bind("<MouseWheel>", self._on_wheel)       # Windows / macOS
            widget.bind("<Button-4>", lambda e: self._resize_step(1))   # X11
            widget.bind("<Button-5>", lambda e: self._resize_step(-1))
        root.bind("<Enter>", lambda e: self.close_btn.place(relx=1.0, x=-2, y=2, anchor="ne"))
        root.bind("<Leave>", self._on_leave)

        self.root = root
        self._size = pet_size()
        box = pet_box(self._size)
        screen = _virtual_screen(root)
        x, y = load_position() or default_position(screen, box)
        x, y = clamp_position(x, y, screen, box)
        root.geometry(f"{box[0]}x{box[1]}+{x}+{y}")
        self._tick()

    # -- animation -----------------------------------------------------------

    def _frames_for(self, mood: str, move: int = 0):
        key = (mood, move)
        if key not in self._frames:
            from PIL import ImageTk
            bg = KEY_COLOR if self.transparent else FALLBACK_BG
            box = pet_box(self._size)
            self._frames[key] = [ImageTk.PhotoImage(flatten(f, bg), master=self.root)
                                 for f in load_strip(mood, box, move)]
        return self._frames[key]

    def _apply_size(self, size: str) -> None:
        """Switch to a new size, keeping the bottom-right corner in place."""
        old = pet_box(self._size)
        new = pet_box(size)
        self._size = size
        self._frames.clear()
        x, y = resize_anchor(self.root.winfo_x(), self.root.winfo_y(), old, new)
        x, y = clamp_position(x, y, _virtual_screen(self.root), new)
        self.root.geometry(f"{new[0]}x{new[1]}+{x}+{y}")
        save_position(x, y)
        try:
            self.size_var.set(size)
        except Exception:
            logger.debug("Couldn't update the size menu", exc_info=True)

    def current_mood(self, now: Optional[float] = None) -> str:
        import time
        now = now or time.time()
        if now < self._poke_until:
            return "done"
        return pet_mood(self.status, now, away=user_away_seconds())

    def _tick(self) -> None:
        if self._stop.is_set():
            self.root.quit()
            self.root.destroy()
            return
        try:
            import time
            if pet_size() != self._size:
                self._apply_size(pet_size())
            mood = self.current_mood()
            mode, snoozed = pet_mode(), time.time() < self._snooze_until
            self._take_says(mode, mood, snoozed)
            want = should_show(mode, mood, snoozed, speaking=self._bubble is not None)
            if want != self._shown:
                (self.root.deiconify if want else self.root.withdraw)()
                if want:
                    self.root.attributes("-topmost", True)
                self._shown = want
            self._place_popups(want)
            if want:
                now = time.time()
                if mood != self._mood:
                    import random
                    self._mood, self._frame = mood, 0
                    self._move, self._move_since = random.randrange(move_count(mood)), now
                elif now - self._move_since > MOVE_SECONDS and self._frame % len(self._frames_for(mood, self._move)) == 0:
                    # Same mood for a while: switch to another move at the end of a loop.
                    self._move, self._move_since, self._frame = next_move(self._move, move_count(mood)), now, 0
                frames = self._frames_for(mood, self._move)
                self.label.configure(image=frames[self._frame % len(frames)])
                self._frame += 1
        except Exception as exc:
            logger.debug("Desktop Kelvin frame failed: %s", exc)
        self.root.after(FRAME_MS, self._tick)

    # -- interaction ---------------------------------------------------------

    def _on_press(self, e) -> None:
        self._press = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), False)

    def _on_drag(self, e) -> None:
        if not self._press:
            return
        x0, y0, wx, wy, moved = self._press
        dx, dy = e.x_root - x0, e.y_root - y0
        if not moved and abs(dx) + abs(dy) < DRAG_THRESHOLD:
            return
        self._press = (x0, y0, wx, wy, True)
        self._dragged_to = (wx + dx, wy + dy)
        self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _on_release(self, e) -> None:
        press, self._press = self._press, None
        if not press:
            return
        if press[4]:
            save_position(*self._dragged_to)
        elif self.status.mood() == "approval":
            self._open("/#needs")             # Kelvin is asking: take the user to it
        else:
            import time
            self._poke_until = time.time() + POKE_MS / 1000
            # Wait a moment: a double-click opens RAPR instead.
            self._cancel_click()
            self._click_job = self.root.after(CLICK_DELAY_MS, self._on_click)

    def _cancel_click(self) -> None:
        if self._click_job is not None:
            try:
                self.root.after_cancel(self._click_job)
            except Exception:
                logger.debug("Couldn't cancel a pending click", exc_info=True)
            self._click_job = None

    def _on_click(self) -> None:
        self._click_job = None
        if self._ask_win is not None:
            self._close_ask()
        else:
            self._open_ask()

    def _on_double(self, e) -> None:
        self._cancel_click()
        self._open()

    def _on_menu(self, e) -> None:
        try:
            self.menu.entryconfigure(0, label=self.status.describe())
        except Exception:
            logger.debug("Couldn't update the menu status", exc_info=True)
        self.menu.tk_popup(e.x_root, e.y_root)

    def _open(self, path: str = "") -> None:
        try:
            self.open_ui(path) if path else self.open_ui()
        except Exception as exc:
            logger.warning("Could not open RAPR AI: %s", exc)

    def _on_leave(self, e) -> None:
        # <Leave> also fires when moving onto the ✕ itself; only hide it once outside the window.
        x, y = self.root.winfo_pointerxy()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        if not (rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height()):
            self.close_btn.place_forget()

    def _on_wheel(self, e) -> None:
        self._resize_step(1 if e.delta > 0 else -1)

    def _resize_step(self, step: int) -> None:
        # Step from the saved size: fast scrolling can outrun the next frame redraw.
        size = next_size(pet_size(), step)
        if size != pet_size():
            set_pet_size(size)

    def _snooze(self) -> None:
        import time
        self._snooze_until = time.time() + SNOOZE_SECONDS
        self.on_hidden("Kelvin is taking a 1 hour break. He'll still pop up if an AI needs your approval.")

    def _hide_by_user(self) -> None:
        self.close_btn.place_forget()
        self._close_ask()
        self._set_bubble(None)
        self.set_enabled(False)
        self.on_hidden("Kelvin is hidden. Bring him back from the tray icon (Kelvin on desktop) or Settings.")

    # -- speaking up ---------------------------------------------------------

    def _on_event(self, data: dict) -> None:
        """Every broadcast payload (server thread): queue what Kelvin should say."""
        from helm.kelvin_voice import line_for, takes_back
        if takes_back(data, self._bubble):
            self._says.put(None)
        try:
            windows = bool(self.has_windows())
        except Exception:
            windows = False
        say = line_for(data, windows)
        if say is None:
            return
        if self._asking and say.kind == "done":
            return                 # the answer to your question shows as the reply instead
        self._says.put(say)

    def say(self, say) -> None:
        """Show a kelvin_voice.Say (any thread)."""
        self._says.put(say)

    def _take_says(self, mode: str, mood: str, snoozed: bool) -> None:
        """Tk thread: show what arrived, drop what's gone stale."""
        while True:
            try:
                say = self._says.get_nowait()
            except queue.Empty:
                break
            if say is None:
                self._set_bubble(None)
                continue
            if not should_show(mode, mood, snoozed, speaking=True):
                # Kelvin is hidden or on a break: only the brief still reaches the desktop.
                if say.kind == "brief":
                    self.notify("Kelvin", say.text)
                continue
            self._set_bubble(say)
        if self._bubble is not None and self._bubble.expired():
            self._set_bubble(None)

    def _set_bubble(self, say) -> None:
        self._bubble = say
        if say is None:
            if self._bubble_win is not None:
                self._bubble_win.withdraw()
            return
        if self.root is None or not hasattr(self.root, "winfo_x"):
            return                 # no real window (tests)
        try:
            self._bubble_window()
            accent = BUBBLE_ACCENT.get(say.kind, BUBBLE_FG)
            self._bubble_frame.configure(highlightbackground=accent, highlightcolor=accent)
            self._bubble_text.configure(text=say.text, cursor="hand2" if say.kind != "thinking" else "")
        except Exception as exc:
            logger.debug("Kelvin's bubble failed: %s", exc)

    def _popup(self):
        import tkinter as tk
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BUBBLE_BG)
        return win

    def _bubble_window(self) -> None:
        if self._bubble_win is not None:
            return
        import tkinter as tk
        win = self._popup()
        frame = tk.Frame(win, bg=BUBBLE_BG, highlightthickness=2, padx=8, pady=6)
        frame.pack(fill="both", expand=True)
        text = tk.Label(frame, bg=BUBBLE_BG, fg=BUBBLE_FG, font=("Segoe UI", 10), justify="left",
                        wraplength=BUBBLE_WRAP, anchor="w")
        text.pack(side="left", fill="both", expand=True)
        close = tk.Label(frame, text="✕", bg=BUBBLE_BG, fg="#b8ad9c", font=("Segoe UI", 9, "bold"),
                         cursor="hand2", padx=4)
        close.pack(side="right", anchor="n")
        text.bind("<ButtonRelease-1>", lambda e: self._bubble_clicked())
        close.bind("<ButtonRelease-1>", lambda e: self._set_bubble(None))
        self._bubble_win, self._bubble_frame, self._bubble_text = win, frame, text

    def _bubble_clicked(self) -> None:
        say = self._bubble
        if say is None or say.kind == "thinking":
            return
        self._set_bubble(None)
        self._open(say.open_path)

    def _place_popups(self, shown: bool) -> None:
        """Keep the bubble or the ask box just above Kelvin (below him at the top of the screen)."""
        if self.root is None or not hasattr(self.root, "winfo_x"):
            return
        for win, visible in ((self._ask_win, self._ask_win is not None),
                             (self._bubble_win, self._bubble is not None and self._ask_win is None)):
            if win is None:
                continue
            if not (shown and visible):
                if win.winfo_ismapped():
                    win.withdraw()
                continue
            win.update_idletasks()
            bw, bh = win.winfo_reqwidth(), win.winfo_reqheight()
            kx, ky = self.root.winfo_x(), self.root.winfo_y()
            kw, kh = self.root.winfo_width(), self.root.winfo_height()
            left, top, width, _ = _virtual_screen(self.root)
            x = min(max(kx + kw - bw, left), left + width - bw)
            y = ky - bh - 4 if ky - bh - 4 >= top else ky + kh + 4
            geo = f"+{x}+{y}"
            if not win.winfo_ismapped():
                win.deiconify()
                win.attributes("-topmost", True)
                if win is self._ask_win:
                    win.focus_force()
                    self._ask_entry.focus_set()
            if geo != getattr(win, "_kelvin_geo", ""):
                win.geometry(geo)
                win._kelvin_geo = geo

    # -- asking Kelvin -------------------------------------------------------

    def _open_ask(self) -> None:
        if self._ask_win is not None or self.root is None:
            return
        import tkinter as tk
        win = self._popup()
        frame = tk.Frame(win, bg=BUBBLE_BG, highlightthickness=2, highlightbackground="#f2b33d",
                         highlightcolor="#f2b33d", padx=8, pady=6)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="Ask Kelvin anything", bg=BUBBLE_BG, fg=BUBBLE_FG,
                 font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        entry = tk.Entry(frame, width=34, font=("Segoe UI", 10), bg="#2b241c", fg=BUBBLE_FG,
                         insertbackground=BUBBLE_FG, relief="flat")
        entry.pack(fill="x", pady=(4, 2), ipady=3)
        tk.Label(frame, text="Enter to send · Esc to close · @codex to pick an AI", bg=BUBBLE_BG,
                 fg="#8a8070", font=("Segoe UI", 8), anchor="w").pack(fill="x")
        entry.bind("<Return>", lambda e: self._submit_ask(entry.get()))
        entry.bind("<Escape>", lambda e: self._close_ask())
        self._ask_win, self._ask_entry = win, entry

    def _close_ask(self) -> None:
        win, self._ask_win = self._ask_win, None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                logger.debug("Couldn't close the ask box", exc_info=True)

    def _submit_ask(self, text: str) -> None:
        text = (text or "").strip()
        self._close_ask()
        if not text:
            return
        result = self.ask(text)
        if result is not None:
            self._set_bubble(result)

    def ask(self, text: str):
        """Send text to Kelvin on the server's loop; the answer arrives as a bubble.
        Returns the Say to show right away (a "thinking" or a problem)."""
        import asyncio
        from helm.kelvin_voice import Say, ask as default_ask, reply_line
        loop = self.get_loop()
        if loop is None:
            return Say("RAPR is still starting. Ask me again in a moment.", "error", linger=30)
        self._asking = True

        def _done(fut) -> None:
            self._asking = False
            try:
                self._says.put(reply_line(fut.result()))
            except Exception as exc:
                logger.warning("Asking Kelvin failed: %s", exc)
                self._says.put(Say("I couldn't get an answer. Open RAPR to try there.", "error", linger=60))

        try:
            future = asyncio.run_coroutine_threadsafe((self.ask_fn or default_ask)(text), loop)
        except Exception as exc:
            self._asking = False
            logger.warning("Asking Kelvin failed: %s", exc)
            return Say("I couldn't reach RAPR. Open it to try there.", "error", linger=60)
        future.add_done_callback(_done)
        return Say("On it…", "thinking")


_instance: Optional[DesktopKelvin] = None


def start_desktop_kelvin(open_ui: Callable[..., None],
                         on_hidden: Optional[Callable[[str], None]] = None,
                         notify: Optional[Callable[[str, str], None]] = None) -> Optional[DesktopKelvin]:
    """Start the floating Kelvin (Windows only for now). open_ui(path="") opens RAPR."""
    global _instance
    if sys.platform != "win32":
        return None
    if _instance is None:
        import helm.state as _st
        from helm.kelvin_status import status
        _instance = DesktopKelvin(status, open_ui, set_enabled=set_pet_enabled, on_hidden=on_hidden,
                                  notify=notify,
                                  get_loop=lambda: getattr(_st, "main_loop", None),
                                  has_windows=lambda: bool(_st.ws_clients))
        _instance.start()
    return _instance


def _save_setting(key: str, value: str) -> None:
    os.environ[key] = value
    try:
        from helm.web_routes.app import update_env
        update_env(key, value)
    except Exception as exc:
        logger.debug("Could not save %s: %s", key, exc)


def set_pet_mode(mode: str) -> None:
    """always | working | off — remembered across restarts."""
    _save_setting("KELVIN_DESKTOP_PET", {"always": "1", "working": "working", "off": "0"}[mode])


def set_pet_enabled(on: bool) -> None:
    """Show or hide desktop Kelvin and remember the choice."""
    set_pet_mode("always" if on else "off")


def set_pet_size(size: str) -> None:
    if size in SIZES:
        _save_setting("KELVIN_DESKTOP_SIZE", size)
