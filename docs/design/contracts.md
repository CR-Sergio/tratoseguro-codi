# Per-sale contracts sealed in the deal

Every deal gets its own contract. The seller picks a category and fills a guided form. The server renders
a plain summary and the full text from a versioned template. The exact text both parties read goes into
the terms hash, and each signature keeps evidence of who agreed. This closes bug B-9.

The owner chose the "solid base plus templates" path of the research `claude/INVESTIGACION-CONTRATOS` in
the claude.ai Project for December 15. This design changes no code. F-38 builds the domain and the API.
F-39 builds the screens.

## The hole it closes

- The four clauses live in `web/app.js#clauses`. Every deal shows them on the sign screen and the receipt.
- `backend/trato/domain/transition.py#terms_hash` seals the deal id, the title, the amount, the delivery
  mode, and the photos. It does not seal the clause text.
- The "Leí el trato" checkbox in `web/app.js#contract` never reaches the server, because `api.sign` sends
  only `termsHash`. `backend/trato/domain/model.py#Signature` keeps the party, the hash, and the time.

If someone edits `clauses`, every old receipt shows the new clauses next to an old hash. That is B-9.
NOM-151, identity verification, vehicles, and amendments are out of scope.

## Two shapes

### Shape A: a typed union per category

```python
class Electronics:  # one frozen dataclass per category; Item = Electronics | Tickets | Bicycle | General
    brand: str
    model: str
    imei_or_serial: str
    common: Common  # condition, notes, meeting, inspection minutes
```

Each class has its own parser, such as `parse_electronics(raw) -> Electronics | FieldErrors`, and
`render(item: Item) -> Rendered` is one `match` that pyright keeps exhaustive.

### Shape B: a validated mapping per template

```python
class Template:  # frozen; TEMPLATES: Mapping[tuple[Category, int], Template]
    category: Category
    version: int
    fields: tuple[FieldSpec, ...]  # key, label, kind, required, max_len, low, high, default, options, help
    title: Callable[[Values], str] | None  # None: the seller types the title
    render: Callable[[Values, str, Mxn], Rendered]  # Values: the parsed fields. Rendered: summary, clauses
```

`draft(category, raw, title, amount, bounds) -> Drafted | FieldErrors` is the one entry point, and the
parser, the renderer, the form, and `GET /deals/templates` all read `TEMPLATES`.

### The pick is shape B

- **One owner per fact.** The registry owns each template's keys, kinds, limits, labels, and text. The
  parser, the renderer, the form, and the route all read it. In shape A the field list lives in a class,
  in its parser, and in a second schema that the form needs for labels.
- **Callers know least.** The API calls `draft` once, and everything else reads `Terms.contract`. In
  shape A the API, the view, and the mail each handle four classes.
- **A stored deal never depends on today's code.** `Contract` keeps its values and text as plain data.
  In shape A every deal decodes through the current class, so removing a field breaks `codec.decode`.
- **The cost is string keys.** A render function that reads a key its template lacks fails at run time.
  A test renders every version with only its required fields and with all of them.

## The data shape

`model.py` has 378 lines and `transition.py` has 359, and `tools/domain_purity.py` refuses a domain file
over 400 lines. So the stored types go in a new `domain/contract_model.py`, which `model.py` re-exports for
`codec.py#_CLASSES` as it does `dispute_model.py`. The registry, `draft`, and rendering go in a new
`domain/templates.py`.

```python
class Contract:  # frozen, in backend/trato/domain/contract_model.py
    category: Category  # Literal["ELECTRONICS", "TICKETS", "BICYCLES", "GENERAL"]
    version: int
    fields: tuple[tuple[str, str | int], ...]  # parsed, in template order, defaults filled, absent optionals left out
    summary: str
    clauses: tuple[str, ...]


class SignEvidence:  # the API handler builds it; domain/ only carries it
    agreed: bool  # the body said "Leí el trato y estoy de acuerdo" was ticked
    name: str | None  # what the signer typed
    ip: str
    user_agent: str  # first 300 characters
    account_id: str | None  # the session's account when no party token matched
```

- `RecordSignature(party, terms_hash, template, version, evidence, at)` is an in-transaction effect,
  and its `template` is a `Category` or `"LEGACY"`. `store.commit` writes it as `DEAL#<id> SIG#<party>`,
  put only if absent. In `model.py`, `Terms.contract` defaults to `None` for a legacy deal, and
  `Sign.evidence` defaults to `None` because tests on main build `Sign(hash)`. `InTxEffect` gains
  `RecordSignature`, and `NotifyTemplate` gains `RECEIPT`.
- `TEMPLATES` only grows, and a new deal uses the newest version of its category. A released version
  never changes. A test pins the SHA-256 of each version's specs and of its text for a fixed sample.
- `draft` is the only constructor of `Contract`. It parses every field, collects every error, builds the
  title when the template has `title`, and renders. `bounds` holds `today` and `meet_by`, dates in Mexico
  City time (UTC-6) that the handler computes from `deps.now_ms()` and `policy.meetup_ttl_ms`.
  `tools/domain_purity.py#ALLOWED_MODULES` has no `datetime`, so date checks are plain arithmetic.
- **What the shape rules out.** An unknown category, because `Category` is a `Literal`. A title that
  contradicts brand and model, because the template builds it. A receipt whose text differs from the
  signed hash, because both read the stored `Contract`. Evidence without its signature, because both
  commit in one transaction. Python cannot hide a constructor, so the render test and review keep
  `draft` the only one.

| Kind | Accepts | Error codes |
|---|---|---|
| `TEXT` | a printable string, trimmed, inner spaces collapsed, 1 to `max_len` characters, with no invisible character, no `<` or `>`, and no link (a scheme, `www.`, an email address or a domain-like word, however spelled) | `REQUIRED`, `NOT_TEXT`, `TOO_LONG`, `HAS_LINK` |
| `CHOICE` | one of `options` | `NOT_AN_OPTION` |
| `INT` | a JSON integer, not a boolean, from `low` to `high`. A missing optional takes `default` | `NOT_A_NUMBER`, `OUT_OF_RANGE` |
| `DATE` | `YYYY-MM-DD` that exists, from `today`. `meet_date` also ends at `meet_by` | `BAD_DATE`, `OUT_OF_RANGE` |
| `TIME` | `HH:MM`, from 00:00 to 23:59 | `BAD_TIME` |
| `IMEI_OR_SERIAL`, `SERIAL` | spaces and hyphens removed, upper case. In `IMEI_OR_SERIAL`, fifteen digits are an IMEI and must pass the Luhn check digit. Anything else is a serial of 4 to 30 letters and digits | `IMEI_CHECK`, `BAD_SERIAL` |
| any key the template lacks | nothing | `UNKNOWN_FIELD` |

A `null` or an empty string counts as a missing value, so an untouched optional input is not an error.

| Template | Own fields, required first | Title | `condition` |
|---|---|---|---|
| `ELECTRONICS` | `brand` text 30, `model` text 49, `imei_or_serial`; optional `battery` int 0 to 100, `accessories` text 120 | brand and model | required |
| `TICKETS` | `event` text 72, `event_date` date, `transfer` choice `APP` or `PRINTED`; optional `event_time` time, `seat` text 40 | "Boleto: " and the event | optional |
| `BICYCLES` | `serial` serial; optional `size` text 30 | typed | required |
| `GENERAL` | none | typed | optional |
| every template, last | `condition` choice; optional `notes` text 200, `meet_place` text 100, `meet_date` date, `meet_time` time, `inspect_minutes` int 5 to 60 with default 15 | | |

Everything in `GENERAL` is optional, so the body of today's `POST /deals` makes a valid `GENERAL`
contract. `TICKETS` offers no PDF transfer, because nobody can check at the meeting that a PDF was not
sold twice. A derived title fits `MAX_TITLE`, 80 characters.

| `condition` | Label | Meaning in the text |
|---|---|---|
| `NEW` | Nuevo | sin usar y en su empaque |
| `LIKE_NEW` | Como nuevo | usado, sin marcas visibles y funciona completo |
| `GOOD` | Buen estado | con marcas leves de uso y funciona completo |
| `WITH_DETAILS` | Con detalles | con marcas visibles o fallas que quien vende describe en los detalles |
| `FOR_PARTS` | Para piezas | no funciona completo y se vende como está |

## The text of version 1

The text is plain Spanish in the voice of section 8 of `design/README.md`. Sellers fill fields, and
nobody writes legal text. `{x}` is a parsed value, and a part in brackets appears only when its values
exist. Every template uses this summary: "{title} por {amount}[, estado «{label}»]. Quien compra lo
revisa hasta {inspect_minutes} minutos en el encuentro antes de mostrar su QR."

| Template | Its own clauses, first in the text |
|---|---|
| `ELECTRONICS` | "Quien vende entrega {brand} {model}, con {IMEI o número de serie} {value}." ["La batería tiene {battery} % de salud."] ["Incluye: {accessories}."] "Quien vende declara que el equipo es suyo, que no tiene reporte de robo y que no está bloqueado." |
| `TICKETS` | "Quien vende entrega un boleto para {event}, el {event_date}[ a las {event_time}][, {seat}]." For `APP`: "En el encuentro, quien vende transfiere el boleto a la cuenta de quien compra en la app de la boletera." For `PRINTED`: "En el encuentro, quien vende entrega el boleto impreso." Then "Quien vende declara que el boleto es válido, que no se ha usado y que no se lo vendió a nadie más." |
| `BICYCLES` | "Quien vende entrega {title}, con número de serie {serial}[, talla {size}]." "Quien vende declara que la bicicleta es suya y que no tiene reporte de robo." |
| `GENERAL` | "Quien vende entrega {title}." |

The common clauses follow, in this order:

1. "Estado: {label}, es decir, {meaning}.[ Detalles que declara quien vende: {notes}.]" Without a
   condition, `GENERAL` says "Quien vende no indicó el estado; quien compra lo revisa en el encuentro."
   and `TICKETS` says nothing.
2. "Encuentro: {meet_place}, {meet_date}, {meet_time}." with the parts that exist, or "El lugar y la
   hora del encuentro los acuerdan entre ustedes."
3. "Quien compra paga {amount} con CoDi y el dinero queda guardado. Nadie lo puede mover."
4. "En el encuentro, quien compra revisa el artículo hasta {inspect_minutes} minutos. Si todo cuadra,
   muestra su QR, quien vende lo escanea y recibe su dinero."
5. "Si no se ven antes del plazo que marca la app, el dinero regresa completo a quien compra."

Dates render as "10 de diciembre de 2026" and times as "18:00", as typed, because both parties meet in
one city. Amounts render as `$9,000.00` through `notices.money`, moved into `domain/money.py`. Rendering
runs once, in `draft`, and the sign screen, the hash, the receipt, and the mail read the stored text.

## The hash

```python
if t.contract is not None:  # only when present, so every deal proposed before contracts keeps its hash
    terms["contract"] = canonical(t.contract)
```

- `canonical(c)` is `{"category", "version", "fields": dict(c.fields), "summary", "clauses": list(...)}`.
  The call stays `json.dumps(..., sort_keys=True)`, so accented text hashes as `\u` escapes.
- A deal proposed before this change has `contract = None` and hashes as before. At d5e4c18,
  `backend/tests/builders.py#new_deal` hashes to
  `04044e0e97347becc9cbd6d52363b24a7be9c3bb0efb07343eabd84689480fe8`, and the same deal with the one photo
  `"a" * 64` hashes to `177ebe31c590f249129efb5536d7e459fd8bbc98ee72a0bc853be141aa44873d`. F-38 pins both.
- `Sign` compares the client's hash with the hash stored in `Proposed` or `PartiallySigned`, so deals in
  flight at the deploy sign as before.
- `LEGACY_CLAUSES` in `templates.py` freezes the four sentences of `web/app.js#clauses` without the bold.
  `git log -G` over `web/app.js` shows them unchanged from e42b3c3, which added the file on 2026-12-02,
  to d5e4c18. A legacy deal's view has `sealed: false` and these clauses. Its receipt claims only this:
  "Estas son las condiciones que la app mostraba al firmar. No forman parte de la huella: la huella sella
  el título, el monto, la entrega y las fotos." It cannot claim that a party read them, because a party
  that signed through the API saw no text.

## Signing evidence

- The sign body gains `agreed` and `name`. The handler adds `requestContext.http.sourceIp`, the
  `user-agent` header, and the session, and passes the `SignEvidence` to `domain/` inside `Sign`.
- Both `Sign` branches that change state emit `RecordSignature`, so `store.commit` writes `SIG#<party>`
  in the same transaction as the state. A repeated signature is `NoOp` and writes nothing. `Signature`
  stays as it is, because the state drops it at funding and the receipt needs the evidence after `Closed`.
- The API records what arrives. `agreed` is true only for a JSON `true`, and `name` is `None` when
  absent. A present name has 2 to 80 characters of letters, spaces, apostrophes, periods, and hyphens, or
  it gets `400 NAME_INVALID`. The web always sends both. See open decision 1.
- Both parties see each signature's name, time, checkbox, template, and version. The IP, the user agent,
  and the account id stay in the item for `trato.ops`, a dispute, or a legal request.
- The privacy notice of F-36 must name the typed name, the IP, and the device, why we keep them, and who
  sees them. If F-36 adds a legal name to the account, the name field starts from it. The signer can
  edit it, and the server does not compare the two.

## API

| Route | Body | Returns |
|---|---|---|
| `GET /deals/templates` | | `200 {today, meetBy, templates: [{category, version, label, askTitle, fields: [{key, label, kind, required, maxLength, min, max, default, options: [{value, label}], help}]}]}`, newest versions only, no token needed |
| `POST /deals` | adds `category`, default `GENERAL`, and `fields`, default `{}`. `title` only when `askTitle` | `201` as today. `400 CATEGORY_INVALID`, `TITLE_INVALID`, or `FIELDS_INVALID` with `fields: {<key>: <code>}` for every bad field |
| `POST /deals/<id>/sign` | adds `agreed` and `name` | as today, or `400 NAME_INVALID` |
| `GET /deals/<id>` | | for parties, `contract: {category, version, label, summary, clauses, sealed}`. A legacy deal has `null` category, version, and summary |
| the receipt in the view | | each `signatures[]` entry adds `name`, `agreed`, `template`, and `version` when its `SIG#` item exists |

- **A route, not `config.json`.** It uses the existing `/deals/{proxy+}` route and the dev server's
  `/deals/` forwarding, so it needs no CDK change and no edit to the judge file
  `backend/tests/dev_server.py`. The handler is its one producer, where `config.json` has two.
- **Judge tests keep passing.** `POST /deals {title, amount}` makes a sealed `GENERAL` contract, and
  `POST /sign {termsHash}` records `agreed: false` and `name: null`. So the 45 create calls in 18 files
  and the 33 sign calls in 15 files of `backend/tests` stay valid, counted with `grep` at d5e4c18.
- `backend/tests/test_receipt.py` pins the receipt's top-level keys and wants one receipt for both
  parties, so the text lives in `view.contract`. No new key or value may contain a word of its `SECRETS`.
- A typed title and every `TEXT` field refuse links, because both reach mail.

## The email receipt

- `_settling` adds `Notify("BUYER", "RECEIPT")` and `Notify("SELLER", "RECEIPT")` to the transition into
  `Closed`. `outbox._notify` sends each only to a linked account that has an email, as F-22 does.
- `notices.compose` gains `details: str = ""` after the amount. For `RECEIPT`, `_notify` fills it from
  `handlers/receipt.py` with the text, the version, the terms hash, each signature's name and time, the
  payment, and how the deal ended. A legacy deal gets the legacy sentence instead of a version.
- F-22's rules hold: one link, no token, invite, pass, code, email, or account id, and delivery at least
  once. `backend/tests/test_notices.py` passes unchanged, since it calls `compose` with four arguments.

## Screens: F-39's contract

All copy follows section 8 of `design/README.md`. Call it "contrato electrónico con huella y fecha",
never "firma electrónica avanzada", as section 5 of the research says.

- **Elige qué vendes.** `#/nuevo` shows four cards: Electrónica, Boletos, Bicicleta, Otra cosa. Direction
  B ("Ilustrado") is not written down in this repo, so F-39's brief must attach it. Until then, follow
  section 6 of the manual: the padlock next to a phone, a ticket, a bicycle, or a box, no people.
- **The guided form** at `#/nuevo/<categoria>` comes from `GET /deals/templates`. It shows the required
  fields, then price and photos, then "El encuentro (opcional)". Each field shows its label, its help, and
  its error from `fields.<key>`. The IMEI help says "Marca *#06# para verlo." Keep `#titulo` and `#monto`.
- **The sign screen** shows the summary first, in a card "En pocas palabras", then "El contrato
  completo" with numbered clauses, the version, and the terms hash. Last come the checkbox `#acepto`, the
  field `#firma-nombre` ("Escribe tu nombre completo"), and **Firmar trato**, which asks for both. Under
  the name: "Tu nombre queda en el contrato. También guardamos la IP y el dispositivo desde donde
  firmas." A legacy deal shows `LEGACY_CLAUSES` and "Este texto no forma parte de la huella."
- **The receipt** shows the stored text, "Contrato de {label}, versión {n}", the terms hash, and per
  signature the time, "como «{name}»", and "marcó «Leí el trato y estoy de acuerdo»". A legacy deal shows
  the sentence of the hash section. F-39 deletes `clauses()`.
- `backend/tests/ui_checks/harness.py` and `ui_cancel.py` create and sign through today's screens, and a
  worker may edit them. `.claude/skills/verify/drive.py` does the same and is a judge file.

## Test plan

- **Domain, `backend/tests/test_contracts.py`.** Each kind accepts its valid values and refuses each bad
  one with its code: IMEI `490154203237518` passes, `490154203237517` fails, `2027-02-29` fails. Every
  version renders with only its required fields and with all of them, every value appears in the text,
  and the pinned digests match. `draft` reports every bad field at once and refuses a typed title where
  it builds one. Changing a clause, the summary, a field, the version, or the category changes
  `terms_hash`. The legacy hashes match, and a deal JSON written by `main` decodes with no contract.
  A sign with evidence emits one `RecordSignature`, and `Closed` notifies `RECEIPT` to both parties.
- **B-9, `backend/tests/test_bug_9_signed_text.py`, from F-38.4.** Through the API, a deal's view and
  receipt show its stored clauses, its terms hash changes when one clause changes, and the receipt keeps
  the clauses when `TEMPLATES` changes. `tools/receipt.ts` proves a test only for a brief with
  `kind: "bug"` that names it as `bugTest`, and only if the test loads at the base. So the test imports
  no new module, and the lead names it in the brief that closes B-9.
- **Properties, `backend/tests/test_contract_properties.py`.** `draft` never raises on any JSON value.
  Recomputing `terms_hash` gives the hash stored in `Proposed`, `PartiallySigned`, and `AwaitingFunds`.
- **Slice, `backend/tests/test_contracts_slice.py`.** Each category runs to `Closed`. `{title, amount}`
  alone makes a sealed `GENERAL` contract. Each `SIG#` item holds the IP, the user agent, the name, and
  the checkbox, and a sign that loses the version race writes none. The receipt is equal for both parties
  and holds no IP, user agent, or account id. The `RECEIPT` mail holds the clauses, both names, one link.
- **Browser, `backend/tests/ui_checks/ui_contract.py`.** The seller fixes a bad IMEI and creates. The
  buyer reads the summary first and cannot sign without the checkbox and a name. Both read the same text,
  version, and names on the receipt. The lead adds a `contract` journey to `drive.py`.

## Negative controls

If F-38 follows this design, no anchor in `tools/negative_controls.py#CONTROLS` moves. `import hashlib\n`
stays in `transition.py` with `terms_hash`. The `_settling` case `Propose() | Sign() | ChargeIssued() |
IssueHandoverPass() | ConfirmHandover()` stays, because the design adds no `DealInput`. `settle.py` is
untouched, and F-39 keeps `html { background: var(--papel); }` in `web/styles.css`.

The lead adds one control in F-38's branch, "the terms hash leaves out the clause text": anchor
`terms["contract"] = canonical(t.contract)` in `transition.py`, new text
`terms["contract"] = canonical(replace(t.contract, clauses=()))`, command `check_py.py pytest`, and
expected `FAILED` from the domain hash tests and the B-9 test.

## Build order

F-38 is one red task. Each unit is a commit that ends in its check.

| Unit | Scope | Check |
|---|---|---|
| F-38.1 | `contract_model.py`, `templates.py`, the money formatter | domain kind and render tests, the `draft` property, `pnpm py:check` |
| F-38.2 | `Terms.contract` and `terms_hash` | legacy hashes, decode test, domain hash tests, the hash property, `pnpm check:full` with the new control |
| F-38.3 | `Sign.evidence`, `RecordSignature`, `SIG#` in `store.commit`, `store.signatures` | domain sign tests; slice: one item per party, none after a lost race |
| F-38.4 | the routes, the view, the receipt evidence, `api.py#_receipt` moved to `handlers/receipt.py` for the outbox, the link rule | `test_contracts_slice.py`, the B-9 test, every existing test unchanged |
| F-38.5 | `RECEIPT` and `compose(details=)` | the slice mail test, `test_notices.py` unchanged |
| F-38.6 | ops lines; in `docs/hackathon/ARCHITECTURE.md`, the `SIG#` row and the divergences from `deals-domain.md`: `BICYCLES` instead of `MOBILITY` and `INSTRUMENTS`, `SIG#` beside an unchanged `Signature`, no `RequestSeal` | an ops test, `pnpm check:full` |
| F-39 | green task, after F-38.4: the screens | `ui_contract.py`, `drive.py contract`, `pnpm check:fast` |

F-38.2 and F-38.3 need an adversarial review. The hash is what both parties sign, and a wrong "only when
present" rule breaks every legacy receipt. The evidence must commit with the state or not at all. The
text rules of `draft` get the same review, because its output reaches mail. F-36's notice ships first.

## Open decisions, with the defaults that hold until the owner decides

1. **Strict signing.** The API records the checkbox and the name as they arrive. Refusing a signature
   without them means editing the 33 sign calls in 15 judge test files. The web always sends both.
2. **The other party's IP.** The receipt hides each party's IP and device from the other party, because
   an IP address shows roughly where a stranger lives. The team keeps both for a dispute or a legal request.
3. **Meeting date.** A meeting can fall at most `meetup_ttl_ms` ahead, 3 days by default, so the deal
   cannot refund before the meeting when the buyer pays at once.
4. **Condition.** Required for electronics and bicycles, optional for tickets and general.
5. **Legal review.** A Mexican lawyer reads the version 1 text before real users sign it.
