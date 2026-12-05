"""Listen for the Waybar network label becoming visible through AT-SPI."""

import time

# The module format prepends U+2060 so AT-SPI can identify the label across updates.
LABEL_MARKER = "\u2060"
SHOWING = "object:state-changed:showing"
NAME = "object:property-change:accessible-name"


class DrawerVisibility:
    def __init__(self):
        self.hidden = set()

    def update(self, label, showing):
        if not showing:
            self.hidden.add(label)
            return False
        if label not in self.hidden:
            return False
        self.hidden.remove(label)
        return True


def children(accessible):
    for index in range(accessible.get_child_count()):
        child = accessible.get_child_at_index(index)
        if child is not None:
            yield child


def labels(widget, atspi):
    if widget.get_role() == atspi.Role.LABEL and (widget.get_name() or "").startswith(
        LABEL_MARKER
    ):
        yield widget
    for child in children(widget):
        yield from labels(child, atspi)


def is_waybar(application):
    return (
        application is not None
        and (application.get_name() or "").casefold() == "waybar"
    )


class DrawerListener:
    def __init__(self, atspi, glib, trigger):
        self.atspi = atspi
        self.glib = glib
        self.trigger = trigger
        self.visibility = DrawerVisibility()

    def seed(self):
        try:
            for application in children(self.atspi.get_desktop(0)):
                if is_waybar(application):
                    for label in labels(application, self.atspi):
                        self.observe_name(label)
        except self.glib.Error:
            pass
        return False

    def observe_name(self, label):
        if not label.get_state_set().contains(self.atspi.StateType.SHOWING):
            self.visibility.update(label, False)

    def event(self, event):
        try:
            label = event.source
            if label.get_role() != self.atspi.Role.LABEL:
                return
            if not (label.get_name() or "").startswith(LABEL_MARKER):
                return
            if not is_waybar(label.get_application()):
                return
            if event.type == NAME:
                self.observe_name(label)
            elif event.type == SHOWING and self.visibility.update(
                label, bool(event.detail1)
            ):
                self.trigger()
        except self.glib.Error:
            pass


def start_listener(atspi, glib, trigger):
    if atspi.init() != 0:
        return None
    drawer = DrawerListener(atspi, glib, trigger)
    listener = atspi.EventListener.new(drawer.event)
    if not listener.register(SHOWING):
        return None
    listener.register(NAME)
    glib.idle_add(drawer.seed)
    return listener


def watch(emit, trigger):
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi, GLib

        listener = start_listener(Atspi, GLib, trigger)
    except (ImportError, ValueError, RuntimeError):
        listener = None

    if listener is None:
        while emit():
            time.sleep(2)
        return

    loop = GLib.MainLoop()

    def refresh():
        if emit():
            return True
        loop.quit()
        return False

    GLib.timeout_add(2000, refresh)
    loop.run()
