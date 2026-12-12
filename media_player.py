"""Binary MoIP Receiver as a Media Player."""
import logging

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
)
from homeassistant.exceptions import HomeAssistantError
from . import DEVICES, DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_DEVICE_CLASS = 'moip'
DEVICE_ID = 'pybinarymoip'
DEVICE_NAME = 'Binary MoIP Rx'

ICON = 'mdi:television'

SUPPORTED_COMMANDS = MediaPlayerEntityFeature.SELECT_SOURCE


def setup_platform(hass, config, add_devices, discovery_info=None):
    """Set up the MoIP receivers as media_player devices."""
    hub = hass.data[DOMAIN]
    devs = [MoIP_MediaPlayer_Rx(hub, num, name)
            for (num, name) in hass.data[DEVICES]['media_player']]
    add_devices(devs, True)
    _LOGGER.debug("MoIP Added %s", devs)
    return True


class MoIP_MediaPlayer_Rx(MediaPlayerEntity):
    """Media Player implementation for MoIP Receiver.

    Holds the receiver's number, not the pybinarymoip object, because the
    hub replaces that object on every reconnect.
    """

    def __init__(self, hub, num, name):
        """Initialize MoIP Rx device."""
        self._hub = hub
        self._num = num
        self._rx_name = name
        # 'tx' is historical; kept so the entity registry still matches.
        self._unique_id = 'binarymoip-tx-{}-{}'.format(name, num)

    @property
    def _rx(self):
        return self._hub.receiver(self._num)

    def update(self):
        """Retrieve latest state of the device (reconnects if needed)."""
        self._hub.update_inputs()

    @property
    def available(self):
        return self._rx is not None

    def tx_full_name(self, tx_num):
        """Returns the full name of the transmitter with number tx_num.
        This returns a string like '1-AVR'."""
        transmitters = self._hub.transmitters()
        if tx_num > len(transmitters):
            _LOGGER.error("tx_num = %s is too large, only %s transmitters",
                          tx_num, len(transmitters))
            return None
        return "%d-%s" % (tx_num, transmitters[tx_num-1].name)

    @property
    def state(self):
        """Return the state of the device."""
        rx = self._rx
        return rx and rx._input and rx._input.num

    @property
    def name(self):
        """Return the name of the device."""
        return "moip_rx_" + self._rx_name

    @property
    def source(self):
        """Return current input of the device."""
        rx = self._rx
        if rx and rx._input:
            return self.tx_full_name(rx._input.num)

    def select_source(self, source):
        """Select input source."""
        (source_num, rest) = source.split("-", 1)
        _LOGGER.info("Switching Rx %s to %s - #%s",
                     self._rx_name, source, source_num)
        # they are 0-indexed in lib
        if not self._hub.switch(self._num, int(source_num)-1):
            raise HomeAssistantError(
                "MoIP controller at %s is not reachable" % self._hub.host)
        self.schedule_update_ha_state()

    @property
    def source_list(self):
        """Return list of available inputs of the device."""
        return ["%d-%s" % (num, t.name)
                for num, t in enumerate(self._hub.transmitters(), start=1)]

    @property
    def supported_features(self):
        """Flag device features that are supported."""
        return SUPPORTED_COMMANDS

    @property
    def unique_id(self):
        """Unique ID of the receiver. TODO make this better."""
        return self._unique_id
