"""Shim de compatibilidade. Permissoes estao em permissoes.py.

DEPRECATED: use `from permissoes import CLASSE, Nivel, Privacidade`.
"""
import warnings
warnings.warn("politicas.py foi unificado em permissoes.py", DeprecationWarning, stacklevel=2)
from permissoes import CLASSE, Nivel, Privacidade

__all__ = ["CLASSE", "Nivel", "Privacidade"]
