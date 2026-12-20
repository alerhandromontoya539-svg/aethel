"""Shim de compatibilidade. A classe real e Aethel, em aethel.py.

DEPRECATED: use `from aethel import Aethel`.
"""
import warnings
warnings.warn("sistema.py foi consolidado em aethel.py", DeprecationWarning, stacklevel=2)
from aethel import Aethel

__all__ = ["Aethel"]
