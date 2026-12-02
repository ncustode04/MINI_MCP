"""Servidor MCP del proyecto Anticipar para cuidar.

Expone tres herramientas de solo lectura:
  - buscar_mortalidad_ine: consulta la tabla agregada public.mortalidad_ine en Supabase.
  - predecir_salud: llama a /predict de la API de regresión logística (encuesta INE 2020).
  - consultar_mortalidad_ine: descarga en directo la tabla 49075 del INE para el agente.

main.py lo monta en /mcp y le pone delante el token (MCP_TOKEN).

Reglas de esta base (mcp 2.x):
  1. La clase se llama MCPServer (no FastMCP ni el paquete fastmcp).
  2. Este archivo no debe llamarse mcp.py.
  3. En Render, RENDER_EXTERNAL_HOSTNAME debe estar en allowed_hosts para evitar 421.
"""
import csv
import io
import logging
import os
import re
import ssl
import unicodedata
from typing import Annotated, Literal

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

logger = logging.getLogger("uvicorn.error")

SOLO_LEER = ToolAnnotations(read_only_hint=True, open_world_hint=True)

CABECERAS = {
    "User-Agent": "mcp-anticipar-para-cuidar/1.0 (https://github.com/ncustode04/MINI_MCP)",
}

DEFAULT_SUPABASE_URL = "https://lxgwhofkkpavqytdgtmg.supabase.co"
DEFAULT_PREDICT_API_URL = "https://nicole-custode-1.onrender.com"
CAUSAS_INE = {"001-102", "009-041", "046-049", "050-052", "053-061", "062-067"}
# Supplemental CA for the incomplete chain served by INE; used only for this request.
INE_CA_CERT = os.path.join(os.path.dirname(__file__), "certs", "fnmt-accomp.pem")

mcp = MCPServer(
    name="anticipar-para-cuidar",
    instructions=(
        "Herramientas del proyecto Anticipar para cuidar: "
        "1) buscar_mortalidad_ine consulta cifras agregadas de mortalidad en España (2017-2025, 2025 provisional) "
        "en Supabase; "
        "2) consultar_mortalidad_ine consulta en directo la tabla oficial 49075 del INE para detectar novedades; "
        "3) predecir_salud devuelve estimaciones exploratorias de respuestas declaradas en la Encuesta Europea de "
        "Salud en España 2020 (no es diagnóstico ni riesgo clínico futuro). "
        "Usa siempre los datos devueltos por las herramientas, no inventes cifras y nunca vincules la mortalidad "
        "agregada con la estimación de una persona."
    ),
)


# ---------- Ayudantes ----------

def _comparable(texto: str) -> str:
    """Normaliza texto sin acentos ni mayúsculas para búsquedas flexibles."""
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_acentos.strip().lower()


def _pedir_json(
    metodo: str,
    url: str,
    quien: str,
    *,
    params: dict | None = None,
    json_body: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> dict | list:
    """Llama a una API HTTP y devuelve su JSON o un ToolError legible."""
    cabeceras = {**CABECERAS, **(headers or {})}
    try:
        respuesta = httpx.request(
            metodo,
            url,
            params=params,
            json=json_body,
            headers=cabeceras,
            timeout=timeout,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        raise ToolError(f"{quien} no responde ahora mismo. Prueba otra vez en un minuto.")

    if respuesta.status_code == 429:
        raise ToolError(f"{quien} limita temporalmente las consultas (error 429). Espera un minuto.")
    if respuesta.status_code >= 500:
        raise ToolError(f"{quien} falla ahora mismo (error {respuesta.status_code}). Prueba más tarde.")
    if respuesta.status_code >= 400:
        raise ToolError(
            f"{quien} rechazó la consulta (error {respuesta.status_code}). "
            "Revisa los parámetros enviados."
        )
    try:
        return respuesta.json()
    except ValueError:
        raise ToolError(f"{quien} no devolvió una respuesta JSON válida.")


def _pedir_csv_ine() -> str:
    """Descarga el CSV oficial de la tabla 49075 del INE."""
    contexto_tls = ssl.create_default_context()
    contexto_tls.load_verify_locations(cafile=INE_CA_CERT)
    try:
        respuesta = httpx.get(
            "https://www.ine.es/jaxi/files/t/es/csv_bdsc/49075.csv",
            headers=CABECERAS,
            timeout=30,
            follow_redirects=True,
            verify=contexto_tls,
        )
    except httpx.HTTPError as error:
        logger.warning(
            "Descarga del CSV del INE falló (%s): %s",
            type(error).__name__,
            error,
        )
        raise ToolError("El INE no responde. Prueba otra vez más tarde.")
    if respuesta.status_code == 429:
        raise ToolError("El INE limita temporalmente las consultas. Espera un minuto y prueba otra vez.")
    if respuesta.status_code >= 500:
        raise ToolError(f"El INE falla ahora mismo (error {respuesta.status_code}). Prueba más tarde.")
    if respuesta.status_code >= 400:
        raise ToolError(
            f"No se pudo descargar la tabla de mortalidad del INE (error {respuesta.status_code}). "
            "Prueba más tarde."
        )
    try:
        return respuesta.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ToolError("El INE devolvió un CSV con una codificación inesperada. Prueba más tarde.")


def _parsear_mortalidad_ine(contenido: str) -> list[dict]:
    """Extrae los datos agregados disponibles desde 2017 para España."""
    lector = csv.DictReader(io.StringIO(contenido), delimiter=";")
    observaciones = []
    for fila in lector:
        causa = (fila.get("Causa de muerte") or "").strip()
        coincidencia = re.match(r"^(\d{3}-\d{3})\s+(.+)$", causa)
        if not coincidencia or fila.get("Sexo") != "Total" or fila.get("Edad") != "Todas las edades":
            continue

        codigo, nombre = coincidencia.groups()
        if codigo not in CAUSAS_INE:
            continue
        try:
            year = int(fila["Periodo"])
        except (KeyError, TypeError, ValueError):
            continue
        if year < 2017:
            continue

        valor = (fila.get("Total") or "").strip().strip('"')
        if not valor:
            continue
        try:
            muertes = int(valor.replace(".", "").replace(",", ""))
        except ValueError:
            continue

        observaciones.append({
            "year": year,
            "cause_code": codigo,
            "cause": nombre.strip(),
            "deaths": muertes,
        })

    return sorted(observaciones, key=lambda item: (item["year"], item["cause_code"]))


# ---------- Herramientas del proyecto ----------

@mcp.tool(annotations=SOLO_LEER)
def buscar_mortalidad_ine(
    causa: Annotated[str | None, Field(
        default=None,
        description="Texto opcional para filtrar por causa (sin distinguir mayúsculas ni acentos), por ejemplo 'tumores' o 'circulatorio'.",
        max_length=100,
    )] = None,
    year: Annotated[int | None, Field(
        default=None,
        description="Año opcional de la serie agregada, entre 2017 y 2025 (2025 es provisional).",
        ge=2017,
        le=2025,
    )] = None,
    deaths_min: Annotated[int | None, Field(
        default=None,
        description="Mínimo opcional de defunciones (entero desde 0).",
        ge=0,
    )] = None,
    deaths_max: Annotated[int | None, Field(
        default=None,
        description="Máximo opcional de defunciones (entero no inferior a deaths_min).",
        ge=0,
    )] = None,
    orden: Annotated[Literal["desc", "asc"], Field(
        default="desc",
        description='Orden por defunciones: "desc" de mayor a menor (por defecto) o "asc" de menor a mayor.',
    )] = "desc",
) -> dict:
    """Consulta de solo lectura la tabla agregada public.mortalidad_ine en Supabase (España, 2017-2025).

    Devuelve registros con año (year), código CIE-10 (cause_code), causa (cause), defunciones (deaths)
    y si el dato es provisional (provisional). No contiene datos individuales y no debe vincularse
    con las estimaciones de una persona.
    """
    if deaths_min is not None and deaths_max is not None and deaths_max < deaths_min:
        raise ToolError("deaths_max no puede ser inferior a deaths_min.")

    supabase_url = os.environ.get("SUPABASE_URL", DEFAULT_SUPABASE_URL).rstrip("/")
    publishable_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not publishable_key:
        raise ToolError(
            "Falta configurar la variable de entorno SUPABASE_PUBLISHABLE_KEY en el servidor MCP."
        )

    filas = _pedir_json(
        "GET",
        f"{supabase_url}/rest/v1/mortalidad_ine",
        "Supabase (mortalidad_ine)",
        params={"select": "year,cause_code,cause,deaths,provisional"},
        headers={
            "apikey": publishable_key,
            "Authorization": f"Bearer {publishable_key}",
        },
        timeout=20.0,
    )
    if not isinstance(filas, list):
        raise ToolError("Supabase devolvió un formato inesperado al leer public.mortalidad_ine.")

    filtro_causa = _comparable(causa) if causa and causa.strip() else ""
    resultados = []
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        if year is not None and fila.get("year") != year:
            continue
        if filtro_causa and filtro_causa not in _comparable(str(fila.get("cause") or "")):
            continue
        muertes = fila.get("deaths")
        if not isinstance(muertes, int):
            continue
        if deaths_min is not None and muertes < deaths_min:
            continue
        if deaths_max is not None and muertes > deaths_max:
            continue
        resultados.append({
            "year": fila["year"],
            "cause_code": fila["cause_code"],
            "cause": fila["cause"],
            "deaths": muertes,
            "provisional": bool(fila.get("provisional", False)),
        })

    if not resultados:
        raise ToolError(
            "No hay registros en public.mortalidad_ine que coincidan con esos filtros. "
            "Prueba ampliando el año, la causa o el rango de defunciones."
        )

    resultados.sort(
        key=lambda item: (-item["deaths"] if orden == "desc" else item["deaths"], item["year"], item["cause_code"])
    )
    return {
        "registros": resultados,
        "total_registros": len(resultados),
        "fuente": "Supabase public.mortalidad_ine (INE España 2017–2025; 2025 provisional)",
    }


@mcp.tool(annotations=SOLO_LEER)
def predecir_salud(
    age: Annotated[int, Field(
        description="Edad en años, entre 15 y 120.",
        ge=15,
        le=120,
    )],
    sex: Annotated[Literal["1", "2"], Field(
        description='Sexo según la encuesta del INE: "1" hombre, "2" mujer.',
    )],
    bmi: Annotated[Literal["1", "2", "3", "4", "9"], Field(
        description='Categoría de IMC: "1" bajo peso, "2" peso normal, "3" sobrepeso, "4" obesidad, "9" no sabe o prefiere no indicarlo.',
    )],
    smoking: Annotated[Literal["1", "2", "3", "4", "8", "9"], Field(
        description='Tabaquismo: "1" diario, "2" ocasional, "3" exfumador, "4" nunca, "8" o "9" desconocido.',
    )],
    activity: Annotated[int, Field(
        description="Días de actividad física en una semana, entre 0 y 7.",
        ge=0,
        le=7,
    )],
) -> dict:
    """Devuelve estimaciones exploratorias de respuestas declaradas de diabetes y condición cardiovascular.

    Llama a POST /predict de la API de Anticipar para cuidar (entrenada con la Encuesta Europea de
    Salud en España 2020). Describe respuestas retrospectivas de la encuesta; no diagnostica, no
    calcula riesgo clínico ni predice enfermedad futura, y no guarda los parámetros enviados.
    """
    api_url = os.environ.get("PREDICT_API_URL", DEFAULT_PREDICT_API_URL).rstrip("/")
    datos = _pedir_json(
        "POST",
        f"{api_url}/predict",
        "La API de Anticipar para cuidar",
        json_body={
            "age": age,
            "sex": sex,
            "bmi": bmi,
            "smoking": smoking,
            "activity": activity,
        },
        timeout=60.0,
    )
    if not isinstance(datos, dict) or "diabetes" not in datos or "cardiovascular" not in datos:
        raise ToolError("La API de estimación devolvió una respuesta incompleta. Prueba de nuevo más tarde.")

    return {
        "diabetes": datos["diabetes"],
        "cardiovascular": datos["cardiovascular"],
        "aviso": datos.get(
            "disclaimer",
            "Resultado exploratorio basado en respuestas de la encuesta del INE 2020; no es diagnóstico ni predicción clínica futura.",
        ),
        "fuente": "API Anticipar para cuidar (Encuesta Europea de Salud en España 2020, INE)",
    }


@mcp.tool(annotations=SOLO_LEER)
def consultar_mortalidad_ine(
    year: Annotated[int | None, Field(
        default=None,
        description="Año opcional de la serie en directo del INE, entre 2017 y 2025.",
        ge=2017,
        le=2025,
    )] = None,
) -> dict:
    """Consulta datos agregados de mortalidad de España en la tabla oficial 49075 del INE.

    Úsala para comprobar cifras nuevas o revisadas desde 2017 para el total y los cinco
    capítulos de causas incluidos en el proyecto. Si se indica year, devuelve solo ese año.
    Devuelve las observaciones disponibles con año, código, causa y defunciones; las filas
    sin cifra publicada se omiten.
    """
    observaciones = _parsear_mortalidad_ine(_pedir_csv_ine())
    if year is not None:
        observaciones = [fila for fila in observaciones if fila["year"] == year]
    if not observaciones:
        detalle_year = f" para {year}" if year is not None else ""
        raise ToolError(
            f"La tabla del INE no devolvió cifras{detalle_year} para las causas previstas. "
            "Comprueba la tabla 49075 del INE e inténtalo más tarde."
        )
    return {
        "observaciones": observaciones,
        "fuente": "INE, tabla 49075",
        "url_fuente": "https://www.ine.es/jaxiT3/Tabla.htm?t=49075",
    }


# ---------- Aplicación web MCP (main.py la monta en /mcp y exige MCP_TOKEN) ----------

app_mcp = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["localhost:*", "127.0.0.1:*", os.environ.get("RENDER_EXTERNAL_HOSTNAME", "localhost")],
    ),
)
