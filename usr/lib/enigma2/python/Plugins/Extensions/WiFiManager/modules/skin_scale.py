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

All the screens of the plugin are written once, for an HD skin
(1280x720). scale_skin() adapts them to the resolution of the skin in use:

    HD    1280x720   x1     (nominal)
    FHD   1920x1080  x1.5
    WQHD  2560x1440  x2
    UHD   3840x2160  x3

but never more than what fits: the tallest screen (700 px in HD) plus the
title bar that the skin draws above it must stay inside the screen, so the
window may use at most FIT_RATIO of the height (factor ~0.94 on HD, ~1.40
on FHD, ~1.87 on WQHD).

position / size / font sizes and a few other numeric attributes are
multiplied; "center", "fill" etc. are kept. Images are drawn with
scale="1", so the same files work at every resolution.
"""

BASE_HEIGHT = 720        # the skins are written for HD
TALLEST_SCREEN = 700     # height of the tallest screen in HD coordinates
FIT_RATIO = 0.91         # room left for the title bar of the skin

import re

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
    nominal = float(h) / BASE_HEIGHT
    fit = h * FIT_RATIO / TALLEST_SCREEN
    return round(min(nominal, fit), 3)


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
