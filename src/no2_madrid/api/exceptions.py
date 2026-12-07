class APIError(Exception):
    status_code = 500
    code = "internal_error"
    message = "No se pudo completar la petición"

    def __init__(self, message=None):
        super().__init__(message or self.message)


class NotFound(APIError):
    status_code = 404
    code = "not_found"
    message = "No se encontraron datos para esta consulta"


class DataUnavailable(APIError):
    status_code = 503
    code = "data_unavailable"
    message = "Los datos no están disponibles temporalmente"


class InvalidTimeRange(APIError):
    status_code = 422
    code = "invalid_time_range"
    message = "El intervalo de fechas no es válido"


class Unauthorized(APIError):
    status_code = 401
    code = "unauthorized"
    message = "Se requiere una clave API válida en X-API-Key"
