# Conector MCP del BOE

Servidor MCP que da a Claude acceso a la API de datos abiertos del BOE.

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `buscar_legislacion` | Busca normas consolidadas por título, texto, rango, departamento, materia, fechas y vigencia |
| `metadatos_norma` | Ficha de una norma (rango, fechas, vigencia, estado de consolidación) |
| `analisis_norma` | Materias, notas y referencias anteriores y posteriores (qué modifica y qué la modifica) |
| `indice_norma` | Índice de artículos y disposiciones con su id de bloque |
| `leer_bloque` | Texto vigente de un artículo, o todas sus versiones con la norma modificadora |
| `sumario_boe` | Sumario del BOE de un día, filtrable por sección y palabras |
| `sumario_borme` | Sumario del BORME de un día |
| `documento_boe` | Texto original publicado de una disposición o anuncio (BOE-A-…, BOE-B-…) |
| `tabla_auxiliar` | Códigos de materias, rangos, departamentos, etc. |

Para leer un artículo, la secuencia es: `buscar_legislacion` → `indice_norma` → `leer_bloque`
(por ejemplo, LEC = `BOE-A-2000-323`, art. 394 = bloque `a394`).

## Requisitos

Python 3.10 o posterior, y la librería MCP 1.x:

    pip install -r requirements.txt

## Opción A — Uso local en Claude Desktop

Añade esto a `claude_desktop_config.json` (en Claude Desktop: Configuración → Desarrollador → Editar configuración)
y reinicia la aplicación:

```json
{
  "mcpServers": {
    "boe": {
      "command": "python",
      "args": ["C:\\ruta\\a\\boe-mcp\\boe_server.py"]
    }
  }
}
```

En Mac, usa `python3` y una ruta del tipo `/Users/tu_usuario/boe-mcp/boe_server.py`.

## Opción B — Conector remoto (claude.ai, web y móvil)

Un conector personalizado de claude.ai necesita una URL pública con HTTPS. Para eso:

    python boe_server.py --http --port 8000

Despliégalo en un servidor o en un servicio de alojamiento (Render, Railway, Fly.io, un VPS…) detrás de HTTPS.
Después, en claude.ai, añade un conector personalizado con la URL `https://tu-dominio/mcp`.
No necesita autenticación, porque la API del BOE es pública.

## Prueba rápida

    npx @modelcontextprotocol/inspector python boe_server.py

## Notas

- Los textos consolidados tienen carácter informativo. Para fines jurídicos hay que consultar la publicación oficial.
- La reutilización de los datos implica aceptar las condiciones de reutilización del BOE.
