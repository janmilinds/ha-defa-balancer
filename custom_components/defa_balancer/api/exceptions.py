"""Exceptions raised by the DEFA Balancer clients."""


class DEFABalancerApiClientError(Exception):
    """Base error of the Balancer clients."""


class DEFABalancerApiClientCommunicationError(DEFABalancerApiClientError):
    """The Balancer could not be reached or read."""


class DEFABalancerBluetoothServicesError(DEFABalancerApiClientCommunicationError):
    """The Balancer answered over Bluetooth, but its measurement characteristic was not discovered."""
