"""EgoFlow's shared business package, without eager optional-feature imports."""

from importlib.metadata import version

__version__ = version("egoflow")

__all__ = ["__version__"]
