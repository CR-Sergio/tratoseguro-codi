"""The words of a deal notice email. Pure: (template, title, amount, link, details) in, subject and body out.
Nothing here can name a token, an invite, a pass, a code or the other party: those never reach this module.
PROPOSED fires when the seller creates the deal, before any buyer account is linked, so no email carries it
today; its copy keeps the match exhaustive for a channel that knows the buyer earlier."""

from __future__ import annotations

from typing import assert_never

from trato.domain.model import NotifyTemplate
from trato.domain.money import Mxn, format_mxn

FOOTER = "Te escribimos porque tu cuenta es parte de este trato."


money = format_mxn


def _copy(template: NotifyTemplate, sealed: bool = True) -> tuple[str, str, str]:
    """(subject lead, what happened, what to do next). `sealed` is false for a deal made before per-sale contracts."""
    match template:
        case "PROPOSED":
            return (
                "Te proponen un trato",
                "Te propusieron este trato.",
                "Revisa las condiciones y firma si estás de acuerdo.",
            )
        case "FUNDING_REQUESTED":
            return (
                "Ya hay QR para pagar",
                "Los dos firmaron. Ya está listo el QR de CoDi.",
                "Págalo para que tu dinero quede guardado.",
            )
        case "FUNDED":
            return (
                "Tu dinero está guardado",
                "El pago llegó y el dinero está guardado.",
                "Nos vemos en persona. Al entregar, el comprador muestra su QR y el vendedor lo escanea.",
            )
        case "RELEASED":
            return (
                "¡Trato hecho!",
                "La entrega se confirmó y el dinero ya va en camino al vendedor.",
                "No tienes que hacer nada más.",
            )
        case "REFUNDED":
            return (
                "Tu dinero va de regreso",
                "El trato no se completó y el dinero se está devolviendo.",
                "No tienes que hacer nada más. Verás el movimiento en tu banco.",
            )
        case "EXPIRED":
            return (
                "El trato venció",
                "El tiempo se acabó y el trato venció sin completarse.",
                "Si todavía quieren hacerlo, creen un trato nuevo.",
            )
        case "LATE_FUNDS":
            return (
                "Llegó un pago fuera de tiempo",
                "Llegó un pago después de que el trato ya no podía recibirlo.",
                "El dinero regresa a quien lo pagó. No tienes que hacer nada.",
            )
        case "CANCELLED":
            return (
                "El trato se canceló",
                "La otra persona canceló el trato.",
                "No se movió dinero de más. Puedes crear otro trato cuando quieras.",
            )
        case "DISPUTE_OPENED":
            return (
                "Quien vende reportó un problema",
                "Quien vende dice que te entregó el artículo.",
                "Cuéntanos tu versión en la app. Si ya lo tienes, muéstrale tu QR.",
            )
        case "DISPUTE_EVIDENCE":
            return (
                "Hay evidencia nueva en tu trato",
                "La otra persona agregó evidencia a la revisión del trato.",
                "Léela en la app y responde si hace falta.",
            )
        case "RULED_RELEASE":
            return (
                "El equipo decidió: el dinero va a quien vende",
                "El equipo revisó el caso y decidió liberar el dinero a quien vende.",
                "Lee el motivo en la app. No tienes que hacer nada más.",
            )
        case "RULED_REFUND":
            return (
                "El equipo decidió: el dinero regresa a quien compra",
                "El equipo revisó el caso y decidió devolver el dinero a quien compra.",
                "Lee el motivo en la app. No tienes que hacer nada más.",
            )
        case "DISPUTE_LAPSED":
            return (
                "Nadie decidió a tiempo",
                "Nadie decidió a tiempo, así que el dinero regresa a quien compra, como dicen las reglas.",
                "No tienes que hacer nada más. Verás el movimiento en tu banco.",
            )
        case "RECEIPT":
            return (
                "Tu comprobante del trato",
                "El trato terminó. Este es el contrato que los dos firmaron, con su huella."
                if sealed
                else "El trato terminó. Este es su comprobante, con la huella del trato.",
                "Guárdalo: es lo que acordaron.",
            )
        case _:
            assert_never(template)


def compose(
    template: NotifyTemplate, title: str, amount: Mxn, link: str, details: str = "", sealed: bool = True
) -> tuple[str, str]:
    lead, happened, next_step = _copy(template, sealed)
    one_line = " ".join(title.split())
    shown = f"{details.strip()}\n\n" if details.strip() else ""
    body = (
        f"{happened}\n\nTrato: {one_line}\nMonto: {money(amount)}\n\n{shown}"
        f"{next_step}\n\nÁbrelo aquí: {link}\n\n{FOOTER}\n"
    )
    return f"{lead}: {one_line}", body
