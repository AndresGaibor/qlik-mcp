"""Recursos MCP: documentos que el cliente puede abrir.

La ruta es la del repositorio; instalado, `paths.resource` cae a la copia de `emulator/assets`."""
from __future__ import annotations

KNOWLEDGE_URI = "dfemu://knowledge/local"  # se genera al vuelo desde .dfemu-mcp/knowledge (no versionado)

RESOURCES = [
    ("dfemu://docs/mcp", "Catálogo de herramientas y permisos del MCP", "docs/MCP.md"),
    ("dfemu://docs/hallazgos", "Hallazgos medidos de la API de Qlik Cloud", "docs/banco-de-pruebas/01-hallazgos-api-qlik.md"),
    ("dfemu://docs/cobertura-script", "Cobertura de Qlik script del corpus", "docs/banco-de-pruebas/05-cobertura-script.md"),
    ("dfemu://skill/dfemu", "Skill del proyecto: mapa de tareas", ".agents/skills/dfemu/SKILL.md"),
    ("dfemu://readme", "README del repositorio", "README.md"),
    ("dfemu://skill/qlik-cloud-mcp", "Skill: controlar Qlik Cloud con el MCP dfemu", ".agents/skills/qlik-cloud-mcp/SKILL.md"),
    ("dfemu://skill/qlik-aprendido", "Skill: conocimiento medido y promovido", ".agents/skills/qlik-aprendido/SKILL.md"),
    (KNOWLEDGE_URI, "Conocimiento local del agente (sin versionar)", ""),
]

MAX_RESOURCE = 400_000  # el cliente no necesita mas y evita mensajes enormes
