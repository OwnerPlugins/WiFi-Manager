# -*- coding: utf-8 -*-

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin - graphical speed test           #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#                                                       #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################

Speed test with live gauges (download / upload), ping and jitter,
automatic choice of the closest server (public LibreSpeed backends,
e.g. GARR Roma/Bologna/Bari) and a verdict for IPTV use.
"""

import json
import time
from threading import Thread

from enigma import eTimer
from twisted.internet import reactor

from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.ProgressBar import ProgressBar

from .. import _
from .skin_scale import scale_skin
from . import speed_engine as engine
from .signal_indicator import WiFiSignalIndicator, skin_compact

try:
    from Tools.LoadPixmap import LoadPixmap
except ImportError:  # pragma: no cover
    LoadPixmap = None

try:
    from enigma import gRGB
except ImportError:  # pragma: no cover
    gRGB = None


GAUGE_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/WiFiManager/icons/gauge/"
LAST_RESULT_FILE = "/etc/enigma2/wifimanager_speedtest.json"

# must be identical to the scale drawn in the gauge images
SCALE = [0, 1, 5, 10, 25, 50, 100, 250, 500, 1000]
STEPS = 60

COLOR_DL = 0x29B6F6
COLOR_UL = 0xAB47BC
COLOR_OK = 0x66BB6A
COLOR_WARN = 0xFFCA28
COLOR_BAD = 0xEF5350
COLOR_DIM = 0x9E9E9E


def mbps_to_amount(mbps):
    """Position on the gauge (0..1): equal steps between the scale values"""
    if not mbps or mbps <= 0:
        return 0.0
    n = len(SCALE) - 1
    for i in range(n):
        lo, hi = SCALE[i], SCALE[i + 1]
        if mbps <= hi:
            return (i + (mbps - lo) / float(hi - lo)) / n
    return 1.0


def format_value(mbps):
    """Number shown inside the gauge (like LibreSpeed: 3 significant digits)"""
    if mbps is None:
        return "-"
    if mbps < 10:
        return "%.2f" % mbps
    if mbps < 100:
        return "%.1f" % mbps
    return "%.0f" % mbps


def iptv_verdict(download, ping=None, jitter=None):
    """Plain-language verdict for a receiver: what can be streamed"""
    lines = []
    if download is None:
        return _("Download test failed")
    if download >= 25:
        lines.append(_("Excellent: 4K/UHD streaming OK (needs about 25 Mbps)"))
    elif download >= 10:
        lines.append(_("Good: Full HD streaming OK, 4K may stutter"))
    elif download >= 5:
        lines.append(_("Sufficient for HD, Full HD at the limit"))
    else:
        lines.append(_("Slow: SD streaming only"))
    if jitter is not None and jitter > 30:
        lines.append(_("High jitter: live streams may freeze"))
    elif ping is not None and ping > 100:
        lines.append(_("High ping: zapping on IPTV may be slow"))
    return "  -  ".join(lines)


class WiFiSpeedGauge(Screen):
    skin = scale_skin("""
    <screen position="center,center" size="800,700" title="WiFi Speed Test">
        <widget name="g_title" position="20,6" size="500,44" font="Regular;30" valign="center" />
        """ + skin_compact(540, 2) + """
        <eLabel position="20,58" size="760,1" backgroundColor="#555555" />
        <widget name="g_server" position="20,66" size="760,30" font="Regular;22" halign="center" valign="center" />
        <widget name="g_client" position="20,96" size="760,24" font="Regular;17" halign="center" valign="center" foregroundColor="#aaaaaa" />
        <widget name="g_ping" position="40,128" size="350,36" font="Regular;24" halign="center" valign="center" />
        <widget name="g_jitter" position="410,128" size="350,36" font="Regular;24" halign="center" valign="center" />

        <ePixmap position="30,172" size="340,250" pixmap="GAUGES/gauge_bg.png" alphatest="blend" scale="1" zPosition="1" />
        <widget name="g_dl_gauge" position="30,172" size="340,250" alphatest="blend" scale="1" zPosition="2" transparent="1" />
        <widget name="g_dl_value" position="80,262" size="240,64" font="Regular;56" halign="center" valign="center" transparent="1" zPosition="3" />
        <widget name="g_dl_unit" position="80,328" size="240,26" font="Regular;18" halign="center" valign="center" transparent="1" zPosition="3" foregroundColor="#aaaaaa" />
        <widget name="g_dl_label" position="30,420" size="340,34" font="Regular;24" halign="center" valign="center" foregroundColor="#29b6f6" />

        <ePixmap position="430,172" size="340,250" pixmap="GAUGES/gauge_bg.png" alphatest="blend" scale="1" zPosition="1" />
        <widget name="g_ul_gauge" position="430,172" size="340,250" alphatest="blend" scale="1" zPosition="2" transparent="1" />
        <widget name="g_ul_value" position="480,262" size="240,64" font="Regular;56" halign="center" valign="center" transparent="1" zPosition="3" />
        <widget name="g_ul_unit" position="480,328" size="240,26" font="Regular;18" halign="center" valign="center" transparent="1" zPosition="3" foregroundColor="#aaaaaa" />
        <widget name="g_ul_label" position="430,420" size="340,34" font="Regular;24" halign="center" valign="center" foregroundColor="#ab47bc" />

        <widget name="g_progress" position="100,466" size="600,8" />
        <widget name="g_status" position="20,482" size="760,30" font="Regular;20" halign="center" valign="center" />
        <widget name="g_verdict" position="20,516" size="760,90" font="Regular;19" halign="center" valign="center" />

        <widget name="key_red" position="10,635" size="180,40" zPosition="1" font="Regular;20" halign="center" valign="center" transparent="1" />
        <widget name="key_green" position="210,635" size="180,40" zPosition="1" font="Regular;20" halign="center" valign="center" transparent="1" />
        <widget name="key_yellow" position="410,635" size="180,40" zPosition="1" font="Regular;20" halign="center" valign="center" transparent="1" />
        <widget name="key_blue" position="600,635" size="180,40" zPosition="1" font="Regular;20" halign="center" valign="center" transparent="1" />
        <eLabel position="9,677" size="180,8" zPosition="3" backgroundColor="#fe0000" />
        <eLabel position="209,677" size="180,8" zPosition="3" backgroundColor="#fe00" />
        <eLabel position="409,677" size="180,8" zPosition="3" backgroundColor="#cccc40" />
        <eLabel position="599,677" size="180,8" zPosition="3" backgroundColor="#1a27408b" />
    </screen>
    """.replace("GAUGES/", GAUGE_DIR))

    def __init__(self, session):
        Screen.__init__(self, session)
        self.session = session
        self.signal_indicator = WiFiSignalIndicator(self)

        self["g_title"] = Label(_("Speed Test"))
        self["g_server"] = Label(_("Server: automatic (lowest ping)"))
        self["g_client"] = Label("")
        self["g_ping"] = Label(_("Ping") + ": -")
        self["g_jitter"] = Label(_("Jitter") + ": -")
        for kind, title in (("dl", _("DOWNLOAD")), ("ul", _("UPLOAD"))):
            self["g_%s_gauge" % kind] = Pixmap()
            self["g_%s_value" % kind] = Label("-")
            self["g_%s_unit" % kind] = Label("Mbps")
            self["g_%s_label" % kind] = Label(title)
        self["g_progress"] = ProgressBar()
        self["g_progress"].setRange((0, 100))
        self["g_progress"].setValue(0)
        self["g_status"] = Label(_("Press GREEN to start the test"))
        self["g_verdict"] = Label("")

        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label(_("Start"))
        self["key_yellow"] = Label(_("Server"))
        self["key_blue"] = Label(_("Advanced"))

        self["actions"] = ActionMap(
            ["OkCancelActions", "ColorActions"],
            {
                "ok": self.start_stop,
                "green": self.start_stop,
                "cancel": self.exit,
                "red": self.exit,
                "yellow": self.choose_server,
                "blue": self.open_advanced,
            }, -1)

        self.server = None          # None = automatic
        self.pings = {}             # label -> PingResult (last selection)
        self.running = False
        self.cancelled = False
        self.closed = False

        # gauge animation: target value from the worker, shown value eases
        self.target = {'dl': 0.0, 'ul': 0.0}
        self.gauge_shown = {'dl': 0.0, 'ul': 0.0}
        self.frame = {'dl': None, 'ul': None}
        self.active_gauge = None
        self.anim = eTimer()
        self.anim.callback.append(self._animate)

        self.setTitle(_("WiFi Speed Test"))
        self.onLayoutFinish.append(self._layout_done)

    # -- helpers -----------------------------------------------------------

    def _layout_done(self):
        self._draw_gauge('dl', 0)
        self._draw_gauge('ul', 0)
        self._show_last_result()

    def _ui(self, func, *args):
        """Run func in the GUI thread (Enigma2 widgets are not thread safe)"""
        def run():
            if not self.closed:
                func(*args)
        reactor.callFromThread(run)

    def _stopped(self):
        return self.cancelled

    def _set_color(self, name, rgb):
        if gRGB is None:
            return
        try:
            if self[name].instance:
                self[name].instance.setForegroundColor(gRGB(rgb))
        except Exception:
            pass

    def _draw_gauge(self, kind, mbps):
        n = int(round(mbps_to_amount(mbps) * STEPS))
        if n == self.frame[kind]:
            return
        widget = self["g_%s_gauge" % kind]
        if widget.instance is None:
            return
        path = "%sgauge_%s_%02d.png" % (GAUGE_DIR, kind, n)
        try:
            pix = LoadPixmap(path=path, cached=True) if LoadPixmap else None
            if pix is not None:
                widget.instance.setPixmap(pix)
            else:
                widget.instance.setPixmapFromFile(path)
            self.frame[kind] = n
        except Exception as e:
            print("[WiFiSpeedGauge] gauge error: %s" % e)

    def _animate(self):
        """10 times per second: the gauge eases towards the live value"""
        for kind in ('dl', 'ul'):
            target = self.target[kind]
            shown = self.gauge_shown[kind]
            if abs(target - shown) < 0.05:
                shown = target
            else:
                shown += (target - shown) * 0.35
            self.gauge_shown[kind] = shown
            self._draw_gauge(kind, shown)
            if kind == self.active_gauge:
                self["g_%s_value" % kind].setText(format_value(shown))

    # -- last result -------------------------------------------------------

    def _show_last_result(self):
        try:
            with open(LAST_RESULT_FILE) as f:
                last = json.load(f)
            self["g_verdict"].setText(
                _("Last test ({date}): download {dl}, upload {ul}, ping {ping}").format(
                    date=last.get(
                        'date', '?'), dl=engine.format_mbps(
                        last.get('dl')), ul=engine.format_mbps(
                        last.get('ul')), ping=(
                        "%.0f ms" %
                        last['ping']) if last.get('ping') else "-"))
            self._set_color("g_verdict", COLOR_DIM)
        except Exception:
            pass

    def _save_result(self, server, dl, ul, ping, jitter):
        try:
            with open(LAST_RESULT_FILE, "w") as f:
                json.dump({'date': time.strftime("%d/%m/%Y %H:%M"),
                           'server': server, 'dl': dl, 'ul': ul,
                           'ping': ping, 'jitter': jitter}, f)
        except Exception as e:
            print("[WiFiSpeedGauge] cannot save result: %s" % e)

    # -- keys --------------------------------------------------------------

    def start_stop(self):
        if self.running:
            self.cancelled = True
            self["g_status"].setText(_("Stopping..."))
            return
        self.running = True
        self.cancelled = False
        self.target = {'dl': 0.0, 'ul': 0.0}
        for kind in ('dl', 'ul'):
            self["g_%s_value" % kind].setText("-")
        self["g_ping"].setText(_("Ping") + ": -")
        self["g_jitter"].setText(_("Jitter") + ": -")
        self["g_verdict"].setText("")
        self["g_progress"].setValue(0)
        self["key_green"].setText(_("Stop"))
        self["key_yellow"].setText("")
        self["key_blue"].setText("")
        self.anim.start(100, False)
        t = Thread(target=self._worker)
        t.daemon = True
        t.start()

    def choose_server(self):
        if self.running:
            return
        menu = [(_("Automatic (lowest ping)"), None)]
        for srv in engine.SERVERS:
            label = engine.server_label(srv)
            res = self.pings.get(label)
            if res is not None:
                label += "  -  " + ("%.0f ms" % res.ping if res.ok
                                    else _("not reachable"))
            menu.append((label, srv))
        self.session.openWithCallback(self._server_chosen, ChoiceBox,
                                      title=_("Choose the test server"),
                                      list=menu)

    def _server_chosen(self, choice):
        if choice is None:
            return
        self.server = choice[1]
        if self.server is None:
            self["g_server"].setText(_("Server: automatic (lowest ping)"))
        else:
            self["g_server"].setText(_("Server: {}").format(
                engine.server_label(self.server)))

    def open_advanced(self):
        if self.running:
            return
        from .speedtest_manager import WiFiSpeedtestManager
        self.session.open(WiFiSpeedtestManager)

    def exit(self):
        self.cancelled = True
        self.closed = True
        self.anim.stop()
        self.close()

    # -- test (worker thread) ---------------------------------------------

    def _status(self, text, progress=None):
        def apply():
            self["g_status"].setText(text)
            if progress is not None:
                self["g_progress"].setValue(int(progress))
        self._ui(apply)

    def _worker(self):
        server = self.server
        ping = jitter = dl = ul = None
        try:
            # 1. server
            if server is None:
                self._status(_("Looking for the closest server..."), 2)
                server, self.pings = engine.select_server(stop=self._stopped)
                if server is None:
                    self._ui(self._finish, None, None, None, None, None, _(
                        "No test server reachable: check the internet connection"))
                    return
            label = engine.server_label(server)
            self._ui(self["g_server"].setText, _("Server: {}").format(label))

            # 2. IP / provider (in parallel, does not delay the test)
            def ipinfo():
                text = engine.get_ip_info(server)
                if text:
                    self._ui(self["g_client"].setText, text)
            Thread(target=ipinfo).start()

            # 3. ping + jitter
            if self.cancelled:
                return self._ui(
                    self._finish,
                    label,
                    None,
                    None,
                    None,
                    None,
                    None)
            self._status(_("Measuring ping and jitter..."), 6)
            pres = engine.measure_ping(server, count=10, stop=self._stopped)
            if pres.ok:
                ping, jitter = pres.ping, pres.jitter
                self._ui(self._show_ping, ping, jitter)

            # 4. download
            if self.cancelled:
                return self._ui(
                    self._finish,
                    label,
                    None,
                    None,
                    ping,
                    jitter,
                    None)
            self.active_gauge = 'dl'
            self._status(_("Testing download..."), 10)
            res = engine.measure_download(
                server, stop=self._stopped, live=self._live('dl'),
                progress=lambda f: self._status(_("Testing download..."),
                                                10 + 45 * f))
            dl = res.mbps if res.ok else None
            self._ui(self._final_value, 'dl', dl, res)

            # 5. upload
            if self.cancelled:
                return self._ui(self._finish, label, dl,
                                None, ping, jitter, None)
            if server.get('ul'):
                self.active_gauge = 'ul'
                self._status(_("Testing upload..."), 55)
                res = engine.measure_upload(
                    server, stop=self._stopped, live=self._live('ul'),
                    progress=lambda f: self._status(_("Testing upload..."),
                                                    55 + 45 * f))
                ul = res.mbps if res.ok else None
                self._ui(self._final_value, 'ul', ul, res)
            self.active_gauge = None
            self._ui(self._finish, label, dl, ul, ping, jitter, None)
        except Exception as e:
            print("[WiFiSpeedGauge] test error: %s" % e)
            self.active_gauge = None
            self._ui(self._finish, None, dl, ul, ping, jitter,
                     _("Test error: {}").format(e))

    def _live(self, kind):
        def cb(mbps):
            self.target[kind] = mbps
        return cb

    # -- GUI updates (GUI thread) -----------------------------------------

    def _show_ping(self, ping, jitter):
        self["g_ping"].setText(_("Ping") + ": %.1f ms" % ping)
        self["g_jitter"].setText(_("Jitter") + ": %.1f ms" % jitter)
        self._set_color("g_ping", COLOR_OK if ping < 40 else
                        COLOR_WARN if ping < 100 else COLOR_BAD)
        self._set_color("g_jitter", COLOR_OK if jitter < 10 else
                        COLOR_WARN if jitter < 30 else COLOR_BAD)

    def _final_value(self, kind, mbps, res):
        self.target[kind] = mbps or 0.0
        self.gauge_shown[kind] = mbps or 0.0
        self._draw_gauge(kind, mbps or 0.0)
        self["g_%s_value" % kind].setText(
            format_value(mbps) if mbps is not None else _("error"))
        if mbps is None:
            print("[WiFiSpeedGauge] %s failed: %s" % (kind, res))

    def _finish(self, label, dl, ul, ping, jitter, error):
        self.running = False
        self.anim.stop()
        self["key_green"].setText(_("Restart"))
        self["key_yellow"].setText(_("Server"))
        self["key_blue"].setText(_("Advanced"))
        if error:
            self["g_status"].setText(_("Test failed"))
            self["g_verdict"].setText(error)
            self._set_color("g_verdict", COLOR_BAD)
            return
        if self.cancelled:
            self["g_status"].setText(_("Test stopped"))
            return
        self["g_progress"].setValue(100)
        self["g_status"].setText(
            _("Download {dl}  |  Upload {ul}  |  Ping {ping}").format(
                dl=engine.format_mbps(dl), ul=engine.format_mbps(ul),
                ping=("%.0f ms" % ping) if ping is not None else "-"))
        verdict = iptv_verdict(dl, ping, jitter)
        self["g_verdict"].setText(verdict)
        self._set_color("g_verdict", COLOR_OK if dl and dl >= 25 else
                        COLOR_WARN if dl and dl >= 5 else COLOR_BAD)
        if dl is not None:
            self._save_result(label, dl, ul, ping, jitter)
