"""Custom exception hierarchy for EV Charging Station Management (PS14)."""


class StationError(Exception):
    """Base exception for all EV station management errors."""


class InvalidVehicleDataError(StationError):
    """Raised when vehicle registration or session parameters fail validation."""


class DuplicateRegistrationError(StationError):
    """Raised when a duplicate vehicle registration number or active ID is submitted."""


class IncompatibleConnectorError(StationError):
    """Raised when a vehicle connector is incompatible with available station bays."""


class InvalidTariffError(StationError):
    """Raised when a negative or invalid electricity tariff is configured."""


class BayUnavailableError(StationError):
    """Raised when a requested charging bay is offline, faulted, or occupied."""


class GridCapacityExceededError(StationError):
    """Raised when station grid capacity drops to zero or cannot sustain minimum safety draw."""
