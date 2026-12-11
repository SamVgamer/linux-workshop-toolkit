"""Interactive, window-local keyboard and fullscreen display tests."""
import os
import sys

# Typical Linux evdev physical keycodes, plus 8 (GDK on Wayland/X11).
# The event list also shows keys that do not exist in this layout.
KEY_ROWS = [
    [(1, "Esc", 1), *[(59+i, "F"+str(i+1), 1) for i in range(10)],
     (87, "F11", 1), (88, "F12", 1), (99, "PrtSc", 1.2), (119, "Pause", 1.2)],
    [(41, "\x60 ~", 1), *[(2+i, str((i+1)%10), 1) for i in range(10)],
     (12, "-", 1), (13, "=", 1), (14, "Backspace", 2)],
    [(15, "Tab", 1.5), *[(16+i, ch, 1) for i, ch in enumerate("QWERTYUIOP")],
     (26, "[", 1), (27, "]", 1), (43, "\\", 1.5)],
    [(58, "Caps Lock", 1.8), *[(30+i, ch, 1) for i, ch in enumerate("ASDFGHJKL")],
     (39, ";", 1), (40, "'", 1), (28, "Enter", 2.2)],
    [(42, "L Shift", 2), (86, "ISO", 1), *[(44+i, ch, 1) for i, ch in enumerate("ZXCVBNM")],
     (51, ",", 1), (52, ".", 1), (53, "/", 1), (54, "R Shift", 2)],
    [(29, "L Ctrl", 1.4), (125, "L Super", 1.4), (56, "L Alt", 1.3),
     (57, "Space", 5.5), (100, "R Alt", 1.3), (126, "R Super", 1.3),
     (127, "Menu", 1.3), (97, "R Ctrl", 1.4)],
    [(110, "Insert", 1), (102, "Home", 1), (104, "PgUp", 1),
     (111, "Delete", 1), (107, "End", 1), (109, "PgDn", 1),
     (105, "Left", 1), (103, "Up", 1), (108, "Down", 1), (106, "Right", 1)],
    [(69, "Num Lock", 1.2), (98, "KP /", 1), (55, "KP *", 1), (74, "KP -", 1),
     (71, "KP 7", 1), (72, "KP 8", 1), (73, "KP 9", 1), (78, "KP +", 1),
     (75, "KP 4", 1), (76, "KP 5", 1), (77, "KP 6", 1)],
    [(79, "KP 1", 1), (80, "KP 2", 1), (81, "KP 3", 1),
     (96, "KP Enter", 1.4), (82, "KP 0", 1.4), (83, "KP .", 1)],
]
KEY_LABELS = {code: label for row in KEY_ROWS for code, label, _ in row}
COLORS = [
    ("White", (1, 1, 1)), ("Black", (0, 0, 0)),
    ("Red", (1, 0, 0)), ("Green", (0, 1, 0)),
    ("Blue", (0, 0, 1)), ("Mid grey", (.5, .5, .5)),
]


class KeyState:
    def __init__(self):
        self.seen = set()
        self.pressed = set()

    def press(self, keycode):
        self.seen.add(keycode)
        self.pressed.add(keycode)

    def release(self, keycode):
        self.pressed.discard(keycode)

    def clear_pressed(self):
        self.pressed.clear()

    def reset(self):
        self.seen.clear()
        self.clear_pressed()


def keyboard_panel(Gtk, Gdk, window, close_callback, integrated=False):
    css = Gtk.CssProvider()
    css.load_from_data(b"""
        .test-key { border-radius: 6px; border: 1px solid alpha(currentColor, 0.25);
                    padding: 8px 3px; font-weight: bold; }
        .key-tested { background-color: #1685a1; color: white; }
        .key-down { background-color: #e4b526; color: #191919; }
        """)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    outer.set_focusable(True)
    for setter in (outer.set_margin_top, outer.set_margin_bottom,
                   outer.set_margin_start, outer.set_margin_end):
        setter(16)
    outer.append(Gtk.Label(label="Press and release keys. Blue = detected; yellow = currently held.",
                           xalign=0, wrap=True))
    outer.append(Gtk.Label(label="Reference layout includes optional ISO and number-pad keys. "
                           "Fn, firmware keys and desktop-reserved shortcuts may not be delivered. "
                           "Only events delivered to this focused window are observed.",
                           xalign=0, wrap=True))
    count = Gtk.Label(label="Distinct keys detected: 0", xalign=0)
    event = Gtk.Label(label="Last key: —", xalign=0, wrap=True)
    outer.append(count)
    outer.append(event)
    scroll = Gtk.ScrolledWindow(vexpand=True)
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    widgets = {}
    for row in KEY_ROWS:
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for evdev, label, width in row:
            key = Gtk.Label(label=label)
            key.set_size_request(int((35 if integrated else 47) * width), 34 if integrated else 39)
            key.add_css_class("test-key")
            widgets[evdev + 8] = key
            line.append(key)
        panel.append(line)
    scroll.set_child(panel)
    outer.append(scroll)
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
    reset = Gtk.Button(label="Reset test", focusable=False)
    close = Gtk.Button(label="Close", focusable=False)
    buttons.append(reset)
    buttons.append(close)
    outer.append(buttons)
    state = KeyState()

    def refresh():
        for code, widget in widgets.items():
            widget.remove_css_class("key-tested")
            widget.remove_css_class("key-down")
            if code in state.pressed:
                widget.add_css_class("key-down")
            elif code in state.seen:
                widget.add_css_class("key-tested")
        count.set_text(f"Distinct keys detected: {len(state.seen)}")

    def pressed(_controller, keyval, keycode, _modifiers):
        state.press(keycode)
        event.set_text(f"Last key: {Gdk.keyval_name(keyval) or 'Unknown'} "
                       f"(hardware code {keycode})")
        refresh()
        return True

    def released(_controller, _keyval, keycode, _modifiers):
        state.release(keycode)
        refresh()

    def focus_changed(*_):
        if not window.is_active():
            state.clear_pressed()
            refresh()

    def reset_state(_):
        state.reset()
        event.set_text("Last key: —")
        refresh()

    controller = Gtk.EventControllerKey()
    controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    controller.connect("key-pressed", pressed)
    controller.connect("key-released", released)
    outer.add_controller(controller)
    focus_handler=window.connect("notify::is-active", focus_changed)
    focus=Gtk.EventControllerFocus()
    focus.connect("leave",lambda *_:(state.clear_pressed(),refresh()))
    outer.add_controller(focus)
    reset.connect("clicked", lambda w:(reset_state(w),outer.grab_focus()))
    close.set_label("Finish keyboard test" if integrated else "Close")
    close.connect("clicked", lambda _: close_callback())
    def dispose():
        if window.handler_is_connected(focus_handler):
            window.disconnect(focus_handler)
        state.clear_pressed()
    return outer,dispose


def keyboard_window(app, Gtk, Gdk):
    window=Gtk.ApplicationWindow(application=app)
    window.set_title("Linux Workshop Toolkit — Keyboard Test")
    window.set_default_size(1080,720)
    panel,dispose=keyboard_panel(Gtk,Gdk,window,window.close)
    window.set_child(panel)
    window.connect("close-request",lambda *_:(dispose(),False)[1])
    window.present()
    panel.grab_focus()


def screen_panel(app, Gtk, Gdk, chooser, set_busy, close_callback, integrated=False):
    active_test = None
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    for setter in (outer.set_margin_top, outer.set_margin_bottom,
                   outer.set_margin_start, outer.set_margin_end):
        setter(20)
    outer.append(Gtk.Label(label="Choose a monitor, then inspect each solid colour for "
                           "dead or stuck pixels, discolouration and visible uniformity issues.",
                           wrap=True, xalign=0))
    outer.append(Gtk.Label(label="Click or press Space/Right to advance. Left goes back. "
                           "Escape or right-click exits fullscreen. This is a visual inspection, "
                           "not an automatic pass/fail measurement.", wrap=True, xalign=0))
    monitors = Gdk.Display.get_default().get_monitors()
    choices = []
    for i in range(monitors.get_n_items()):
        monitor = monitors.get_item(i)
        geometry = monitor.get_geometry()
        choices.append(f"{i+1}. {monitor.get_model() or 'Display'} "
                       f"({geometry.width} × {geometry.height} logical pixels)")
    if not choices:
        choices = ["Current display"]
    dropdown = Gtk.DropDown.new_from_strings(choices)
    outer.append(dropdown)
    start = Gtk.Button(label="Start fullscreen test")
    outer.append(start)
    close = Gtk.Button(label="Close")
    outer.append(close)
    close.set_label("Back to tools" if integrated else "Close")
    close.connect("clicked", lambda _: close_callback())

    def launch(_):
        nonlocal active_test
        if active_test is not None:
            return
        index = 0
        test = Gtk.ApplicationWindow(application=app)
        active_test = test
        test.set_transient_for(chooser)
        test.set_title("Screen Test")
        test.set_decorated(False)
        canvas = Gtk.DrawingArea(hexpand=True, vexpand=True)

        def draw(_area, cr, width, height):
            cr.set_source_rgb(*COLORS[index][1])
            cr.rectangle(0, 0, width, height)
            cr.fill()

        def advance(direction):
            nonlocal index
            index = (index + direction) % len(COLORS)
            print("Screen Test — " + COLORS[index][0], flush=True)
            canvas.queue_draw()

        def key(_controller, keyval, _keycode, _modifiers):
            if keyval == Gdk.KEY_Escape:
                test.close()
            elif keyval in (Gdk.KEY_space, Gdk.KEY_Right, Gdk.KEY_Return):
                advance(1)
            elif keyval == Gdk.KEY_Left:
                advance(-1)
            else:
                return False
            return True

        def click(gesture, *_):
            if gesture.get_current_button() == 3:
                test.close()
            else:
                advance(1)

        def closed(_):
            nonlocal active_test
            active_test = None
            start.set_sensitive(True)
            close.set_sensitive(True)
            set_busy(False)
            chooser.present()
            return False

        canvas.set_draw_func(draw)
        canvas.set_cursor_from_name("none")
        gesture = Gtk.GestureClick()
        gesture.set_button(0)
        gesture.connect("pressed", click)
        canvas.add_controller(gesture)
        controller = Gtk.EventControllerKey()
        controller.connect("key-pressed", key)
        test.add_controller(controller)
        test.connect("close-request", closed)
        test.set_child(canvas)
        selected = dropdown.get_selected()
        start.set_sensitive(False)
        close.set_sensitive(False)
        set_busy(True)
        if not integrated:
            chooser.hide()
        monitor = monitors.get_item(selected) if selected < monitors.get_n_items() else None
        if monitor is not None:
            test.fullscreen_on_monitor(monitor)
        else:
            test.fullscreen()
        test.present()
        print("Screen Test — " + COLORS[index][0], flush=True)

    start.connect("clicked", launch)
    def dispose():
        if active_test is not None:
            active_test.close()
    return outer,dispose


def screen_window(app, Gtk, Gdk):
    chooser=Gtk.ApplicationWindow(application=app)
    chooser.set_title("Linux Workshop Toolkit — Screen Test")
    chooser.set_default_size(500,260)
    panel,dispose=screen_panel(app,Gtk,Gdk,chooser,lambda busy:None,chooser.close)
    chooser.set_child(panel)
    chooser.connect("close-request",lambda *_:(dispose(),False)[1])
    chooser.present()


def main():
    tool = sys.argv[1] if len(sys.argv) == 2 else ""
    if tool not in ("KeyboardTest", "ScreenTest"):
        return 2
    if os.geteuid() == 0 or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print("This test requires a normal user graphical desktop session.", file=sys.stderr)
        return 1
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gdk
    app = Gtk.Application(application_id="io.github.samvgamer.Workshop" + tool)
    callback = keyboard_window if tool == "KeyboardTest" else screen_window
    app.connect("activate", lambda application: callback(application, Gtk, Gdk))
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
