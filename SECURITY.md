# Seguridad

`dfemu` se conecta a Qlik Cloud con la CLI oficial y puede **escribir** en un espacio de pruebas.
Está diseñado para que el peor fallo razonable no toque nada que no sea `emu_*`, y para no publicar
secretos. Este documento dice qué se garantiza, qué no, y cómo reportar un fallo.

## Qué garantiza el diseño

- **Una sola puerta al tenant.** Toda llamada pasa por `emulator/bridge.py`. Las escrituras exigen
  `--apply` (o `DFEMU_MCP_APPLY=1` en el MCP); sin ello, simulan.
- **El instalador verifica lo que instala.** Compara el SHA-256 del wheel con `checksums.txt` del release y
  se niega a instalar si no coincide.
- **`dfemu mcp setup` solo toca su entrada.** Escribe o quita la entrada `dfemu` de cada cliente, guarda una
  copia `.bak-dfemu` la primera vez y no edita un JSON con comentarios (JSONC).
- **Solo objetos `emu_*`.** Antes de escribir, `Bridge._authorize` comprueba el nombre y el espacio:
  apps, flujos, tareas, automatizaciones y archivos con otro nombre se rechazan con `SafetyError`.
  Una tarea solo arranca si **todos** los `STORE` de su script escriben en `emu_*`.
- **Los secretos no se tocan.** La API key se pide con `getpass` y se guarda solo en el contexto de
  la CLI de Qlik (`~/.qlik`), nunca en el repositorio. No hay variables con la clave ni logs que la
  impriman; `-v/--verbose` de la CLI está prohibido en este proyecto porque la muestra.
- **El host del tenant no se publica.** `dfemu doctor`, los informes y **los errores del MCP** pasan
  por el mismo filtro (`emulator/redact.py`: URL, host, JWT y cadenas con pinta de clave), y la
  auditoría del MCP guarda herramienta, riesgo y resultado, nunca los argumentos.
- **Lecturas reintentables, escrituras no.** Un 429/5xx en un `GET` se reintenta con espera
  exponencial; un `POST`/`PUT`/`DELETE` con error **no** se repite nunca, para no duplicar efectos.

## Qué no cubre

- No es un proxy multiusuario ni un servicio con autenticación propia: se ejecuta con las
  credenciales de quien lo lanza y hereda sus permisos en el tenant.
- No valida las reglas de negocio de su tenant: el emulador es un banco de pruebas, no el motor de
  Qlik. Una comparación `dfemu compare` en verde dice que las huellas coinciden **para ese `.dfw`**.
- `dfemu ui` y `dfemu flow` manejan el Chrome del usuario mediante `playwright-cli`; la depuración
  remota la habilita la persona, no el programa.

## Versiones con soporte

Se mantiene la última versión publicada (`1.x`) y se aceptan fallos de seguridad sobre ella. Las
versiones anteriores no reciben parches: instale el wheel de la versión nueva y compruebe con
`dfemu doctor`.

## Cómo reportar un fallo

**No abra un issue público** con detalles explotables. Escriba a la persona mantenedora del
repositorio (el contacto está en el perfil de GitHub del proyecto) con:

1. versión (`dfemu --version`) y sistema operativo;
2. la traza o el comando que lo reproduce, **con el host del tenant y los ids sustituidos**;
3. el impacto que cree que tiene.

Acuse de recibo en 3 días laborables y una primera valoración en 10. Si el fallo se confirma, se
publica un parche en la rama `main` con etiqueta nueva y la nota en `CHANGELOG.md` bajo
`### Seguridad`.

## Recomendaciones de uso

- Use un espacio de pruebas **distinto** del de producción y una API key con permisos mínimos.
- Revise `out/audit.jsonl` (y `.dfemu-mcp/audit.jsonl` si usa el MCP) cuando algo no cuadre.
- No versiones `dfemu.local.json` ni `connections.local.json`: están en `.gitignore` porque pueden
  contener ids reales.
