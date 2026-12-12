"""
Component for interacting with a SnapAV Binary-Brand Media Over IP
(MoIP) system for video distribution.

For more details about this component, please refer to the documentation at
https://home-assistant.io/components/binarymoip/

The controller's only network link is through the Araknis MoIP switch, which
is often powered off.  MoIPHub owns the pybinarymoip connection: when a poll
or command fails it drops the connection, the entities go unavailable, and
later polls reconnect (at most every RECONNECT_INTERVAL) with a fresh MoIP
object.  pybinarymoip's connect() can't be called twice on one object (it
appends to its device lists), so a reconnect always builds a new one.
"""
from datetime import timedelta
import logging
import socket
import threading
import time

import voluptuous as vol

import homeassistant.helpers.config_validation as cv
from homeassistant.const import (CONF_HOST, CONF_USERNAME,
                                 CONF_PASSWORD, CONF_SCAN_INTERVAL)
from homeassistant.helpers import discovery
from homeassistant.helpers.event import call_later

DOMAIN = 'binarymoip'
DEVICES = 'binarymoip_devices'

_LOGGER = logging.getLogger(__name__)

# TODO: Make CONF_SCAN_INTERVAL do something
SCAN_INTERVAL = timedelta(seconds=120)

MOIP_PORT = 23  # pybinarymoip's fixed telnet port
PROBE_TIMEOUT = 5
RETRY_INITIAL = timedelta(seconds=60)
RETRY_MAX = timedelta(minutes=10)
RECONNECT_INTERVAL = 30  # seconds between reconnect attempts while down
MIN_UPDATE_INTERVAL = 5  # seconds; every Rx entity polls, one query serves all
READ_QUIET_GAP = 0.5  # seconds of silence that ends a multi-line reply

CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_USERNAME): cv.string,
        vol.Optional(CONF_PASSWORD): cv.string,
        vol.Optional(CONF_SCAN_INTERVAL, default=SCAN_INTERVAL): cv.time_period,
        })
}, extra=vol.ALLOW_EXTRA)


def _reachable(host):
    """Return True if the controller's telnet port accepts a connection.

    Checked before MoIP.connect() so that retries while the controller is
    unreachable don't log an ERROR from pybinarymoip every time.
    """
    try:
        with socket.create_connection((host, MOIP_PORT), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _patient_moip_class():
    """pybinarymoip's MoIP, reading multi-line replies more patiently.

    The library's _read_full() stops at the first 0.1 s gap. Just after the
    controller's link comes up its replies can stall longer than that, so
    the device or routing list came back cut short (seen 2026-12-12:
    IndexError in ?Receivers).  Also stop on EOF instead of spinning.
    """
    from pybinarymoip import MoIP

    class PatientMoIP(MoIP):
        def _read_full(self):
            answer = ""
            while True:
                chunk = self._read_raw(timeout=READ_QUIET_GAP)
                if not chunk:  # None = quiet gap, "" = connection closed
                    return answer
                answer += chunk

    return PatientMoIP


def _complete(m):
    """Return None if m's device lists and routing are complete, else why not."""
    with m._socket_lock:
        m._read_full()  # drain anything unread
        m._send("?Devices\n")
        num_tx, num_rx = (int(x) for x in m._read_after_equals().split(",", 1))
    if (len(m.transmitters), len(m.receivers)) != (num_tx, num_rx):
        return "got %d Tx/%d Rx names, controller has %d/%d" % (
            len(m.transmitters), len(m.receivers), num_tx, num_rx)
    m._update_inputs()  # raises if the routing map doesn't fit the lists
    return None


def _connect(host, username, password):
    """Return a connected MoIP with its devices enumerated, or None."""
    if not _reachable(host):
        return None
    m = None
    try:
        m = _patient_moip_class()(host, username, password)
        m.connect()  # logs and returns (does not raise) on failure
        if not m.receivers:
            problem = "no receivers"
        else:
            problem = _complete(m)
    except Exception as e:
        problem = "%s: %s" % (type(e).__name__, e)
    if problem:
        _LOGGER.warning("MoIP at %s answered but the setup was incomplete "
                        "(%s); will retry", host, problem)
        if m is not None:
            _close(m)
        return None
    return m


def _close(m):
    sock = getattr(m, '_sock', None)
    if sock is not None:
        try:
            sock.close()
        except OSError:
            pass


class MoIPHub:
    """Owns the (replaceable) pybinarymoip connection.

    All methods block on network I/O, so call them from executor threads
    (sync entity update()/select_source() are run there).
    """

    def __init__(self, host, username, password):
        self.host = host
        self._username = username
        self._password = password
        self._lock = threading.RLock()
        self.moip = None
        self._last_attempt = 0.0
        self._last_update = 0.0

    @property
    def connected(self):
        return self.moip is not None

    def try_connect(self):
        """Connect if not connected. Return True if connected afterwards."""
        with self._lock:
            if self.moip is not None:
                return True
            self._last_attempt = time.monotonic()
            m = _connect(self.host, self._username, self._password)
            if m is None:
                return False
            self.moip = m
            self._last_update = time.monotonic()  # connect() read inputs
            return True

    def ensure(self):
        """Return the MoIP, reconnecting (throttled) if it is down."""
        with self._lock:
            if (self.moip is None and
                    time.monotonic() - self._last_attempt >= RECONNECT_INTERVAL):
                if self.try_connect():
                    _LOGGER.warning("MoIP controller at %s is back; reconnected",
                                    self.host)
            return self.moip

    def mark_failed(self, err):
        with self._lock:
            if self.moip is None:
                return
            _LOGGER.warning(
                "Lost MoIP controller at %s (%s: %s); entities unavailable, "
                "retrying every %ss", self.host, type(err).__name__, err,
                RECONNECT_INTERVAL)
            _close(self.moip)
            self.moip = None
            self._last_attempt = time.monotonic()

    def update_inputs(self):
        """Refresh which Tx each Rx shows; at most once per MIN_UPDATE_INTERVAL."""
        with self._lock:
            m = self.ensure()
            if m is None:
                return
            if time.monotonic() - self._last_update < MIN_UPDATE_INTERVAL:
                return
            try:
                # A dead link shows up as a read timeout (None.split ->
                # AttributeError) or a socket error.
                m._update_inputs()
                self._last_update = time.monotonic()
            except Exception as e:
                self.mark_failed(e)

    def receiver(self, num):
        m = self.moip
        if m is None or num > len(m.receivers):
            return None
        return m.receivers[num - 1]

    def transmitters(self):
        m = self.moip
        return m.transmitters if m is not None else []

    def switch(self, rx_num, tx_index):
        """Switch receiver rx_num to 0-based transmitter tx_index."""
        with self._lock:
            rx = self.receiver(rx_num) if self.ensure() else None
            if rx is None:
                return False
            try:
                rx.switch_to_tx(tx_index)
                self._last_update = time.monotonic()
                return True
            except Exception as e:
                self.mark_failed(e)
                return False


def setup(hass, config):
    """Set up the Binary MoIP component.

    If the controller is unreachable at boot, keep retrying in the background
    with backoff and create the entities once it answers.  After that the
    hub reconnects by itself whenever the controller drops off and returns.
    """
    moip_config = config[DOMAIN]
    hub = MoIPHub(moip_config[CONF_HOST], moip_config.get(CONF_USERNAME),
                  moip_config.get(CONF_PASSWORD))
    hass.data[DOMAIN] = hub

    def finish_setup():
        m = hub.moip
        # Entities keep (num, name) and look the live objects up in the hub.
        hass.data[DEVICES] = {
            'media_player': [(r.num, r.name) for r in m.receivers],
            'sensor': [(t.num, t.name) for t in m.transmitters]}
        for mp in m.receivers:
            _LOGGER.info("adding MoIP Rx %s", mp)
        for s in m.transmitters:
            _LOGGER.info("adding MoIP Tx %s", s)
        discovery.load_platform(hass, 'media_player', DOMAIN, None, config)
        discovery.load_platform(hass, 'sensor', DOMAIN, None, config)

    def retry(delay):
        def attempt(_now):
            # Runs in the executor (plain function), so blocking I/O is fine.
            if hass.is_stopping:
                return
            if hub.try_connect():
                _LOGGER.warning("MoIP controller at %s is back; adding entities",
                                hub.host)
                finish_setup()
            else:
                retry(min(delay * 2, RETRY_MAX))
        call_later(hass, delay, attempt)

    if hub.try_connect():
        finish_setup()
    else:
        _LOGGER.warning(
            "MoIP controller at %s:%s is unreachable; will keep retrying "
            "(every %ss, backing off to %ss) and add entities when it answers",
            hub.host, MOIP_PORT, int(RETRY_INITIAL.total_seconds()),
            int(RETRY_MAX.total_seconds()))
        retry(RETRY_INITIAL)

    return True
