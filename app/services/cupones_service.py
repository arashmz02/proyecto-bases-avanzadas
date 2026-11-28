from datetime import datetime, timezone
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from app.database.mongodb import db
from app.database.redis import cliente_redis


PREFIJO_CLAVE = "promocion_activa:"


SCRIPT_OBTENER_CUPON = """
if redis.call('EXISTS', KEYS[1]) == 0 then
    return -1
end

local ttl = redis.call('TTL', KEYS[1])

if ttl <= 0 then
    return -1
end

local stock = tonumber(
    redis.call('HGET', KEYS[1], 'cupones_disponibles')
)

if stock == nil then
    return -2
end

if stock <= 0 then
    return 0
end

redis.call(
    'HINCRBY',
    KEYS[1],
    'cupones_disponibles',
    -1
)

return 1
"""


def normalizar_cliente(nombre):
    if not isinstance(nombre, str):
        raise ValueError("El nombre del cliente debe ser texto.")

    nombre_normalizado = " ".join(nombre.strip().split()).casefold()

    if not nombre_normalizado:
        raise ValueError("Debes ingresar el nombre del cliente.")

    return nombre_normalizado


def crear_indice_unico_cupones():
    coleccion = db["cupones"]

    coleccion.create_index(
        [
            ("cliente_nombre_normalizado", 1),
            ("promocion_id", 1)
        ],
        unique=True,
        name="cliente_promocion_unica"
    )


def generar_codigo_cupon():
    return f"CUP-{uuid4().hex.upper()}"


def obtener_datos_promocion_activa(promocion_id):
    if not promocion_id:
        raise ValueError("Debes seleccionar una promoción.")

    clave = f"{PREFIJO_CLAVE}{promocion_id}"

    datos = cliente_redis.hgetall(clave)

    if not datos:
        raise ValueError(
            "La promoción seleccionada no está activa o ya expiró."
        )

    tiempo_restante = cliente_redis.ttl(clave)

    if tiempo_restante <= 0:
        raise ValueError(
            "La promoción seleccionada ya expiró."
        )

    stock = int(datos.get("cupones_disponibles", 0))

    if stock <= 0:
        raise ValueError(
            "La promoción seleccionada no tiene cupones disponibles."
        )

    return {
        "clave": clave,
        "promocion_id": datos["promocion_id"],
        "promocion_nombre": datos["promocion_nombre"],
        "departamento": datos["departamento"],
        "cupones_disponibles": stock
    }


def cliente_ya_tiene_cupon(cliente_nombre_normalizado, promocion_id):
    coleccion = db["cupones"]

    return coleccion.find_one(
        {
            "cliente_nombre_normalizado": cliente_nombre_normalizado,
            "promocion_id": promocion_id
        }
    ) is not None


def descontar_cupon_redis(clave):
    resultado = cliente_redis.eval(
        SCRIPT_OBTENER_CUPON,
        1,
        clave
    )

    if resultado == -1:
        raise ValueError(
            "La promoción ya no está activa o expiró."
        )

    if resultado == -2:
        raise ValueError(
            "La promoción activa no tiene una cantidad de cupones válida."
        )

    if resultado == 0:
        raise ValueError(
            "La promoción seleccionada no tiene cupones disponibles."
        )

    return True


def devolver_cupon_redis(clave):
    if cliente_redis.exists(clave):
        cliente_redis.hincrby(
            clave,
            "cupones_disponibles",
            1
        )


def obtener_cupon(cliente_nombre, promocion_id):
    cliente_nombre_normalizado = normalizar_cliente(cliente_nombre)

    promocion = obtener_datos_promocion_activa(promocion_id)

    if cliente_ya_tiene_cupon(
        cliente_nombre_normalizado,
        promocion["promocion_id"]
    ):
        raise ValueError(
            "El cliente ya obtuvo un cupón para esta promoción."
        )

    descontar_cupon_redis(promocion["clave"])

    codigo = generar_codigo_cupon()

    fecha_obtencion = datetime.now(
        timezone.utc
    ).isoformat()

    cupon = {
        "_id": codigo,
        "cliente_nombre": cliente_nombre.strip(),
        "cliente_nombre_normalizado": cliente_nombre_normalizado,
        "promocion_id": promocion["promocion_id"],
        "promocion_nombre": promocion["promocion_nombre"],
        "departamento": promocion["departamento"],
        "fecha_obtencion": fecha_obtencion
    }

    coleccion = db["cupones"]

    try:
        coleccion.insert_one(cupon)

    except DuplicateKeyError:
        devolver_cupon_redis(promocion["clave"])

        raise ValueError(
            "El cliente ya obtuvo un cupón para esta promoción."
        )

    return cupon
