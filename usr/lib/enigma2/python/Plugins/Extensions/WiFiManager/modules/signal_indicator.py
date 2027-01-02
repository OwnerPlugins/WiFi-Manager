# -*- coding: utf-8 -*-

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin - live signal indicator          #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#                                                       #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################

Reusable animated WiFi signal indicator for any Screen.

How to use it in a Screen:

    from .modules.signal_indicator import WiFiSignalIndicator

    class MyScreen(Screen):
        skin = '''
        <screen ...>
            <widget name="wifi_signal_icon"  position="752,6" size="40,40"
                    alphatest="blend" scale="1" zPosition="2" />
            <widget name="wifi_signal_text"  position="520,6" size="225,22"
                    font="Regular;18" halign="right" transparent="1" />
            <widget name="wifi_signal_essid" position="520,28" size="225,18"
                    font="Regular;14" halign="right" transparent="1" />
            <widget name="wifi_signal_bar"   position="520,48" size="225,4" />
        </screen>'''

        def __init__(self, session):
            Screen.__init__(self, session)
            self.signal_indicator = WiFiSignalIndicator(self)

Every widget is optional: put in the skin only the ones you want.
The indicator starts when the screen is shown, pauses when another
screen is opened on top of it, and stops when the screen closes.

The signal is read from /proc/net/wireless (no external process is
started), so polling it every second does not slow the GUI down.
"""

from os.path import exists, join

from enigma import eTimer
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.ProgressBar import ProgressBar

from . import _
from .skin_scale import BAR, BG, DIM, TEXT

try:
    from Tools.LoadPixmap import LoadPixmap
except ImportError:  # pragma: no cover - always present on Enigma2
    LoadPixmap = None

try:
    from enigma import gRGB
except ImportError:  # pragma: no cover
    gRGB = None


PROC_WIRELESS = "/proc/net/wireless"
ICON_DIR = "/usr/lib/enigma2/python/Plugins/Extensions/WiFiManager/icons/signal"

# Text colour for each level (0 = connected but no usable signal)
LEVEL_COLORS = {
    0: 0x9E9E9E,
    1: 0xE53935,
    2: 0xFB8C00,
    3: 0xC0CA33,
    4: 0x43A047,
}
SEARCH_TEXT_COLOR = 0x29B6F6
OFF_TEXT_COLOR = 0x9E9E9E


# ---------------------------------------------------------------------------
# Skin snippets
# ---------------------------------------------------------------------------

def skin_compact(x=850, y=8, prefix="wifi_signal"):
    """Header indicator, 260x52: text + network name + bar, icon on the right"""
    return """
        <widget name="{p}_text" position="{x},{y}" size="200,26" font="Regular;21" halign="right" valign="center" backgroundColor="{bg}" foregroundColor="{fg}" transparent="0" zPosition="2" />
        <widget name="{p}_essid" position="{x},{y2}" size="200,22" font="Regular;17" halign="right" valign="center" noWrap="1" backgroundColor="{bg}" foregroundColor="{dim}" transparent="0" zPosition="2" />
        <widget name="{p}_bar" position="{xb},{y3}" size="160,4" zPosition="2" backgroundColor="#00263445" />
        <widget name="{p}_icon" position="{xi},{y}" size="48,48" alphatest="blend" scale="1" zPosition="2" />
    """.format(p=prefix, x=x, y=y, y2=y + 26, y3=y + 49, xb=x + 40, xi=x + 208,
               bg=BAR, fg=TEXT, dim=DIM)


def skin_large(x, y, width=260, prefix="wifi_signal"):
    """Big indicator: 160x160 icon with text, network name and bar below"""
    return """
        <widget name="{p}_icon" position="{xi},{y}" size="160,160" alphatest="blend" scale="1" zPosition="2" />
        <widget name="{p}_text" position="{x},{y2}" size="{w},40" font="Regular;30" halign="center" valign="center" backgroundColor="{bg}" foregroundColor="{fg}" transparent="0" zPosition="2" />
        <widget name="{p}_essid" position="{x},{y3}" size="{w},34" font="Regular;24" halign="center" valign="center" noWrap="1" backgroundColor="{bg}" foregroundColor="{dim}" transparent="0" zPosition="2" />
        <widget name="{p}_bar" position="{x},{y4}" size="{w},8" zPosition="2" backgroundColor="#00263445" />
    """.format(p=prefix, x=x, y=y, w=width, xi=x + (width - 160) // 2,
               y2=y + 170, y3=y + 214, y4=y + 258, bg=BG, fg=TEXT, dim=DIM)


# ---------------------------------------------------------------------------
# Data helpers (pure python: easy to test, no Enigma2 needed)
# ---------------------------------------------------------------------------

def _to_number(token):
    """'-56.' -> -56.0, '54.' -> 54.0; None if not a number"""
    try:
        return float(token.rstrip('.'))
    except (ValueError, AttributeError):
        return None


def read_proc_wireless(path=PROC_WIRELESS):
    """Parse /proc/net/wireless.

    Returns {ifname: {'link': float, 'level': float, 'noise': float}}
    """
    stats = {}
    try:
        with open(path, 'r') as f:
            lines = f.readlines()
    except (IOError, OSError):
        return stats

    for line in lines[2:]:
        if ':' not in line:
            continue
        ifname, rest = line.split(':', 1)
        parts = rest.split()
        # parts: status link level noise ...
        if len(parts) < 4:
            continue
        stats[ifname.strip()] = {
            'link': _to_number(parts[1]) or 0.0,
            'level': _to_number(parts[2]),
            'noise': _to_number(parts[3]),
        }
    return stats


def level_to_dbm(level):
    """Convert the 'level' column to dBm, or None if it is not in dBm.

    - modern drivers print a negative value in dBm (e.g. -56)
    - old drivers print it as an unsigned byte (e.g. 200 -> -56 dBm)
    - some drivers print a relative value 1..100 (not dBm)
    """
    if level is None:
        return None
    if level < 0:
        return int(level) if level > -120 else None
    if level >= 128:
        return int(level) - 256
    return None


def quality_percent(link, qmax=70, dbm=None):
    """Link quality in percent (0..100)"""
    if link and link > 0:
        if not qmax or qmax <= 0 or link > qmax:
            qmax = 100.0
        return int(round(max(0.0, min(100.0, link * 100.0 / qmax))))
    if dbm is not None:
        # -100 dBm -> 0%, -50 dBm -> 100%
        return int(max(0, min(100, 2 * (dbm + 100))))
    return 0


def signal_level(dbm=None, quality=0):
    """Number of icon elements to light: 0..4"""
    if dbm is not None:
        if dbm >= -55:
            return 4
        if dbm >= -67:
            return 3
        if dbm >= -75:
            return 2
        return 1
    if quality >= 75:
        return 4
    if quality >= 50:
        return 3
    if quality >= 30:
        return 2
    if quality > 0:
        return 1
    return 0


def describe_level(level):
    return {
        0: _("No signal"),
        1: _("Weak"),
        2: _("Fair"),
        3: _("Good"),
        4: _("Excellent"),
    }.get(level, _("Unknown"))


def read_signal(ifname=None, qmax_cache=None, essid_reader=None,
                path=PROC_WIRELESS):
    """Read the current signal without starting any process.

    Returns a dict:
        state:   'off' (no wireless interface), 'disconnected', 'connected'
        ifname, dbm, quality, level, essid
    """
    stats = read_proc_wireless(path)
    result = {'state': 'off', 'ifname': ifname, 'dbm': None,
              'quality': 0, 'level': 0, 'essid': ''}

    if not stats:
        return result

    if ifname is None or ifname not in stats:
        # prefer an interface that has a link
        linked = [n for n, s in stats.items() if s['link'] > 0]
        ifname = linked[0] if linked else sorted(stats)[0]
    result['ifname'] = ifname

    data = stats[ifname]
    dbm = level_to_dbm(data['level'])
    qmax = 70
    if qmax_cache is not None:
        qmax = qmax_cache.get(ifname, 70)

    essid = ''
    if essid_reader is not None:
        try:
            essid = essid_reader(ifname) or ''
        except Exception:
            essid = ''

    connected = data['link'] > 0 or (
        dbm is not None and dbm < 0) or bool(essid)
    if not connected:
        result['state'] = 'disconnected'
        return result

    quality = quality_percent(data['link'], qmax, dbm)
    result.update({
        'state': 'connected',
        'dbm': dbm,
        'quality': quality,
        'level': signal_level(dbm, quality),
        'essid': essid,
    })
    return result


# ---------------------------------------------------------------------------
# ioctl helpers (fast, no fork, no log spam) - they fail silently
# ---------------------------------------------------------------------------

SIOCGIWESSID = 0x8B1B
IW_ESSID_MAX_SIZE = 32

# max link quality per interface: read once per Enigma2 session
_QMAX_CACHE = {}


class _IwHelper(object):
    """Reads ESSID (quiet ioctl) and max link quality (cached)"""

    def __init__(self):
        self.qmax = _QMAX_CACHE
        self._sock = None

    def essid(self, ifname):
        """Current ESSID via SIOCGIWESSID, '' if not associated/unknown"""
        try:
            import array
            import fcntl
            import socket
            import struct
            if self._sock is None:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            buf = array.array('B', b'\0' * (IW_ESSID_MAX_SIZE + 1))
            addr = buf.buffer_info()[0]
            req = struct.pack('16sPHH', ifname.encode('utf-8')[:15], addr,
                              IW_ESSID_MAX_SIZE + 1, 0)
            # struct iwreq is 32 bytes on 32 and 64 bit: pad the request
            res = fcntl.ioctl(self._sock.fileno(), SIOCGIWESSID,
                              req.ljust(64, b'\0'))
            length = struct.unpack('16sPHH',
                                   res[:struct.calcsize('16sPHH')])[2]
            length = max(0, min(length, IW_ESSID_MAX_SIZE))
            return buf.tobytes()[:length].decode(
                'utf-8', 'ignore').strip('\x00')
        except Exception:
            return ''

    def load_qmax(self, ifname):
        if not ifname or ifname in self.qmax:
            return
        qmax = 70  # mac80211 default
        try:
            from .iwlibs import Wireless
            wifi = Wireless(ifname)
            q = wifi.getQualityMax()
            value = getattr(q, 'quality', 0)
            if isinstance(value, int) and value > 0:
                qmax = value
            wifi.sockfd.close()
        except Exception:
            pass
        self.qmax[ifname] = qmax

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None


# ---------------------------------------------------------------------------
# The indicator
# ---------------------------------------------------------------------------

class WiFiSignalIndicator(object):
    """Animated WiFi icon + dBm/percent text + bar for any Screen."""

    POLL_MS = 1000          # how often the signal is read
    STEP_MS = 110           # speed of the bar-by-bar movement
    SEARCH_MS = 380         # speed of the 'searching' animation
    WAVE_EVERY = 5          # polls between two 'waves' (0 = never)
    ESSID_EVERY = 5         # polls between two ESSID reads

    def __init__(self, screen, prefix="wifi_signal", ifname=None,
                 wave=True):
        self.screen = screen
        self.prefix = prefix
        self.ifname = ifname
        self.wave = wave

        self.w_icon = prefix + "_icon"
        self.w_text = prefix + "_text"
        self.w_essid = prefix + "_essid"
        self.w_bar = prefix + "_bar"

        screen[self.w_icon] = Pixmap()
        screen[self.w_text] = Label("")
        screen[self.w_essid] = Label("")
        screen[self.w_bar] = ProgressBar()
        screen[self.w_bar].setRange((0, 100))
        screen[self.w_bar].setValue(0)

        self.iw = _IwHelper()
        self.icon_size = 48
        self.info = {'state': 'off', 'level': 0}
        self.shown_frame = None       # file currently on screen
        self.shown_level = 0          # level currently drawn
        self.search_step = 1
        self.poll_count = 0
        self.essid = ''
        self.running = False

        self.poll_timer = eTimer()
        self.poll_timer.callback.append(self.poll)
        self.anim_timer = eTimer()
        self.anim_timer.callback.append(self.animate)

        screen.onLayoutFinish.append(self._layout_finished)
        screen.onShow.append(self.start)
        screen.onHide.append(self.stop)
        screen.onClose.append(self.close)

    # -- lifecycle ---------------------------------------------------------

    def _layout_finished(self):
        try:
            # icon files: 48, 128, 256 px (scale="1" adapts them to the
            # widget, which is larger on FHD / WQHD skins)
            inst = self.screen[self.w_icon].instance
            if inst is not None:
                width = inst.size().width()
                self.icon_size = 48 if width <= 56 else 128 if width <= 140 else 256
        except Exception:
            pass
        self._set_frame(self._off_frame())

    def start(self):
        if self.running:
            return
        self.running = True
        self.poll_count = 0
        self.poll()
        self.poll_timer.start(self.POLL_MS, False)

    def stop(self):
        self.running = False
        self.poll_timer.stop()
        self.anim_timer.stop()

    def close(self):
        self.stop()
        self.iw.close()

    # -- data --------------------------------------------------------------

    def _read_essid(self, ifname):
        # the ESSID changes rarely: read it only every few polls
        if self.poll_count % self.ESSID_EVERY == 0:
            self.essid = self.iw.essid(ifname)
        return self.essid

    def poll(self):
        try:
            info = read_signal(self.ifname, self.iw.qmax, self._read_essid)
            if info['ifname'] and info['ifname'] not in self.iw.qmax:
                self.iw.load_qmax(info['ifname'])
        except Exception as e:
            print("[WiFiSignal] poll error: %s" % e)
            info = {'state': 'off', 'level': 0, 'quality': 0,
                    'dbm': None, 'essid': '', 'ifname': None}

        previous_state = self.info.get('state')
        self.info = info
        self.poll_count += 1
        self._update_text()

        state = info['state']
        if state == 'off':
            self.anim_timer.stop()
            self._set_frame(self._off_frame())
        elif state == 'disconnected':
            if previous_state != 'disconnected':
                self.search_step = 1
                self.anim_timer.start(self.SEARCH_MS, False)
        else:
            if previous_state != 'connected':
                # coming from off/searching: grow from an empty icon
                self.shown_level = 0
                self._draw_level(0)
            if (self.wave and self.WAVE_EVERY and
                    self.poll_count % self.WAVE_EVERY == 0 and
                    self.shown_level == info['level'] and info['level'] > 1):
                # the signal "radiates" up to the current level
                self.shown_level = 1
            if self.shown_level != info['level']:
                self.anim_timer.start(self.STEP_MS, False)
            else:
                self._draw_level(self.shown_level)

    def animate(self):
        state = self.info.get('state')
        if state == 'disconnected':
            self._set_frame("search_%d_%d.png" % (self.icon_size,
                                                  self.search_step))
            self.search_step = self.search_step % 4 + 1
            return
        if state != 'connected':
            self.anim_timer.stop()
            return

        target = self.info['level']
        if self.shown_level < target:
            self.shown_level += 1
        elif self.shown_level > target:
            self.shown_level -= 1
        self._draw_level(self.shown_level)
        if self.shown_level == target:
            self.anim_timer.stop()

    # -- drawing -----------------------------------------------------------

    def _off_frame(self):
        return "off_%d.png" % self.icon_size

    def _draw_level(self, level):
        self._set_frame("signal_%d_%d.png" % (self.icon_size, level))

    def _set_frame(self, filename):
        if filename == self.shown_frame:
            return
        widget = self.screen[self.w_icon]
        if widget.instance is None:
            return
        path = join(ICON_DIR, filename)
        try:
            if LoadPixmap is not None:
                pix = LoadPixmap(path=path, cached=True)
                if pix is not None:
                    widget.instance.setPixmap(pix)
                    self.shown_frame = filename
                    return
            if exists(path):
                widget.instance.setPixmapFromFile(path)
                self.shown_frame = filename
        except Exception as e:
            print("[WiFiSignal] icon error %s: %s" % (path, e))

    def _set_color(self, widget_name, rgb):
        if gRGB is None:
            return
        try:
            inst = self.screen[widget_name].instance
            if inst is not None:
                inst.setForegroundColor(gRGB(rgb))
        except Exception:
            pass

    def _update_text(self):
        info = self.info
        state = info.get('state')

        if state == 'off':
            text, essid, value = _("WiFi not available"), "", 0
            color = OFF_TEXT_COLOR
        elif state == 'disconnected':
            text = _("Not connected")
            essid = info.get('ifname') or ""
            value = 0
            color = SEARCH_TEXT_COLOR
        else:
            quality = info.get('quality', 0)
            dbm = info.get('dbm')
            if dbm is not None:
                text = "%d dBm  |  %d%%" % (dbm, quality)
            else:
                text = "%d%%  |  %s" % (quality,
                                        describe_level(info['level']))
            essid = info.get('essid') or info.get('ifname') or ""
            value = quality
            color = LEVEL_COLORS.get(info['level'], OFF_TEXT_COLOR)

        self.screen[self.w_text].setText(text)
        self.screen[self.w_essid].setText(essid)
        self.screen[self.w_bar].setValue(value)
        self._set_color(self.w_text, color)
