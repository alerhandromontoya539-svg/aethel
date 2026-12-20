"""Shim de compatibilidade. As identidades estao em identidades.py.

DEPRECATED: use `from identidades import Identidades`.
"""
import warnings
warnings.warn("identidade.py foi consolidado em identidades.py", DeprecationWarning, stacklevel=2)
from identidades import Identidades

__all__ = ["Identidades"]
