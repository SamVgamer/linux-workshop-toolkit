"""Monitor-aware initial sizing for suite windows (logical pixels)."""


CONTEXT_REVIEW_SIZE=(580,560)
CONTEXT_PROGRESS_SIZE=(490,235)
CONTEXT_DETAILS_SIZE=(550,440)

# Storage 0.1.0 package recipes already carry this module, so they can deliver
# the icon when upgrading even though their asset allowlist is fixed.
STORAGE_ICON_NAME = "io.github.samvgamer.SuperStorage"
STORAGE_ICON = b"""<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <rect x="5" y="9" width="118" height="112" rx="26" fill="#284767"/>
  <rect x="10" y="9" width="108" height="106" rx="24" fill="#5481a8"/>
  <rect x="29" y="29" width="70" height="29" rx="8" fill="#d2e9f9" stroke="#284767" stroke-width="3"/>
  <rect x="29" y="66" width="70" height="29" rx="8" fill="#edf8ff" stroke="#284767" stroke-width="3"/>
  <path d="M41 44h24m-24 37h24" stroke="#284767" stroke-width="4" stroke-linecap="round"/>
  <circle cx="84" cy="44" r="4" fill="#397c68"/>
  <circle cx="84" cy="81" r="4" fill="#397c68"/>
</svg>
"""


def preferred_size(displays,desired=(1080,880)):
    # GTK4/Wayland does not expose a reliable global work area. Leave
    # clearance for shell panels and window decorations and accommodate
    # the smallest attached monitor; the compositor chooses placement.
    screens=[(w,h) for w,h in displays if w>0 and h>0]
    if not screens:
        return desired
    width=min(w for w,h in screens)
    height=min(h for w,h in screens)
    return min(desired[0],max(320,width-72)),min(desired[1],max(280,height-96))


def size_window(window,Gdk,desired=(1080,880)):
    display=Gdk.Display.get_default()
    sizes=[]
    if display is not None:
        monitors=display.get_monitors()
        for i in range(monitors.get_n_items()):
            geometry=monitors.get_item(i).get_geometry()
            sizes.append((geometry.width,geometry.height))
    window.set_default_size(*preferred_size(sizes,desired))


def version_footer(Gtk, root):
    """Keep the running release visible below a standalone app's workspace."""
    return Gtk.Label(label=(root / "VERSION").read_text().strip(), xalign=0,
                     margin_start=14, margin_end=14, margin_top=5, margin_bottom=7,
                     css_classes=["dim-label"])
