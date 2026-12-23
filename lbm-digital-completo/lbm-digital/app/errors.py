"""Errores de LBM digital. Cada error lleva un mensaje listo para mostrar al usuario."""


class LBMError(Exception):
    code = "error"

    def __init__(self, message, code=None, **extra):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.extra = extra


class ValidationError(LBMError):
    code = "validacion"


class NotFoundError(LBMError):
    code = "no_encontrado"


class ConflictError(LBMError):
    code = "conflicto"


class SecurityError(LBMError):
    code = "seguridad"


class PinNotSet(SecurityError):
    code = "pin_no_configurado"


class PinInvalid(SecurityError):
    code = "pin_incorrecto"


class PinLocked(SecurityError):
    code = "pin_bloqueado"
