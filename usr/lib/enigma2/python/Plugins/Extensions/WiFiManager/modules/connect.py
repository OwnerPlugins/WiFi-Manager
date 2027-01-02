# -*- coding: utf-8 -*-

import time
import traceback
import subprocess

from re import IGNORECASE, search
from twisted.internet import reactor, threads

from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox

from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.MenuList import MenuList
from Components.config import ConfigPassword, ConfigSubsection, ConfigYesNo

from . import _
from .skin_scale import LIST_LOOK, TEXT_LOOK, skin_page
from .signal_indicator import WiFiSignalIndicator, skin_compact
from .tools import (
    open_virtual_keyboard,
    dbm_to_percent,
    group_networks,
    format_signal_quality,
    get_current_connected_essid,
    get_interface_info,
    get_ip_address,
    get_wifi_interfaces,
    load_saved_networks,
    save_networks,
    # parse_iwlist_detailed,
    scan_networks as tools_scan,
    # scan_networks_simple,
)
from .link import (
    address_of, connect, disconnect, forget, reload_enigma2_network)
from .config import WiFiConfigScreen

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin                                  #
#  Version: 1.0                                         #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#  https://creativecommons.org/licenses/by-nc-sa/4.0    #
#  Last Modified: "00:00 - 20251110"                    #
#                                                       #
#  Credits:                                             #
#  - Original concept by Lululla                        #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################
"""


CONFIG_FILE = "/etc/wifi_saved_networks.json"
MODE_LIST = ["WPA/WPA2", "WPA2", "WPA", "WEP", "Unencrypted"]
WEP_LIST = ["ASCII", "HEX"]


class WiFiConnectZ(Screen):
    # a closed screen loses its attributes: work that comes back later
    # (scan, connection) finds this one
    _closed = True

    skin = skin_page("""
        <widget name="network_list" position="40,88" size="1200,322" font="Regular;27" itemHeight="46" """ + LIST_LOOK + """ />
        <eLabel position="40,420" size="1200,2" backgroundColor="#00263445" />
        <widget name="status" position="40,430" size="1200,210" font="Regular;24" """ + TEXT_LOOK + """ />
    """, keys=("red", "blue"), indicator=skin_compact(), hint="OK")

    def __init__(self, session):
        self.list = []
        Screen.__init__(self, session)
        self._closed = False
        self._timers = []
        self.onClose.append(self._on_close)

        self.session = session
        self.networks = []
        self.current_network = None
        self.interface = None
        self.is_scanning = False
        self.is_connecting = False
        self.helpList = []

        self.connect_config = ConfigSubsection()
        self.connect_config.password = ConfigPassword(
            default="", fixed_size=False)
        self.connect_config.remember = ConfigYesNo(default=True)

        self["network_list"] = MenuList([])
        self.signal_indicator = WiFiSignalIndicator(self)
        self["status"] = Label(_("Initializing WiFi..."))
        self["key_red"] = Label(_("Exit"))
        self["key_green"] = Label()
        self["key_yellow"] = Label()
        self["key_blue"] = Label(_("Scan"))

        self.normal_actions = ActionMap(
            ["ColorActions", "OkCancelActions", "DirectionActions"],
            {
                "red": self.keyExit,
                "green": self.do_nothing,
                "yellow": self.do_nothing,
                "blue": self.scan_networks,
                "cancel": self.keyExit,
                "ok": self.show_network_options,
                "up": self.keyUp,
                "down": self.keyDown,
                "left": self.keyLeft,
                "right": self.keyRight
            },
            -1
        )
        self.setTitle(_("WiFi Connection Manager"))

        self.interfaces = get_wifi_interfaces()
        self.find_wifi_interface()

        self.saved_networks = load_saved_networks(CONFIG_FILE, self.interface)

        self.check_current_connection()
        self._later(1, self.force_initial_scan)
        self["actions"] = self.normal_actions

    def _on_close(self):
        self._closed = True
        for call in self._timers:
            if call.active():
                call.cancel()

    def _later(self, seconds, function):
        """reactor.callLater, cancelled when the screen closes"""
        self._timers = [x for x in self._timers if x.active()]
        self._timers.append(reactor.callLater(seconds, function))

    def do_nothing(self):
        print("[DEBUG] Button in pause")

    def force_initial_scan(self):
        """Force initial scan with fallback"""
        print("[DEBUG] Force initial scan")
        if not self.interface:
            print("[DEBUG] No interface available for initial scan")
            self["status"].setText(_("No WiFi interface available"))
            return

        print(f"[DEBUG] Starting initial scan on interface: {self.interface}")
        self["status"].setText(_("Performing initial scan..."))
        self.scan_networks()

    def find_wifi_interface(self):
        """Find available WiFi interface using the improved function from tools.py"""
        print("[WiFiConnectZ] Finding WiFi interface...")

        interfaces = self.interfaces

        if interfaces:
            self.interface = interfaces[0]
            print(f"[WiFiConnectZ] Using interface: {self.interface}")
            self["status"].setText(
                _("Interface found: {}").format(
                    self.interface))
        else:
            self.interface = None
            self["status"].setText(_("No WiFi interface found"))
            self.show_message(
                _("No WiFi interface detected. Please check your hardware."))
            print("[WiFiConnectZ] No WiFi interfaces found")

    def select_network_simple(self):
        """Automatically select when browsing"""
        print("[DEBUG] select_network_simple CALLED")
        index = self["network_list"].getSelectionIndex()
        print("[DEBUG] Current index: " + str(index))
        print("[DEBUG] Total networks: " + str(len(self.networks)))

        if index is not None and index < len(self.networks):
            self.current_network = self.networks[index]
            essid = self.current_network.get('essid')
            print("[DEBUG] SELECTED NETWORK: " + str(essid))
            self.update_status_based_on_network()
        else:
            print(f"[DEBUG] NO NETWORK SELECTED - index: {index}")

    def scan_networks(self):
        """Scan for available WiFi networks - NON-BLOCKING"""
        if self.is_scanning:
            return

        if not self.interface:
            self["status"].setText(_("No WiFi interface available"))
            return

        self.is_scanning = True
        self["key_blue"].setText(_("Scanning..."))
        self["status"].setText(_("Scanning for networks..."))

        interface = self.interface

        def do_scan():
            try:
                return tools_scan(interface, detailed=True)
            except Exception as e:
                print(f"[DEBUG] Scan failed: {e}")
                return []

        def scan_completed(networks):
            if self._closed:
                return
            self.is_scanning = False
            self["key_blue"].setText(_("Scan"))
            # one line per network name (strongest access point), sorted
            self.networks = group_networks(networks)
            self.update_display_after_scan()

        def scan_failed(failure):
            if self._closed:
                return
            self.is_scanning = False
            self["key_blue"].setText(_("Scan"))
            self["status"].setText(_("Scan failed"))
            print(f"[DEBUG] Scan error: {failure}")

        deferred = threads.deferToThread(do_scan)
        deferred.addCallback(scan_completed)
        deferred.addErrback(scan_failed)

    def update_network_list(self):
        """Update the network list display with connection indicators"""
        network_list = []
        current_essid = get_current_connected_essid(self.interface)

        print(f"[DEBUG] Current connected ESSID: {current_essid}")

        # Save the current selection
        current_index = self["network_list"].getSelectionIndex()

        for net in self.networks:
            essid = net.get('essid', _('Unknown'))
            signal = net.get('signal')
            if signal is None:
                signal = "%d%%" % net.get('quality_percent', 0)
            else:
                signal = "%d dBm" % signal
            is_encrypted = net.get('encryption', False)

            # CONNECTION INDICATOR - mark if this is the currently connected
            # network
            if essid == current_essid:
                connection_indicator = "-> "
            else:
                connection_indicator = "   "

            # Security icon
            if is_encrypted:
                icon = _("[LOCK]")
                security = _("Secured")
            else:
                icon = _("[OPEN]")
                security = _("Open")

            # Saved password indicator
            if self.get_saved_password(essid):
                saved_indicator = _("[SAVED] ")
            else:
                saved_indicator = ""

            network_list.append(
                _("{connection}{saved}{icon} {essid} | {security} | {signal}").format(
                    connection=connection_indicator,
                    saved=saved_indicator,
                    icon=icon,
                    essid=essid,
                    security=security,
                    signal=signal))

        print(f"[DEBUG] update_network_list - {len(network_list)} items")

        # Update the list
        self["network_list"].setList(network_list)

        # Restore the previous selection if possible
        if current_index is not None and current_index < len(network_list):
            self["network_list"].moveToIndex(current_index)
        elif network_list:
            self["network_list"].moveToIndex(0)

    def update_status(self, message):
        """Update status label"""
        self["status"].setText(message)

    def update_status_selection(self):
        """Update status based on current selection"""
        if not self.current_network:
            self.show_current_connection_status()
            return

        essid = self.current_network.get('essid')
        current_essid = get_current_connected_essid(self.interface)

        print(
            f"[DEBUG] update_status_selection - Selected: {essid}, Connected: {current_essid}")

        if current_essid == essid:
            # Already connected to this network
            self.update_status(
                _("CONNECTED to: {} - Press OK for options").format(essid))
        elif self.current_network.get('encryption'):
            # Protected network
            if self.get_saved_password(essid):
                self.update_status(
                    _("{} - Password saved - Press OK for options").format(essid))
            else:
                self.update_status(
                    _("{} - Password required - Press OK for options").format(essid))
        else:
            # Open network
            self.update_status(
                _("{} - Open network - Press OK for options").format(essid))

    def update_button_labels(self):
        """Update button labels based on selection"""
        if not self.current_network:
            return
        return  # hide buttons

    def update_status_based_on_network(self):
        """Update status with network info"""
        if not self.current_network:
            self.show_current_connection_status()
            return

        essid = self.current_network.get('essid')
        current_essid = get_current_connected_essid(self.interface)
        is_encrypted = self.current_network.get('encryption', False)
        has_saved_password = self.get_saved_password(essid)
        signal_strength = self.current_network.get('signal')
        percent = self.current_network.get('quality_percent')
        if percent is None:
            percent = dbm_to_percent(signal_strength)
        signal_quality = format_signal_quality(percent)
        if signal_strength is None:
            signal_strength = "-"

        # IF CONNECTED TO THIS NETWORK
        if current_essid == essid:
            ip = get_ip_address(self.interface) if self.interface else None

            # Check if static IP is configured
            network_type = _("DHCP")
            net = address_of(essid, self.saved_networks.get(essid))
            if net.get('type') == "static":
                network_type = _("Static")

            status_msg = _("CONNECTED to: {essid}\nIP: {ip} | Network: {network_type}\nSignal: {quality} ({strength} dBm)\nPress OK for options").format(
                essid=essid, ip=ip or _("No IP"), network_type=network_type, quality=signal_quality, strength=signal_strength)

        # PROTECTED NETWORK WITH SAVED PASSWORD
        elif is_encrypted and has_saved_password:
            status_msg = _("{essid} - Password saved\nSignal: {quality} ({strength} dBm)\nPress OK to connect or edit").format(
                essid=essid, quality=signal_quality, strength=signal_strength)

        # PROTECTED NETWORK WITHOUT PASSWORD
        elif is_encrypted:
            status_msg = _("{essid} - Password required\nSignal: {quality} ({strength} dBm)\nPress OK to enter password").format(
                essid=essid, quality=signal_quality, strength=signal_strength)

        # OPEN NETWORK
        else:
            status_msg = _("{essid} - Open network\nSignal: {quality} ({strength} dBm)\nPress OK to connect").format(
                essid=essid, quality=signal_quality, strength=signal_strength)

        if signal_strength == "-":
            # driver without dBm: the quality % is already shown
            status_msg = status_msg.replace(" (- dBm)", "")
        self["status"].setText(status_msg)

    def _security_of(self, essid, default="WPA/WPA2"):
        """Security type seen in the scan for this network"""
        for net in self.networks:
            if net.get('essid') == essid:
                sec = net.get('security')
                if sec in ("WPA", "WPA2", "WPA/WPA2", "WEP"):
                    return sec
                if not net.get('encryption'):
                    return "Open"
        return default if default in (
            "WPA", "WPA2", "WPA/WPA2", "WEP") else "WPA/WPA2"

    def update_display_after_scan(self):
        """Update display after scanning completes"""
        print("[DEBUG] ENTERED update_display_after_scan")

        try:
            if self.networks:
                print(f"[DEBUG] Networks found: {len(self.networks)}")

                # UPDATE THE VISIBLE LIST
                self.update_network_list()
                print("[DEBUG] After update_network_list")

                self["network_list"].moveToIndex(0)
                print("[DEBUG] Before select_network_simple")
                self.select_network_simple()
                print("[DEBUG] After select_network_simple")
            else:
                print("[DEBUG] No networks found")
                self["status"].setText(
                    _("No networks found - Press BLUE to rescan"))
                self["network_list"].setList([_("No networks found")])

            print("[DEBUG] update_display_after_scan COMPLETED")

        except Exception as e:
            print(f"[DEBUG] ERROR in update_display_after_scan: {e}")
            traceback.print_exc()

    def refresh_after_configuration(self):
        """Refresh after configuration"""
        print("[DEBUG] Refresh after configuration")
        # Reload saved networks
        self.saved_networks = load_saved_networks(CONFIG_FILE, self.interface)
        # Update the network list in the UI
        self.update_network_list()
        # Update status based on the currently selected network
        self.update_status_based_on_network()

    def refresh_after_connection(self):
        """Simple but effective refresh"""
        print("[DEBUG] Refreshing GUI after connection change")

        # 1. Update current connection status
        self.check_current_connection()

        # 2. Refresh the network list (rebuild the entire list)
        self.update_network_list()

        # 3. Update the buttons
        self.update_button_labels()

        # 4. Update the status display
        self.update_status_selection()

        print("[DEBUG] GUI refresh completed")

    def save_network_password(self, essid, password):
        """Save the password; the other settings of the network stay"""
        try:
            entry = dict(self.saved_networks.get(essid) or {})
            entry.update({
                'password': password,
                'encryption': self._security_of(
                    essid, entry.get('encryption', "WPA/WPA2")),
                'timestamp': time.time(),
                'interface': self.interface
            })
            self.saved_networks[essid] = entry
            save_networks(self.saved_networks, CONFIG_FILE)
        except Exception as e:
            print("[DEBUG] Error saving network: " + str(e))

    def get_saved_password(self, essid):
        """Get saved password for network"""
        saved = self.saved_networks.get(essid, {})
        password = saved.get('password', "")
        print("[DEBUG] get_saved_password for '%s': '%s'" % (
            essid, "***" if password else "EMPTY"))
        return password

    def execute_connection(self, message=False):
        """Connect in a thread: it takes 10-60 seconds"""
        if self.is_connecting or not self.current_network:
            return
        self.is_connecting = True
        interface = self.interface
        essid = self.current_network.get('essid')
        entry = dict(self.saved_networks.get(essid) or {})
        security = self._security_of(essid, entry.get('encryption', ""))
        self["status"].setText(_("Connecting to %s...") % essid)

        def finished(success):
            if success:
                reload_enigma2_network()
            if self._closed:
                return
            self.is_connecting = False
            self.refresh_after_connection()
            if success:
                self["status"].setText(_("Connected to %s") % essid)
            else:
                self["status"].setText(_("Failed to connect to %s") % essid)
            if message:
                self.show_message(
                    _("Connected successfully!") if success
                    else _("Connection failed!"))

        def failed(failure):
            print("[WiFiConnectZ] connection error: %s" % failure.value)
            finished(False)

        d = threads.deferToThread(connect, interface, essid, entry, security)
        d.addCallbacks(finished, failed)
        d.addErrback(lambda f: print("[WiFiConnectZ] %s" % f.value))

    def open_configuration_with_callback(self, callback):
        """Open configuration and return to callback - FIXED"""
        print("[DEBUG] OPEN CONFIGURATION CALLED")

        try:
            if not self.current_network:
                print("[DEBUG] No current network")
                if callback:
                    callback()
                return

            essid = self.current_network.get('essid')
            if not essid:
                print("[DEBUG] No ESSID")
                if callback:
                    callback()
                return

            saved_config = self.saved_networks.get(essid, {})

            network_info = {
                'essid': essid,
                'encryption': saved_config.get('encryption', 'WPA/WPA2'),
                'password': saved_config.get('password', ''),
                'hidden': saved_config.get('hidden', False),
                'wep_ascii': saved_config.get('wep_ascii', True),
                'network': address_of(essid, saved_config)
            }
            if not saved_config:
                # never saved: what the scan saw
                seen = self._security_of(essid)
                network_info['encryption'] = (
                    'Unencrypted' if seen == "Open" else seen)

            def config_callback(result=None):
                # the settings already connected, if asked
                self.refresh_after_configuration()
                if callback:
                    callback()

            print("[DEBUG] Opening WiFiConfigScreen...")
            self.session.openWithCallback(
                config_callback,
                WiFiConfigScreen,
                self.interface,
                network_info
            )

        except Exception as e:
            print("[DEBUG] Error opening config:", str(e))
            traceback.print_exc()
            if callback:
                callback()

    def open_password_dialog_with_callback(self, callback):
        """Ask the password with the virtual keyboard, then callback"""
        def password_entered(password):
            if password:
                essid = self.current_network.get('essid')
                self.save_network_password(essid, password)

                self.update_network_list()

                def answered(answer):
                    if answer:
                        self.execute_connection(message=True)

                self.session.openWithCallback(
                    answered, MessageBox,
                    _("Password saved for %s\n\nConnect now?") % essid,
                    MessageBox.TYPE_YESNO)
            else:
                if callback:
                    callback()

        essid = self.current_network.get('essid')
        open_virtual_keyboard(
            self.session,
            password_entered,
            title=_("Enter password for: %s") % essid,
            # prefill with the saved password, if any
            text=self.get_saved_password(essid) or "")

    def disconnect_from_network(self):
        """Disconnect from current network - IN THREAD"""
        def finished(success):
            if self._closed:
                return
            if success:
                self.refresh_after_connection()
                self["status"].setText(_("Disconnected"))
            else:
                self["status"].setText(_("Error disconnecting"))

        d = threads.deferToThread(disconnect, self.interface)
        d.addCallbacks(finished, lambda failure: finished(False))

    def forget_network_with_callback(self, callback):
        """Forget network and return to callback - FIXED"""

        def forget_finished():
            self.session.openWithCallback(
                lambda result: callback() if callback else None,
                MessageBox,
                _("Network forgotten!"),
                MessageBox.TYPE_INFO,
                timeout=3
            )

        self.forget_network()
        self._later(0.5, forget_finished)

    def forget_network(self):
        """Forget saved network - removes ALL fields"""
        if not self.current_network:
            return

        essid = self.current_network.get('essid')
        try:
            if self.saved_networks.pop(essid, None) is not None:
                save_networks(self.saved_networks, CONFIG_FILE)
            # also out of the file used at the start of the receiver
            forget(self.interface, essid)
            reload_enigma2_network()
            self.update_network_list()
        except Exception as e:
            self.show_message(_("Error: {}").format(str(e)))

    def show_current_connection_status(self):
        """Show current connection status"""
        try:
            result = subprocess.run(
                ['iwconfig', self.interface],
                capture_output=True,
                text=True
            )

            if 'ESSID:' in result.stdout:
                essid_match = search(r'ESSID:"([^"]*)"', result.stdout)

                if essid_match and essid_match.group(1):
                    essid = essid_match.group(1)

                    signal_match = search(
                        r'Signal level=(-?\d+)', result.stdout)
                    signal = signal_match.group(1) if signal_match else "?"

                    # Get IP address
                    ip_result = subprocess.run(
                        ['ip', 'addr', 'show', self.interface],
                        capture_output=True,
                        text=True
                    )

                    ip_match = search(
                        r'inet (\d+\.\d+\.\d+\.\d+)', ip_result.stdout)
                    ip_addr = ip_match.group(1) if ip_match else _("No IP")

                    self["status"].setText(
                        _("Connected: {} | Signal: {} dBm | IP: {}").format(
                            essid,
                            signal,
                            ip_addr
                        )
                    )
                    return

            self["status"].setText(_("Not connected to any network"))

        except Exception as e:
            self["status"].setText(_("Status check failed: {}".format(e)))

    def show_connection_details_with_callback(self, callback):
        """Show connection details in vertical format"""
        try:
            result = subprocess.run(
                ['iwconfig', self.interface],
                capture_output=True,
                text=True
            )

            if result.returncode == 0:
                details = []

                # Parse and organize connection details
                lines = result.stdout.split('\n')

                for line in lines:
                    line = line.strip()
                    if not line:
                        continue

                    # Organize key information in readable format
                    if 'ESSID:' in line:
                        essid_match = search(r'ESSID:"([^"]*)"', line)
                        if essid_match:
                            details.append(
                                _("Network: {essid}").format(
                                    essid=essid_match.group(1)
                                )
                            )

                    elif 'Frequency:' in line:
                        freq_match = search(r'Frequency:([0-9.]+ GHz)', line)
                        if freq_match:
                            details.append(
                                _("Frequency: {frequency}").format(
                                    frequency=freq_match.group(1)
                                )
                            )

                    elif 'Access Point:' in line:
                        ap_match = search(
                            r'Access Point: ([0-9A-Fa-f:]+)', line)
                        if ap_match:
                            details.append(
                                _("Access Point: {ap}").format(
                                    ap=ap_match.group(1)
                                )
                            )

                    elif 'Bit Rate=' in line:
                        rate_match = search(
                            r'Bit Rate=([0-9.]+ [GM]b/s)', line)
                        if rate_match:
                            details.append(
                                _("Bit Rate: {rate}").format(
                                    rate=rate_match.group(1)
                                )
                            )

                    elif 'Signal level=' in line:
                        signal_match = search(
                            r'Signal level=(-?\d+) dBm', line)
                        if signal_match:
                            details.append(
                                _("Signal Level: {signal} dBm").format(
                                    signal=signal_match.group(1)
                                )
                            )

                    elif 'Link Quality=' in line:
                        quality_match = search(r'Link Quality=([0-9/]+)', line)
                        if quality_match:
                            details.append(
                                _("Link Quality: {quality}").format(
                                    quality=quality_match.group(1)
                                )
                            )

                    elif 'Mode:' in line:
                        mode_match = search(r'Mode:([A-Za-z]+)', line)
                        if mode_match:
                            details.append(
                                _("Mode: {mode}").format(
                                    mode=mode_match.group(1)
                                )
                            )

                # Add IP address information
                try:
                    ip_result = subprocess.run(
                        ['ip', 'addr', 'show', self.interface],
                        capture_output=True,
                        text=True
                    )

                    ip_match = search(
                        r'inet (\d+\.\d+\.\d+\.\d+)',
                        ip_result.stdout
                    )

                    if ip_match:
                        details.append(
                            _("IP Address: {ip}").format(
                                ip=ip_match.group(1)
                            )
                        )

                    # Add MAC address
                    mac_match = search(
                        r'link/ether ([0-9a-f:]+)',
                        ip_result.stdout,
                        IGNORECASE
                    )

                    if mac_match:
                        details.append(
                            _("MAC Address: {mac}").format(
                                mac=mac_match.group(1)
                            )
                        )

                except Exception as e:
                    print(e)
                    pass

                if details:
                    details_text = "\n".join(details)

                    formatted_text = _("Connection Details:\n\n{details}").format(
                        details=details_text)

                    self.session.openWithCallback(
                        lambda result: callback() if callback else None,
                        MessageBox,
                        formatted_text,
                        MessageBox.TYPE_INFO
                    )
                    return

            # Fallback if no details found
            self.session.openWithCallback(
                lambda result: callback() if callback else None,
                MessageBox,
                _("No connection details available"),
                MessageBox.TYPE_INFO
            )

        except Exception as e:
            self.session.openWithCallback(
                lambda result: callback() if callback else None,
                MessageBox,
                _("Error: {}").format(str(e)),
                MessageBox.TYPE_ERROR
            )

        except Exception as e:
            self.session.openWithCallback(
                lambda result: callback() if callback else None,
                MessageBox,
                _("Error getting connection details: {error}").format(
                    error=str(e)),
                MessageBox.TYPE_ERROR)

    def show_message(self, message, callback=None, timeout=None):
        """Show message with proper callback handling"""
        print(f"[DEBUG] show_message: '{message}'")

        try:
            if callback:
                self.session.openWithCallback(
                    lambda result: callback() if callback else None,
                    MessageBox,
                    message,
                    MessageBox.TYPE_INFO,
                    timeout=timeout or 3
                )
            else:
                def show_msg():
                    try:
                        self.session.open(
                            MessageBox,
                            message,
                            MessageBox.TYPE_INFO,
                            timeout=timeout or 3)
                    except Exception as e:
                        print(f"[DEBUG] Error showing message: {e}")
                        # Fallback: update status instead
                        self["status"].setText(message)

                self._later(0.1, show_msg)
        except Exception as e:
            print(f"[DEBUG] Error in show_message: {e}")
            # Fallback: update status instead
            self["status"].setText(message)

    def show_network_options(self):
        """ChoiceBox with all possible options"""
        print("[DEBUG] OK PRESSED - Network options")

        # GET CURRENT SELECTION FROM LIST
        current_index = self["network_list"].getSelectionIndex()
        print("[DEBUG] Current index from list: " + str(current_index))

        if current_index is not None and current_index < len(self.networks):
            self.current_network = self.networks[current_index]
            essid = self.current_network.get('essid')
            current_essid = get_current_connected_essid(self.interface)

            print("[DEBUG] Network for options: " + str(essid))
            print("[DEBUG] Current connected: " + str(current_essid))

            options = []

            # IF CONNECTED TO THIS NETWORK
            if current_essid == essid:
                print("[DEBUG] Already connected to this network")
                options = [
                    (_("Disconnect"), "disconnect"),
                    (_("Connection Info"), "info"),
                    (_("Edit Configuration"), "edit_config"),
                    (_("Back"), "back")
                ]
                title = _("Connected to: %s") % essid

            # IF NOT CONNECTED
            else:
                print("[DEBUG] Not connected to this network")
                options = [(_("Connect"), "connect")]

                if self.current_network.get('encryption'):
                    if self.get_saved_password(essid):
                        options.append((_("Edit Password"), "enter_password"))
                    else:
                        options.append((_("Enter Password"), "enter_password"))

                options.append((_("Edit Configuration"), "edit_config"))
                options.append((_("Forget Network"), "forget"))
                options.append((_("Connection Info"), "info"))
                options.append((_("Back"), "back"))

                title = _("Network: %s") % essid

            print("[DEBUG] Final options: " + str([opt[0] for opt in options]))

            def choice_callback(choice):
                print(f"[DEBUG] choice_callback called with: {choice}")
                if choice is None:
                    print("[DEBUG] User cancelled ChoiceBox")
                    return

                action = choice[1]
                print(f"[DEBUG] Action selected: {action}")

                if action == "back":
                    print("[DEBUG] Back selected")
                    return

                elif action == "connect":
                    if (self.current_network.get('encryption') and
                            not self.get_saved_password(essid)):
                        # protected network, no password yet: ask it first
                        self.open_password_dialog_with_callback(lambda: None)
                    else:
                        self.execute_connection()
                        self["status"].setText(
                            _("Connecting to %s...") % essid)

                elif action == "disconnect":
                    print("[DEBUG] Disconnect selected")
                    # SEMPLICE: esegui disconnessione e aggiorna status
                    self.disconnect_from_network()
                    self["status"].setText(_("Disconnecting..."))

                elif action == "enter_password":
                    print("[DEBUG] Enter password selected")
                    self.open_password_dialog_with_callback(lambda: None)

                elif action == "edit_config":
                    print("[DEBUG] Edit config selected")
                    self.open_configuration_with_callback(lambda: None)

                elif action == "forget":
                    print("[DEBUG] Forget selected")
                    self.forget_network_with_callback(lambda: None)

                elif action == "info":
                    print("[DEBUG] Info selected")
                    self.show_connection_details_with_callback(lambda: None)

            # Open ChoiceBox with callback
            self.session.openWithCallback(
                choice_callback, ChoiceBox, title, options)

        else:
            print("[DEBUG] No valid network selected")
            self["status"].setText(_("No network selected"))

    def check_current_connection(self):
        """Check current connection status using tools.py"""
        if not self.interface:
            return

        info = get_interface_info(self.interface)

        if 'error' in info:
            self["status"].setText(_("Not connected to any network"))
            return

        if info.get('essid') and info['essid'] != _("Not connected"):
            essid = info['essid']
            quality = info.get('quality', _('?'))
            ip_addr = get_ip_address(self.interface) or _("No IP")

            self["status"].setText(
                _("Connected to: {essid}\nSignal: {quality} | IP: {ip}").format(
                    essid=essid, quality=quality, ip=ip_addr))
        else:
            self["status"].setText(_("Not connected to any network"))

    def keyUp(self):
        """Handle UP key - navigate and auto-select"""
        print("[DEBUG] UP pressed")
        self["network_list"].up()
        current_index = self["network_list"].getSelectionIndex()
        print("[DEBUG] After UP - index: " + str(current_index))
        if current_index is not None and current_index < len(self.networks):
            self.current_network = self.networks[current_index]
            print("[DEBUG] Selected after UP: " +
                  str(self.current_network.get('essid')))
            self.update_status_based_on_network()

    def keyDown(self):
        """Handle DOWN key - navigate and auto-select"""
        print("[DEBUG] DOWN pressed")
        self["network_list"].down()
        current_index = self["network_list"].getSelectionIndex()
        print("[DEBUG] After DOWN - index: " + str(current_index))
        if current_index is not None and current_index < len(self.networks):
            self.current_network = self.networks[current_index]
            print("[DEBUG] Selected after DOWN: " +
                  str(self.current_network.get('essid')))
            self.update_status_based_on_network()

    def keyLeft(self):
        """Handle LEFT key - navigate and auto-select"""
        print("[DEBUG] LEFT pressed")
        self["network_list"].pageUp()
        current_index = self["network_list"].getSelectionIndex()
        print("[DEBUG] After LEFT - index: " + str(current_index))
        if current_index is not None and current_index < len(self.networks):
            self.current_network = self.networks[current_index]
            self.update_status_based_on_network()

    def keyRight(self):
        """Handle RIGHT key - navigate and auto-select"""
        print("[DEBUG] RIGHT pressed")
        self["network_list"].pageDown()
        current_index = self["network_list"].getSelectionIndex()
        print("[DEBUG] After RIGHT - index: " + str(current_index))
        if current_index is not None and current_index < len(self.networks):
            self.current_network = self.networks[current_index]
            self.update_status_based_on_network()

    def keyExit(self):
        """Handle exit"""
        self.close()
