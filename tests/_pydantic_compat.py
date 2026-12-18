"""Offline test helper: provides a minimal pydantic shim ONLY when pydantic is not installed yet."""

from __future__ import annotations

import sys
import types
from enum import Enum
from typing import Any


def ensure_pydantic_available() -> bool:
    """Return True if real pydantic is installed; otherwise register a minimal test shim."""
    try:
        import pydantic  # noqa: F401

        return True
    except ImportError:
        pass

    mod = types.ModuleType("pydantic")

    class _FieldInfo:
        def __init__(self, default: Any = ..., **kwargs: Any) -> None:
            self.default = default
            self.kwargs = kwargs

    def Field(default: Any = ..., **kwargs: Any) -> Any:
        return _FieldInfo(default=default, **kwargs)

    def model_validator(*, mode: str = "after"):
        def decorator(fn):
            fn._is_model_validator = mode
            return fn

        return decorator

    class BaseModel:
        def __init__(self, **data: Any) -> None:
            annotations = {}
            for cls in reversed(type(self).__mro__):
                annotations.update(getattr(cls, "__annotations__", {}))

            for field_name in annotations:
                cls_val = getattr(type(self), field_name, ...)
                if field_name in data:
                    val = data[field_name]
                elif isinstance(cls_val, _FieldInfo):
                    if cls_val.default is ...:
                        raise ValueError(f"Missing required field: {field_name}")
                    val = cls_val.default
                elif cls_val is not ...:
                    val = cls_val
                else:
                    raise ValueError(f"Missing required field: {field_name}")

                # Enforce numeric bounds if specified on Field
                if isinstance(cls_val, _FieldInfo) and val is not None:
                    ge = cls_val.kwargs.get("ge")
                    le = cls_val.kwargs.get("le")
                    if ge is not None and val < ge:
                        raise ValueError(f"{field_name} must be >= {ge}")
                    if le is not None and val > le:
                        raise ValueError(f"{field_name} must be <= {le}")

                # Coerce Enum values from strings
                if field_name == "intent" and isinstance(val, str):
                    for cls in type(self).__mro__:
                        mod_obj = sys.modules.get(cls.__module__)
                        enum_cls = getattr(mod_obj, "IntentType", None)
                        if enum_cls and issubclass(enum_cls, Enum):
                            val = enum_cls(val)
                            break

                setattr(self, field_name, val)

            # Run any @model_validator(mode="after") methods
            for attr_name in dir(type(self)):
                attr = getattr(type(self), attr_name, None)
                if callable(attr) and getattr(attr, "_is_model_validator", None) == "after":
                    attr(self)

        @classmethod
        def model_validate(cls, data: dict) -> "BaseModel":
            return cls(**data)

    mod.BaseModel = BaseModel
    mod.Field = Field
    mod.model_validator = model_validator
    sys.modules["pydantic"] = mod
    return False
