// A name is money when its last token is a clear money noun (amount, price, fee...), or when it ends
// in a word that is money only next to one (total, due, received...) and the name has a money noun too.
// So `amountDue` and `feeTotal` are money; `total`, `totalCount`, `timeoutDue` and `feeBps` are not.
const MONEY_NOUNS = new Set([
  "amount", "amounts", "amt", "price", "prices", "cost", "fee", "fees", "balance", "payout", "refund",
  "deposit", "centavos", "cents", "pesos", "mxn", "monto", "precio", "importe", "saldo", "comision",
]);
const MONEY_ONLY_WITH_A_NOUN = new Set(["total", "subtotal", "due", "received", "funds", "funded"]);

export function nameTokens(name: string): string[] {
  return name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .split(/[\s_$-]+/)
    .filter((t) => t.length > 0)
    .map((t) => t.toLowerCase());
}

export function isMoneyName(name: string): boolean {
  const tokens = nameTokens(name);
  const last = tokens.at(-1);
  if (last === undefined) return false;
  if (MONEY_NOUNS.has(last)) return true;
  return MONEY_ONLY_WITH_A_NOUN.has(last) && tokens.some((t) => MONEY_NOUNS.has(t));
}
