# -*- coding: utf-8 -*-

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin - update check                   #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#                                                       #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################

Checks the version published in installer.sh on GitHub
(version='x.y' / changelog='...') and, after confirmation, runs the
installer in the Enigma2 console. The check runs in a thread and at most
once per Enigma2 session (plus on demand from the About screen).
"""

import re
import ssl
from urllib.request import Request, urlopen

from twisted.internet import threads
from Screens.MessageBox import MessageBox

from .. import _, __version__


REPO = "Belfagor2005/WiFi-Manager"
INSTALLER_URL = "https://raw.githubusercontent.com/%s/main/installer.sh" % REPO
INSTALL_CMD = 'wget -q --no-check-certificate "%s" -O - | /bin/sh' % INSTALLER_URL

_state = {'checked': False}


def version_tuple(text):
    """'1.10' -> (1, 10); non numeric parts ignored"""
    return tuple(int(p) for p in re.findall(r"\d+", str(text)))


def is_newer(remote, local=__version__):
    try:
        return version_tuple(remote) > version_tuple(local)
    except Exception:
        return False


def parse_installer(text):
    """(version, changelog) from installer.sh content"""
    version = re.search(r"""^version=['"]([^'"]+)['"]""", text, re.M)
    changelog = re.search(r"""^changelog=['"](.*)['"]""", text, re.M)
    if not version:
        return None, None
    log = changelog.group(1).replace("\\n", "\n").strip() if changelog else ""
    return version.group(1).strip(), log


def fetch_remote_version(timeout=8):
    """Runs in a worker thread. Returns (version, changelog) or (None, None)"""
    req = Request(INSTALLER_URL, headers={"User-Agent": "Enigma2-WiFiManager",
                                          "Cache-Control": "no-cache"})
    for ctx in (None, ssl._create_unverified_context()):
        try:
            data = urlopen(req, timeout=timeout, context=ctx).read()
            return parse_installer(data.decode("utf-8", "ignore"))
        except Exception as e:
            # old images may lack CA certificates: retry without checking
            print("[WiFiManager] update check failed: %s" % e)
    return None, None


class UpdateChecker(object):
    """Use from a Screen: UpdateChecker(session).check(silent=True)"""

    def __init__(self, session):
        self.session = session

    def check(self, silent=True):
        """silent=True: automatic check, say nothing when up to date"""
        if silent and _state['checked']:
            return
        _state['checked'] = True
        d = threads.deferToThread(fetch_remote_version)
        d.addCallback(self._got_version, silent)
        d.addErrback(lambda f: self._got_version((None, None), silent))

    def _got_version(self, result, silent):
        version, changelog = result
        if version and is_newer(version):
            text = _("New version {new} available (installed: {old}).").format(
                new=version, old=__version__)
            if changelog:
                text += "\n\n" + changelog
            text += "\n\n" + _("Update now?")
            self.session.openWithCallback(self._answer, MessageBox, text,
                                          MessageBox.TYPE_YESNO)
        elif not silent:
            if version:
                msg = _("WiFi Manager is up to date (version {}).").format(
                    __version__)
            else:
                msg = _("Cannot check for updates: no connection to GitHub.")
            self.session.open(MessageBox, msg, MessageBox.TYPE_INFO, timeout=6)

    def _answer(self, yes):
        if not yes:
            return
        try:
            from Screens.Console import Console
            self.session.openWithCallback(
                self._installed, Console,
                title=_("Updating WiFi Manager..."), cmdlist=[INSTALL_CMD])
        except Exception as e:
            self.session.open(MessageBox, _("Update failed: {}").format(e),
                              MessageBox.TYPE_ERROR)

    def _installed(self, *args):
        self.session.openWithCallback(
            self._restart, MessageBox,
            _("Update installed. Restart the GUI now to use the new version?"),
            MessageBox.TYPE_YESNO)

    def _restart(self, yes):
        if yes:
            from Screens.Standby import TryQuitMainloop
            self.session.open(TryQuitMainloop, 3)
