# MCP de Anticipar para cuidar

Servidor MCP del proyecto **Anticipar para cuidar**, con tres herramientas de solo lectura conectadas a las piezas del proyecto:

- `buscar_mortalidad_ine`: consulta `public.mortalidad_ine` en Supabase (serie agregada 2017–2025; 2025 provisional), con filtros por causa, año, rango de defunciones y orden.
- `predecir_salud`: llama a `POST /predict` en la API del modelo (`https://nicole-custode-1.onrender.com`) para obtener estimaciones educativas de respuestas declaradas en la Encuesta Europea de Salud 2020 (no diagnostica ni predice enfermedad futura).
- `consultar_mortalidad_ine`: descarga en directo el CSV oficial de la tabla 49075 del INE (usada por el agente programado para detectar cambios respecto a Supabase); permite filtrar opcionalmente por año (2017–2025).

| Archivo | Qué hace | ¿Lo tocas? |
|---|---|---|
| `servidor_mcp.py` | `buscar_mortalidad_ine`, `predecir_salud` y `consultar_mortalidad_ine` | Sí: herramientas e instrucciones |
| `probar.py` | Lista las herramientas y llama a cada una; acaba en "Todo bien" | Sí: la lista `PRUEBAS` |
| `main.py` | La aplicación web: `/health`, y el MCP en `/mcp` con token | No |
| `requirements.txt` | Las versiones exactas probadas (`mcp==2.3.0`) | No |
| `render.yaml` | Los valores de Render, por si usas "New, Blueprint" | Variables de entorno |

`consultar_mortalidad_ine` acepta `year` opcional, de 2017 a 2025. Sin ese filtro conserva el comportamiento anterior y devuelve todos los años disponibles; `probar.py` verifica también que 2026 se rechace.

## Variables de entorno en Render y en local

- `MCP_TOKEN`: token secreto para autorizar peticiones a `/mcp`. Nunca se guarda en el repositorio.
- `SUPABASE_PUBLISHABLE_KEY`: clave publicable de Supabase (`sb_publishable_...`) para leer `public.mortalidad_ine` en `buscar_mortalidad_ine`. Configúrala en Render y en local; no la guardes en archivos del repo.
- `SUPABASE_URL` (opcional): por defecto `https://lxgwhofkkpavqytdgtmg.supabase.co`.
- `PREDICT_API_URL` (opcional): por defecto `https://nicole-custode-1.onrender.com`.

## Las reglas que no se tocan

- La librería es `mcp==2.3.0` y la clase es `MCPServer`. `FastMCP` era la versión 1.x: no la uses, ni instales el paquete `fastmcp`.
- Ningún archivo se llama `mcp.py`: taparía la librería.
- Ninguna clave ni token va al repo.
- `/mcp` acepta el token en la cabecera `Authorization: Bearer <tu token>` o en la URL `/mcp?token=<tu token>` (solo si el cliente no admite cabeceras).

## Probarlo en local

Python 3.10 o más. Dos terminales, en esta carpeta. En local, `MCP_TOKEN` puede ser cualquier palabra.

**Windows PowerShell.** Terminal 1:

```powershell
.venv\Scripts\Activate.ps1
$env:MCP_TOKEN = "prueba-local"
$env:SUPABASE_PUBLISHABLE_KEY = "tu-clave-publicable-de-supabase"
uvicorn main:app --reload
```

Terminal 2:

```powershell
.venv\Scripts\Activate.ps1
$env:MCP_URL = "http://localhost:8000/mcp"
$env:MCP_TOKEN = "prueba-local"
python probar.py
```

Las pruebas locales del filtro no necesitan conexión al INE:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

Si PowerShell dice "running scripts is disabled": `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` y vuelve a activar el entorno.
