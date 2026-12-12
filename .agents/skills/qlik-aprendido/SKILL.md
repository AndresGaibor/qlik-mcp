---
name: qlik-aprendido
description: Conocimiento medido y promovido por los agentes que usan el MCP dfemu: errores con su solución, recetas y hallazgos de Qlik Cloud. Load before creating Data Flows, apps, automations or using connections through dfemu.
metadata:
  version: 1.0.0
  scope: project
---

# Qlik aprendido

Esta skill la alimentan los agentes que usan el servidor MCP `dfemu`. Lo que aprenden (errores con su firma,
recetas, hallazgos y objetos del espacio) se guarda primero en local, en `.dfemu-mcp/knowledge/`, y se promueve
aquí con `dfemu_knowledge_promote`: el texto pasa por `redact.publicable`, así que no lleva host, ids, UUID ni
correos. Cada viñeta indica el tipo y las veces que se ha visto. Revisa el diff antes de commitear; no se hace
push sin que el usuario lo pida.

Antes de crear un Data Flow, una app, una automatización o de usar una conexión por dfemu, busca aquí y en
`dfemu_knowledge_search`: un error ya resuelto se arregla con la receta que ya existe.

Formato de cada viñeta: `- **titulo** (kind, visto N veces[, arregla <firma>]): cuerpo`. La firma (10 hex) es la que muestra un error (`firma:`); así `dfemu_diagnose` y `solution` la encuentran.

## dataflow

(sin entradas)

## script

(sin entradas)

## automate

(sin entradas)

## conexiones

(sin entradas)

## archivos

(sin entradas)

## ui

(sin entradas)

## lotes

(sin entradas)

## general

(sin entradas)
