# TratoSeguro — Manual de diseño

> **Tu dinero, bien cuidado.**

TratoSeguro es un escrow P2P para compraventa de segunda mano en México: comprador y vendedor firman un contrato rápido, el comprador fondea con CoDi y el dinero queda en custodia hasta que el intercambio se confirma con un QR presencial o con la entrega rastreada. Este manual define cómo se ve, cómo suena y cómo se construye la marca. Agentes y personas construyen a partir de aquí.

---

## 1. Concepto: el candado amable

Toda la marca nace de un solo personaje: **un candado con cara que cuida tu dinero y te sonríe mientras lo hace**. Es seguridad que no da miedo.

- **El arco rosa** es el comprador. **El cuerpo azul** es el vendedor. El candado solo existe cuando los dos se juntan: así se cierra un trato.
- **La boca es el ojo de la cerradura.** La cara *es* el mecanismo de seguridad; ese doble sentido hace a la marca memorable.
- **El candado siente lo que pasa con tu dinero.** Cambia de expresión con cada estado del trato (sección 4), así que el usuario sabe cómo va su operación sin leer nada.

Alrededor del personaje, el mundo visual es **impreso y cálido**: papel crema, grano de risografía y colores planos y saturados. Una app de dinero que se siente hecha a mano, no fría como un banco.

### Valores

| Valor | Qué significa en diseño |
|---|---|
| **Seguridad amable** | Todo lo que protege tiene cara y tono humano. Nunca candados fríos, escudos metálicos ni lenguaje bancario. |
| **Neutralidad** | El candado es de los dos: rosa y azul pesan lo mismo, siempre. |
| **Evidencia antes que promesas** | Folios, números de serie y sellos de tiempo siempre visibles, en tipografía mono. |
| **Calma** | Mucho papel, pocas cosas por pantalla, el estado del dinero visible en un vistazo. |
| **Celebración** | Cerrar un trato es un logro: se celebra a pantalla completa, en amarillo. |

---

## 2. Logo

El logo es el candado con la cara de **boca de cerradura** junto a la palabra `tratoseguro` en minúsculas (Bricolage Grotesque 800, interletrado −0.05em, color `tinta`).

### Versiones (grupo de recursos *Logos*)

| Archivo | Uso |
|---|---|
| `candado-icono.svg` | Ícono de app, favicon y avatar: candado sobre cuadro redondeado `tinta` (radio 26%), arco `rosa`, cuerpo `azul-luz`. |
| `candado.svg` | Sobre `papel` o fondos claros: arco `rosa`, cuerpo `azul`, cara en `papel`. |
| `candado-noche.svg` | Sobre fondos oscuros: arco `rosa`, cuerpo `azul-luz`, cara en el color del fondo. |
| `candado-tinta.svg` | A una tinta, para sellos, documentos, grabado e impresión de un color. |

### Reglas

- **Composición horizontal**: candado a la izquierda, logotipo a la derecha; el candado mide 1.3× la altura de las mayúsculas, con separación de 0.25× su ancho.
- **Zona de respeto**: la altura del arco alrededor de todo el logo.
- **Tamaño mínimo**: 18px en pantalla, 6mm impreso.
- **La cara del logo siempre es la de boca de cerradura.** Las demás expresiones son del sistema de estados.
- **Animación**: el arco baja y encaja con un pequeño rebote (300ms) y los ojos parpadean una vez.

**No hacer:** intercambiar colores entre arco y cuerpo; agregar brazos, piernas, cejas o accesorios; deformar proporciones; sombras o gradientes; poner el candado sobre fotos sin cuadro de fondo; escribir el logotipo con mayúsculas (en texto corrido sí: *TratoSeguro*).

---

## 3. Color

Los colores son tokens semánticos (ver *Colors*). Dos temas: **papel** (claro, el principal) y **noche** (oscuro).

| Token | Significa | Úsalo para |
|---|---|---|
| `papel` | el soporte | fondo de todo |
| `tinta` | la voz | texto, botón principal, fondo del ícono |
| `rosa` | el comprador | arco del candado, su lado del chat, patrones |
| `azul` / `azul-luz` | el vendedor | cuerpo del candado, su lado del chat, patrones |
| `trato` | el trato en custodia | insignia y bloques "En custodia" |
| `amarillo` | la fiesta | pago liberado, trato hecho |
| `naranja` | algo no cuadra | disputas, errores |

**Reglas**

1. **El color siempre significa algo.** Rosa nunca decora: es el comprador. Si algo no es de nadie, va en `tinta` o `papel`.
2. **Proporción típica de pantalla:** 70% papel, 20% tinta, 10% color. En celebración y redes se invierte.
3. **Texto sobre rellenos de color** (rosa, azul-luz, amarillo, naranja) siempre en `tinta` #1E2350, en ambos temas. Para texto rosa sobre papel, `rosa-texto`.
4. **Los velos** (`rosa-velo`, `azul-velo`, `trato-velo`, `amarillo-velo`, `naranja-velo`) son fondos de insignias, burbujas y avisos.
5. **Contraste**: todo texto cumple 4.5:1 sobre su fondo indicado.

---

## 4. El candado y los estados del dinero

El corazón del sistema. **El candado cambia de expresión según el estado del dinero** (grupo de recursos *Estados*):

| Estado | Expresión del candado | Insignia | Token |
|---|---|---|---|
| **Esperando pago** | entreabierto, cuerpo `papel-hundido`, cara neutra | "Esperando pago" | `tinta-suave` sobre `papel-hundido` |
| **En custodia** | cerrado, cuerpo `azul`, ojos contentos y relajados | "En custodia" | `trato` sobre `trato-velo` |
| **Liberado** | el arco salta, cuerpo `amarillo`, sonrisa abierta | "Liberado" | `tinta` sobre `amarillo-velo` |
| **En disputa** | cerrado, cuerpo `naranja`, cejas preocupadas, boca ondulada | "En disputa" | `naranja-texto` sobre `naranja-velo` |
| **Reembolsado / expirado** | entreabierto, cuerpo `rosa-velo`, boca un poco triste | "Reembolsado" | `rosa-texto` sobre `rosa-velo` |

**Reglas**

- Estas cinco caras, más la del logo, son las únicas. No se inventan expresiones por pantalla.
- La expresión **nunca** va sola: siempre la acompaña la insignia con texto.
- Las transiciones se animan: al fondear, el arco baja y cierra con un "clic"; al liberar, el arco salta y el cuerpo pasa a amarillo. Respeta `prefers-reduced-motion`.

---

## 5. Tipografía

- **Bricolage Grotesque** (Google Fonts, variable 200–800, eje opsz): titulares, texto, botones y montos.
- **DM Mono** (Google Fonts, 400/500): la **capa de evidencia**. Folios, números de serie, CLABE, fechas y horas.

Carga: `https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,200..800&family=DM+Mono:wght@400;500&display=swap`

**Reglas**

- Titulares en minúscula de oración, con interletrado negativo; TODO MAYÚSCULAS solo en el estilo `etiqueta` (mono).
- El **monto** es siempre lo más grande de una tarjeta de trato.
- Pesos: 400 texto, 600 botones y subtítulos, 700 títulos, 800 para `cartel`, `monto` y el logotipo.
- Números con separador de miles y signo de peso: `$6,200`. Centavos solo en comprobantes.

---

## 6. Lenguaje gráfico: las piezas del candado

Todo lo gráfico se construye con **las cuatro piezas del candado**. No se usan otras formas decorativas.

| Pieza | Forma | Para qué se usa |
|---|---|---|
| **El arco** | U invertida de trazo grueso y puntas redondas | Marco de fotos ("ventana de arco"), patrones de arcos, divisores, el gesto de "abrir y cerrar" en animaciones |
| **El cuerpo** | rectángulo de esquinas grandes (radio ≈ 27% del alto) | Tarjetas, contenedores, el ícono de app |
| **La cerradura** | círculo + trapecio | Viñetas de lista, marca de "verificado", patrón de casilleros, recorte para fotos pequeñas |
| **Los ojos** | dos puntos | Indicador de carga (parpadean), estados vacíos, microdetalles de personalidad |

### Patrones (grupo *Patrones*)

Ocho patrones hechos con las piezas del candado. Tres son **principales** y tienen un rol fijo; los otros cinco son **de apoyo**.

| Patrón | Rol | Úsalo en |
|---|---|---|
| **Casilleros** (`patron-casilleros.svg`) | **Principal: la marca** | Casilleros de resguardo, cada uno con su cerradura, sobre `tinta`. Es la metáfora de la custodia. Pantalla de inicio, portadas, empaques, fondos oscuros de la web. |
| **Mosaico de arcos** (`patron-mosaico-arcos.svg`) | **Principal: lo llamativo** | Arcos sólidos que encajan como azulejos. Redes, stickers, tote bags, banners de eventos. |
| **Confeti** (`patron-confeti.svg`) | **Principal: celebrar** | Piezas del candado regadas sobre `papel`. Solo para momentos de éxito: trato liberado, hitos, casos de éxito en redes. |
| Arcos anidados (`patron-arcos-anidados.svg`) | Apoyo: editorial | Fondos claros y sobrios: presentaciones, cabecera de WhatsApp, correos. |
| La cadena (`patron-cadena.svg`) | Apoyo: franja | Bordes, divisores y franjas delgadas (pie de página, bordes de flyers). |
| Abre y cierra (`patron-abre-y-cierra.svg`) | Apoyo: movimiento | Banda horizontal en web o redes; se puede animar abriendo y cerrando los arcos. |
| Monograma (`patron-monograma.svg`) | Apoyo: firma | Merch, empaques, interiores de bolsas, fondos sutiles del sitio. |
| Ojitos (`patron-ojitos.svg`) | Apoyo: calidez | Estados vacíos, mensajes de bienvenida y redes con tono juguetón. |

**Reglas de patrones**

- **Un patrón por pieza.** Nunca combines dos patrones en la misma composición.
- **El patrón es fondo, no protagonista**: siempre deja una zona limpia (papel o tinta) para el texto y el candado.
- **Escala**: en pantalla, cada módulo del patrón mide entre 24 y 48px; en impreso, entre 15 y 30mm.
- **Nunca debajo de formularios, montos ni texto menor a 16px.**

### Otros recursos

- `marco-arco.svg`: ejemplo de **ventana de arco**, la foto real del artículo dentro de un arco con borde `rosa`. Es la forma estándar de mostrar la evidencia del vendedor.
- `cerradura.svg`: el glifo de cerradura para viñetas y marcas de verificado.
- `grano.svg` (grupo *Texturas*): ruido de papel al 15–25% sobre piezas de celebración y redes.

### Reglas de ilustración

1. **Cero personas ilustradas.** Los protagonistas son el candado y los objetos reales del trato.
2. **Fotos reales en ventanas de arco**, ligeramente giradas (−6° a 6°). La evidencia del vendedor siempre se ve así.
3. **El candado puede aparecer junto a objetos** (cuidando una bici, junto a un celular), siempre con una de sus expresiones oficiales y sin extremidades.
4. **Máximo tres colores de la paleta por pieza**, más papel o tinta.
5. **Prueba de fuego:** si la pieza podría ser de cualquier fintech, está mal. Si el candado o sus piezas cuentan algo del trato, está bien.

---

## 7. Forma y espacio

- **Esquinas**: botones e insignias en píldora (`radio-pildora`); tarjetas `radio-grande` (28px), que es el radio del cuerpo del candado; campos y fotos pequeñas `radio-chico`.
- **Bordes**: 1px `linea` en reposo. Las piezas tipo póster usan 2px `linea-fuerte` + `sombra-registro`.
- **Sombras difusas**: no existen. La profundidad se da con color (`papel-elevado`) o con el desfase de registro.
- **Espaciado**: escala `esp-*` de 4px. Márgenes de pantalla en móvil: `esp-4`. Entre bloques: `esp-6`.
- **Foco**: anillo `foco` de 2px con 2px de separación en `papel`.

---

## 8. Voz y tono

Hablamos como **el candado amable**: alguien de confianza que cuida tu dinero, tutea, habla corto y celebra contigo.

| Sí | No |
|---|---|
| Tu dinero está guardado | Fondos retenidos en cuenta de custodia |
| Ana ya recibió sus $6,200 | La liquidación SPEI fue procesada exitosamente |
| Algo no cuadra. Vamos a revisarlo juntos | Se ha iniciado un procedimiento de disputa |
| Ya lo tengo, mostrar QR | Confirmar recepción del bien |
| Tu dinero, bien cuidado | Protegemos tus transacciones P2P |

**Reglas**

- Nombra a la otra persona por su nombre ("Carlos", "Ana"), nunca "la contraparte".
- Botones con verbo primero, 1 a 4 palabras, sin punto final.
- Exclamaciones solo en celebración: "¡Trato hecho!". Nunca en errores.
- Errores: qué pasó + qué hacer. "El QR ya expiró. Pídele a Carlos que lo genere de nuevo."
- El candado nunca habla en primera persona en la interfaz; la marca sí puede hacerlo en redes ("Aquí lo cuido yo").

---

## 9. Componentes

Ver *Components*. Cada uno tiene una vista previa y sus reglas:

- **Logo**: el candado, el logotipo y sus versiones.
- **Boton**: principal (tinta), secundario (contorno) y celebración (amarillo con registro).
- **InsigniaEstado**: las cinco expresiones del candado con su insignia.
- **TarjetaTrato**: el resumen de un trato con la foto en ventana de arco.
- **Celebracion**: la pantalla de pago liberado.
- **MensajeWhatsApp**: la tarjeta interactiva que se envía por WhatsApp.
- **PostSocial**: plantilla de carrusel para redes.

En código usa las variables CSS (`var(--tinta)`, `var(--esp-4)`, `var(--radio-pildora)`), nunca valores escritos a mano.

---

## 10. Aplicaciones

- **App móvil y web**: formularios y la consola de mediación son la parte **silenciosa** de la marca: papel, tinta y un acento. El candado aparece en el encabezado, en cada tarjeta de trato y en las pantallas de estado.
- **Ícono de app y avatar**: siempre `candado-icono.svg`.
- **Notificaciones**: ícono de la app y texto en la voz de la sección 8 ("Carlos fondeó $8,500. Tu dinero está guardado.").
- **WhatsApp**: la imagen del mensaje lleva el candado con la expresión del estado actual sobre el patrón de arcos anidados, más el monto y el folio.
- **Redes sociales**: carruseles con titular `cartel`, el candado con la expresión que corresponde al mensaje y fondo de color plano o el patrón de mosaico de arcos.
- **Impreso y merch**: stickers del candado en sus expresiones, sticker de puesto "aquí se vende con trato seguro", tote bags con el patrón de mosaico de arcos, empaques con casilleros o monograma.

---

## 11. Checklist antes de publicar algo

- [ ] ¿El color significa algo (comprador, vendedor, custodia, fiesta, disputa)?
- [ ] ¿Las formas salen de las piezas del candado (arco, cuerpo, cerradura, ojos)?
- [ ] ¿El estado del dinero se entiende con la cara del candado + la insignia de texto?
- [ ] ¿El logo usa la cara de boca de cerradura y no una expresión de estado?
- [ ] ¿Folios y números de serie van en DM Mono?
- [ ] ¿Hay cero personas ilustradas, cero gradientes y cero sombras difusas?
- [ ] ¿El texto suena a alguien de confianza y no a banco?
- [ ] ¿Todo texto cumple 4.5:1 de contraste?
