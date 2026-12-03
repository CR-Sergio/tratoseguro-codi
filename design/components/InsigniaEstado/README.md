# InsigniaEstado

Píldora que dice en qué estado está el dinero; siempre lleva texto, nunca solo color.

| Estado (`DealState`) | Clase | Texto |
|---|---|---|
| `AwaitingPayment` | `.ts-creado` | Esperando pago |
| `Funded`, `InTransit`, `MeetupScheduled`, `Delivered` | `.ts-custodia` | En custodia |
| `Released` | `.ts-liberado` | Liberado |
| `Disputed` | `.ts-disputa` | En disputa |
| `Refunded`, `Expired` | `.ts-reembolso` | Reembolsado / Expirado |

Junto a la insignia va la expresión del candado del grupo *Estados* (esperando, custodia, liberado, disputa, reembolsado); la cara y el texto siempre van juntos. El punto de color de 8px repite la tinta del estado. Para estados intermedios de custodia, cambia solo el texto secundario ("En camino", "Cita el sábado"), no el color.
