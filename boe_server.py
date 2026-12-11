"""
Conector MCP para la API de datos abiertos del BOE
https://www.boe.es/datosabiertos/api/api.php

Herramientas:
  - buscar_legislacion      Búsqueda en legislación consolidada
  - metadatos_norma         Metadatos de una norma consolidada
  - analisis_norma          Materias, notas y referencias (anteriores/posteriores)
  - indice_norma            Índice de bloques (artículos, disposiciones...) de una norma
  - leer_bloque             Texto de un bloque (p. ej. un artículo), versión vigente o todas
  - sumario_boe             Sumario del BOE de un día, con filtro opcional
  - sumario_borme           Sumario del BORME de un día
  - documento_boe           Texto de una disposición publicada (BOE-A-..., BOE-B-...)
  - tabla_auxiliar          Códigos de materias, rangos, departamentos, ámbitos...

Uso:
  python boe_server.py                         # stdio (Claude Desktop)
  python boe_server.py --http --port 8000      # HTTP (conector remoto en /mcp)
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Any, Literal, Optional

from mcp.server.fastmcp import FastMCP

BASE = "https://www.boe.es/datosabiertos/api"
UA = "boe-mcp/1.0 (+https://www.boe.es/datosabiertos/)"
TIMEOUT = 30

mcp = FastMCP(
    "BOE",
    instructions=(
        "Acceso a la API oficial de datos abiertos del BOE: legislación consolidada "
        "(búsqueda, metadatos, análisis, índice y texto de artículos), sumarios diarios "
        "del BOE y del BORME y texto de disposiciones publicadas. Para leer un artículo "
        "de una ley: buscar_legislacion → indice_norma → leer_bloque. Los textos "
        "consolidados son informativos; para fines jurídicos, la publicación oficial."
    ),
)


# --------------------------------------------------------------------------- HTTP

class BoeError(Exception):
    pass


def _get(url: str, accept: str = "application/json") -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise BoeError(f"No existe la información solicitada (404): {url}")
        if e.code == 400:
            raise BoeError(f"Identificador o parámetros incorrectos (400): {url}")
        raise BoeError(f"Error HTTP {e.code} del BOE: {url}")
    except urllib.error.URLError as e:
        raise BoeError(f"No se pudo conectar con el BOE: {e.reason}")


def _get_json(url: str) -> Any:
    raw = _get(url, "application/json")
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        raise BoeError("La respuesta del BOE no es JSON válido.")
    status = data.get("status", {}) if isinstance(data, dict) else {}
    code = str(status.get("code", "200"))
    if code != "200":
        raise BoeError(f"El BOE devolvió {code}: {status.get('text', '')}")
    return data.get("data", data)


def _get_xml(url: str) -> ET.Element:
    raw = _get(url, "application/xml")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        raise BoeError("La respuesta del BOE no es XML válido.")


# ----------------------------------------------------------------------- helpers

def _fecha(f: Optional[str], nombre: str = "fecha") -> Optional[str]:
    """Acepta AAAAMMDD, AAAA-MM-DD, DD/MM/AAAA o 'hoy'. Devuelve AAAAMMDD."""
    if f is None or f == "":
        return None
    f = f.strip().lower()
    if f == "hoy":
        return date.today().strftime("%Y%m%d")
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(f, fmt).strftime("%Y%m%d")
        except ValueError:
            pass
    raise BoeError(f"{nombre} no válida: '{f}'. Usa AAAA-MM-DD o DD/MM/AAAA.")


def _fmt_fecha(f: Any) -> str:
    s = str(f or "")
    return f"{s[6:8]}/{s[4:6]}/{s[0:4]}" if re.fullmatch(r"\d{8}", s) else s


def _txt(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("texto") or v.get("#text") or v.get("codigo") or "")
    return "" if v is None else str(v)


def _as_list(v: Any) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _recortar(s: str, max_chars: int) -> str:
    if max_chars and len(s) > max_chars:
        return s[:max_chars] + f"\n\n[… texto recortado a {max_chars} caracteres; sube max_chars para ver más]"
    return s


def _q(s: str) -> str:
    """Escapa comillas para query_string."""
    return s.replace('"', '\\"')


def _xml_texto(el: ET.Element) -> str:
    """Convierte párrafos XML/HTML del BOE en texto plano con saltos de línea."""
    lineas: list[str] = []
    for node in el.iter():
        tag = node.tag.split("}")[-1].lower()
        if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th"):
            t = " ".join("".join(node.itertext()).split())
            if t:
                lineas.append(t)
    if not lineas:
        lineas = [" ".join("".join(el.itertext()).split())]
    return "\n".join(lineas)


# ------------------------------------------------------- legislación consolidada

@mcp.tool()
def buscar_legislacion(
    texto: Optional[str] = None,
    titulo: Optional[str] = None,
    rango: Optional[str] = None,
    departamento: Optional[str] = None,
    materia: Optional[str] = None,
    ambito: Optional[Literal["estatal", "autonomico"]] = None,
    solo_vigentes: bool = True,
    publicada_desde: Optional[str] = None,
    publicada_hasta: Optional[str] = None,
    query_avanzada: Optional[str] = None,
    orden: Literal["reciente", "antigua"] = "reciente",
    limit: int = 20,
    offset: int = 0,
) -> str:
    """Busca normas en la legislación consolidada del BOE.

    Args:
        texto: palabras a buscar en el texto completo de la norma.
        titulo: palabras a buscar en el título (p. ej. "enjuiciamiento civil", "arrendamientos urbanos").
        rango: código de rango (1300=Ley, 1290=Ley Orgánica, 1310=Real Decreto-ley,
            1320=Real Decreto Legislativo, 1340=Real Decreto, 1350=Orden). Ver tabla_auxiliar("rangos").
        departamento: código de departamento emisor (ver tabla_auxiliar("departamentos")).
        materia: código de materia (ver tabla_auxiliar("materias")).
        ambito: "estatal" o "autonomico".
        solo_vigentes: excluye normas con vigencia agotada (derogadas).
        publicada_desde / publicada_hasta: rango de fecha de publicación (AAAA-MM-DD o DD/MM/AAAA).
        query_avanzada: condición libre en sintaxis del BOE, que sustituye a los filtros anteriores,
            p. ej. 'titulo:crisis and (materia@codigo:6658 or materia@codigo:4107)'.
        orden: por fecha de publicación.
        limit: máximo de resultados (1-200).
        offset: resultados a saltar (paginación).
    """
    limit = max(1, min(int(limit), 200))
    conds: list[str] = []
    if query_avanzada:
        conds.append(f"({query_avanzada})")
    else:
        if titulo:
            conds.append(f'titulo:"{_q(titulo)}"' if " " in titulo.strip() else f"titulo:{_q(titulo)}")
        if texto:
            conds.append(f'texto:"{_q(texto)}"' if " " in texto.strip() else f"texto:{_q(texto)}")
        if rango:
            conds.append(f"rango@codigo:{rango}")
        if departamento:
            conds.append(f"departamento@codigo:{departamento}")
        if materia:
            conds.append(f"materia@codigo:{materia}")
        if ambito:
            conds.append(f"ambito@codigo:{'1' if ambito == 'estatal' else '2'}")
        if solo_vigentes:
            conds.append("vigencia_agotada:N")

    q: dict[str, Any] = {"query": {}}
    if conds:
        q["query"]["query_string"] = {"query": " and ".join(conds)}
    d1, d2 = _fecha(publicada_desde, "publicada_desde"), _fecha(publicada_hasta, "publicada_hasta")
    if d1 or d2:
        rng: dict[str, str] = {}
        if d1:
            rng["gte"] = d1
        if d2:
            rng["lte"] = d2
        q["query"]["range"] = {"fecha_publicacion": rng}
    q["sort"] = [{"fecha_publicacion": "desc" if orden == "reciente" else "asc"}]

    params = {"query": json.dumps(q, ensure_ascii=False), "offset": offset, "limit": limit}
    url = f"{BASE}/legislacion-consolidada?{urllib.parse.urlencode(params)}"
    data = _get_json(url)
    normas = data if isinstance(data, list) else []
    if not normas:
        return "Sin resultados. Prueba con menos filtros o con solo_vigentes=False."

    out = [f"{len(normas)} resultado(s) (offset {offset}):\n"]
    for n in normas:
        estado = "DEROGADA" if n.get("vigencia_agotada") == "S" else "vigente"
        out.append(
            f"• {n.get('titulo', '')}\n"
            f"  id: {n.get('identificador')} | {_txt(n.get('rango'))} | {_txt(n.get('departamento'))}\n"
            f"  publicada: {_fmt_fecha(n.get('fecha_publicacion'))} | {estado} | "
            f"consolidación: {_txt(n.get('estado_consolidacion'))} | "
            f"actualizada: {_fmt_fecha(str(n.get('fecha_actualizacion', ''))[:8])}\n"
            f"  {n.get('url_html_consolidada') or n.get('url_eli') or ''}"
        )
    if len(normas) == limit:
        out.append(f"\nPuede haber más: repite con offset={offset + limit}.")
    return "\n".join(out)


@mcp.tool()
def metadatos_norma(id_norma: str) -> str:
    """Metadatos de una norma consolidada (rango, fechas, vigencia, estado de consolidación, enlaces).

    Args:
        id_norma: identificador BOE, p. ej. "BOE-A-2000-323" (LEC).
    """
    data = _get_json(f"{BASE}/legislacion-consolidada/id/{urllib.parse.quote(id_norma)}/metadatos")
    m = data[0] if isinstance(data, list) and data else data
    return json.dumps(m, ensure_ascii=False, indent=1)


@mcp.tool()
def analisis_norma(id_norma: str, max_chars: int = 15000) -> str:
    """Análisis jurídico de una norma: materias, notas y referencias anteriores
    (normas que modifica/deroga) y posteriores (normas que la modifican, desarrollan o declaran inconstitucional).

    Args:
        id_norma: identificador BOE, p. ej. "BOE-A-1994-26003" (LAU).
        max_chars: límite de caracteres de la respuesta.
    """
    data = _get_json(f"{BASE}/legislacion-consolidada/id/{urllib.parse.quote(id_norma)}/analisis")
    a = data[0] if isinstance(data, list) and data else data
    out: list[str] = []

    materias = [_txt(m) for m in _as_list((a.get("materias") or {}).get("materia"))]
    if materias:
        out.append("MATERIAS: " + "; ".join(materias))
    notas = [_txt(n) for n in _as_list((a.get("notas") or {}).get("nota"))]
    if notas:
        out.append("\nNOTAS:\n" + "\n".join(f"- {n}" for n in notas))

    refs = a.get("referencias") or {}
    for clave, etiqueta in (("anteriores", "REFERENCIAS ANTERIORES"), ("posteriores", "REFERENCIAS POSTERIORES")):
        bloque = refs.get(clave) or {}
        items = _as_list(bloque.get(clave[:-1]) or bloque.get("anterior") or bloque.get("posterior"))
        if items:
            out.append(f"\n{etiqueta} ({len(items)}):")
            for r in items:
                out.append(
                    f"- [{r.get('id_norma', '')}] {_txt(r.get('relacion'))} {r.get('texto', '')}".strip()
                )
    if not out:
        return json.dumps(a, ensure_ascii=False, indent=1)[:max_chars]
    return _recortar("\n".join(out), max_chars)


@mcp.tool()
def indice_norma(id_norma: str, filtro: Optional[str] = None) -> str:
    """Índice de bloques de una norma consolidada (preámbulo, artículos, disposiciones, anexos)
    con el id de cada bloque para usarlo en leer_bloque.

    Args:
        id_norma: identificador BOE, p. ej. "BOE-A-2000-323".
        filtro: texto para filtrar títulos de bloque (p. ej. "Artículo 394", "transitoria").
    """
    data = _get_json(f"{BASE}/legislacion-consolidada/id/{urllib.parse.quote(id_norma)}/texto/indice")
    bloques = _as_list(data.get("bloque") if isinstance(data, dict) else data)
    if filtro:
        f = filtro.lower()
        bloques = [b for b in bloques if f in str(b.get("titulo", "")).lower() or f == str(b.get("id", "")).lower()]
    if not bloques:
        return "No hay bloques que coincidan."
    lineas = [f"{len(bloques)} bloque(s) en {id_norma}:"]
    for b in bloques:
        lineas.append(f"- {b.get('id')}: {b.get('titulo', '')} (act. {_fmt_fecha(b.get('fecha_actualizacion'))})")
    return "\n".join(lineas)


@mcp.tool()
def leer_bloque(
    id_norma: str,
    id_bloque: str,
    todas_las_versiones: bool = False,
    max_chars: int = 20000,
) -> str:
    """Texto consolidado de un bloque de una norma (un artículo, una disposición...).
    Por defecto devuelve solo la versión vigente; con todas_las_versiones=True, la historia completa.

    Args:
        id_norma: identificador BOE, p. ej. "BOE-A-2000-323".
        id_bloque: id del bloque según indice_norma, p. ej. "a394" (art. 394), "dtsegunda", "pr" (preámbulo).
        todas_las_versiones: incluir versiones anteriores con su norma modificadora y fecha.
        max_chars: límite de caracteres.
    """
    root = _get_xml(
        f"{BASE}/legislacion-consolidada/id/{urllib.parse.quote(id_norma)}"
        f"/texto/bloque/{urllib.parse.quote(id_bloque)}"
    )
    bloque = root.find(".//bloque")
    if bloque is None:
        raise BoeError("La respuesta no contiene el bloque solicitado.")
    titulo = bloque.get("titulo", id_bloque)
    versiones = bloque.findall("version")
    if not versiones:
        return _recortar(f"{titulo}\n\n{_xml_texto(bloque)}", max_chars)

    sel = versiones if todas_las_versiones else versiones[-1:]
    out = [f"{id_norma} — {titulo}"]
    for v in reversed(sel):
        cab = f"Versión desde {_fmt_fecha(v.get('fecha_vigencia'))}"
        if v.get("id_norma"):
            cab += f" (introducida por {v.get('id_norma')}, publ. {_fmt_fecha(v.get('fecha_publicacion'))})"
        out.append(f"\n— {cab} —\n{_xml_texto(v)}")
    if not todas_las_versiones and len(versiones) > 1:
        out.append(f"\n[Hay {len(versiones) - 1} versión(es) anterior(es): usa todas_las_versiones=True]")
    return _recortar("\n".join(out), max_chars)


# -------------------------------------------------------------------- sumarios

def _recorrer_items(nodo: Any, ctx: dict, acc: list, nivel: Optional[str] = None) -> None:
    """Recorre diario → seccion → departamento → epigrafe → item y recoge cada disposición."""
    if isinstance(nodo, list):
        for x in nodo:
            _recorrer_items(x, ctx, acc, nivel)
        return
    if not isinstance(nodo, dict):
        return
    if nivel == "item":
        acc.append({**ctx, **nodo})
        return
    nuevo = dict(ctx)
    if nivel in ("seccion", "departamento", "epigrafe", "apartado") and "nombre" in nodo:
        nuevo[nivel] = nodo["nombre"]
        if nivel == "seccion":
            nuevo["seccion_codigo"] = str(nodo.get("codigo", ""))
    for k in ("diario", "seccion", "departamento", "epigrafe", "apartado", "item"):
        if k in nodo:
            _recorrer_items(nodo[k], nuevo, acc, k)


def _sumario(diario: str, fecha: Optional[str]) -> list[dict]:
    f = _fecha(fecha or "hoy")
    data = _get_json(f"{BASE}/{diario}/sumario/{f}")
    acc: list[dict] = []
    _recorrer_items(data.get("sumario", data), {}, acc)
    return acc


@mcp.tool()
def sumario_boe(
    fecha: str = "hoy",
    filtro: Optional[str] = None,
    seccion: Optional[str] = None,
    max_items: int = 150,
) -> str:
    """Sumario del BOE de un día: disposiciones agrupadas por sección y departamento.

    Args:
        fecha: AAAA-MM-DD, DD/MM/AAAA o "hoy".
        filtro: palabras que deben aparecer en el título, departamento o epígrafe (p. ej. "Illes Balears", "contratación").
        seccion: filtra por sección: "1" (Disposiciones generales), "2A" (Nombramientos), "2B" (Oposiciones),
            "3" (Otras disposiciones), "4" (Administración de Justicia), "5A" (Licitaciones), "5B" (Otros anuncios), "T" (TC).
        max_items: máximo de disposiciones a listar.
    """
    items = _sumario("boe", fecha)
    if seccion:
        s = seccion.upper().strip()
        items = [i for i in items if i.get("seccion_codigo", "").upper() == s]
    if filtro:
        palabras = filtro.lower().split()
        items = [i for i in items if all(p in " ".join(str(i.get(k, "")) for k in ("titulo", "departamento", "epigrafe", "seccion")).lower() for p in palabras)]
    if not items:
        return f"Sin disposiciones para el BOE de {_fmt_fecha(_fecha(fecha))} con esos filtros (o no hubo BOE ese día)."
    return _render_items(items, max_items, f"BOE de {_fmt_fecha(_fecha(fecha))}")


def _render_items(items: list[dict], max_items: int, cab: str) -> str:
    out = [f"{cab}: {len(items)} disposición(es)"]
    ultimo = None
    for i in items[:max_items]:
        grupo = " / ".join(x for x in (str(i.get("seccion", "")), str(i.get("departamento", ""))) if x)
        if grupo != ultimo:
            out.append(f"\n## {grupo}")
            ultimo = grupo
        if i.get("epigrafe"):
            pref = f"[{i['epigrafe']}] "
        else:
            pref = ""
        pdf = _txt(i.get("url_pdf"))
        out.append(f"- {i.get('identificador')}: {pref}{i.get('titulo')}\n  {i.get('url_html') or pdf}")
    if len(items) > max_items:
        out.append(f"\n[… {len(items) - max_items} más; usa filtro o sube max_items]")
    return "\n".join(out)


@mcp.tool()
def sumario_borme(fecha: str = "hoy", filtro: Optional[str] = None, max_items: int = 150) -> str:
    """Sumario del BORME de un día (secciones, provincias y anuncios con sus PDF).

    Args:
        fecha: AAAA-MM-DD, DD/MM/AAAA o "hoy".
        filtro: palabras a buscar en título/provincia/sección (p. ej. "Illes Balears", "convocatoria").
        max_items: máximo de entradas.
    """
    items = _sumario("borme", fecha)
    if filtro:
        palabras = filtro.lower().split()
        items = [i for i in items if all(p in " ".join(str(v) for v in i.values() if isinstance(v, str)).lower() for p in palabras)]
    if not items:
        return f"Sin entradas en el BORME de {_fmt_fecha(_fecha(fecha))} con esos filtros (o no hubo BORME ese día)."
    return _render_items(items, max_items, f"BORME de {_fmt_fecha(_fecha(fecha))}")


# ----------------------------------------------------------- documento publicado

@mcp.tool()
def documento_boe(id_documento: str, max_chars: int = 30000) -> str:
    """Texto de una disposición o anuncio tal como se publicó en el BOE (versión original, no consolidada).

    Args:
        id_documento: p. ej. "BOE-A-2025-1234" o "BOE-B-2025-5678".
        max_chars: límite de caracteres.
    """
    if not re.fullmatch(r"BOE-[A-Z]-\d{4}-\d+", id_documento.strip()):
        raise BoeError("Identificador no válido. Formato: BOE-A-AAAA-NNNN.")
    url = f"https://www.boe.es/diario_boe/xml.php?id={urllib.parse.quote(id_documento.strip())}"
    root = _get_xml(url)
    meta = root.find("metadatos")
    campos = {}
    if meta is not None:
        for k in ("titulo", "departamento", "rango", "fecha_disposicion", "fecha_publicacion",
                  "fecha_vigencia", "numero_oficial", "url_pdf", "estatus_derogacion"):
            el = meta.find(k)
            if el is not None and (el.text or "").strip():
                campos[k] = el.text.strip()
    texto_el = root.find("texto")
    texto = _xml_texto(texto_el) if texto_el is not None else ""
    cab = [f"{id_documento}: {campos.pop('titulo', '')}"]
    for k, v in campos.items():
        if k.startswith("fecha"):
            v = _fmt_fecha(v)
        if k == "url_pdf" and v.startswith("/"):
            v = "https://www.boe.es" + v
        cab.append(f"{k}: {v}")
    cab.append(f"html: https://www.boe.es/diario_boe/txt.php?id={id_documento}")
    return _recortar("\n".join(cab) + "\n\n" + texto, max_chars)


# -------------------------------------------------------------- tablas auxiliares

@mcp.tool()
def tabla_auxiliar(
    tabla: Literal["materias", "ambitos", "estados-consolidacion", "departamentos",
                   "rangos", "relaciones-anteriores", "relaciones-posteriores"],
    filtro: Optional[str] = None,
) -> str:
    """Códigos oficiales para usar en buscar_legislacion (materia, rango, departamento...).

    Args:
        tabla: nombre de la tabla.
        filtro: texto para filtrar (p. ej. "contratos", "Illes Balears").
    """
    data = _get_json(f"{BASE}/datos-auxiliares/{tabla}")
    filas: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, (str, int)):
                filas.append((str(k), str(v)))
            else:
                for x in _as_list(v):
                    if isinstance(x, dict):
                        filas.append((str(x.get("codigo", "")), _txt(x)))
    elif isinstance(data, list):
        for x in data:
            if isinstance(x, dict):
                filas.append((str(x.get("codigo", "")), str(x.get("descripcion") or x.get("texto") or "")))
    if filtro:
        f = filtro.lower()
        filas = [r for r in filas if f in r[1].lower() or f == r[0]]
    if not filas:
        return "Sin coincidencias."
    return "\n".join(f"{c}\t{t}" for c, t in filas[:500])


# ----------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description="Conector MCP del BOE")
    ap.add_argument("--http", action="store_true", help="Servir por HTTP (streamable) en /mcp")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if a.http:
        from mcp.server.transport_security import TransportSecuritySettings
        mcp.settings.host = a.host
        mcp.settings.port = a.port
        # Servidor público: aceptar cualquier dominio (Render, etc.)
        mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
