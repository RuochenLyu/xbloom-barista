"""Structured error codes and deterministic CLI exit codes."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any


class ExitCode(IntEnum):
    OK = 0
    VALIDATION_ERROR = 2
    SAFETY_REJECTED = 3
    DEVICE_UNAVAILABLE = 4
    DEVICE_REFUSED = 5
    TIMEOUT_OR_LINK_LOST = 6
    STATE_UNKNOWN = 7
    STORAGE_OR_CONFIG_ERROR = 8
    INTERNAL_ERROR = 10


class ErrorCode(StrEnum):
    E_SCHEMA = "E_SCHEMA"
    E_YAML_PARSE = "E_YAML_PARSE"
    E_DUPLICATE_KEY = "E_DUPLICATE_KEY"
    E_HARDWARE_RANGE = "E_HARDWARE_RANGE"
    E_TEMP_DOMAIN = "E_TEMP_DOMAIN"
    E_WATER_TANK_LIMIT = "E_WATER_TANK_LIMIT"
    E_BYPASS_UNSUPPORTED = "E_BYPASS_UNSUPPORTED"
    E_GRIND_COMMIT_GATE = "E_GRIND_COMMIT_GATE"
    E_RECIPE_INCONSISTENT = "E_RECIPE_INCONSISTENT"
    E_NEEDS_REASON = "E_NEEDS_REASON"
    E_WIRE_ROUNDTRIP = "E_WIRE_ROUNDTRIP"
    E_SAFETY_FORBIDDEN_OPCODE = "E_SAFETY_FORBIDDEN_OPCODE"
    E_SAFETY_POLICY = "E_SAFETY_POLICY"
    E_DEVICE_LOCKED = "E_DEVICE_LOCKED"
    E_DEVICE_NOT_FOUND = "E_DEVICE_NOT_FOUND"
    E_BLE_UNAVAILABLE = "E_BLE_UNAVAILABLE"
    E_BLE_PERMISSION = "E_BLE_PERMISSION"
    E_DEVICE_NOT_PRO_MODE = "E_DEVICE_NOT_PRO_MODE"
    E_DEVICE_BUSY = "E_DEVICE_BUSY"
    E_DEVICE_LOW_WATER = "E_DEVICE_LOW_WATER"
    E_DEVICE_FAULT = "E_DEVICE_FAULT"
    E_DEVICE_REFUSED = "E_DEVICE_REFUSED"
    E_MACHINE_INFO_TIMEOUT = "E_MACHINE_INFO_TIMEOUT"
    E_MACHINE_INFO_INVALID = "E_MACHINE_INFO_INVALID"
    E_PRESET_PARTIAL_SYNC = "E_PRESET_PARTIAL_SYNC"
    E_COMMAND_TIMEOUT = "E_COMMAND_TIMEOUT"
    E_LINK_LOST = "E_LINK_LOST"
    E_GRIND_NOT_COMMITTED = "E_GRIND_NOT_COMMITTED"
    E_NOT_FOUND = "E_NOT_FOUND"
    E_CONFIG = "E_CONFIG"
    E_STORAGE = "E_STORAGE"
    E_COMMUNITY_UNAVAILABLE = "E_COMMUNITY_UNAVAILABLE"
    E_INTERNAL = "E_INTERNAL"


class XBarError(Exception):
    """Structured domain/application error serializable into CLI/MCP JSON envelopes."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        exit_code: ExitCode = ExitCode.INTERNAL_ERROR,
        path: str | None = None,
        hint: str | None = None,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.path = path
        self.hint = hint
        self.retryable = retryable
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.path is not None:
            payload["path"] = self.path
        if self.hint is not None:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload
