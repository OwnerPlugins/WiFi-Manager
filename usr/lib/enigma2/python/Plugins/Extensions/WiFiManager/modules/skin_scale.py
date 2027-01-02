# -*- coding: utf-8 -*-

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin - skin resolution support        #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#                                                       #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################

All the screens of the plugin are written once, full screen, for an HD skin
(1280x720). scale_skin() adapts them to the resolution of the skin in use:

    HD    1280x720   x1
    FHD   1920x1080  x1.5
    WQHD  2560x1440  x2
    UHD   3840x2160  x3

position / size / font sizes and a few other numeric attributes are
multiplied; "center", "fill" etc. are kept. Images are drawn with
scale="1", so the same files work at every resolution.

skin_page() gives every screen the same look: header, body, colour keys.
Everything has a plain opaque background: nothing flickers when a text
changes, also where the CPU draws the OSD (OpenPLi).
"""

import re
BASE_HEIGHT = 720        # the skins are written for HD


try:
    from enigma import getDesktop
except ImportError:  # pragma: no cover - tests
    getDesktop = None


def desktop_height():
    try:
        return getDesktop(0).size().height()
    except Exception:
        return 720


def get_scale(height=None):
    """Scale factor for the current skin (HD = about 1)"""
    h = desktop_height() if height is None else height
    return round(float(h) / BASE_HEIGHT, 3)


def resolution_name(height=None):
    h = desktop_height() if height is None else height
    if h >= 2160:
        return "UHD"
    if h >= 1440:
        return "WQHD"
    if h >= 1080:
        return "FHD"
    return "HD"


SCALE = get_scale()

_NUM_ATTRS = re.compile(
    r'\b(position|size|itemHeight|cornerRadius|borderWidth|scrollbarWidth|'
    r'scrollbarSliderBorderWidth|scrollbarBorderWidth|textOffset|'
    r'itemSpacing|textBorderWidth|shadowOffset)="([^"]*)"')
_FONT = re.compile(r'\b(font|valueFont|itemFont)="([^";]+);\s*(\d+)"')
_INT = re.compile(r'^-?\d+$')


def scale_value(value, factor=None):
    """Scale one number (used for sizes computed in python)"""
    f = SCALE if factor is None else factor
    return int(round(value * f))


def scale_skin(xml, factor=None):
    """Return the skin XML adapted to the current resolution"""
    f = SCALE if factor is None else factor
    if f == 1.0:
        return xml

    def attr(match):
        parts = []
        for v in match.group(2).split(","):
            v = v.strip()
            parts.append(str(int(round(int(v) * f))) if _INT.match(v) else v)
        return '%s="%s"' % (match.group(1), ",".join(parts))

    def font(match):
        return '%s="%s;%d"' % (match.group(1), match.group(2),
                               int(round(int(match.group(3)) * f)))

    return _FONT.sub(font, _NUM_ATTRS.sub(attr, xml))


# ---------------------------------------------------------------------------
# Common look (HD coordinates)
# ---------------------------------------------------------------------------

BG = "#00101a26"        # page
BAR = "#000b121b"       # header and footer
TEXT = "#00f2f5f8"
DIM = "#00a9b7c6"
ACCENT = "#0029a9f6"
SELECTED = "#001c5f94"  # selected row

# attributes shared by all the lists and by the long texts
LIST_LOOK = (
    'backgroundColor="%s" foregroundColor="%s" '
    'backgroundColorSelected="%s" foregroundColorSelected="#00ffffff" '
    'scrollbarMode="showOnDemand" transparent="0"' %
    (BG, TEXT, SELECTED))
TEXT_LOOK = 'backgroundColor="%s" foregroundColor="%s" transparent="0"' % (
    BG, TEXT)
BAR_LOOK = 'backgroundColor="%s" foregroundColor="%s" transparent="0"' % (
    BAR, TEXT)
DIM_LOOK = 'backgroundColor="%s" foregroundColor="%s" transparent="0"' % (
    BG, DIM)
# the settings: without "font" Enigma2 uses a fixed 20 px, tiny on Full HD
CONFIG_LOOK = ('font="Regular;28" secondfont="Regular;28" itemHeight="46" ' +
               LIST_LOOK)

_KEYS = {
    "red": (40, "#00e53935"),
    "green": (275, "#0043a047"),
    "yellow": (510, "#00fbc02d"),
    "blue": (745, "#001e88e5"),
}


def skin_page(body, keys=(), indicator="", title=None, hint=""):
    """A full screen page, already scaled.

    body       widgets between y=84 and y=636, x=40 and x=1240
    keys       colours in use: the screen owns key_<colour>
    indicator  skin_compact(...) of the signal indicator
    title      name of a Label used as title (default: the screen title)
    hint       short text at the bottom right, e.g. "OK"
    """
    bar = 'backgroundColor="%s" transparent="0"' % BAR
    out = [
        '<screen position="0,0" size="1280,720" title="WiFi Manager" '
        'flags="wfNoBorder" backgroundColor="%s">' %
        BG,
        '<eLabel position="0,0" size="1280,68" backgroundColor="%s" zPosition="-1" />' %
        BAR,
        '<eLabel position="0,68" size="1280,3" backgroundColor="%s" />' %
        ACCENT]
    head = (
        'position="40,10" size="%d,48" font="Regular;32" valign="center" '
        'noWrap="1" foregroundColor="%s" %s' %
        (760 if indicator else 1050, TEXT, bar))
    if title:
        out.append('<widget name="%s" %s />' % (title, head))
    else:
        out.append('<widget source="Title" render="Label" %s />' % head)
    out.append(
        '<widget source="global.CurrentTime" render="Label" '
        'position="1120,10" size="120,48" font="Regular;30" halign="right" '
        'valign="center" foregroundColor="%s" %s>'
        '<convert type="ClockToText">Format:%%H:%%M</convert></widget>' %
        (TEXT, bar))
    out.append(indicator)
    out.append(body)
    out.append(
        '<eLabel position="0,650" size="1280,70" backgroundColor="%s" zPosition="-1" />' %
        BAR)
    for key in keys:
        x, colour = _KEYS[key]
        out.append(
            '<eLabel position="%d,668" size="8,34" backgroundColor="%s" />' %
            (x, colour))
        out.append(
            '<widget name="key_%s" position="%d,660" size="210,50" font="Regular;23" '
            'halign="left" valign="center" foregroundColor="%s" %s />' %
            (key, x + 18, TEXT, bar))
    if hint:
        out.append(
            '<eLabel text="%s" position="985,660" size="255,50" font="Regular;21" '
            'halign="right" valign="center" foregroundColor="%s" %s />' %
            (hint, DIM, bar))
    out.append('</screen>')
    return scale_skin("\n".join(out))
