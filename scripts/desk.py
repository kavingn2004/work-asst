#!/usr/bin/env python3
"""Work asst logo that floats over every app and workspace; click it to show/hide the WA Bot chat.

Drag the logo to move it. The chat window's close button only hides it, so a running answer keeps going.
Runs as an X11 client (XWayland): GNOME on Wayland ignores "always on top" from native Wayland apps.
"""
import os
import sys
os.environ.setdefault("GDK_BACKEND", "x11")
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GdkPixbuf, Gtk, WebKit2  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402  (stdlib only, so the system python3 can load it)
URL = f"http://127.0.0.1:{config.get('WA_PORT', '8765')}/bot"
LOGO = Path(__file__).resolve().parent.parent / "web/public/favicon.svg"
DATA = Path.home() / ".local/share/work-asst-desk"   # keeps the chat's localStorage between runs
SIZE = 52


def over_all(w: Gtk.Window):
    w.set_keep_above(True); w.stick(); w.set_skip_taskbar_hint(True); w.set_skip_pager_hint(True)


class Desk:
    def __init__(self):
        # chat window: built once, then only shown/hidden
        self.chat = Gtk.Window(title="WA Bot")
        self.chat.set_default_size(960, 680)   # over 820px, so the chat list sits beside the chat
        self.chat.set_icon_from_file(str(LOGO))
        over_all(self.chat)
        ctx = WebKit2.WebContext.new_with_website_data_manager(WebKit2.WebsiteDataManager(
            base_data_directory=str(DATA), base_cache_directory=str(DATA / "cache")))
        view = WebKit2.WebView.new_with_context(ctx)
        ua = view.get_settings(); ua.set_user_agent(ua.get_user_agent() + " WADesk")   # the page shows the full Bot page, no app around it
        self.chat.add(view); view.show()
        self.chat.get_child().load_uri(URL)
        self.chat.connect("delete-event", lambda w, e: w.hide() or True)

        # logo: a small borderless round button
        self.logo = Gtk.Window(type_hint=Gdk.WindowTypeHint.UTILITY, decorated=False, resizable=False, app_paintable=True)
        self.logo.set_visual(self.logo.get_screen().get_rgba_visual())
        self.logo.set_tooltip_text("WA Bot (click: show/hide, drag: move)")
        over_all(self.logo)
        box = Gtk.EventBox(visible_window=False)
        box.add(Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(str(LOGO), SIZE, SIZE)))
        box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        box.connect("button-press-event", self.press)
        box.connect("motion-notify-event", self.motion)
        box.connect("button-release-event", self.release)
        self.logo.add(box)
        self.logo.connect("destroy", Gtk.main_quit)
        geo = Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
        a = geo.get_workarea()
        self.logo.move(a.x + a.width - SIZE - 24, a.y + a.height - SIZE - 24)
        self.logo.show_all()
        self.start = None

    def press(self, _w, e):
        if e.button == 1: self.start = (e.x_root, e.y_root, e.time)

    def motion(self, _w, e):
        # a real drag hands the move to the window manager
        if self.start and abs(e.x_root - self.start[0]) + abs(e.y_root - self.start[1]) > 4:
            self.logo.begin_move_drag(1, int(e.x_root), int(e.y_root), e.time)
            self.start = None

    def release(self, _w, e):
        if self.start is None: return
        self.start = None
        if self.chat.get_visible(): self.chat.hide(); return
        lx, ly = self.logo.get_position()
        a = self.logo.get_window().get_display().get_monitor_at_window(self.logo.get_window()).get_workarea()
        w, h = self.chat.get_size()
        # open next to the logo, kept on screen
        self.chat.move(max(a.x, min(lx + SIZE - w, a.x + a.width - w)), max(a.y, min(ly - h - 12, a.y + a.height - h)))
        self.chat.present()


if __name__ == "__main__":
    Desk()
    Gtk.main()
