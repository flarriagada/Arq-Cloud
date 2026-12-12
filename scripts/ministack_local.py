"""Compatibilidad de API Gateway REST con el proveedor AWS en Ministack 1.5.36."""


def corregir_scopes(gateway):
    aplicar_patch = gateway._apply_patch
    responder = gateway._v1_response

    def responder_con_scopes(datos, status=200):
        # El UpdateMethod anterior pudo guardar un string antes de devolver HTTP 200.
        # GetResources incluye esos métodos anidados durante el refresh de Terraform.
        def normalizar(objeto):
            if not isinstance(objeto, dict):
                return objeto
            scopes = objeto.get("authorizationScopes")
            if isinstance(scopes, str) and "httpMethod" in objeto:
                return {**objeto, "authorizationScopes": [scopes]}
            if isinstance(objeto.get("resourceMethods"), dict):
                return {**objeto, "resourceMethods": {
                    nombre: normalizar(metodo) for nombre, metodo in objeto["resourceMethods"].items()
                }}
            if isinstance(objeto.get("item"), list):
                return {**objeto, "item": [normalizar(item) for item in objeto["item"]]}
            return objeto

        return responder(normalizar(datos), status)

    def aplicar_patch_con_scopes(objeto, operaciones):
        for operacion in operaciones:
            if operacion.get("path") != "/authorizationScopes":
                aplicar_patch(objeto, [operacion])
                continue

            scopes = objeto.get("authorizationScopes", [])
            if isinstance(scopes, str):
                scopes = [scopes]
            valor = operacion.get("value")
            accion = operacion.get("op", "replace")
            if accion == "add" and isinstance(valor, str):
                objeto["authorizationScopes"] = list(dict.fromkeys([*scopes, valor]))
            elif accion == "remove" and isinstance(valor, str):
                objeto["authorizationScopes"] = [scope for scope in scopes if scope != valor]
            else:
                aplicar_patch(objeto, [operacion])

    gateway._apply_patch = aplicar_patch_con_scopes
    gateway._v1_response = responder_con_scopes


if __name__ == "__main__":
    from importlib.metadata import version
    from ministack.app import main
    from ministack.services import apigateway_v1

    if version("ministack") == "1.5.36":
        corregir_scopes(apigateway_v1)
    main()
