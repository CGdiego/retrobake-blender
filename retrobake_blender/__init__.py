from . import operators, properties, ui


def register():
    properties.register()
    operators.register()
    ui.register()
    print("[RetroBake] Extension registered.")


def unregister():
    ui.unregister()
    operators.unregister()
    properties.unregister()
    print("[RetroBake] Extension unregistered.")
