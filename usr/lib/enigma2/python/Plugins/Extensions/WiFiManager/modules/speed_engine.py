# -*- coding: utf-8 -*-

"""
#########################################################
#                                                       #
#  WiFi Manager Plugin - speed measurement engine       #
#  Created by Lululla (https://github.com/Belfagor2005) #
#  License: Gnu Gpl v2                                  #
#                                                       #
#  Usage of this code without proper attribution        #
#  is strictly prohibited.                              #
#  For modifications and redistribution,                #
#  please maintain this credit header.                  #
#########################################################

Measurement method (the same ideas used by LibreSpeed and speedtest.net):

- several parallel connections (one TCP connection alone often cannot
  fill a 100-200 Mbps line)
- timed test instead of "download a whole file", so it works on slow and
  fast lines alike; the first seconds are not counted (TCP slow start,
  buffers filling up)
- only the bytes really transferred are counted
- upload counts only data confirmed by the server, request size adapts
- ping/jitter over HTTP keep-alive (LibreSpeed formula: minimum ping,
  jitter = weighted average of ping variations)
- IPv4 is tried first: many receivers have no working IPv6 route

Servers: public LibreSpeed backends (GARR in Italy, Clouvider, Hetzner...,
from github.com/librespeed/speedtest server-list.json) plus plain
file servers. Pure python: no wget/curl needed.
"""

import os
import ssl
import json
import time
import random
import socket
import threading
from urllib.parse import urlsplit

try:
    import http.client as httplib
except ImportError:  # pragma: no cover
    import httplib


USER_AGENT = "Mozilla/5.0 (Linux; Enigma2) WiFiManager-Speedtest"
CHUNK = 64 * 1024
CONNECT_TIMEOUT = 10
UPLOAD_MIN_SIZE = 64 * 1000
UPLOAD_MAX_SIZE = 25 * 1000 * 1000

DL_STREAMS, DL_WARMUP, DL_DURATION = 6, 1.5, 8.5
UL_STREAMS, UL_WARMUP, UL_DURATION = 3, 3.0, 8.0


def _ls(name, sponsor, base, dl="garbage.php", ul="empty.php",
        ping="empty.php", ip="getIP.php"):
    """LibreSpeed backend"""
    if base.startswith("//"):
        base = "https:" + base
    if not base.endswith("/"):
        base += "/"
    return {
        'name': name, 'sponsor': sponsor, 'type': 'librespeed',
        'dl': base + dl, 'ul': base + ul, 'ul_method': 'POST',
        'ping': base + ping, 'ip': base + ip,
    }


def _file(name, sponsor, dl, ul=None, ul_method='POST'):
    """Plain file server (ping = TCP connect time)"""
    return {
        'name': name, 'sponsor': sponsor, 'type': 'file',
        'dl': dl, 'ul': ul, 'ul_method': ul_method, 'ping': None, 'ip': None,
    }


SERVERS = [
    _ls("Roma, Italy", "GARR", "https://st-be-rm2.infra.garr.it"),
    _ls("Bologna, Italy", "GARR", "https://st-be-bo1.infra.garr.it"),
    _ls("Bari, Italy", "GARR", "https://st-be-ba1.infra.garr.it"),
    _ls("Frankfurt, Germany", "Clouvider",
        "//fra.speedtest.clouvider.net/backend"),
    _ls("Nuremberg, Germany", "Hetzner", "//de1.backend.librespeed.org"),
    _ls("Amsterdam, Netherlands", "Clouvider",
        "//ams.speedtest.clouvider.net/backend"),
    _ls("Prague, Czech Republic", "CESNET", "//speedtest.cesnet.cz/backend"),
    _ls("London, England", "Clouvider",
        "//lon.speedtest.clouvider.net/backend"),
    _file("Paris, France", "OVH", "http://proof.ovh.net/files/100Mb.dat"),
    _file("Europe (anycast)", "Tele2", "http://speedtest.tele2.net/100MB.zip",
          "http://speedtest.tele2.net/upload.php", "PUT"),
    _file("Global (anycast)", "Cloudflare",
          "https://speed.cloudflare.com/__down?bytes=25000000",
          "https://speed.cloudflare.com/__up", "POST"),
]

_PAYLOAD = os.urandom(CHUNK)   # random data: cannot be compressed


def server_label(server):
    return "%s (%s)" % (server['name'], server['sponsor'])


# ---------------------------------------------------------------------------
# connections
# ---------------------------------------------------------------------------

_ssl_state = {'insecure': False}


def _ssl_context():
    ctx = ssl.create_default_context()
    if _ssl_state['insecure']:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _create_connection_v4_first(address, timeout=CONNECT_TIMEOUT,
                                source_address=None, *args, **kwargs):
    """Like socket.create_connection, but IPv4 addresses first"""
    host, port = address
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    infos.sort(key=lambda i: 0 if i[0] == socket.AF_INET else 1)
    last_error = None
    for family, socktype, proto, _canon, sockaddr in infos:
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            if timeout is not None:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except (OSError, socket.error) as e:
            last_error = e
            if sock is not None:
                sock.close()
    if last_error is not None:
        raise last_error
    raise OSError("getaddrinfo returned no address for %s" % host)


def _open(url, timeout=CONNECT_TIMEOUT):
    """Return (connection, path) for url"""
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    if parts.scheme == "https":
        conn = httplib.HTTPSConnection(parts.hostname, parts.port or 443,
                                       timeout=timeout,
                                       context=_ssl_context())
    else:
        conn = httplib.HTTPConnection(parts.hostname, parts.port or 80,
                                      timeout=timeout)
    conn._create_connection = _create_connection_v4_first
    return conn, path


def _path_of(url):
    parts = urlsplit(url)
    return (parts.path or "/") + ("?" + parts.query if parts.query else "")


def _same_origin(a, b):
    pa, pb = urlsplit(a), urlsplit(b)
    return (
        pa.scheme,
        pa.hostname,
        pa.port) == (
        pb.scheme,
        pb.hostname,
        pb.port)


def _is_cert_error(exc):
    # many receiver images ship without (or with old) CA certificates:
    # for a speed test we accept the connection anyway
    return isinstance(exc, ssl.SSLError) and 'CERTIFICATE' in str(exc).upper()


def _close(conn):
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def _with_random(url):
    """Add a random parameter (no caches in the way)"""
    sep = "&" if "?" in url else "?"
    return "%s%sr=%s" % (url, sep, random.random())


def format_mbps(mbps):
    if mbps is None:
        return "-"
    if mbps >= 1000:
        return "%.2f Gbps" % (mbps / 1000.0)
    if mbps >= 100:
        return "%.0f Mbps" % mbps
    if mbps >= 10:
        return "%.1f Mbps" % mbps
    return "%.2f Mbps" % mbps


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------

class SpeedResult(object):
    """Result of one measurement"""

    def __init__(self, server, mbps=None, megabytes=0.0, seconds=0.0,
                 streams=0, error=None):
        self.server = server          # label (str)
        self.mbps = mbps
        self.megabytes = megabytes
        self.seconds = seconds
        self.streams = streams
        self.error = error

    @property
    def ok(self):
        return self.mbps is not None

    def __str__(self):
        if not self.ok:
            return "%s: %s" % (self.server, self.error or "failed")
        return "%s: %s  (%.0f MB in %.1f s, %d conn.)" % (
            self.server, format_mbps(self.mbps), self.megabytes,
            self.seconds, self.streams)


class PingResult(object):
    def __init__(self, server, ping=None, jitter=None, samples=None,
                 error=None):
        self.server = server
        self.ping = ping
        self.jitter = jitter
        self.samples = samples or []
        self.error = error

    @property
    def ok(self):
        return self.ping is not None

    def __str__(self):
        if not self.ok:
            return "%s: %s" % (self.server, self.error or "failed")
        return "%s: %.1f ms (jitter %.1f ms)" % (self.server, self.ping,
                                                 self.jitter or 0)


# ---------------------------------------------------------------------------
# ping / jitter
# ---------------------------------------------------------------------------

def _jitter_ping(samples):
    """LibreSpeed formula: ping = minimum, jitter = weighted average of the
    differences between consecutive pings (spikes weigh more)"""
    ping = None
    jitter = 0.0
    prev = None
    for i, s in enumerate(samples):
        if s < 1.0:
            s = prev or 1.0
        if ping is None or s < ping:
            ping = s
        if prev is not None:
            inst = abs(s - prev)
            if i == 1:
                jitter = inst
            elif inst > jitter:
                jitter = jitter * 0.3 + inst * 0.7
            else:
                jitter = jitter * 0.8 + inst * 0.2
        prev = s
    return ping, jitter


def measure_ping(server, count=10, stop=None):
    """HTTP ping (LibreSpeed backends) or TCP connect time (file servers)"""
    label = server_label(server)
    samples = []
    try:
        if server.get('ping'):
            conn, _path = _open(server['ping'], timeout=5)
            try:
                for i in range(count + 1):
                    if stop and stop():
                        break
                    path = _path_of(_with_random(server['ping']))
                    t0 = time.time()
                    conn.request("GET", path, headers={
                        "User-Agent": USER_AGENT,
                        "Cache-Control": "no-cache"})
                    resp = conn.getresponse()
                    resp.read()
                    dt = (time.time() - t0) * 1000.0
                    if resp.status >= 400:
                        return PingResult(label, error="HTTP %d" % resp.status)
                    if i > 0:       # the first one includes TCP/TLS setup
                        samples.append(dt)
                    if resp.will_close:
                        conn.close()
                        conn, _path = _open(server['ping'], timeout=5)
            finally:
                _close(conn)
        else:
            parts = urlsplit(server['dl'])
            port = parts.port or (443 if parts.scheme == "https" else 80)
            for i in range(count):
                if stop and stop():
                    break
                t0 = time.time()
                sock = _create_connection_v4_first((parts.hostname, port), 5)
                samples.append((time.time() - t0) * 1000.0)
                sock.close()
    except Exception as e:
        if _is_cert_error(e) and not _ssl_state['insecure']:
            _ssl_state['insecure'] = True
            return measure_ping(server, count, stop)
        return PingResult(label, error=str(e) or e.__class__.__name__)

    if not samples:
        return PingResult(label, error="no reply")
    ping, jitter = _jitter_ping(samples)
    return PingResult(label, ping, jitter, samples)


def select_server(servers=None, stop=None, count=3):
    """Ping all servers in parallel, return (best_server, {label: PingResult})"""
    servers = servers or SERVERS
    results = {}

    def worker(srv):
        results[server_label(srv)] = measure_ping(srv, count, stop)

    threads = [threading.Thread(target=worker, args=(s,)) for s in servers]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(15)
    # prefer LibreSpeed backends (download + upload + IP info, HTTP ping);
    # plain file servers only if none of them answers
    for wanted in ('librespeed', 'file'):
        best, best_ping = None, None
        for srv in servers:
            if srv.get('type') != wanted:
                continue
            res = results.get(server_label(srv))
            if res is not None and res.ok and (best_ping is None or
                                               res.ping < best_ping):
                best, best_ping = srv, res.ping
        if best is not None:
            return best, results
    return None, results


def get_ip_info(server=None, timeout=6):
    """'IP - ISP, Country' as a string, or None"""
    urls = []
    if server and server.get('ip'):
        urls.append(server['ip'] + "?isp=true")
    urls.append("https://ipinfo.io/json")
    for url in urls:
        conn = None
        try:
            conn, path = _open(url, timeout=timeout)
            conn.request("GET", path, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
            resp = conn.getresponse()
            data = resp.read().decode("utf-8", "ignore")
            if resp.status != 200:
                continue
            obj = json.loads(data)
            if 'processedString' in obj:
                return obj['processedString']
            text = obj.get('ip', '')
            if obj.get('org'):
                text += " - " + obj['org']
            if obj.get('city') or obj.get('country'):
                text += ", %s %s" % (obj.get('city', ''),
                                     obj.get('country', ''))
            return text.strip()
        except Exception:
            continue
        finally:
            _close(conn)
    return None


# ---------------------------------------------------------------------------
# throughput workers
# ---------------------------------------------------------------------------

class _Meter(object):
    """Shared state between the worker threads of one measurement"""

    def __init__(self, streams, start, warmup, duration, stop):
        self.counted = [0] * streams      # download: bytes inside window
        self.last = [0.0] * streams
        self.total = [0] * streams        # every byte (live display)
        self.requests = []                # upload: (bytes, t_start, t_end)
        self.errors = []
        self.lock = threading.Lock()
        self.measure_from = start + warmup
        self.deadline = start + warmup + duration
        self._stop = stop or (lambda: False)

    def running(self):
        return time.time() < self.deadline and not self._stop()

    def cancelled(self):
        return self._stop()

    def add(self, idx, nbytes):
        now = time.time()
        self.total[idx] += nbytes
        if self.measure_from <= now <= self.deadline:
            self.counted[idx] += nbytes
            self.last[idx] = now

    def add_request(self, idx, nbytes, t_start, t_end):
        with self.lock:
            self.requests.append((nbytes, t_start, t_end))

    def bytes_in_window(self):
        """Upload bytes inside [measure_from, deadline], assuming each
        request was transferred at constant speed between start and end"""
        total = 0.0
        for nbytes, t0, t1 in self.requests:
            overlap = min(t1, self.deadline) - max(t0, self.measure_from)
            if overlap > 0 and t1 > t0:
                total += nbytes * overlap / (t1 - t0)
        return total


def _download_worker(url_factory, meter, idx):
    conn = None
    url = None
    try:
        while meter.running():
            try:
                new_url = url_factory()
                if conn is None or not _same_origin(new_url, url):
                    _close(conn)
                    conn, _p = _open(new_url)
                url = new_url
                conn.request("GET", _path_of(url), headers={
                    "User-Agent": USER_AGENT,
                    "Accept-Encoding": "identity",
                    "Cache-Control": "no-cache",
                })
                resp = conn.getresponse()
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.getheader("Location")
                    resp.read()
                    if location and location.startswith("http"):
                        url_factory = (lambda loc=location: loc)
                        _close(conn)
                        conn = None
                        continue
                if resp.status != 200:
                    meter.errors.append("HTTP %d" % resp.status)
                    return
                while meter.running():
                    data = resp.read(CHUNK)
                    if not data:
                        break       # finished: request it again
                    meter.add(idx, len(data))
                if not meter.running():
                    return
                if resp.will_close:
                    _close(conn)
                    conn = None
            except Exception as e:
                _close(conn)
                conn = None
                if _is_cert_error(e) and not _ssl_state['insecure']:
                    _ssl_state['insecure'] = True
                    continue
                if not meter.running():
                    return
                meter.errors.append(str(e) or e.__class__.__name__)
                return
    finally:
        _close(conn)


def _upload_worker(url, method, meter, idx):
    size = 128 * 1000      # adapts so that a request lasts about 1 s
    conn = None
    try:
        while meter.running():
            try:
                if conn is None:
                    conn, _p = _open(url)
                t0 = time.time()
                conn.putrequest(method, _path_of(_with_random(url)),
                                skip_accept_encoding=True)
                conn.putheader("User-Agent", USER_AGENT)
                conn.putheader("Content-Type", "application/octet-stream")
                conn.putheader("Content-Length", str(size))
                conn.endheaders()
                sent = 0
                while sent < size:
                    # a request in progress is completed even after the
                    # deadline (it lasts ~1 s), so that it can be counted
                    if meter.cancelled() or time.time() > meter.deadline + 15:
                        return
                    n = min(CHUNK, size - sent)
                    conn.send(_PAYLOAD[:n])
                    sent += n
                    meter.add(idx, n)
                resp = conn.getresponse()
                resp.read()
                t1 = time.time()
                if resp.status >= 400:
                    meter.errors.append("HTTP %d" % resp.status)
                    return
                if resp.will_close:
                    _close(conn)
                    conn = None
                meter.add_request(idx, size, t0, t1)
                # next request should last about one second; grow at most
                # x2 per step (small requests look too fast because they
                # only fill the socket buffers)
                rate = size / max(t1 - t0, 0.001)
                size = int(min(UPLOAD_MAX_SIZE, size * 2,
                               max(UPLOAD_MIN_SIZE, rate)))
            except Exception as e:
                _close(conn)
                conn = None
                if _is_cert_error(e) and not _ssl_state['insecure']:
                    _ssl_state['insecure'] = True
                    continue
                if not meter.running():
                    return
                meter.errors.append(str(e) or e.__class__.__name__)
                return
    finally:
        _close(conn)


def _run(target, args, label, streams, duration, warmup, stop, progress,
         live, stagger=0.2):
    start = time.time()
    meter = _Meter(streams, start, warmup, duration, stop)
    workers = []
    for idx in range(streams):
        t = threading.Thread(target=target, args=args + (meter, idx))
        t.daemon = True
        t.start()
        workers.append(t)
        if stagger and idx < streams - 1:
            time.sleep(stagger)    # like LibreSpeed: streams start staggered

    total_time = warmup + duration
    history = []        # (time, total bytes) for the live speed
    while any(t.is_alive() for t in workers):
        now = time.time()
        elapsed = now - start
        if progress:
            try:
                progress(min(1.0, elapsed / total_time))
            except Exception:
                pass
        if live:
            history.append((now, sum(meter.total)))
            while len(history) > 2 and now - history[0][0] > 1.5:
                history.pop(0)
            if len(history) >= 2 and now <= meter.deadline:
                dt = history[-1][0] - history[0][0]
                if dt > 0:
                    try:
                        live((history[-1][1] - history[0][1]) * 8 / dt / 1e6)
                    except Exception:
                        pass
        if elapsed > total_time + CONNECT_TIMEOUT + 15:
            break       # a worker is stuck on a dead socket
        time.sleep(0.2)

    if stop and stop():
        return SpeedResult(label, error="cancelled")

    if meter.requests:
        counted = meter.bytes_in_window()
        seconds = meter.deadline - meter.measure_from
    else:
        counted = sum(meter.counted)
        last = max(meter.last) if counted else 0
        seconds = last - meter.measure_from
    if counted == 0 or seconds < 0.5:
        return SpeedResult(
            label, error=meter.errors[0] if meter.errors else "no data")

    mbps = counted * 8 / seconds / 1000000.0
    return SpeedResult(label, mbps=mbps, megabytes=counted / 1000000.0,
                       seconds=seconds, streams=streams)


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def _dl_factory(server_or_url):
    if isinstance(server_or_url, dict):
        url = server_or_url['dl']
        if server_or_url.get('type') == 'librespeed':
            return lambda: _with_random(url) + "&ckSize=100"
        return lambda: url
    return lambda: server_or_url


def measure_download(server, name=None, duration=DL_DURATION,
                     streams=DL_STREAMS, warmup=DL_WARMUP, stop=None,
                     progress=None, live=None):
    """server: a SERVERS entry or a plain URL"""
    label = name or (server_label(server) if isinstance(server, dict)
                     else urlsplit(server).hostname)
    return _run(_download_worker, (_dl_factory(server),), label, streams,
                duration, warmup, stop, progress, live)


def measure_upload(server, method="POST", name=None, duration=UL_DURATION,
                   streams=UL_STREAMS, warmup=UL_WARMUP, stop=None,
                   progress=None, live=None):
    """server: a SERVERS entry or a plain URL"""
    if isinstance(server, dict):
        if not server.get('ul'):
            return SpeedResult(server_label(server), error="no upload")
        url, method = server['ul'], server.get('ul_method', 'POST')
        label = name or server_label(server)
    else:
        url, label = server, name or urlsplit(server).hostname
    return _run(_upload_worker, (url, method), label, streams, duration,
                warmup, stop, progress, live)


def first_working(kind, servers=None, stop=None, progress=None, live=None,
                  **kwargs):
    """Measure on the first server of the list that works.

    kind: 'download' or 'upload'. Returns (result, [failed results])
    """
    failed = []
    for server in servers or SERVERS:
        if stop and stop():
            break
        if kind == 'upload' and not server.get('ul'):
            continue
        func = measure_download if kind == 'download' else measure_upload
        res = func(server, stop=stop, progress=progress, live=live, **kwargs)
        if res.ok:
            return res, failed
        failed.append(res)
    return None, failed


def servers_by_ping(stop=None):
    """SERVERS sorted by ping (unreachable last), plus the ping results"""
    _best, pings = select_server(SERVERS, stop)

    def key(srv):
        res = pings.get(server_label(srv))
        reachable = res is not None and res.ok
        group = 0 if reachable and srv['type'] == 'librespeed' else \
            1 if reachable else 2
        return (group, res.ping if reachable else 0)
    return sorted(SERVERS, key=key), pings
