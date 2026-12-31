"""Optional visible Windows tray icon. No startup or registry changes are made here."""

import threading
import webbrowser


def start(http, employee_url, store):
    import pystray
    from PIL import Image, ImageDraw

    art = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    pen = ImageDraw.Draw(art)
    pen.rounded_rectangle((1, 1, 62, 62), radius=15, fill="#95e5ce")
    pen.line(
        [(8, 33), (20, 33), (27, 14), (35, 48), (43, 26), (49, 33), (56, 33)],
        fill="#153446",
        width=5,
        joint="curve",
    )
    stop = threading.Event()

    def show(icon, item):
        webbrowser.open_new_tab(employee_url)

    def quit_app(icon, item):
        stop.set()
        http.should_exit = True
        icon.stop()

    icon = pystray.Icon(
        "DeskPulseHybrid",
        art,
        "DeskPulse • Local support",
        menu=pystray.Menu(
            pystray.MenuItem("Open employee support", show, default=True),
            pystray.MenuItem("Stop DeskPulse", quit_app),
        ),
    )

    def last():
        return store.rows("""SELECT COALESCE(max(u.seq),0) AS seq FROM updates u
             JOIN requests r ON r.ref=u.ref WHERE r.owner='local' AND u.actor!='Employee'
             AND u.internal=0""")[0]["seq"]

    def notices():
        idx = last()
        while not stop.wait(8):
            try:
                n = last()
                if n > idx and icon.visible and icon.HAS_NOTIFICATION:
                    # Never place an issue, device identity, or ticket text on a lock screen.
                    icon.notify("Open My tickets for an update.", "DeskPulse")
                    idx = n
            except (RuntimeError, OSError):
                continue

    threading.Thread(target=icon.run, name="windows-tray", daemon=True).start()
    threading.Thread(target=notices, name="support-notices", daemon=True).start()

    def finish():
        if not stop.is_set():
            stop.set()
            icon.stop()

    return finish
