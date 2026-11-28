const MONEY_NOUNS = new Set([
  "amount", "amounts", "amt", "price", "prices", "cost", "fee", "fees", "total", "subtotal",
  "balance", "payout", "refund", "deposit", "funds", "funded", "received", "due", "centavos",
  "cents", "pesos", "mxn", "monto", "precio", "importe", "saldo", "comision",
]);

export function nameTokens(name: string): string[] {
  return name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .split(/[\s_$-]+/)
    .filter((t) => t.length > 0)
    .map((t) => t.toLowerCase());
}

export function isMoneyName(name: string): boolean {
  const last = nameTokens(name).at(-1);
  return last !== undefined && MONEY_NOUNS.has(last);
}
