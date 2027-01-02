# -*- coding: utf-8 -*-

"""Connect to a WiFi network, and keep the connection after a restart.

Used by the connection manager and by the settings. connect() and
disconnect() take some seconds: call them in a thread, never from the GUI.

No Enigma2 imports at the top, so it can be tested on a PC.
"""

import os
import re
import subprocess
import time

from os.path import exists

from .tools import (
    get_current_connected_essid, get_ip_address, wpa_network_block,
    write_wpa_supplicant)

INTERFACES_FILE = "/etc/network/interfaces"
BACKUP_FILE = "/etc/network/interfaces.wifimanager.bak"
LEGACY_NETWORK_FILE = "/etc/enigma2/network.conf"   # up to version 1.8
RESOLV_FILE = "/etc/resolv.conf"
DHCP_CLIENTS = ("udhcpc", "dhcpcd", "dhclient")
OPEN = ("Open", "Unencrypted")


def _run(cmd, timeout=15):
    """Exit code of a command, None if it cannot run.

    The output is thrown away: the DHCP clients stay in the background with
    it open, and waiting for its end would take the whole timeout.
    """
    try:
        return subprocess.run(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=timeout).returncode
    except Exception as e:
        print("[WiFiLink] %s: %s" % (cmd[0], e))
        return None


def wpa_path(ifname):
    return "/etc/wpa_supplicant.%s.conf" % ifname


# ---------------------------------------------------------------------------
# Programs of this interface only (the DHCP client of the cable must live)
# ---------------------------------------------------------------------------

def _pids(names, ifname):
    found = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                args = f.read().decode("utf-8", "ignore").split("\0")
        except (IOError, OSError):
            continue
        if os.path.basename(args[0]) in names and any(
                a in (ifname, "-i" + ifname) for a in args[1:]):
            found.append(int(pid))
    return found


def stop_programs(ifname, names=DHCP_CLIENTS + ("wpa_supplicant",)):
    import signal
    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids = _pids(names, ifname)
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        for _unused in range(10):
            if not _pids(names, ifname):
                return
            time.sleep(0.2)


# ---------------------------------------------------------------------------
# Address of a network: {'type': 'dhcp'} or
# {'type': 'static', 'ip', 'netmask', 'gateway', 'dns': [..]} (texts)
# ---------------------------------------------------------------------------

def legacy_address(essid, path=LEGACY_NETWORK_FILE):
    """The static address saved by version 1.8 or older, if it was for essid"""
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except (IOError, OSError):
        return None
    if "# Network configuration for %s" % essid not in lines:
        return None
    data = dict(x.split("=", 1) for x in lines if "=" in x and x[0] != "#")
    if data.get("connection_type") != "static":
        return {"type": "dhcp"}
    return {
        "type": "static", "ip": data.get("ip", ""),
        "netmask": data.get("netmask", ""), "gateway": data.get("gateway", ""),
        "dns": [data[k] for k in ("dns1", "dns2") if data.get(k)]}


def address_of(essid, entry):
    """Address settings of a saved network, DHCP if there are none"""
    return (entry or {}).get("network") or legacy_address(essid) or {
        "type": "dhcp"}


def _is_set(address):
    return bool(address) and address != "0.0.0.0"


def _set_static(ifname, net):
    _run(["ip", "addr", "flush", "dev", ifname, "scope", "global"])
    if _run(["ifconfig",
             ifname,
             net["ip"],
             "netmask",
             net["netmask"],
            "up"]) != 0:
        return False
    if _is_set(net.get("gateway")):
        _run(["ip", "route", "replace", "default", "via", net["gateway"],
              "dev", ifname])
    dns = [d for d in net.get("dns", ()) if _is_set(d)]
    if dns:
        try:
            with open(RESOLV_FILE, "w") as f:
                f.write("".join("nameserver %s\n" % d for d in dns))
        except (IOError, OSError) as e:
            print("[WiFiLink] DNS not written: %s" % e)
    return get_ip_address(ifname) == net["ip"]


def _ask_dhcp(ifname):
    _run(["ip", "addr", "flush", "dev", ifname, "scope", "global"])
    for cmd in (["udhcpc", "-i", ifname, "-t", "8", "-n"],
                ["dhcpcd", ifname],
                ["dhclient", ifname]):
        if _run(cmd, timeout=35) == 0:
            for _unused in range(10):
                if get_ip_address(ifname):
                    return True
                time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def _associated(ifname, essid):
    """True when the access point accepted us (password included)"""
    try:
        out = subprocess.run(
            ["wpa_cli", "-i", ifname, "status"], capture_output=True,
            text=True, timeout=5).stdout
        if "wpa_state=" in out:
            return "wpa_state=COMPLETED" in out
    except Exception:
        pass    # no wpa_cli: trust the network name
    return get_current_connected_essid(ifname) == essid


def wpa_file_has(ifname, essid):
    """Does the wpa_supplicant file already hold this network?"""
    try:
        with open(wpa_path(ifname)) as f:
            text = f.read()
    except (IOError, OSError):
        return False
    names = ('"%s"' % essid, essid.encode("utf-8").hex())
    return any(m.group(1).strip() in names for m in re.finditer(
        r"^\s*ssid=(.*)$", text, re.M))


def connect(ifname, essid, entry, security="WPA/WPA2"):
    """Connect ifname to essid. entry: what is saved for it (may be empty).

    True when the network accepted us and there is an IP address.
    """
    entry = entry or {}
    password = entry.get("password") or ""
    if password or security in OPEN:
        write_wpa_supplicant(ifname, wpa_network_block(
            essid, password, security, hidden=bool(entry.get("hidden")),
            wep_ascii=entry.get("wep_ascii", True)))
    elif not wpa_file_has(ifname, essid):
        print("[WiFiLink] no password for this network")
        return False

    stop_programs(ifname)
    _run(["ip", "link", "set", ifname, "up"])
    cmd = ["wpa_supplicant", "-B", "-i", ifname, "-c", wpa_path(ifname)]
    if _run(cmd + ["-D", "nl80211,wext"]) != 0 and _run(cmd) != 0:
        return False
    for _unused in range(25):
        if _associated(ifname, essid):
            break
        time.sleep(1)
    else:
        print("[WiFiLink] %s: not accepted (password?)" % ifname)
        return False

    net = address_of(essid, entry)
    if net.get("type") == "static" and net.get("ip") and net.get("netmask"):
        ok = _set_static(ifname, net)
    else:
        ok = _ask_dhcp(ifname)
    if ok:
        keep_after_restart(ifname, net)
    return ok


def disconnect(ifname):
    stop_programs(ifname)
    _run(["ip", "addr", "flush", "dev", ifname, "scope", "global"])
    _run(["ip", "link", "set", ifname, "down"])
    _run(["ip", "link", "set", ifname, "up"])
    return True


def forget(ifname, essid):
    """The network must not come back: neither now nor after a restart"""
    if wpa_file_has(ifname, essid):
        write_wpa_supplicant(ifname, "")
        keep_after_restart(ifname, None)
    try:
        if legacy_address(essid):
            os.remove(LEGACY_NETWORK_FILE)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# /etc/network/interfaces: only the lines of the WiFi interface change
# ---------------------------------------------------------------------------

_STANZA = re.compile(r"^\s*(#?)\s*(auto|allow-\S+|iface)\s+(\S.*)$")
_HOOKS = ("pre-up", "up", "post-up", "pre-down", "down", "post-down")


def interfaces_text(text, ifname, net):
    """The file with ifname set as net; net None: not started at boot.

    What Enigma2 wrote for the interface to start wpa_supplicant is kept.
    """
    out, hooks, ipv6, dns = [], [], [], []
    mine = False        # inside the lines of ifname
    active = False      # ... not commented out
    static = False      # the address set until now
    body = []
    for line in text.splitlines():
        m = _STANZA.match(line)
        if m:
            commented, word, rest = m.groups()
            names = rest.split()
            if word == "iface":
                mine = names[0] == ifname
                active = mine and not commented
                if mine:
                    if "inet6" in names:
                        ipv6.append(line)
                    elif active:
                        body.append(line)
                        static = "static" in names
                    continue
            elif ifname in names:
                mine, active = False, False
                names.remove(ifname)
                if names:
                    out.append("%s%s %s" % (
                        "# " if commented else "", word, " ".join(names)))
                continue
            else:
                mine = False
        if not mine or line.startswith("# Only WakeOnWiFi"):
            out.append(line)
            continue
        words = line.split()
        if active and words:
            body.append(line)
            if words[0] in _HOOKS:
                hooks.append(line.strip())
            elif words[0] == "dns-nameservers":
                dns = words[1:]
    while out and not out[-1].strip():
        out.pop()
    out.append("")
    if net is None:
        out += ipv6 + body
        return "\n".join(out).rstrip("\n") + "\n"

    if not any("wpa_supplicant" in h for h in hooks):
        hooks = [
            "pre-up wpa_supplicant -i%s -c%s -B -Dnl80211,wext || true" % (
                ifname, wpa_path(ifname)),
            "pre-down wpa_cli -i%s terminate || true" % ifname] + hooks
    out.append("auto " + ifname)
    out += ipv6
    if net.get("type") == "static":
        out.append("iface %s inet static" % ifname)
        out.append("\taddress " + net["ip"])
        out.append("\tnetmask " + net["netmask"])
        if _is_set(net.get("gateway")):
            out.append("\tgateway " + net["gateway"])
        dns = [d for d in net.get("dns", ()) if _is_set(d)]
    else:
        out.append("iface %s inet dhcp" % ifname)
        if static:
            dns = []    # they belonged to the static address
        # how this image wants its DHCP client (OpenPLi: do not wait for ever)
        options = re.search(r"^\s*udhcpc_opts .*$", text, re.M)
        if options:
            out.append(options.group(0))
    out += ["\t" + h for h in hooks]
    if dns:
        out.append("\tdns-nameservers " + " ".join(dns))
    return "\n".join(out) + "\n"


def keep_after_restart(ifname, net, path=INTERFACES_FILE, backup=BACKUP_FILE):
    """Let Enigma2's network start this connection at boot"""
    try:
        if exists("/tmp/bcm/" + ifname):
            return False    # Broadcom driver with its own programs
        if not exists(path):
            return False    # the image does not use this file
        with open(path) as f:
            old = f.read()
        new = interfaces_text(old, ifname, net)
        if new == old:
            return True
        if not exists(backup):
            with open(backup, "w") as f:
                f.write(old)
            os.chmod(backup, 0o600)
        mode = os.stat(path).st_mode & 0o777
        part = path + ".part"
        with open(part, "w") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(part, mode)
        os.rename(part, path)
        return True
    except Exception as e:
        print("[WiFiLink] %s not changed: %s" % (path, e))
        return False


def reload_enigma2_network():
    """Enigma2 keeps the file in memory: read it again (GUI thread)"""
    try:
        try:
            from Components.NetworkManager import networkManager
        except ImportError:
            from Components.Network import iNetwork
            iNetwork.getInterfaces()
        else:
            networkManager.load()
    except Exception as e:
        print("[WiFiLink] network of Enigma2 not read again: %s" % e)
