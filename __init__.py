"""
Component for interacting with a SnapAV Binary-Brand Media Over IP
(MoIP) system for video distribution.

For more details about this component, please refer to the documentation at
https://home-assistant.io/components/binarymoip/
"""
# import asyncio
from datetime import timedelta
import logging
import socket

import voluptuous as vol

import homeassistant.helpers.config_validation as cv
from homeassistant.const import (CONF_HOST, CONF_USERNAME,
                                 CONF_PASSWORD, CONF_SCAN_INTERVAL)
from homeassistant.helpers import discovery
from homeassistant.helpers.event import call_later
# from homeassistant.helpers.entity import Entity

DOMAIN = 'binarymoip'
DEVICES = 'binarymoip_devices'

_LOGGER = logging.getLogger(__name__)

# TODO: Make CONF_SCAN_INTERVAL do something
SCAN_INTERVAL = timedelta(seconds=120)

MOIP_PORT = 23  # pybinarymoip's fixed telnet port
PROBE_TIMEOUT = 5
RETRY_INITIAL = timedelta(seconds=60)
RETRY_MAX = timedelta(minutes=10)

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
    powered off don't log an ERROR from pybinarymoip every time.
    """
    try:
        with socket.create_connection((host, MOIP_PORT), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _connect(host, username, password):
    """Return a connected MoIP with its devices enumerated, or None."""
    from pybinarymoip import MoIP

    if not _reachable(host):
        return None
    try:
        m = MoIP(host, username, password)
        m.connect()  # logs and returns (does not raise) on failure
    except Exception as e:
        _LOGGER.error("Could not set up MoIP at %s - %s", host, e)
        return None
    if not m.receivers:
        _LOGGER.warning("MoIP at %s answered but reported no receivers", host)
        return None
    return m


def setup(hass, config):
    """Set up the Binary MoIP component.

    If the controller is unreachable (e.g. powered down with the AV system),
    keep retrying in the background with backoff and create the entities
    once it answers, instead of staying empty until the next HA restart.
    """
    moip_config = config[DOMAIN]
    host = moip_config[CONF_HOST]
    username = moip_config.get(CONF_USERNAME)
    password = moip_config.get(CONF_PASSWORD)

    def finish_setup(m):
        hass.data[DEVICES] = {'media_player': list(m.receivers),
                              'sensor': list(m.transmitters)}
        for mp in m.receivers:
            _LOGGER.info("adding MoIP Rx %s", mp)
        for s in m.transmitters:
            _LOGGER.info("adding MoIP Tx %s", s)
        hass.data[DOMAIN] = m
        discovery.load_platform(hass, 'media_player', DOMAIN, None, config)
        discovery.load_platform(hass, 'sensor', DOMAIN, None, config)

    def retry(delay):
        def attempt(_now):
            # Runs in the executor (plain function), so blocking I/O is fine.
            if hass.is_stopping:
                return
            m = _connect(host, username, password)
            if m is not None:
                _LOGGER.warning("MoIP controller at %s is back; adding entities",
                                host)
                finish_setup(m)
            else:
                retry(min(delay * 2, RETRY_MAX))
        call_later(hass, delay, attempt)

    m = _connect(host, username, password)
    if m is not None:
        finish_setup(m)
    else:
        _LOGGER.warning(
            "MoIP controller at %s:%s is unreachable; will keep retrying "
            "(every %ss, backing off to %ss) and add entities when it answers",
            host, MOIP_PORT, int(RETRY_INITIAL.total_seconds()),
            int(RETRY_MAX.total_seconds()))
        retry(RETRY_INITIAL)

    return True
