"""Shim de compatibilidade. O codigo real esta em permissoes.py.

DEPRECATED: use `from permissoes import Privacidade, redigir`.
"""
import warnings
warnings.warn("privacidade.py foi unificado em permissoes.py", DeprecationWarning, stacklevel=2)
from permissoes import Privacidade, redigir, caminho_seguro, CLASSE, Nivel

__all__ = ["Privacidade", "redigir", "caminho_seguro", "CLASSE", "Nivel"]
