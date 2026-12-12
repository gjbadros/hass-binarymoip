"""Binary MoIP Transmitter as a sensor."""
import logging

from homeassistant.helpers.entity import Entity
from . import DEVICES, DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_DEVICE_CLASS = 'moip'
DEVICE_ID = 'pybinarymoip'
DEVICE_NAME = 'Binary MoIP Tx'


def setup_platform(hass, config, add_entities, discovery_info=None):
    """Set up the MoIP transmitters as sensors."""
    hub = hass.data[DOMAIN]
    devs = [MoIP_Sensor_Tx(hub, num, name)
            for (num, name) in hass.data[DEVICES]['sensor']]
    add_entities(devs, True)
    _LOGGER.debug("MoIP Tx Added %s", devs)
    return True


class MoIP_Sensor_Tx(Entity):
    """Sensor implementation for MoIP Transmitter.

    Polled only so that availability follows the hub's connection; the
    receivers' polls do the actual reconnecting.
    """

    def __init__(self, hub, num, name):
        """Initialize MoIP Tx device."""
        self._hub = hub
        self._num = num
        self._tx_name = name
        self._unique_id = 'binarymoip-tx-{}-{}'.format(name, num)

    def update(self):
        """Nothing to fetch; availability comes from the hub."""

    @property
    def available(self):
        return self._hub.connected

    @property
    def state(self):
        """Return the state of the device."""
        return self._num

    @property
    def name(self):
        """Return the name of the device."""
        return "moip_tx_" + self._tx_name

    @property
    def unique_id(self):
        """Unique ID of the transmitter. TODO make this better."""
        return self._unique_id
