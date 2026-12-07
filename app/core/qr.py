"""Geração de QR code (SVG embutido em data URI, funciona sem internet)."""
import base64
import io

import segno


def qr_data_uri(texto: str) -> str:
    qr = segno.make(texto, error="m")
    saida = io.BytesIO()
    qr.save(saida, kind="svg", scale=6, border=2, dark="#000000", light="#ffffff")
    return "data:image/svg+xml;base64," + base64.b64encode(saida.getvalue()).decode("ascii")