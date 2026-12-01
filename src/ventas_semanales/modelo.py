from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from zoneinfo import ZoneInfo

TIENDAS = {"id1": "Tienda1", "id2": "Tienda2", "id3": "Tienda3"}
COLUMNAS = (
    "Ticket ID", "Tienda ID", "Cliente ID", "Vendedor ID", "Fecha Venta",
    "Nombre Producto", "Producto ID", "Cantidad", "Precio Unitario", "Precio Total",
)
ZONA = ZoneInfo("America/Bogota")


class ErrorDatos(ValueError):
    """Entrada inválida: no producir ni reemplazar resultados."""


@dataclass(frozen=True)
class Periodo:
    anio: int
    semana: int
    inicio: date
    fin: date

    @classmethod
    def crear(cls, anio, semana):
        if not 1900 <= anio <= 9998:
            raise ErrorDatos("El año debe estar entre 1900 y 9998.")
        enero = date(anio, 1, 1)
        base = enero - timedelta(days=(enero.weekday() + 1) % 7)
        ultima = 1 + (date(anio, 12, 31) - base).days // 7
        if not 1 <= semana <= ultima:
            raise ErrorDatos(f"Semana fuera de rango para {anio}: 1–{ultima}.")
        inicio = base + timedelta(weeks=semana - 1)
        fin = inicio + timedelta(days=6)
        if inicio.year != anio or fin.year != anio:
            raise ErrorDatos("El periodo cruza años: falta acordar su asignación anual con el usuario.")
        return cls(anio, semana, inicio, fin)


def numero(valor):
    """Admite números Excel y texto decimal sin separadores de miles."""
    if isinstance(valor, bool):
        raise ErrorDatos("Se esperaba un número, no un booleano.")
    try:
        resultado = Decimal(str(valor).strip())
    except (InvalidOperation, ValueError):
        raise ErrorDatos("Número inválido; usar decimal con punto, sin separadores de miles.") from None
    if not resultado.is_finite() or resultado < 0:
        raise ErrorDatos("El número debe ser finito y no negativo.")
    # Acotar magnitud evita desbordes y mantiene exactitud de las operaciones.
    if resultado.adjusted() > 20 or resultado.as_tuple().exponent < -10:
        raise ErrorDatos("Número fuera de precisión admitida (21 enteros, 10 decimales).")
    return resultado


def fecha(valor, epoca_1904=False):
    if isinstance(valor, bool):
        raise ErrorDatos("Fecha inválida.")
    try:
        if isinstance(valor, (Decimal, int, float)):
            serial = Decimal(str(valor))
            if not serial.is_finite() or serial < 0:
                raise ValueError
            if epoca_1904:
                base = datetime(1904, 1, 1)
            else:
                if 60 <= serial < 61:
                    raise ValueError  # Excel incluye un 29/02/1900 inexistente.
                base = datetime(1899, 12, 31) if serial < 60 else datetime(1899, 12, 30)
            valor = base + timedelta(microseconds=int(serial * 86400000000))
        elif isinstance(valor, str):
            valor = valor.strip()
            try:
                valor = datetime.fromisoformat(valor)
            except ValueError:
                valor = datetime.strptime(valor, "%d/%m/%Y")
        if isinstance(valor, datetime):
            return valor.replace(tzinfo=ZONA) if valor.tzinfo is None else valor.astimezone(ZONA)
        if isinstance(valor, date):
            return datetime.combine(valor, datetime.min.time(), ZONA)
    except (ValueError, OverflowError, InvalidOperation):
        pass
    raise ErrorDatos("Fecha inválida; se admite fecha Excel, ISO 8601 o DD/MM/AAAA.")


def producto_exacto(a, b):
    with localcontext() as contexto:
        contexto.prec = 80
        return a * b


@dataclass(frozen=True)
class Venta:
    ticket: str
    tienda: str
    cliente: str
    vendedor: str
    fecha: datetime
    producto: str
    producto_id: str
    cantidad: Decimal
    precio_unitario: Decimal
    total: Decimal

    @property
    def transaccion(self):
        return self.tienda, self.ticket
