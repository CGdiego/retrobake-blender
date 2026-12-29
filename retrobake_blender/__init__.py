from . import operators, properties, ui


def register():
    properties.register()
    operators.register()
    ui.register()
    print("[RetroBake] Stage 1 extension registered.")


def unregister():
    ui.unregister()
    operators.unregister()
    properties.unregister()
    print("[RetroBake] Stage 1 extension unregistered.")
