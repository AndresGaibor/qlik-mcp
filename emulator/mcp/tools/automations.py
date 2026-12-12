import re
def _sin_ip(texto: str) -> str:
    """El nombre de la conexión de Impala suele llevar la IP del servidor: no se muestra."""
    return re.sub(r"\d{1,3}(?:\.\d{1,3}){3}", "<ip>", texto)


    def pipeline_create(self, flow: str, tables: Any = "", mode: str = "append", database: str = "default",
                        connection: str = "", name: str = "", run: bool = False, dry_run: bool = False) -> str:
        """Data Flow -> Impala en un paso: detecta lo que el flujo escribe, propone tablas y crea la automatizacion.

        El usuario no declara esquema ni tipos: el escritor los mide al ejecutarse. `dry_run` solo muestra el plan.
        """
        from ... import automate, automate_templates, pipeline

        ref = self._flow(flow)
        script = str(self.bridge(False).script_get(ref.app_id))
        try:
            destinos = pipeline.plan(script, tables, mode, database)
            remote = self.remote(False)
            espacios = {str(s["id"]): str(s["name"]) for s in remote.spaces()}
            conexion = pipeline.impala_connection(remote.connections(None), espacios, connection)
        except ValueError as e:
            raise Failed(str(e)) from e
        auto = name or f"{ref.name}_a_impala"
        escritora = f"{auto}_app"
        plan = "\n".join(f"- {d['source'].rsplit('/', 1)[-1]} -> {d['database']}.{d['table']} ({d['mode']})" for d in destinos)
        if dry_run:
            return (f"plan (no se creo nada): automatizacion {auto}, app escritora {escritora}, conexion Impala {_sin_ip(conexion)}\n{plan}\n"
                    "los tipos de cada columna se miden al ejecutar; el modo y la tabla se cambian luego con dfemu_automation_set_params")
        space_id = remote.space_id("")
        self._check_write(auto, space_id, "el nombre de la automatizacion")
        self._check_write(escritora, space_id, "la app escritora")
        try:
            app_id = str(self._app(escritora).app_id)
        except Failed:
            app_id = self.remote(True).create_app(escritora, space_id)
        params = {"app": app_id, "dataflow_app": str(ref.app_id), "connection": conexion, "targets": json.dumps(destinos)}
        if len(destinos) == 1:
            params = {"app": app_id, "dataflow_app": str(ref.app_id), "connection": conexion, **destinos[0]}
        steps = automate_templates.plantilla("dataflow_to_impala", params)
        a = automate.new(self.bridge(True), auto, automate_templates.build_workspace(steps), "", space_id)
        salida = (f"pipeline creado: {a.get('name')} ({a.get('id')}); escribe en Impala:\n{plan}\n"
                  "ejecutalo con dfemu_automation_run; cambia modo o tabla con dfemu_automation_set_params "
                  "(mode, table; con varios destinos mode_1, table_2...)")
        if run:
            salida += "\n" + self.automation_run(str(a.get("id")))
        return salida
