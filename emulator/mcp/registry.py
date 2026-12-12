    "dfemu_pipeline_create": ("write",
                              ("Data Flow -> Impala sin esquema: detecta los archivos que escribe el flujo, propone tablas "
                               "(modo append/replace/truncate/create) y crea la automatizacion. dry_run muestra el plan."),
                              _schema({"flow": _S, "tables": {"type": ["string", "object"]},
                                       "mode": {"type": "string", "enum": ["create", "replace", "append", "truncate"]},
                                       "database": _S, "connection": _S, "name": _S, "run": _B, "dry_run": _B},
                                      ["flow"]), "pipeline_create"),