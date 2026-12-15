"""Versión del paquete, en un solo sitio.

La lee `pyproject.toml` (`[tool.setuptools.dynamic] version = {attr = ...}`) y la importa
el CLI, el servidor MCP y el diagnóstico. Aquí va **solo el literal**, sin código: así
setuptools la lee sin importar el paquete (que carga `dfemu.local.json` al importarse).
"""

__version__ = "1.1.0"
