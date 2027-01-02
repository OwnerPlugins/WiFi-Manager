# -*- coding: utf-8 -*-

import subprocess
from re import search
from time import time

from twisted.internet import threads

from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Pixmap import Pixmap
from Components.Label import Label
from Components.config import ConfigIP, ConfigSubsection, ConfigText, ConfigYesNo, ConfigPassword, ConfigSelection, getConfigListEntry

from . import _
from .skin_scale import CONFIG_LOOK, skin_page
from .link import address_of, connect, reload_enigma2_network
from .tools import (open_virtual_keyboard, get_current_connected_essid,
                    load_saved_networks, save_networks)
"""
#########################################################
#                                                       #
#  WiFi Manager Plugin                                  #
#  Version: 1.0                                         #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#  https://creativecommons.org/licenses/by-nc-sa/4.0    #
#  Last Modified: "00:00 - 20250101"                    #
#                                                       #
#  Credits:                                             #
#  - Original concept by Lululla                        #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################
"""


WEP_LIST = ["ASCII", "HEX"]
MODE_LIST = [
    "WPA/WPA2",
    "WPA2",
    "WPA",
    "WEP",
    "Unencrypted"
]
NETWORK_CONFIGS = [
    ("dhcp", _("Automatic (DHCP)")),
    ("static", _("Manual (Static IP)"))
]


class WiFiConfigScreen(Screen, ConfigListScreen):
    _closed = True      # see WiFiConnectZ

    skin = skin_page("""
        <widget name="config" position="40,88" size="1200,552" """ + CONFIG_LOOK + """ />
    """, keys=("red", "green", "yellow", "blue"), hint="OK / TXT: keyboard")

    def __init__(self, session, iface='wlan0', network_info=None):
        Screen.__init__(self, session)

        self._closed = False
        self._connecting = False
        self.onClose.append(self._on_close)
        self.session = session
        self.iface = iface

        self.network_info = network_info if network_info is not None else {}

        self.list = []
        self.onChangedEntry = []
        self.helpList = []
        self.advanced_mode = False

        ConfigListScreen.__init__(
            self,
            self.list,
            session=session,
            on_change=self.onSelectionChanged)
        self.network_config = ConfigSubsection()
        self.wifi_config = ConfigSubsection()
        self.wifi_config.essid = ConfigText(
            default=self.network_info.get(
                'essid', ''), fixed_size=False)
        self.wifi_config.hiddenessid = ConfigYesNo(
            default=bool(self.network_info.get('hidden')))
        self.wifi_config.encryption = ConfigSelection(
            MODE_LIST, default=self.network_info.get(
                'encryption', 'WPA/WPA2'))
        self.wifi_config.wepkeytype = ConfigSelection(
            WEP_LIST, default="ASCII" if self.network_info.get(
                'wep_ascii', True) else "HEX")
        self.wifi_config.psk = ConfigPassword(
            default=self.network_info.get(
                'password', ''), fixed_size=False)

        self.wifi_config.connection_type = ConfigSelection(
            NETWORK_CONFIGS, default="dhcp")
        self.wifi_config.ip = ConfigIP(default=[192, 168, 1, 100])
        self.wifi_config.netmask = ConfigIP(default=[255, 255, 255, 0])
        self.wifi_config.gateway = ConfigIP(default=[192, 168, 1, 1])
        self.wifi_config.dns1 = ConfigIP(default=[8, 8, 8, 8])
        self.wifi_config.dns2 = ConfigIP(default=[8, 8, 4, 4])

        self._show_address(self.network_info.get('network'))

        # ADVANCED SETTINGS (dalla classe WiFiConfig originale)
        self.wifi_config.interface = ConfigSelection(
            choices=self.get_interfaces(), default=iface)
        self.wifi_config.mode = ConfigSelection(choices=[
            ("managed", "Managed (Client)"),
            ("ad-hoc", "Ad-Hoc"),
            ("master", "Master (AP)"),
            ("monitor", "Monitor"),
            ("auto", "Auto")
        ], default="managed")

        # Channel Selection
        channels = [("auto", "Auto")]
        channels.extend([(str(i), f"Channel {i}") for i in range(1, 14)])
        self.wifi_config.channel = ConfigSelection(
            choices=channels, default="auto")

        # TX Power
        self.wifi_config.txpower = ConfigSelection(choices=[
            ("auto", "Auto"),
            ("1", "1 dBm (Min)"),
            ("5", "5 dBm"),
            ("10", "10 dBm"),
            ("15", "15 dBm"),
            ("20", "20 dBm (Max)")
        ], default="auto")

        # RTS Threshold
        self.wifi_config.rts = ConfigSelection(choices=[
            ("auto", "Auto"),
            ("off", "Disabled"),
            ("2347", "2347 (Default)"),
            ("1000", "1000 bytes"),
            ("500", "500 bytes"),
            ("250", "250 bytes")
        ], default="auto")

        # Fragmentation Threshold
        self.wifi_config.frag = ConfigSelection(choices=[
            ("auto", "Auto"),
            ("off", "Disabled"),
            ("2346", "2346 (Default)"),
            ("1000", "1000 bytes"),
            ("500", "500 bytes")
        ], default="auto")

        # Country Code
        self.wifi_config.country = ConfigSelection(choices=[
            ("auto", "Auto"),
            ("US", "United States (US)"),
            ("EU", "Europe (EU)"),
            ("GB", "United Kingdom (GB)"),
            ("DE", "Germany (DE)"),
            ("IT", "Italy (IT)"),
            ("FR", "France (FR)"),
            ("JP", "Japan (JP)")
        ], default="auto")

        # Data Rate
        self.wifi_config.rate = ConfigSelection(choices=[
            ("auto", "Auto"),
            ("1", "1 Mbps"),
            ("2", "2 Mbps"),
            ("5.5", "5.5 Mbps"),
            ("11", "11 Mbps"),
            ("6", "6 Mbps"),
            ("9", "9 Mbps"),
            ("12", "12 Mbps"),
            ("18", "18 Mbps"),
            ("24", "24 Mbps"),
            ("36", "36 Mbps"),
            ("48", "48 Mbps"),
            ("54", "54 Mbps")
        ], default="auto")

        self["HelpWindow"] = Pixmap()
        self["HelpWindow"].hide()
        self["key_red"] = Label(_("Cancel"))
        self["key_green"] = Label(_("Save & Connect"))
        self["key_yellow"] = Label(_("Advanced"))
        self["key_blue"] = Label(_("Defaults"))

        self["actions"] = ActionMap(["ColorActions", "OkCancelActions", "VirtualKeyboardActions"], {
            "red": self.cancel,
            "green": self.save_and_connect,
            "yellow": self.toggle_advanced,
            "blue": self.set_defaults,
            "cancel": self.cancel,
            "ok": self.keyOK,
            "showVirtualKeyboard": self.keyOK,  # TXT key
        })
        # these two decide which rows are shown
        for element in (self.wifi_config.connection_type,
                        self.wifi_config.encryption):
            element.addNotifier(self.configChanged, initial_call=False)
        self.buildConfigList()
        self.setTitle(
            _("Configure {}").format(
                self.network_info.get(
                    'essid',
                    'WiFi Network')))

        if not network_info:
            self.load_current_settings()
            self.prefill_current_network()

    def _on_close(self):
        self._closed = True

    def _show_address(self, net):
        """Put the address saved for the network in the settings"""
        if not net:
            return

        def numbers(text):
            parts = [int(x) for x in text.split(".")]
            if len(parts) != 4 or not all(0 <= x <= 255 for x in parts):
                raise ValueError(text)
            return parts

        cfg = self.wifi_config
        if net.get('type') == "static":
            dns = list(net.get('dns') or []) + ["0.0.0.0", "0.0.0.0"]
            for element, text in ((cfg.ip, net.get('ip')),
                                  (cfg.netmask, net.get('netmask')),
                                  (cfg.gateway, net.get('gateway') or "0.0.0.0"),
                                  (cfg.dns1, dns[0]), (cfg.dns2, dns[1])):
                try:
                    element.value = numbers(text)
                except (ValueError, AttributeError):
                    print("[WiFiConfig] bad address ignored")
        cfg.connection_type.value = (
            "static" if net.get('type') == "static" else "dhcp")

    def _address(self):
        """The address settings as they are saved with the network"""
        cfg = self.wifi_config
        if cfg.connection_type.value != "static":
            return {'type': "dhcp"}

        def text(element):
            return ".".join(str(x) for x in element.value)

        return {
            'type': "static", 'ip': text(cfg.ip), 'netmask': text(cfg.netmask),
            'gateway': text(cfg.gateway),
            'dns': [text(x) for x in (cfg.dns1, cfg.dns2)
                    if text(x) != "0.0.0.0"]}

    def configChanged(self, configElement=None):
        """Handle configuration changes"""
        self.buildConfigList()

    def changedEntry(self):
        self.item = self["config"].getCurrent()
        for x in self.onChangedEntry:
            x()

    def onSelectionChanged(self):
        """A value was changed (on_change of ConfigListScreen)"""
        for x in self.onChangedEntry:
            x()

    def get_interfaces(self):
        """Get available WiFi interfaces using system commands"""
        interfaces = []
        try:
            # Method 1: Check /proc/net/wireless
            with open('/proc/net/wireless', 'r') as f:
                lines = f.readlines()
            for line in lines[2:]:  # Skip header lines
                if ':' in line:
                    ifname = line.split(':')[0].strip()
                    if ifname and (ifname, ifname) not in interfaces:
                        interfaces.append((ifname, ifname))

            # Method 2: Check ip link for common WiFi interfaces
            if not interfaces:
                for iface in ['wlan0', 'wlan1', 'wlan2', 'wlp2s0', 'wlp3s0']:
                    try:
                        result = subprocess.run(['ip', 'link', 'show', iface],
                                                capture_output=True, text=True)
                        if result.returncode == 0:
                            interfaces.append((iface, iface))
                    except Exception as e:
                        print(e)
                        continue

            # Method 3: Use iwconfig to find wireless interfaces
            if not interfaces:
                try:
                    result = subprocess.run(
                        ['iwconfig'], capture_output=True, text=True)
                    if result.returncode == 0:
                        for line in result.stdout.split('\n'):
                            if 'IEEE 802.11' in line and 'no wireless extensions' not in line:
                                ifname = line.split()[0]
                                if ifname and (
                                        ifname, ifname) not in interfaces:
                                    interfaces.append((ifname, ifname))
                except Exception as e:
                    print(e)
                    pass

        except Exception as e:
            print(f"[WiFiConfig] Error getting interfaces: {e}")

        if not interfaces:
            interfaces = [("wlan0", "wlan0")]

        return interfaces

    def load_current_settings(self):
        """Load current WiFi settings using system commands"""
        try:
            ifname = self.wifi_config.interface.value

            # Get current settings using iwconfig
            result = subprocess.run(
                ['iwconfig', ifname], capture_output=True, text=True)
            if result.returncode != 0:
                print(f"[WiFiConfig] Cannot get settings for {ifname}")
                return

            output = result.stdout

            # Load current mode
            mode_match = search(r'Mode:(\w+)', output)
            if mode_match:
                current_mode = mode_match.group(1).lower()
                if current_mode in [choice[0]
                                    for choice in self.wifi_config.mode.choices]:
                    self.wifi_config.mode.value = current_mode

            # Load current channel
            channel_match = search(r'Channel[=:](\d+)', output)
            if channel_match:
                current_channel = channel_match.group(1)
                if current_channel in [choice[0]
                                       for choice in self.wifi_config.channel.choices]:
                    self.wifi_config.channel.value = current_channel

            # Load TX power
            power_match = search(r'Tx-Power[=:](\d+)', output)
            if power_match:
                current_power = power_match.group(1)
                if current_power in [choice[0]
                                     for choice in self.wifi_config.txpower.choices]:
                    self.wifi_config.txpower.value = current_power

            # Load rate
            rate_match = search(r'Rate[=:](\d+\.?\d*)', output)
            if rate_match:
                current_rate = rate_match.group(1)
                # Remove decimal for matching
                current_rate_clean = current_rate.split('.')[0]
                if current_rate_clean in [choice[0]
                                          for choice in self.wifi_config.rate.choices]:
                    self.wifi_config.rate.value = current_rate_clean

            # Load RTS threshold
            rts_match = search(r'RTS thr[=:](\w+)', output)
            if rts_match:
                rts_val = rts_match.group(1)
                if rts_val == "off":
                    self.wifi_config.rts.value = "off"
                elif rts_val.isdigit() and rts_val in [choice[0] for choice in self.wifi_config.rts.choices]:
                    self.wifi_config.rts.value = rts_val

            # Load fragmentation threshold
            frag_match = search(r'Fragment thr[=:](\w+)', output)
            if frag_match:
                frag_val = frag_match.group(1)
                if frag_val == "off":
                    self.wifi_config.frag.value = "off"
                elif frag_val.isdigit() and frag_val in [choice[0] for choice in self.wifi_config.frag.choices]:
                    self.wifi_config.frag.value = frag_val

            print(f"[WiFiConfig] Loaded settings for {ifname}")

        except Exception as e:
            print(f"[WiFiConfig] Error loading settings: {e}")

    def advanced_commands(self):
        """The commands of the advanced settings (none in basic mode)"""
        commands = []
        if self.advanced_mode:
            ifname = self.wifi_config.interface.value

            if self.wifi_config.mode.value != "auto":
                commands.append(
                    ['iwconfig', ifname, 'mode', self.wifi_config.mode.value])

            if self.wifi_config.channel.value != "auto":
                commands.append(
                    ['iwconfig', ifname, 'channel', self.wifi_config.channel.value])

            if self.wifi_config.txpower.value != "auto":
                commands.append(
                    ['iwconfig', ifname, 'txpower', self.wifi_config.txpower.value])

            if self.wifi_config.rts.value != "auto":
                rts_val = "off" if self.wifi_config.rts.value == "off" else self.wifi_config.rts.value
                commands.append(['iwconfig', ifname, 'rts', rts_val])

            if self.wifi_config.frag.value != "auto":
                frag_val = "off" if self.wifi_config.frag.value == "off" else self.wifi_config.frag.value
                commands.append(['iwconfig', ifname, 'frag', frag_val])

            if self.wifi_config.country.value != "auto":
                commands.append(
                    ['iw', 'reg', 'set', self.wifi_config.country.value])

            if self.wifi_config.rate.value != "auto":
                commands.append(['iwconfig', ifname, 'rate',
                                 self.wifi_config.rate.value + 'M'])
        return commands

    def buildConfigList(self):
        """Build configuration list with basic/advanced/network sections"""
        self.list = []

        # BASIC SECTION (always shown)
        section = u'\u2022  ' + _("BASIC SETTINGS")
        self.list.append(getConfigListEntry(section))
        self.list.append(
            getConfigListEntry(
                _("Interface"),
                self.wifi_config.interface))

        self.list.append(
            getConfigListEntry(
                _("Network Name (SSID)"),
                self.wifi_config.essid))
        self.list.append(
            getConfigListEntry(
                _("Hidden Network"),
                self.wifi_config.hiddenessid))
        self.list.append(
            getConfigListEntry(
                _("Encryption"),
                self.wifi_config.encryption))

        # Show password field only for encrypted networks
        if self.wifi_config.encryption.value != "Unencrypted":
            self.list.append(
                getConfigListEntry(
                    _("Password"),
                    self.wifi_config.psk))

            # Show WEP key type for WEP encryption
            if self.wifi_config.encryption.value == "WEP":
                self.list.append(
                    getConfigListEntry(
                        _("WEP Key Type"),
                        self.wifi_config.wepkeytype))

        # NETWORK SECTION (sempre visibile)
        section = u'\u2022  ' + _("NETWORK SETTINGS")
        self.list.append(getConfigListEntry(section))
        self.list.append(
            getConfigListEntry(
                _("IP Configuration"),
                self.wifi_config.connection_type))

        # Mostra configurazione IP solo se manuale
        if self.wifi_config.connection_type.value == "static":
            self.list.append(
                getConfigListEntry(
                    _("IP Address"),
                    self.wifi_config.ip))
            self.list.append(
                getConfigListEntry(
                    _("Netmask"),
                    self.wifi_config.netmask))
            self.list.append(
                getConfigListEntry(
                    _("Gateway"),
                    self.wifi_config.gateway))
            self.list.append(
                getConfigListEntry(
                    _("DNS Server 1"),
                    self.wifi_config.dns1))
            self.list.append(
                getConfigListEntry(
                    _("DNS Server 2"),
                    self.wifi_config.dns2))

        # ADVANCED SECTION (conditional)
        if self.advanced_mode:
            section = u'\u2022  ' + _("ADVANCED SETTINGS")
            self.list.append(getConfigListEntry(section))
            self.list.append(
                getConfigListEntry(
                    _("Operation Mode"),
                    self.wifi_config.mode))
            self.list.append(
                getConfigListEntry(
                    _("Channel"),
                    self.wifi_config.channel))
            self.list.append(
                getConfigListEntry(
                    _("TX Power"),
                    self.wifi_config.txpower))
            self.list.append(
                getConfigListEntry(
                    _("RTS Threshold"),
                    self.wifi_config.rts))
            self.list.append(
                getConfigListEntry(
                    _("Fragmentation"),
                    self.wifi_config.frag))
            self.list.append(
                getConfigListEntry(
                    _("Country Code"),
                    self.wifi_config.country))
            self.list.append(
                getConfigListEntry(
                    _("Data Rate"),
                    self.wifi_config.rate))

        self["config"].list = self.list
        self["config"].l.setList(self.list)

    def toggle_advanced(self):
        """Toggle advanced settings visibility"""
        self.advanced_mode = not self.advanced_mode
        self["key_yellow"].setText(
            _("Basic") if self.advanced_mode else _("Advanced"))
        self.buildConfigList()

    def keyOK(self):
        """OK / TXT on a text field (SSID, password) opens the keyboard"""
        current = self["config"].getCurrent()
        if not current or len(current) < 2:
            return
        element = current[1]
        if not isinstance(element, ConfigText):  # ConfigPassword included
            # other entries: default Enigma2 behaviour (e.g. choice list)
            try:
                ConfigListScreen.keyOK(self)
            except Exception:
                pass
            return

        def keyboard_closed(text):
            if text is not None:
                element.value = text
                self["config"].invalidateCurrent()

        open_virtual_keyboard(
            self.session, keyboard_closed, title=current[0],
            text=element.value)

    def cancel(self):
        """Cancel configuration"""
        self.close(None)

    def save_and_connect(self):
        """Save the network, then connect to it (in a thread)"""
        if self._connecting:
            return
        cfg = self.wifi_config
        essid = cfg.essid.value
        encryption = cfg.encryption.value
        password = "" if encryption == "Unencrypted" else cfg.psk.value
        error = None
        if not essid:
            error = _("Please enter a network name")
        elif encryption != "Unencrypted" and not password:
            error = _("Please enter a password")
        elif encryption.startswith("WPA") and not 8 <= len(password) <= 64:
            error = _("The WiFi password must have 8 to 63 characters")
        if error:
            self.session.open(MessageBox, error, MessageBox.TYPE_ERROR)
            return

        ifname = cfg.interface.value or self.iface
        entry = {
            'password': password,
            'encryption': encryption,
            'hidden': cfg.hiddenessid.value,
            'wep_ascii': cfg.wepkeytype.value == "ASCII",
            'network': self._address(),
            'timestamp': time(),
            'interface': ifname}
        try:
            networks = load_saved_networks(interface=ifname)
            networks[essid] = entry
            save_networks(networks)
        except Exception as e:
            self.session.open(
                MessageBox, _("Error: {}").format(e), MessageBox.TYPE_ERROR)
            return

        commands = self.advanced_commands()
        self._connecting = True
        self["key_green"].setText(_("Connecting..."))
        self.setTitle(_("Connecting to %s...") % essid)

        def work():
            failed = []
            for cmd in commands:
                try:
                    result = subprocess.run(
                        cmd, capture_output=True, text=True, timeout=10)
                    if result.returncode != 0:
                        failed.append("%s: %s" % (
                            " ".join(cmd), result.stderr.strip()))
                except Exception as e:
                    failed.append("%s: %s" % (" ".join(cmd), e))
            return connect(ifname, essid, entry, encryption), failed

        def done(answer):
            success, failed = answer
            if success:
                reload_enigma2_network()
            if self._closed:
                return
            self._connecting = False
            self["key_green"].setText(_("Save & Connect"))
            self.setTitle(_("Configure {}").format(essid))
            text = _("Connected successfully!") if success else _(
                "Connection failed!")
            if failed:
                text += "\n\n" + _("Failed: {} commands").format(
                    len(failed)) + "\n" + "\n".join(failed[:3])
            self.session.openWithCallback(
                lambda *args: self.close(True) if success else None,
                MessageBox, text,
                MessageBox.TYPE_INFO if success else MessageBox.TYPE_ERROR,
                timeout=6 if success else 0)

        def crashed(failure):
            done((False, [str(failure.value)]))

        d = threads.deferToThread(work)
        d.addCallbacks(done, crashed)
        d.addErrback(lambda f: print("[WiFiConfig] %s" % f.value))

    def prefill_current_network(self):
        """Opened from the main menu: show the network in use"""
        try:
            iface = self.wifi_config.interface.value
            essid = get_current_connected_essid(iface)
            if essid and not self.wifi_config.essid.value:
                self.wifi_config.essid.value = essid
                saved = load_saved_networks(interface=iface).get(essid, {})
                if saved.get('password'):
                    self.wifi_config.psk.value = saved['password']
                enc = saved.get('encryption')
                if enc in MODE_LIST:
                    self.wifi_config.encryption.value = enc
                self.wifi_config.hiddenessid.value = bool(saved.get('hidden'))
                self.wifi_config.wepkeytype.value = (
                    "ASCII" if saved.get('wep_ascii', True) else "HEX")
                self._show_address(address_of(essid, saved))
                self.buildConfigList()
        except Exception as e:
            print("[WiFiConfig] prefill error: %s" % e)

    def set_defaults(self):
        """Reset all settings to defaults"""
        self.wifi_config.hiddenessid.value = False
        self.wifi_config.encryption.value = "WPA/WPA2"
        self.wifi_config.wepkeytype.value = "ASCII"
        self.wifi_config.psk.value = ""

        # Network defaults
        self.wifi_config.connection_type.value = "dhcp"
        self.wifi_config.ip.value = [192, 168, 1, 100]
        self.wifi_config.netmask.value = [255, 255, 255, 0]
        self.wifi_config.gateway.value = [192, 168, 1, 1]
        self.wifi_config.dns1.value = [8, 8, 8, 8]
        self.wifi_config.dns2.value = [8, 8, 4, 4]

        # Advanced defaults
        self.wifi_config.mode.value = "managed"
        self.wifi_config.channel.value = "auto"
        self.wifi_config.txpower.value = "auto"
        self.wifi_config.rts.value = "auto"
        self.wifi_config.frag.value = "auto"
        self.wifi_config.country.value = "auto"
        self.wifi_config.rate.value = "auto"

        self.buildConfigList()

        self.session.open(MessageBox,
                          _("All settings reset to defaults"),
                          MessageBox.TYPE_INFO)


WiFiConfig = WiFiConfigScreen
